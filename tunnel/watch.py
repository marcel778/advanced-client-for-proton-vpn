# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Compares what the window shows with what the VPN connection really does.

Proton's library reports "connected" and "disconnected" only when its own steps
are through. If one of them fails (most often because the card of its kill
switch is already gone), nobody is told; and after a restart of NetworkManager
Proton no longer hears that a tunnel has ended. The window would go on showing a
protection that is not there, or wait for ever. So one task looks every two
seconds, and puts right what stays wrong for several looks in a row. A block that
is ended leaves traffic open: it comes back without waiting for the next looks.

Runs on the loop of the ProtonService. Everything that changes connections or
blocks holds the connector's lock, so Proton handles no event meanwhile.
"""
import asyncio
import collections
import logging
import socket
import time

from . import guard, lost
from .nm import BLOCK_CARDS, IPV6_BLOCK_CARDS, PASSING_BLOCK, PERMANENT_BLOCK, TUNNEL_CARD, NetworkManager
from .routes import cards_of_table, diverted, main_routes, past_tunnel, ways_out
from .runner import daemon_job

log = logging.getLogger(__name__)

LOOK_SECONDS = 2.0
ASK_KERNEL_SECONDS = 30.0       # the ways that packets take are looked up again after this time
NETWORK_LOSS_SECONDS = 20.0     # a VPN reported as ended this soon after the network went with it
PERMANENT = 2                   # Proton's kill switch setting that blocks without a VPN, too

UNTOLD = "Proton did not report this state"
GONE = "NetworkManager does not know the connection any more"
NO_BLOCK = "its kill switch or IPv6 protection was ended"
UNSETTLED = "its blocks could not be put right"
STRANDED = "the next server does not start"
OPEN = "Proton could not put up its block"
STUCK = "no result"
LEFT_OVER = "a tunnel that nobody ends is still there"
UNEXPLAINED = "a permanent block is up although the kill switch is not permanent here"
# so many looks in a row until something is done (OpenVPN itself may take 60 s to connect)
LOOKS = {UNTOLD: 2, NO_BLOCK: 2, GONE: 3, UNSETTLED: 3, STRANDED: 3, LEFT_OVER: 3, OPEN: 3,
         UNEXPLAINED: 3, STUCK: 45}


class ConnectionWatch:
    def __init__(self, tell, is_unanswered, will_reconnect, on_diverted, on_exit, follow_setting, proton_app_runs, on_stale_dns):
        """
        tell:           shows a state of Proton's connector in the window.
        is_unanswered:  whether a connected state still waits for the VPN server.
        will_reconnect: whether a lost connection is restored by itself.
        on_diverted:    gets the ranges of the internet that go past the tunnel, whenever they change.
        on_exit:        gets after an error whether the internet is blocked, and whether only names are not resolved.
        follow_setting: tells Proton without a connection which kill switch the settings file asks for.
        proton_app_runs: whether Proton's own app is open.
        on_stale_dns:   gets whether NetworkManager holds on to the name server of an ended tunnel.
        """
        self._tell = tell
        self._is_unanswered = is_unanswered
        self._will_reconnect = will_reconnect
        self._on_diverted = on_diverted
        self._on_exit = on_exit
        self._follow_setting = follow_setting
        self._proton_app_runs = proton_app_runs
        self._on_stale_dns = on_stale_dns
        self._stale_dns = self._told_stale_dns = False       # at the last look, and what on_stale_dns got last
        self._told_diverted = []       # what on_diverted got last
        self._diverted = False         # the kernel's last answer ...
        self._asked = None             # ... the connection and routes it is about ...
        self._ask_again_at = 0.0       # ... and how long it holds
        self._exit_seen = None         # the cards and routes at the last question for the way out ...
        self._exit_again_at = 0.0      # ... and when it is asked again without a change
        self.servers = collections.deque(maxlen=50)     # addresses of the VPN servers of this run, the latest last
        self._nm = NetworkManager()
        self.connector = None          # Proton's, as soon as there is one
        self._task = None
        self._told = None              # the last state Proton reported
        self._unsettled = None         # a state whose steps did not all run, so its blocks may be wrong
        self._tuns_before = set()      # OpenVPN's cards before connecting ...
        self._own_tun = None           # ... and the one that came with our connection
        self._block_seen_for = None    # the state, connection and setting whose block has been looked at
        self._refusal_expected = False
        self._was_lost = False         # the answer of was_lost()

    def start(self):
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self):
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    # ---------- what the service tells and asks ----------
    @property
    def told(self):
        return self._told

    def heard(self, state):
        """Proton reported state."""
        self._told = state
        if type(state).__name__ != "Connected":
            return
        self._refusal_expected = False
        address = state.context.connection.server_ip
        if address not in self.servers:
            self.servers.append(address)
        if self._own_tun is None and str(state.context.connection.protocol).startswith("openvpn"):
            new = self._nm.tun_cards() - self._tuns_before
            if len(new) == 1:
                self._own_tun = new.pop()

    @property
    def network_was_lost(self) -> bool:
        """Networking was switched off a moment ago, and the VPN went with it: nobody wished that."""
        off_at = self._nm.networking_off_at
        return off_at is not None and time.monotonic() - off_at < NETWORK_LOSS_SECONDS

    def lost_with_network(self, connection):
        self._nm.ended(connection)

    def stopped_half_way(self, state):
        """One of Proton's steps for this state has failed, and those after it did not run."""
        if type(state).__name__ in ("Connected", "Disconnected"):      # nothing else may run twice
            self._unsettled = state

    def refused_once(self, state) -> bool:
        """Proton's tunnel service refuses the first attempt after its tunnel was cut
        off, and cleans up in doing so: the next one works."""
        if (self._refusal_expected and type(state).__name__ == "Error"
                and type(state.context.event).__name__ == "UnexpectedError"):
            self._refusal_expected = False
            return True
        return False

    # ---------- before Proton changes anything ----------
    async def tidy_blocks(self):
        """Never raises: whatever goes wrong here, Proton's own steps go on as before."""
        try:
            await self._nm.tidy_blocks()
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Looking for ended blocks failed: %r", exc)

    async def remove_unfinished(self):
        try:
            await self._nm.remove_unfinished()
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Looking for unfinished connections failed: %r", exc)

    async def _remove_old_ways(self):
        try:
            await guard.remove_old_ways()
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Looking for ways to earlier servers failed: %r", exc)

    async def was_lost(self, kill_switch) -> bool:
        """At the start, before anything is changed: whether the kill switch has gone on blocking since the app ended.
        The block of the setting "on" goes with a disconnect and with a restart of the computer; the permanent one
        says nothing. Without an answer it stays, as the user can lift it. Never raises."""
        if not kill_switch:
            return False
        if not self._was_lost:       # else a start before this one has failed, and may have removed the block
            try:
                self._was_lost = (lost.stored_since_boot() if kill_switch == PERMANENT
                                  else await self._nm.has_passing_block())
            except Exception as exc:  # pylint: disable=broad-except
                log.warning("Looking for a lost connection failed: %r", exc)
                self._was_lost = True
        return self._was_lost

    async def find_own_tun(self):
        """At the start: the card of OpenVPN that an earlier run has left is the one that our own routing table
        leads the internet to. Never raises."""
        try:
            tuns = self._nm.tun_cards()
            if tuns:
                own = await daemon_job(cards_of_table, guard.TUNNEL_TABLE)
                self._own_tun = next((tun for tun in tuns if tun[0] in own), None)
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Looking for OpenVPN's card failed: %r", exc)

    async def clear_the_way(self):
        """Call this right before every connect."""
        async with self.connector._lock:  # pylint: disable=protected-access
            await self.tidy_blocks()
            await self.renew_block()
            await self._cut_off_left_over(connecting=True)
            await self._remove_old_ways()
            self._tuns_before = self._nm.tun_cards()
            self._own_tun = None

    async def block_before_change(self):
        """Without a block from the kill switch, Proton blocks between two servers only when the old tunnel is gone:
        meanwhile everything would go out in the open. The setting does not say whether there is one, Proton's app
        may have just changed it. Call this with the connector's lock, before the change. Never raises."""
        state = self.connector.current_state
        if type(state).__name__ in ("Connected", "Error"):
            try:
                await state.context.kill_switch.enable(permanent=state.context.kill_switch_setting == PERMANENT)
            except Exception as exc:  # pylint: disable=broad-except
                log.warning("Blocking before the change of servers failed: %r", exc)

    async def renew_block(self):
        """A block that Proton's app or an earlier version has put up is still in the main routing table, where
        the network can get around it, and Proton keeps the one it finds. And if Proton's library has changed
        since, ours would block its tunnels. Call this with the connector's lock. Never raises."""
        try:
            from proton.vpn.connection.enum import KillSwitchSetting
            state = self.connector.current_state
            kind, kill_switch = type(state).__name__, state.context.kill_switch
            setting = state.context.kill_switch_setting
            if (kind == "Disconnected" and setting != KillSwitchSetting.PERMANENT
                    or not await self._nm.has_block_outside(guard.block_table())):
                return
            if setting == KillSwitchSetting.OFF:       # a connect follows, and puts it up again
                await kill_switch.enable()      # first, so nothing gets out meanwhile
                await kill_switch.disable_ipv6_leak_protection()
            elif guard.foreign_tunnel():
                pass            # beside it a new block would be in the main table, too
            elif kind == "Connected":
                # Only while a tunnel with routes of its own holds the traffic, so nothing gets out meanwhile
                await kill_switch.enable_ipv6_leak_protection()       # not every tunnel takes IPv6
                try:
                    await kill_switch.disable()
                    await self.put_up_block(state)
                finally:                # also after a failure: without any block the watch puts it up
                    await kill_switch.disable_ipv6_leak_protection()
            elif kind in ("Disconnected", "Error"):
                # The other block first, which takes the place of the old one: so there is always one
                permanent = setting == KillSwitchSetting.PERMANENT
                await kill_switch.enable(permanent=not permanent)
                for _ in range(30):        # NetworkManager lists it a little longer, and Proton keeps one that it finds
                    if (PERMANENT_BLOCK if permanent else PASSING_BLOCK) not in (await self._nm.look(None)).names:
                        break
                    await asyncio.sleep(0.1)
                await kill_switch.enable(permanent=permanent)
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Renewing the block failed: %r", exc)

    async def put_up_block(self, state):
        """The block that belongs to a connected state (call it with the connector's lock)."""
        from proton.vpn.connection.enum import KillSwitchSetting
        context = state.context
        if context.kill_switch_setting == KillSwitchSetting.OFF:
            await context.kill_switch.enable_ipv6_leak_protection()
            return
        # WireGuard's own packets need a way around the block. Proton sets it only while
        # connecting; it is lost with the next network if the app was restarted since.
        wireguard = context.connection.protocol == "wireguard"
        await context.kill_switch.enable(context.connection.server if wireguard else None,
                                         permanent=context.kill_switch_setting == KillSwitchSetting.PERMANENT)

    # ---------- the watch ----------
    async def _run(self):
        found, looks = None, 0
        said = failed = no_routes = None     # what is in the log already: some things stay wrong for a long time
        while True:
            block_ended = await self._next_look()
            try:
                state = self.connector.current_state
                now = type(state).__name__, state.context.connection, await self._look(state)
                if now != found:
                    looks = 0
                # one that comes early says nothing about how long anything else has been wrong
                counts = not block_ended or now[2] == NO_BLOCK
                looks += counts
                if block_ended and counts and now[0] != "Disconnected" and not self._proton_is_busy():
                    looks = LOOKS[NO_BLOCK]     # without a VPN, Proton's app may just be lifting it on purpose
                found = now
                if not now[2]:
                    said = failed = None
                if counts and looks == LOOKS.get(now[2]):
                    if now != said:
                        log.warning("Proton's connection is %s, but: %s", now[0], now[2])
                    said = now
                    if now[2] == NO_BLOCK:
                        found = None            # it may be ended again before the next look
                    await self._put_right(state, now[2])
                await self._look_at_block(state)
            except Exception as exc:  # pylint: disable=broad-except
                found = None
                if repr(exc) != failed:         # e.g. no NetworkManager at all
                    log.warning("Looking after the connection failed: %r", exc)
                failed = repr(exc)
            try:
                await self._look_at_routes(self.connector.current_state)
                await self.look_at_exit()
                no_routes = None
            except Exception as exc:  # pylint: disable=broad-except
                if repr(exc) != no_routes:
                    log.warning("Looking for traffic past the tunnel failed: %r", exc)
                no_routes = repr(exc)

    def _proton_is_busy(self) -> bool:
        return self.connector._lock.locked()  # pylint: disable=protected-access

    async def _next_look(self) -> bool:
        """Waits for it. True: it comes early, because one of Proton's blocks has just ended."""
        ended = self._nm.block_ended
        try:
            await asyncio.wait_for(ended.wait(), LOOK_SECONDS)
        except asyncio.TimeoutError:
            return False
        ended.clear()
        return True

    async def _look(self, state) -> str:
        """What is wrong with Proton's current state, "" if nothing is."""
        kind, connection = type(state).__name__, state.context.connection
        view = await self._nm.look(connection)
        self._look_at_dns(view.stale_dns)
        if state is not self.connector.current_state:
            return ""
        up = kind == "Connected" and view.running
        locked = self._proton_is_busy()
        open_ = view.running and view.networking and not view.blocked and not locked
        if view.active is None and (up or kind == "Disconnecting" and view.running):
            return GONE
        if kind == "Disconnected" and state.context.reconnection:
            # Proton goes on to the next server without letting go of its lock
            return "" if locked else STRANDED
        if kind == "Connecting" and open_:
            return OPEN          # the block comes before the tunnel: there will not be one
        if kind in ("Connecting", "Disconnecting"):
            return STUCK
        if state is not self._told:
            return UNTOLD
        if view.running and self._is_still(self._unsettled):
            return UNSETTLED
        setting = state.context.kill_switch_setting
        must_block = setting == PERMANENT or kind == "Error" and setting
        if up and not view.blocked or open_ and must_block:
            return NO_BLOCK
        if self._is_unanswered(state):
            return STUCK
        if (kind == "Disconnected" and setting != PERMANENT and view.permanent and not view.tunnel
                and not locked):
            return UNEXPLAINED         # Proton's app has put it up, or it has signed out and left it there
        return LEFT_OVER if kind == "Disconnected" and self._left_over(view) else ""

    def _look_at_dns(self, stale):
        """Told when it is still there at the next look: a tunnel may just be starting or ending."""
        first, self._stale_dns = stale and not self._stale_dns, stale
        if not first and stale != self._told_stale_dns:
            self._told_stale_dns = stale
            self._on_stale_dns(stale)

    async def _look_at_block(self, state):
        """Once for each state and setting of a connection: Proton keeps a block that it finds, also one in the main routing table."""
        kind, setting = type(state).__name__, state.context.kill_switch_setting
        seen = kind, state.context.connection, setting
        if kind not in ("Connected", "Disconnected", "Error"):
            return
        if kind != "Connected" and setting and (self._proton_is_busy() or await self._block_is_in_use()):
            self._block_seen_for = None     # that ends some time, and may leave an old block: the next look asks again
            return
        if seen == self._block_seen_for:
            return
        self._block_seen_for = seen
        if setting:
            async with self.connector._lock:  # pylint: disable=protected-access
                if self._is_still(state):
                    await self.renew_block()

    async def _block_is_in_use(self) -> bool:
        """Whether an old block is up that is better left alone without a VPN of our own: beside another tunnel the
        new one would be in the main table, too, and Proton's app may be changing its blocks right now. If two
        programs do that at the same time, NetworkManager crashes."""
        return (await self._nm.has_block_outside(guard.block_table())
                and (guard.foreign_tunnel() or await self._proton_app_runs()))

    async def _look_at_routes(self, state):
        """Whether the network leads traffic past the tunnel. Reading the routes costs next to nothing; only if
        one could do that, a program is started to ask the kernel."""
        connection, routes = state.context.connection, []
        if type(state).__name__ == "Connected":
            # Proton may leave its way to an earlier server there
            routes = diverted(main_routes(), [connection.server_ip, *self.servers])
        now = time.monotonic()
        if (connection, routes) == self._asked and now < self._ask_again_at:
            return
        found = [net for net, _card in await daemon_job(past_tunnel, routes)] if routes else []
        if not self._is_still(state):
            return
        # the tunnel may just be starting: a diversion counts when it is still there at the next look
        first = bool(found) and not self._diverted
        self._diverted, self._asked = bool(found), (connection, routes)
        self._ask_again_at = now if first else now + ASK_KERNEL_SECONDS
        if not first and found != self._told_diverted:
            self._told_diverted = found
            self._on_diverted(found)

    async def look_at_exit(self, again=False):
        """After an error: whether anything still gets out. Not only a block holds the traffic, but also a tunnel
        whose server is silent; and another VPN may come before both. again: also if nothing has changed."""
        state = self.connector.current_state
        if type(state).__name__ != "Error":
            return
        cards = [name for _number, name in socket.if_nameindex()]
        seen, now = (cards, main_routes()), time.monotonic()
        if not again and seen == self._exit_seen and now < self._exit_again_at:
            return
        # a card that is just coming up has no routes yet, so after a change the next look asks once more
        self._exit_again_at = now + (ASK_KERNEL_SECONDS if seen == self._exit_seen else 0)
        self._exit_seen = seen
        ways = await self._ways_out()
        if ways and self._is_still(state):          # without a network there is nothing to tell
            blocked = ways <= {*BLOCK_CARDS, TUNNEL_CARD, *(self._own_tun or ())[:1]}
            self._on_exit(blocked, not blocked and self._names_taken())

    @staticmethod
    async def _ways_out() -> set:
        """The cards that packets take to the internet now, none without a network."""
        ways = set().union(*await daemon_job(ways_out))
        # Proton's IPv6 protection is a way for IPv6 also when the network is gone
        return ways if ways.difference(IPV6_BLOCK_CARDS) else set()

    @staticmethod
    def _names_taken() -> bool:
        """Proton's IPv6 protection names a server that does not exist for all names."""
        return any(name in IPV6_BLOCK_CARDS for _number, name in socket.if_nameindex())

    async def finds_only_blocks(self) -> bool:
        """Whether Proton's blocks keep this app from the internet, too. Never raises."""
        try:
            ways = await self._ways_out()
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Looking for a way out failed: %r", exc)
            return False
        return bool(ways) and ways.issubset(BLOCK_CARDS)

    async def free_names(self) -> bool:
        """For a start that does not reach Proton: after a drop without the kill switch the internet is open, but
        Proton's IPv6 protection is still up, and with it no name is found, Proton's own neither. So it goes; the
        next connection puts it up again. Returns whether that was the case. Never raises."""
        try:
            async with self.connector._lock:  # pylint: disable=protected-access
                state = self.connector.current_state
                if (type(state).__name__ != "Error" or state.context.kill_switch_setting
                        or not self._names_taken()
                        or not (await self._ways_out()).difference(BLOCK_CARDS)):
                    return False
                await state.context.kill_switch.disable_ipv6_leak_protection()
                for _ in range(20):         # the card goes a moment later; one that stays must not start this over and over
                    if not self._names_taken():
                        return True
                    await asyncio.sleep(0.1)
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Lifting the IPv6 protection failed: %r", exc)
        return False

    def _left_over(self, view) -> str:
        """The card of a tunnel that nobody ends any more. Stealth, Smart, Proton WireGuard and OpenVPN keep it
        in a program that survives a restart of NetworkManager: it goes on after "disconnect", or, once its way to
        the server is gone, swallows every packet, also those of the next attempt."""
        if view.tunnel:
            return ""        # somebody's tunnel, but not a forgotten one
        # only Proton's own program leaves a card of this kind; one of WireGuard in the kernel is somebody else's
        cards = [TUNNEL_CARD] if self._nm.is_tun(TUNNEL_CARD) else []
        if self._own_tun in self._nm.tun_cards():
            cards.append(self._own_tun[0])
        return next((card for card in cards if card in view.names), "")

    async def _cut_off_left_over(self, connecting):
        """connecting: a new connection follows, so nothing may get out meanwhile. Never raises."""
        try:
            from proton.vpn.connection.enum import KillSwitchSetting
            state = self.connector.current_state
            # When networking comes back, NetworkManager starts WireGuard again by itself. Proton ends that
            # tunnel next, and hears only after this look when it is gone.
            card = self._left_over(await self._nm.look(state.context.connection))
            if not card:
                return
            if (connecting and type(state).__name__ != "Disconnected"
                    and state.context.kill_switch_setting == KillSwitchSetting.OFF):
                await state.context.kill_switch.enable()      # as Proton does between two servers
            await self._nm.cut_off(card)
            self._refusal_expected = card == TUNNEL_CARD
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Looking for a left-over tunnel failed: %r", exc)

    def _is_still(self, state) -> bool:
        """The agent repeats "connected" now and then, each time with a new state object."""
        now = self.connector.current_state
        return type(now) is type(state) and now.context.connection is state.context.connection

    async def _put_right(self, state, wrong):
        from proton.vpn.connection import events
        kind, context = type(state).__name__, state.context
        if wrong == UNTOLD:
            self._tell(state)
            if kind != "Error":
                await self._settle(state)
        elif wrong == UNSETTLED:
            await self._settle(state)
        elif wrong == UNEXPLAINED or wrong == NO_BLOCK and kind == "Disconnected":
            await self._follow_setting()      # Proton's app may have put it up or lifted it on purpose
            await self._settle(state)
        elif wrong == NO_BLOCK:
            async with self.connector._lock:  # pylint: disable=protected-access
                if self._is_still(state):
                    await self._nm.tidy_blocks()
                    await self.put_up_block(state)
        elif wrong == LEFT_OVER:
            async with self.connector._lock:  # pylint: disable=protected-access
                if self._is_still(state):
                    await self._cut_off_left_over(connecting=False)
        elif wrong == STRANDED:
            await self._feed(events.Up, context.reconnection)
        elif wrong == GONE:            # tell Proton what NetworkManager did not
            async with self.connector._lock:  # pylint: disable=protected-access
                if not self._is_still(state):
                    return
                await self._cut_off_left_over(connecting=bool(context.reconnection)
                                              or kind == "Connected" and self._will_reconnect())
            await self._feed(events.DeviceDisconnected, context.connection)
        else:                          # as if the server had not answered: the block stays (a disconnect lifts it)
            await self._feed(events.Timeout, context.connection)

    async def _settle(self, state):
        self._unsettled = state
        async with self.connector._lock:  # pylint: disable=protected-access
            if self._is_still(state):
                await self.finish(state)

    async def finish(self, state):
        """Proton's steps for a connected or disconnected state stop at the first failure: here they run
        again, so what is left of its blocks goes, or comes back, as the setting says. Until that works it is
        tried again: otherwise the internet stays blocked for no visible reason. Call this with the connector's lock."""
        self._unsettled = state
        await self.tidy_blocks()       # Proton would wait for an ended block in vain
        await state.run_tasks()
        self._unsettled = None

    async def finish_steps(self):
        """Quitting: waits for Proton's steps, and those that have failed get one more chance."""
        async with self.connector._lock:  # pylint: disable=protected-access
            if self._is_still(self._unsettled):
                await self.finish(self.connector.current_state)

    async def _feed(self, event, connection):
        """An event for Proton's state machine, as if NetworkManager had reported it."""
        from proton.vpn.connection.events import EventContext
        await self.connector._on_connection_event(  # pylint: disable=protected-access
            event(EventContext(connection=connection)))
