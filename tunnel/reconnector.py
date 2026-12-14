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
  sees the error and decides.
* Anything the user does (connect elsewhere, disconnect) stops the retries.
* A connection that keeps dropping right after it came up (three times within
  FLAP_SECONDS of being up) is given up: retrying would only repeat it. Seen
  with OpenVPN and Protun when NetworkManager tears the tunnel down with
  Proton's temporary kill switch.

All public methods are thread-safe.
"""
import asyncio
import logging
import random
import time
from typing import Awaitable, Callable, Optional

log = logging.getLogger(__name__)

NETWORK_POLL_SECONDS = 5.0
MAX_DELAY_SECONDS = 120.0
FLAP_SECONDS = 30.0      # a drop this soon after "connected" counts as flapping
MAX_FLAPS = 3            # ... and this many in a row stop the retries


async def network_is_up() -> bool:
    """Same check as Proton's app: is there any route to the internet?"""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ip", "route", "get", "192.0.2.1",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        return await proc.wait() == 0
    except OSError:
        return True  # cannot tell: don't block reconnection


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

    def stop(self):
        self._call(self._stop)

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

    def connection_lost(self, retry: bool = True):
        """The VPN went into an error state. retry=False for errors a retry cannot fix."""
        self._call(self._on_lost, retry)

    def user_action(self):
        """The user connected somewhere else or disconnected: forget the old connection."""
        self._call(self._forget)

    def retry_now(self):
        self._call(self._retry_now)

    @property
    def is_waiting(self) -> bool:
        return self._waiting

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
        self._up_at = time.monotonic()
        restored = self._waiting
        if restored:
            log.info("Reconnected after %d attempt(s)", self._attempts)
        self._reset(True)
        if restored and self._on_restored:
            self._on_restored()

    def _on_lost(self, retry: bool):
        if not (retry and self._armed and self._is_enabled()):
            self._reset(False)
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
        first_drop = not self._waiting
        self._waiting = True
        self._schedule()
        if first_drop and self._on_dropped:
            self._on_dropped()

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
            self._timer = None

    def _schedule(self, delay: Optional[float] = None):
        self._cancel_timer()
        if delay is None:
            delay = min(2 ** self._attempts, MAX_DELAY_SECONDS) * random.uniform(0.9, 1.1)
        self._timer = self._loop.call_later(delay, self._fire)
        self._publish(reconnectAttempt=self._attempts + 1,
                      reconnectAt=int((time.time() + delay) * 1000))
        log.info("Reconnection attempt #%d in %.1f s", self._attempts + 1, delay)

    def _fire(self):
        self._timer = None
        if not self._waiting:
            return
        self._loop.create_task(self._run_attempt())

    async def _run_attempt(self):
        epoch = self._epoch
        network_up = await self._check_network()
        if epoch != self._epoch or not self._waiting:
            # The user disconnected or connected elsewhere while the network
            # was being checked: this attempt is no longer wanted.
            return
        if not network_up:
            # No network: wait for it, the poller triggers the next attempt.
            self._network_up = False
            self._attempts += 1
            self._schedule()
            return
        self._attempts += 1
        # reconnectAt is left as is: the service switches to "connecting" next,
        # and a failed attempt schedules (and publishes) the following one.
        self._publish(reconnectAttempt=self._attempts)
        try:
            await self._attempt_fn()
        except Exception:  # pylint: disable=broad-except
            log.exception("Reconnection attempt failed")
            if self._waiting and epoch == self._epoch:
                self._schedule()

    async def _poll_network(self):
        while True:
            await asyncio.sleep(NETWORK_POLL_SECONDS)
            up = await self._check_network()
            came_back = up and not self._network_up
            self._network_up = up
            if came_back and self._waiting:
                log.info("Network is back, reconnecting now")
                self._attempts = 0
                self._schedule(delay=1.0)
