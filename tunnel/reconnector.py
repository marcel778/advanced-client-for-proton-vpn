# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Automatic reconnection after a dropped VPN connection.

Modelled on the reconnector of Proton's GTK app (GPLv3), but runs on our
asyncio loop instead of GLib:

* A connection that was up and then fails is retried with growing pauses
  (1 s, 2 s, 4 s ... up to two minutes, with a little jitter).
* While the network is down nothing is attempted; as soon as it comes back
  (Wi-Fi to cable, wake from suspend), the next attempt starts right away.
* A connection that fails on the very first try is not retried: the user
  sees the error and decides. Only what the app started by itself is retried
  from the first failure on (keep_trying).
* Anything the user does (connect elsewhere, disconnect, switch the automatic
  reconnection off) stops the retries.
* A connection that keeps dropping right after it came up (three times within
  FLAP_SECONDS of being up) is given up: retrying would only repeat it. Seen
  with OpenVPN and Protun when NetworkManager tears the tunnel down with
  Proton's temporary kill switch. Losses of the network itself do not count.

All public methods are thread-safe.
"""
import asyncio
import logging
import random
import time
from typing import Awaitable, Callable, Optional

from .nm import BLOCK_CARDS, TUNNEL_CARD

log = logging.getLogger(__name__)

NETWORK_POLL_SECONDS = 5.0
COMMAND_SECONDS = 5.0
MAX_DELAY_SECONDS = 120.0
FLAP_SECONDS = 30.0      # a drop this soon after "connected" counts as flapping
MAX_FLAPS = 3            # ... and this many in a row stop the retries
OWN_CARDS = (*BLOCK_CARDS, TUNNEL_CARD)


async def network_is_up() -> bool:
    """Is there a way to the internet that is not Proton's own? Its block and a dead
    tunnel have routes too, so "ip route get" finds one without any network."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ip", "route", "show", "default",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return True  # cannot tell: don't block reconnection
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), COMMAND_SECONDS)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return True
    words = out.decode("utf-8", "replace").split()
    cards = [card for word, card in zip(words, words[1:]) if word == "dev"]
    return proc.returncode != 0 or any(not card.startswith(OWN_CARDS) for card in cards)


