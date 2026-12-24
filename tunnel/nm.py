# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
What NetworkManager really holds of Proton's connection: the connection itself,
the blocks of the kill switch, and what is left over of both.

Each of Proton's clients of NetworkManager belongs to the thread of its GLib loop,
so its lists are read there. Changes go through nmcli, with the user's own rights.
"""
import asyncio
import contextlib
import functools
import importlib
import logging
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any, NamedTuple

log = logging.getLogger(__name__)

NET = Path("/sys/class/net")
TUNNEL_CARD = "proton0"          # WireGuard, Stealth, Smart and Proton WireGuard
TUNNEL_PREFIX = "ProtonVPN "     # names of Proton's connections
BLOCK_PREFIX = "pvpn-"           # names of Proton's kill switch and IPv6 protection
PERMANENT_BLOCK = "pvpn-killswitch-perm"
PASSING_BLOCK = "pvpn-killswitch"          # that of the kill switch "on"
# Proton's dummy cards: what is routed there goes nowhere
KILL_SWITCH_CARDS = ("pvpnksintrf0", "pvpnksintrf1", "pvpnrouteintrf0", "pvpnrouteintrf1")
IPV6_BLOCK_CARDS = ("ipv6leakintrf0", "ipv6leakintrf1")
BLOCK_CARDS = KILL_SWITCH_CARDS + IPV6_BLOCK_CARDS
TUNNEL_DNS_PRIORITY = -1500      # of the name servers of Proton's tunnels


class View(NamedTuple):
    running: bool      # NetworkManager itself
    active: Any        # its object for the connection asked about, or None
    names: set         # names of all active connections
    blocked: bool      # one of Proton's blocks is up
    networking: bool   # not switched off as a whole: then nothing can be put up
    tunnel: bool       # one of Proton's tunnels is up, no matter whose
    permanent: bool    # the block of the kill switch "permanent" is up
    stale_dns: bool = False      # the name server of an ended tunnel comes before all others


# The type counts as well as the name: a Wi-Fi's connection has the name that the network gives itself.
def is_tunnel(connection) -> bool:
    return (connection.get_id() or "").startswith(TUNNEL_PREFIX) and connection.get_connection_type() in (
        "wireguard", "vpn")


def is_block(connection) -> bool:
    return (connection.get_id() or "").startswith(BLOCK_PREFIX) and connection.get_connection_type() == "dummy"


def is_stale_dns(entry) -> bool:
    """When OpenVPN replaces its card (its server was silent for a minute), NetworkManager 1.54 keeps the entry of
    the old one for good. VPNs without a card, as with IPsec, have such entries, too, but not with this priority."""
    return entry.get_vpn() and not entry.get_interface() and entry.get_priority() == TUNNEL_DNS_PRIORITY


def on_own_thread(proton, look) -> Future:
    """look() on the thread that owns this client of Proton's; at once if that is the one that asks."""
    future = Future()
    future.set_running_or_notify_cancel()

    def run():
        try:
            future.set_result(look())
        except BaseException as exc:  # pylint: disable=broad-except
            future.set_exception(exc)
    # the first name is that of the client for the tunnel, the other one of those for the blocks
    start = getattr(proton, "_run_on_main_loop_thread", None) or proton._run_on_glib_loop_thread  # pylint: disable=protected-access
    start(run)
    return future


async def _read(fn):
    """fn(client) on the thread that owns Proton's client."""
    from proton.vpn.backend.networkmanager.core.nmclient import NMClient
    # the first use connects to NetworkManager and waits for it
    proton = await asyncio.get_running_loop().run_in_executor(None, NMClient)
    found = on_own_thread(proton, lambda: fn(proton._nm_client))  # pylint: disable=protected-access
    return await asyncio.wait_for(asyncio.wrap_future(found), 5)


def keep_proton_to_threads():
    """Proton itself reads some of the lists on the thread that asks, while the one that owns them changes and
    frees them: sooner or later the app crashes over that. Call this before Proton's library connects."""
    for module, names in (("core.nmclient", ("get_active_connection", "get_connection")),
                          ("killswitch.wireguard.nmclient", (
                              "get_physical_devices", "start_monitoring_network_config_changes",
                              "stop_monitoring_network_config_changes", "add_route_to_device",
                              "remove_route_from_device"))):
        try:
            client = importlib.import_module(f"proton.vpn.backend.networkmanager.{module}").NMClient
            methods = {name: client.__dict__[name] for name in names}
        except (ImportError, AttributeError, KeyError) as exc:
            log.warning("Proton's library is not as expected, and %s stays as it is: %r", module, exc)
            continue
        for name, method in methods.items():
            function = getattr(method, "__func__", method)
            if not hasattr(function, "__wrapped__"):       # else a start that failed has done it already
                changed = _from_any_thread(function)
                setattr(client, name, classmethod(changed) if isinstance(method, classmethod) else changed)


def _from_any_thread(function):
    @functools.wraps(function)
    def changed(proton, *args, **kwargs):
        return on_own_thread(proton, lambda: function(proton, *args, **kwargs)).result()
    return changed


