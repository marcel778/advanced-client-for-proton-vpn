# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reading NetworkManager's lists, and what of them is removed (with made-up lists, no NetworkManager)."""
import asyncio
import os
import sys
import tempfile
import threading
import types
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from tests import helpers  # noqa: F401  (project path)
from tunnel import nm

try:
    import gi
    gi.require_version("NM", "1.0")
    from gi.repository import NM
    from proton.vpn.backend.networkmanager.core.nmclient import NMClient
    from proton.vpn.backend.networkmanager.killswitch.wireguard.nmclient import NMClient as BlockClient
except (ImportError, ValueError):          # Proton's libraries are not installed
    NMClient = None


def entry(name, active=False, card="", kind="dummy", unsaved=False):
    """A profile; active: it is connected."""
    return types.SimpleNamespace(
        get_id=lambda: name, get_uuid=lambda: f"uuid {name}", get_unsaved=lambda: unsaved,
        get_interface_name=lambda: card, get_connection_type=lambda: kind, active=active, connect=mock.Mock())


def client(*entries, cards=(), dns=None):
    """cards: (name, connected) pairs."""
    return types.SimpleNamespace(
        get_nm_running=lambda: True, connect=mock.Mock(), networking_get_enabled=lambda: False,
        get_dns_configuration=lambda: dns, get_connections=lambda: list(entries), get_active_connections=lambda: [e for e in entries if e.active],
        get_devices=lambda: [types.SimpleNamespace(
            get_iface=lambda name=name: name, get_active_connection=lambda on=on: on or None) for name, on in cards])