class Reconnector:
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        attempt: Callable[[], Awaitable[None]],
        publish: Callable[..., None],
        is_enabled: Callable[[], bool],
        check_network: Callable[[], Awaitable[bool]] = network_is_up,
        on_restored: Optional[Callable[[], None]] = None,
        on_dropped: Optional[Callable[[], None]] = None,
        on_given_up: Optional[Callable[[], None]] = None,
    ):
        """
        attempt:       coroutine function that reconnects to the last server.
        publish:       receives reconnectAttempt / reconnectAt (epoch ms, 0 = none)
                       for the UI.
        is_enabled:    the user's "reconnect automatically" setting.
        check_network: coroutine returning whether the network is up.
        on_restored:   called when a dropped connection is back.
        on_dropped:    called once when a connection drops and retrying starts.
        on_given_up:   called when retrying stops because the connection keeps
                       dropping right after it comes up.
        """
        self._loop = loop
        self._attempt_fn = attempt
        self._publish = publish
        self._is_enabled = is_enabled
        self._check_network = check_network
        self._on_restored = on_restored
        self._on_dropped = on_dropped
        self._on_given_up = on_given_up
        self._up_at: Optional[float] = None   # monotonic time the connection last came up
        self._flaps = 0              # drops in a row soon after coming up
        self._armed = False          # a connection was up, so a drop is worth retrying
        self._attempts = 0
        self._timer: Optional[asyncio.TimerHandle] = None
        self._waiting = False        # dropped, waiting for the next attempt or the network
        self._network_up = True
        self._poll_task: Optional[asyncio.Task] = None
        self._epoch = 0              # changes with every reset: marks running attempts as stale

    # ---------- events (any thread) ----------
    def start(self):
        self._call(self._start)

    async def aclose(self):
        """Stops everything and waits for the network poller to finish (loop thread)."""
        task = self._poll_task
        self._stop()
        if task is not None:
            try:
                await task
            except asyncio.CancelledError:
                pass

    def connection_up(self):
        """The VPN is connected."""
        self._call(self._on_up)

    def connection_lost(self, retry: bool = True, wait: Optional[float] = None):
        """The VPN went into an error state. retry=False for errors a retry cannot fix.
        wait: the connection may recover by itself, so the next attempt has so many seconds time."""
        self._call(self._on_lost, retry, wait)

    def restore(self):
        """Brings back a connection that was lost before this app was started."""
        self._call(self._restore)

    def user_action(self):
        """The user connected somewhere else or disconnected: forget the old connection."""
        self._call(self._forget)

    def keep_trying(self):
        """The connection just asked for came from the app itself and nobody is
        watching: its first failure is retried like a drop."""
        self._call(self._arm)

    def retry_now(self):
        self._call(self._retry_now)

    @property
    def is_waiting(self) -> bool:
        return self._waiting

    @property
    def attempts(self) -> int:
        """Attempts since the drop, or since the network came back."""
        return self._attempts

    # ---------- implementation (loop thread) ----------
    def _call(self, fn, *args):
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            fn(*args)
        else:
            self._loop.call_soon_threadsafe(fn, *args)

    def _start(self):
        if self._poll_task is None:
            self._poll_task = self._loop.create_task(self._poll_network())

    def _stop(self):
        self._forget()
        if self._poll_task is not None:
            self._poll_task.cancel()
            self._poll_task = None

    def _on_up(self):
        if self._up_at is None:      # the server repeats its status now and then
            self._up_at = time.monotonic()
        restored = self._waiting
        if restored:
            log.info("Reconnected after %d attempt(s)", self._attempts)
        self._reset(True)
        if restored and self._on_restored:
            self._on_restored()

    def _on_lost(self, retry: bool, wait: Optional[float] = None):
        if wait is not None:
            self._armed = True
            self._up_at = None               # no drop: the server only wants something new
        if not (retry and self._armed and self._is_enabled()):
            self._reset(False)
            self._up_at = None
            return
        if self._up_at is not None:      # first report of this drop
            soon = time.monotonic() - self._up_at < FLAP_SECONDS
            self._flaps = self._flaps + 1 if soon else 0
            self._up_at = None
            if self._flaps >= MAX_FLAPS:
                log.warning("Connection dropped %d times right after connecting: giving up", self._flaps)
                self._forget()
                if self._on_given_up:
                    self._on_given_up()
                return
            self._loop.create_task(self._has_network())      # the next attempt may already find it back
        first_drop = not self._waiting
        self._waiting = True
        self._schedule(wait)
        if first_drop and self._on_dropped:
            self._on_dropped()

    def _arm(self):
        self._armed = True

    def _restore(self):
        self._arm()
        self._on_lost(True)

    def _forget(self):
        self._reset(False)
        self._flaps = 0
        self._up_at = None

    def _reset(self, armed: bool):
        self._cancel_timer()
        self._armed = armed
        self._attempts = 0
        self._waiting = False
        self._epoch += 1
        self._publish(reconnectAttempt=0, reconnectAt=0)

    def _retry_now(self):
        if self._waiting:
            self._cancel_timer()
            self._fire()

    def _cancel_timer(self):
        if self._timer is not None:
            self._timer.cancel()

    def _schedule(self, delay: Optional[float] = None):
        self._cancel_timer()
        if delay is None:
            delay = min(2 ** self._attempts, MAX_DELAY_SECONDS) * random.uniform(0.9, 1.1)
        self._timer = self._loop.call_later(delay, self._fire)
        self._publish(reconnectAttempt=self._attempts + 1,
                      reconnectAt=int((time.time() + delay) * 1000))
        log.info("Reconnection attempt #%d in %.1f s", self._attempts + 1, delay)

    def _fire(self):
        was_down = not self._network_up
        self._network_up = True      # the attempt asks for itself; the poller must not start a second one over it
        self._loop.create_task(self._run_attempt(self._epoch, was_down))

    async def _has_network(self) -> bool:
        up = await self._check_network()
        if not up:
            self._flaps = 0      # without a network every tunnel drops: that says nothing about this one
        return up

    async def _run_attempt(self, epoch, was_down):
        network_up = await self._has_network()
        if epoch != self._epoch:
            # The user disconnected or connected elsewhere while the network
            # was being checked: this attempt is no longer wanted.
            return
        if not network_up:
            # No network: wait for it, the poller triggers the next attempt.
            self._network_up = False
            self._attempts += 1
            self._schedule()
            return
        if was_down:
            self._attempts = 0       # those without a network say nothing about the server
        self._attempts += 1
        # reconnectAt is left as is: the service switches to "connecting" next,
        # and a failed attempt schedules (and publishes) the following one.
        self._publish(reconnectAttempt=self._attempts)
        try:
            await self._attempt_fn()
        except Exception:  # pylint: disable=broad-except
            log.exception("Reconnection attempt failed")
            if epoch == self._epoch:
                self._schedule()

    async def _poll_network(self):
        while True:
            await asyncio.sleep(NETWORK_POLL_SECONDS)
            if self._waiting and not self._is_enabled():
                self._reset(False)      # switched off while retrying; an attempt under way may still get through
            if not self._waiting:       # each attempt asks for itself first
                self._network_up = True
                continue
            up = await self._check_network()
            came_back = up and not self._network_up
            self._network_up = up
            if came_back and self._waiting:
                log.info("Network is back, reconnecting now")
                self._attempts = 0
                self._schedule(delay=1.0)