async def _nmcli(*args) -> int:
    proc = await asyncio.create_subprocess_exec(
        "nmcli", "-w", "5", *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        return await asyncio.wait_for(proc.wait(), 10)
    except asyncio.TimeoutError:
        proc.kill()
        return await proc.wait()


class NetworkManager:
    def __init__(self):
        self.networking_off_at = None     # monotonic time networking was last switched off
        self.block_ended = asyncio.Event()       # one of Proton's blocks went down, by whomever
        self._client = None
        self._followed = (None, None)     # a connection, and the object of NetworkManager that Proton listens to

    async def look(self, connection) -> View:
        """The state of things around connection (None: only the rest)."""
        loop = asyncio.get_running_loop()

        def read(client):
            if client is not self._client:
                self._client = client
                client.connect("notify::networking-enabled", self._on_networking)
                client.connect("active-connection-removed", self._on_ended, loop)
            active = list(client.get_active_connections())
            uuid = getattr(connection, "_unique_id", None)
            own = next((c for c in active if uuid and c.get_uuid() == uuid), None)
            if own is not None:
                self._follow(connection, own)
            return View(running=client.get_nm_running(), active=own, names={c.get_id() or "" for c in active},
                        blocked=any(map(is_block, active)), networking=client.networking_get_enabled(),
                        tunnel=any(map(is_tunnel, active)),
                        permanent=any(is_block(c) and c.get_id() == PERMANENT_BLOCK for c in active),
                        stale_dns=any(map(is_stale_dns, client.get_dns_configuration() or ())))
        return await _read(read)

    def _on_networking(self, client, _property):
        if not client.networking_get_enabled():
            self.networking_off_at = time.monotonic()

    def _on_ended(self, _client, active, loop):
        if is_block(active):
            with contextlib.suppress(RuntimeError):      # the app has quit, and the loop is closed
                loop.call_soon_threadsafe(self.block_ended.set)

    def _follow(self, connection, active):
        """After a restart NetworkManager has a new object for the same connection.
        Proton listens to the old one only and would never hear that the tunnel ended."""
        known, before = self._followed
        if known is connection and before is not active:
            active.connect(connection.SIGNAL_NAME, connection._on_state_changed)  # pylint: disable=protected-access
        self._followed = (connection, active)

    def ended(self, connection):
        """The tunnel is down: if it is seen up again, NetworkManager has started it by itself."""
        self._followed = (connection, None)

    async def tidy_blocks(self):
        """Removes blocks that were ended in the desktop's network menu. Proton looks for its blocks by name
        and would take the dead profile for the real one; and NetworkManager never starts a card again by
        itself that was ended there, so putting the block up again would fail."""
        def ended_profiles(client):
            active = {c.get_uuid() for c in client.get_active_connections()}
            return {c.get_uuid() for c in client.get_connections()
                    if is_block(c) and c.get_uuid() not in active}

        def ended_cards(client):
            return {d.get_iface() for d in client.get_devices()
                    if d.get_iface() in BLOCK_CARDS and d.get_active_connection() is None}

        for what, find in (("connection", ended_profiles), ("device", ended_cards)):
            ended = await _read(find)
            if ended:
                await asyncio.sleep(0.1)       # a block that is just starting has not ended
                ended &= await _read(find)
            if ended:
                code = await _nmcli(what, "delete", *ended)
                log.warning("Removed %d ended blocks (%s): %s", len(ended), what, code)
                await asyncio.sleep(0.2)       # until Proton's own lists know it

    async def remove_unfinished(self):
        """Removes connections of an app that ended while connecting: Proton does not find them again, but
        NetworkManager keeps them up. They exist in memory only; what the user has saved is never touched."""
        def unfinished(client):
            return {c.get_uuid() for c in client.get_connections()
                    if c.get_unsaved() and is_tunnel(c)
                    and (c.get_interface_name() == TUNNEL_CARD or c.get_connection_type() == "vpn")}
        left = await _read(unfinished)
        if left:
            log.warning("Removed %d unfinished connections: %s", len(left),
                        await _nmcli("connection", "delete", *left))

    async def has_passing_block(self) -> bool:
        """Whether there is a block of the kill switch "on", or the one that Proton has while connecting (with
        "-routed" in its name). Also one that is down now, as while networking is switched off."""
        return await _read(lambda client: any(is_block(c) and c.get_id().endswith("killswitch")
                                              for c in client.get_connections()))

    async def has_block_outside(self, table: int) -> bool:
        """Whether one of Proton's blocks leads into another routing table."""
        def read(client):
            blocks = [c.get_connection() for c in client.get_active_connections() if is_block(c)]
            return any(ip.props.route_table != table for block in blocks if block is not None
                       for ip in (block.get_setting_ip4_config(), block.get_setting_ip6_config())
                       if ip is not None and ip.props.method != "disabled")
        return await _read(read)

    @staticmethod
    async def cut_off(card):
        """Ends a tunnel that belongs to nobody any more. The card of OpenVPN has to go: disconnected only, it would
        stay the one that is asked for all names, and none would be found. Its program notices that late and keeps a
        processor core busy for a minute."""
        how = "disconnect" if card == TUNNEL_CARD else "delete"
        log.warning("Cut off the left-over tunnel %s: %s", card, await _nmcli("device", how, card))

    @staticmethod
    def is_tun(card) -> bool:
        """A card that a program feeds, unlike WireGuard's in the kernel."""
        return (NET / card / "tun_flags").exists()

    @staticmethod
    def tun_cards() -> set:
        """(name, number) of OpenVPN's cards; the kernel gives every new card a new number."""
        cards = set()
        for card in NET.glob("tun*"):
            try:
                cards.add((card.name, (card / "ifindex").read_text().strip()))
            except OSError:
                pass
        return cards