class RealWayTest(unittest.IsolatedAsyncioTestCase):
    """How Proton's client is asked, and nmcli is started. The tests below have stand-ins for both."""

    async def test_the_client_is_asked_on_its_own_thread(self):
        class NMClient:
            _nm_client = "the client"

            def _run_on_main_loop_thread(self, function):
                threading.Thread(target=function, name="Proton's").start()
        module = types.SimpleNamespace(NMClient=NMClient)
        with mock.patch.dict(sys.modules, {"proton.vpn.backend.networkmanager.core.nmclient": module}):
            self.assertEqual(await nm._read(lambda client: (client, threading.current_thread().name)),
                             ("the client", "Proton's"))
            with self.assertRaises(ZeroDivisionError):
                await nm._read(lambda client: 1 / 0)

    async def test_nmcli(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(os.environ, PATH=f"{folder}:{os.environ['PATH']}"):
            program, said = Path(folder, "nmcli"), Path(folder, "said")
            program.write_text(f'#!/bin/sh\necho "$@" > "{said}"\nexit 3\n')
            program.chmod(0o700)
            self.assertEqual(await nm._nmcli("device", "delete", "card"), 3)
            self.assertEqual(said.read_text(), "-w 5 device delete card\n")

            async def too_long(answer, _seconds):
                answer.close()
                raise asyncio.TimeoutError
            program.write_text("#!/bin/sh\nexec sleep 60\n")
            with mock.patch.object(asyncio, "wait_for", too_long):
                self.assertEqual(await nm._nmcli("device", "delete", "card"), -9, "it is ended")


@unittest.skipIf(NMClient is None, "Proton VPN's Python libraries are not installed")
class ThreadTest(unittest.TestCase):
    """Which thread reads the lists of Proton's clients. Each has one of its own, as in the app, but no NetworkManager."""

    def setUp(self):
        self.read = set()                          # the threads that have read a list
        for client, start in ((NMClient, "_run_on_main_loop_thread"), (BlockClient, "_run_on_glib_loop_thread")):
            for name, value in list(vars(client).items()):
                if not name.startswith("__"):      # the test leaves nothing behind
                    self.addCleanup(setattr, client, name, value)
            thread = ThreadPoolExecutor(1, thread_name_prefix=client.__module__)
            self.addCleanup(thread.shutdown)
            client._nm_client, client._signal_handlers = self.lists(), []
            setattr(client, start, classmethod(self.starter(thread, client.__module__)))
        nm.keep_proton_to_threads()

    @staticmethod
    def starter(thread, name):
        def start(_cls, function, *args, **kwargs):
            if threading.current_thread().name.startswith(name):       # as GLib does it: at once
                future = Future()
                future.set_result(function(*args, **kwargs))
                return future
            return thread.submit(function, *args, **kwargs)
        return start

    def lists(self):
        def noted(answer):
            def look(*_):
                self.read.add(threading.current_thread().name.removesuffix("_0"))
                return answer
            return look
        device = types.SimpleNamespace(
            get_device_type=lambda: NM.DeviceType.WIFI, get_state=lambda: NM.DeviceState.ACTIVATED,
            get_active_connection=noted(None))
        active = types.SimpleNamespace(
            get_uuid=lambda: "one", props=types.SimpleNamespace(type=NM.SETTING_WIRELESS_SETTING_NAME),
            connect=noted(1), disconnect=noted(None))
        return types.SimpleNamespace(
            get_active_connections=noted([active]), get_connection_by_uuid=noted("a profile"),
            get_devices=noted([device]), connect=noted(2), disconnect=noted(None))

    def test_the_client_for_the_tunnel(self):
        client = object.__new__(NMClient)
        self.assertEqual(client.get_active_connection("one").get_uuid(), "one")
        self.assertIsNone(client.get_active_connection("two"))
        self.assertEqual(client.get_connection("one"), "a profile")
        self.assertEqual(self.read, {NMClient.__module__})

    def test_the_client_for_the_blocks(self):
        client = object.__new__(BlockClient)
        self.assertEqual(client.get_physical_devices(), [])
        client.start_monitoring_network_config_changes(mock.Mock())
        self.assertTrue(client.is_monitoring_network_config_changes())
        with self.assertRaises(RuntimeError):      # the caller gets what Proton's method raises
            client.start_monitoring_network_config_changes(mock.Mock())
        client.stop_monitoring_network_config_changes()
        self.assertFalse(client.is_monitoring_network_config_changes())
        device, = client._nm_client.get_devices()
        self.read.clear()
        for change in (client.add_route_to_device, client.remove_route_from_device):
            self.assertIsNotNone(change(device, "192.0.2.1").exception(5), "a card without a connection")
        self.assertEqual(self.read, {BlockClient.__module__})

    def test_the_own_thread_does_not_wait_for_itself(self):
        client = object.__new__(NMClient)
        answer = client._run_on_main_loop_thread(lambda: client.get_connection("one"))
        self.assertEqual(answer.result(5), "a profile")

    def test_a_second_start_changes_nothing(self):
        before = dict(vars(NMClient)), dict(vars(BlockClient))
        nm.keep_proton_to_threads()
        self.assertEqual((dict(vars(NMClient)), dict(vars(BlockClient))), before)

    def test_an_unknown_library(self):
        del BlockClient.get_physical_devices
        for modules in ({}, {NMClient.__module__: None, BlockClient.__module__: None}):
            with mock.patch.dict(sys.modules, modules), self.assertLogs(nm.log, "WARNING"):
                nm.keep_proton_to_threads()        # the start goes on


class NetworkManagerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client, self.orders = client(), []

        async def read(fn):
            return fn(self.client)

        async def nmcli(*args):
            self.orders.append(args)
            return 0
        for name, fake in (("_read", read), ("_nmcli", nmcli)):
            patch = mock.patch.object(nm, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.nm = nm.NetworkManager()

    async def test_only_ended_blocks_are_removed(self):
        self.client = client(entry("pvpn-killswitch"), entry("pvpn-killswitch-ipv6", active=True), entry("Home"),
                             cards=[("pvpnksintrf0", False), ("ipv6leakintrf0", True), ("eth0", False)])
        with self.assertLogs(nm.log, "WARNING"):
            await self.nm.tidy_blocks()
        self.assertEqual(self.orders, [("connection", "delete", "uuid pvpn-killswitch"),
                                       ("device", "delete", "pvpnksintrf0")])

    async def test_a_block_that_is_just_starting_is_not_removed(self):
        starting, started = (client(entry("pvpn-killswitch", active=up), cards=[("pvpnksintrf0", up)])
                             for up in (False, True))
        looks = iter((starting, started) * 2)
        with mock.patch.object(nm, "_read", lambda fn: asyncio.sleep(0, fn(next(looks)))):
            await self.nm.tidy_blocks()
        self.assertEqual((self.orders, list(looks)), ([], []))

    async def test_connections_without_a_name(self):
        """NetworkManager may be just taking them away."""
        going = entry(None, active=True)
        going.get_uuid = lambda: None
        self.client = client(going, entry("ProtonVPN DE#1", active=True, kind="wireguard"))
        for connection in (None, types.SimpleNamespace(_unique_id=None)):
            view = await self.nm.look(connection)
            self.assertEqual((view.active, view.names, view.tunnel), (None, {"", "ProtonVPN DE#1"}, True))

    async def test_a_wifi_is_never_taken_for_protons(self):
        """The connection of a Wi-Fi has the name that the network gives itself."""
        names = ("ProtonVPN Free", "pvpn-killswitch", nm.PERMANENT_BLOCK)
        for kind in ("802-11-wireless", "802-3-ethernet"):
            self.client = client(*(entry(name, active=True, card="wlan0", kind=kind) for name in names))
            view = await self.nm.look(None)
            self.assertEqual((view.tunnel, view.blocked, view.permanent), (False, False, False))
            self.assertFalse(await self.nm.has_block_outside(5))
            self.client = client(*(entry(name, card="wlan0", kind=kind, unsaved=True) for name in names))
            await self.nm.tidy_blocks()
            await self.nm.remove_unfinished()
        self.assertEqual(self.orders, [])

    async def test_nothing_is_ordered_when_all_is_well(self):
        self.client = client(entry("pvpn-killswitch", active=True), cards=[("pvpnksintrf0", True)])
        await self.nm.tidy_blocks()
        await self.nm.remove_unfinished()
        self.assertEqual(self.orders, [])

    async def test_the_name_server_of_an_ended_tunnel(self):
        """Only Proton's: other VPNs have entries without a card while they are up."""
        def name_server(card, priority, vpn=True):
            return types.SimpleNamespace(get_interface=lambda: card, get_priority=lambda: priority, get_vpn=lambda: vpn)
        home, up, left = name_server("wlan0", 100, False), name_server("tun0", -1500), name_server(None, -1500)
        for entries, stale in ((None, False), ([], False), ([home], False), ([up, home], False), ([left, home], True),
                               ([up, left, home], True), ([name_server(None, 50), home], False),       # strongSwan
                               ([name_server(None, -1500, False), home], False)):
            self.client = client(dns=entries)
            self.assertIs((await self.nm.look(None)).stale_dns, stale)

    async def test_a_permanent_block_is_told_from_the_other_one(self):
        for name, permanent in (("pvpn-killswitch", False), ("pvpn-killswitch-perm", True)):
            self.client = client(entry(name, active=True))
            view = await self.nm.look(None)
            self.assertEqual((view.blocked, view.permanent), (True, permanent))

    async def test_the_block_that_a_lost_connection_leaves(self):
        for name, kind, found in (("pvpn-killswitch", "dummy", True), ("pvpn-routed-killswitch", "dummy", True),
                                  ("pvpn-killswitch-perm", "dummy", False), ("pvpn-killswitch-ipv6", "dummy", False),
                                  ("pvpn-killswitch", "802-11-wireless", False), (None, "dummy", False)):
            self.client = client(entry(name, kind=kind))
            self.assertEqual(await self.nm.has_passing_block(), found, name)

    async def test_a_left_over_tunnel_is_cut_off(self):
        with self.assertLogs(nm.log, "WARNING"):
            for card in ("proton0", "tun0"):
                await self.nm.cut_off(card)
        self.assertEqual(self.orders, [("device", "disconnect", "proton0"), ("device", "delete", "tun0")])

    async def test_only_unfinished_connections_are_removed(self):
        self.client = client(entry("ProtonVPN DE#1", card="proton0", kind="wireguard", unsaved=True),
                             entry("ProtonVPN CH#1", kind="vpn", unsaved=True),
                             entry("ProtonVPN mine", kind="vpn"),                    # saved by the user
                             entry("ProtonVPN home", card="wg0", kind="wireguard", unsaved=True),
                             entry("Office", kind="vpn", unsaved=True))
        with self.assertLogs(nm.log, "WARNING"):
            await self.nm.remove_unfinished()
        (what, order, *left), = self.orders
        self.assertEqual((what, order, sorted(left)),
                         ("connection", "delete", ["uuid ProtonVPN CH#1", "uuid ProtonVPN DE#1"]))

    async def test_the_view_of_a_connection(self):
        own = entry("ProtonVPN DE#1", active=True, kind="wireguard")
        self.client = client(own, entry("pvpn-killswitch"))
        self.client.get_active_connections = lambda: [entry("Home", active=True), own]
        connection = types.SimpleNamespace(_unique_id=own.get_uuid(), SIGNAL_NAME="state-changed",
                                           _on_state_changed=mock.Mock())
        view = await self.nm.look(connection)
        self.assertEqual(view, (True, own, {"Home", "ProtonVPN DE#1"}, False, False, True, False, False))
        self.assertIsNone((await self.nm.look(types.SimpleNamespace(_unique_id=None))).active)

    async def test_proton_hears_the_connection_after_a_restart(self):
        connection = types.SimpleNamespace(_unique_id="uuid ProtonVPN DE#1", SIGNAL_NAME="state-changed",
                                           _on_state_changed=mock.Mock())
        before, after = (entry("ProtonVPN DE#1", active=True) for _ in range(2))
        for now in ((before,), (), (before,), (after,), (), (after,)):
            self.client = client(*now)
            await self.nm.look(connection)
        before.connect.assert_not_called()         # Proton has done that itself
        after.connect.assert_called_once_with("state-changed", connection._on_state_changed)

    async def test_proton_hears_a_tunnel_that_networkmanager_starts_again(self):
        connection = types.SimpleNamespace(_unique_id="uuid ProtonVPN DE#1", SIGNAL_NAME="state-changed",
                                           _on_state_changed=mock.Mock())
        self.nm.ended(connection)                  # before the first look at it
        again = entry("ProtonVPN DE#1", active=True)
        self.client = client(again)
        await self.nm.look(connection)
        again.connect.assert_called_once_with("state-changed", connection._on_state_changed)

    async def test_blocks_in_another_routing_table(self):
        def block(name, *tables):
            found = entry(name, active=True)
            if not tables:                         # it is just going away
                found.get_connection = lambda: None
                return found
            ip4, ip6 = (None if table == "none" else types.SimpleNamespace(props=types.SimpleNamespace(
                method="disabled" if table is None else "manual", route_table=table or 0)) for table in tables)
            found.get_connection = lambda: types.SimpleNamespace(
                get_setting_ip4_config=lambda: ip4, get_setting_ip6_config=lambda: ip6)
            return found
        for blocks, other in (((), False), ((block("pvpn-killswitch"),), False),
                              ((block("pvpn-killswitch-perm", 5, 5),), False), ((block("pvpn-killswitch-perm", 5, 0),), True),
                              ((block("pvpn-killswitch-perm", 0, 5),), True),
                              ((block("pvpn-killswitch-perm", 5, "none"),), False),
                              ((block("pvpn-killswitch-ipv6", None, 5),), False), ((block("Office", 0, 0),), False)):
            self.client = client(*blocks)
            self.assertEqual(await self.nm.has_block_outside(5), other)

    async def test_switched_off_networking_is_noted_once_per_client(self):
        for _ in range(3):
            await self.nm.look(None)
        (signal, tell), _ = (call.args for call in self.client.connect.call_args_list)
        self.assertEqual(signal, "notify::networking-enabled")
        self.assertIsNone(self.nm.networking_off_at)
        with mock.patch.object(self.client, "networking_get_enabled", lambda: True):
            tell(self.client, None)
        self.assertIsNone(self.nm.networking_off_at, "it was switched on")
        tell(self.client, None)
        self.assertIsNotNone(self.nm.networking_off_at)

    async def test_an_ended_block_is_told(self):
        await self.nm.look(None)
        _, (signal, tell, *extra) = (call.args for call in self.client.connect.call_args_list)
        self.assertEqual(signal, "active-connection-removed")
        for name, kind, told in (("ProtonVPN DE#1", "wireguard", False), ("pvpn-killswitch", "802-11-wireless", False),
                                 ("pvpn-killswitch", "dummy", True)):
            await asyncio.to_thread(tell, self.client, entry(name, kind=kind), *extra)     # Proton's thread
            await asyncio.sleep(0)
            self.assertEqual(self.nm.block_ended.is_set(), told, name)
        closed = asyncio.new_event_loop()
        closed.close()
        tell(self.client, entry("pvpn-killswitch"), closed)          # the app has quit: no error

    def test_cards_that_a_program_feeds(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(nm, "NET", Path(folder)):
            for card, files in (("tun0", ("ifindex", "tun_flags")), ("proton0", ("ifindex",)), ("wlan0", ("ifindex",))):
                (nm.NET / card).mkdir()
                for file in files:
                    (nm.NET / card / file).write_text("7\n")
            (nm.NET / "tun1").mkdir()              # it is just going away
            self.assertEqual(self.nm.tun_cards(), {("tun0", "7")})
            self.assertEqual([self.nm.is_tun(card) for card in ("tun0", "proton0", "gone")], [True, False, False])
