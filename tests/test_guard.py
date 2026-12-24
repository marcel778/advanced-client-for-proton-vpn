# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Routing tables of the tunnel and the kill switch, in the profiles that Proton's library makes (none is started)."""
import asyncio
import ipaddress
import threading
import types
import unittest
from concurrent.futures import Future
from unittest import mock

from tests import helpers  # noqa: F401  (project path)

try:
    import gi
    gi.require_version("NM", "1.0")
    from gi.repository import NM
    from proton.vpn.backend.networkmanager.killswitch.default import killswitch_connection as other_block
    from proton.vpn.backend.networkmanager.killswitch.default.nmclient import NMClient as OtherNMClient
    from proton.vpn.backend.networkmanager.killswitch.default.killswitch_connection_handler import (
        KillSwitchConnectionHandler as OtherHandler)
    from proton.vpn.backend.networkmanager.killswitch.wireguard import killswitch_connection as wireguard_block
    from proton.vpn.backend.networkmanager.killswitch.wireguard.killswitch_connection_handler import (
        KillSwitchConnectionHandler)
    from proton.vpn.backend.networkmanager.killswitch.wireguard.nmclient import NMClient
    from proton.vpn.backend.networkmanager.protocol.openvpn.openvpn import OpenVPN
    from proton.vpn.backend.networkmanager.protocol.protun.protun import Protun
    from proton.vpn.backend.networkmanager.protocol.wireguard.wireguard import Wireguard
    from proton.vpn.core.api import ProtonVPNAPI
except (ImportError, ValueError):          # Proton's libraries are not installed
    NM = None
from tunnel import guard

SERVER = "192.0.2.1"
foreign_tunnel = guard.foreign_tunnel      # the tests have a stand-in for it


def rules(ip):
    flags = NM.IPRoutingRuleAsStringFlags
    return [ip.get_routing_rule(number).to_string(flags.NONE, None).replace(" from 0.0.0.0/0", "").replace(
        " from ::/0", "") for number in range(ip.get_num_routing_rules())]


@unittest.skipIf(NM is None, "Proton VPN's Python libraries are not installed")
class GuardTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(guard._take_back)
        self.api = types.SimpleNamespace(_registry=ProtonVPNAPI.create_registry())
        foreign = mock.patch.object(guard, "foreign_tunnel", return_value=False)
        self.foreign = foreign.start()
        self.addCleanup(foreign.stop)

    @staticmethod
    def tunnel(cls, ipv6, own_dns=()):
        """The IP settings that Proton's class for a protocol makes."""
        connection = NM.SimpleConnection.new()
        for ip in (NM.SettingIP4Config.new(), NM.SettingIP6Config.new()):
            connection.add_setting(ip)
        dns = types.SimpleNamespace(enabled=bool(own_dns), get_enabled_dns_list_based_on_ip_version=lambda version: [
            address for address in map(ipaddress.ip_address, own_dns) if isinstance(address, version)])
        this = mock.Mock(spec=cls, connection=connection, enable_ipv6_support=ipv6, protocol=cls.protocol,
                         _vpnserver=types.SimpleNamespace(server_ip=SERVER),
                         _settings=types.SimpleNamespace(custom_dns=dns))
        if hasattr(cls, "FWMARK"):                 # else asking for it is an error, as in Proton's library
            this.FWMARK = cls.FWMARK
        if hasattr(cls, "_configure_dns"):
            this._configure_dns = types.MethodType(cls._configure_dns, this)
        if hasattr(cls, "_set_route"):
            cls._set_route(this)
        elif not ipv6:
            connection.get_setting_ip6_config().props.method = "disabled"
        cls._set_dns(this)
        return connection.get_setting_ip4_config(), connection.get_setting_ip6_config()

    @staticmethod
    def block(module, handler, server=None):
        ipv4 = handler._ipv4_ks_settings if module is wireguard_block else handler._get_ipv4_ks_settings(server)
        block = module.KillSwitchConnection(module.KillSwitchGeneralConfig("pvpn-x", "pvpnksintrf0", False),
                                            ipv4_settings=ipv4, ipv6_settings=handler._ipv6_ks_settings)
        return block._generate_ipv4_settings(), block._generate_ipv6_settings()

    def test_no_route_of_the_network_comes_before_the_tunnel(self):
        self.assertTrue(guard.install(self.api))
        for cls in (Wireguard, Protun, OpenVPN):
            with self.subTest(cls.__name__):
                ip, ip6 = self.tunnel(cls, ipv6=False)
                self.assertEqual(ip.props.route_table, guard.TUNNEL_TABLE)
                self.assertLess(ip.get_dns_priority(), 0, "Proton's own step: no other card's DNS server is asked")
                for rule in rules(ip):
                    if "table 254" in rule:        # the main table only for the server and private ranges
                        self.assertRegex(rule, rf" to {SERVER} |(to 1[0679]\S+ suppress_prefixlength 0)")
                self.assertEqual(ip6.get_num_routing_rules(), 0)
                own_rule = f"priority 30000 table {guard.TUNNEL_TABLE}" in rules(ip)
                self.assertEqual(own_rule, cls is not Wireguard, "NetworkManager makes it for WireGuard")

    def test_the_rules(self):
        """In the order in which the kernel asks them."""
        def home(first):
            nets = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10")
            return [f"priority {first + number} to {net} table 254 suppress_prefixlength 0"
                    for number, net in enumerate(nets)]
        home6 = ["priority {} to fe80::/10 table 254 suppress_prefixlength 0",
                 "priority {} to fc00::/7 table 254 suppress_prefixlength 0"]
        self.assertEqual(sorted(guard.tunnel_rules(4, SERVER, 7)), [
            f"priority 28980 to {SERVER} table 254 fwmark 7", "priority 28990 to 10.2.0.1 table 7", *home(29000)])
        self.assertEqual(sorted(guard.tunnel_rules(4, SERVER)), [
            f"priority 28980 to {SERVER} table 254", "priority 28990 to 10.2.0.1 table 51811",
            "priority 28991 table 51811 suppress_prefixlength 0", *home(29000), "priority 30000 table 51811"])
        self.assertEqual(sorted(guard.tunnel_rules(6, SERVER)), [
            "priority 28991 table 51811 suppress_prefixlength 0", home6[0].format(29000), home6[1].format(29001),
            "priority 30000 table 51811"])
        self.assertEqual(sorted(guard.block_rules(4, wireguard=True)), [
            *home(32000), "priority 32010 not from all fwmark 0 table 254 suppress_prefixlength 31",
            "priority 32011 ipproto 6 dport 7770 table 254 suppress_prefixlength 31", "priority 32020 table 51812"])
        self.assertEqual(sorted(guard.block_rules(4, wireguard=False)), [*home(32000), "priority 32020 table 51812"])
        self.assertEqual(sorted(guard.block_rules(6, wireguard=True)), [
            home6[0].format(32000), home6[1].format(32001), "priority 32020 table 51812"])

    def test_the_way_to_the_server_does_not_depend_on_a_route(self):
        guard.install(self.api)
        for cls, mark in ((Wireguard, f" fwmark {hex(Wireguard.FWMARK)}"), (Protun, ""), (OpenVPN, "")):
            ip, _ = self.tunnel(cls, ipv6=False)
            self.assertIn(f"priority 28980 to {SERVER}{mark} table 254", rules(ip))

    def test_ipv6_in_the_tunnel(self):
        guard.install(self.api)
        _, ip6 = self.tunnel(Wireguard, ipv6=True)
        self.assertEqual(ip6.props.route_table, guard.TUNNEL_TABLE)
        self.assertEqual(rules(ip6), ["priority 29000 to fe80::/10 suppress_prefixlength 0 table 254",
                                      "priority 29001 to fc00::/7 suppress_prefixlength 0 table 254"])

    def test_blocks(self):
        guard.install(self.api)
        for module, handler in ((wireguard_block, KillSwitchConnectionHandler()), (other_block, OtherHandler())):
            with self.subTest(module.__name__):
                for ip in self.block(module, handler):
                    self.assertEqual(ip.props.route_table, guard.BLOCK_TABLE)
                    self.assertIn(f"priority 32020 table {guard.BLOCK_TABLE}", rules(ip))
                ways_out = any("dport 7770" in rule for rule in rules(self.block(module, handler)[0]))
                self.assertEqual(ways_out, module is wireguard_block)

    def test_settings_without_ipv6_stay_as_they_are(self):
        guard.install(self.api)
        disabled = NM.SettingIP6Config.new()
        disabled.props.method = "disabled"
        block = types.SimpleNamespace(_ipv6_settings=disabled)
        changed = guard._block_settings(lambda this: this._ipv6_settings, 6, True)
        self.assertEqual((changed(block).props.route_table, disabled.get_num_routing_rules()), (0, 0))
        connection = NM.SimpleConnection.new()
        connection.add_setting(NM.SettingIP4Config.new())      # and nothing about IPv6
        guard._separate_tunnel(connection, SERVER, None)
        self.assertEqual(connection.get_setting_ip4_config().props.route_table, guard.TUNNEL_TABLE)

    def test_no_name_is_asked_past_the_block_or_the_tunnel(self):
        """NetworkManager gives all names to a card by itself only if its default route is in the main table."""
        guard.install(self.api)
        cards = [self.tunnel(cls, ipv6=True, own_dns=own)
                 for cls in (Wireguard, Protun, OpenVPN) for own in ((), ("9.9.9.9",))]
        cards += [self.block(wireguard_block, KillSwitchConnectionHandler()), self.block(other_block, OtherHandler()),
                  self.block(other_block, OtherHandler(), SERVER)]
        for ip in (ip for card in cards for ip in card if ip.props.route_table):
            self.assertEqual([ip.get_dns_search(number) for number in range(ip.get_num_dns_searches())], ["~"])

    def test_a_block_beside_a_tunnel_in_the_main_table_stays_there(self):
        guard.install(self.api)
        self.foreign.return_value = True
        for ip in self.block(wireguard_block, KillSwitchConnectionHandler()):
            self.assertEqual((ip.props.route_table, ip.get_num_routing_rules()), (0, 0))

    def test_only_a_tunnel_in_the_main_table_is_foreign(self):
        def up(name, kind, table):
            ip = types.SimpleNamespace(props=types.SimpleNamespace(route_table=table))
            return types.SimpleNamespace(
                get_id=lambda: name, get_connection_type=lambda: kind,
                get_connection=lambda: types.SimpleNamespace(get_setting_ip4_config=lambda: ip))
        going = up("ProtonVPN DE#1", "vpn", 0)
        going.get_connection = lambda: None
        for active, foreign in (([], False), ([up("ProtonVPN DE#1", "wireguard", guard.TUNNEL_TABLE)], False),
                                ([up("ProtonVPN DE#1", "wireguard", 0)], True),
                                ([up("ProtonVPN DE#1", "vpn", 0)], True),
                                ([up("ProtonVPN Free", "802-11-wireless", 0)], False), ([up("Work", "vpn", 0)], False),
                                ([going], False)):
            asked = []

            def connections(active=active, asked=asked):
                asked.append(threading.current_thread().name)
                return active
            client = types.SimpleNamespace(
                _nm_client=types.SimpleNamespace(get_active_connections=connections),
                _run_on_main_loop_thread=lambda look: threading.Thread(target=look, name="Proton's").start())
            with mock.patch("proton.vpn.backend.networkmanager.core.nmclient.NMClient", return_value=client):
                self.assertIs(foreign_tunnel(), foreign)
            self.assertEqual(asked, ["Proton's"])

    def test_the_block_has_a_way_to_the_server(self):
        guard.install(self.api)
        ip = NM.SettingIP4Config.new()
        active = types.SimpleNamespace(get_connection=lambda: types.SimpleNamespace(get_setting_ip4_config=lambda: ip))

        def ways():
            return [(route.get_dest(), guard._table(route)) for route in map(ip.get_route, range(ip.get_num_routes()))]
        ip.add_route(NM.IPRoute.new(2, "198.51.100.7", 32, "192.168.1.9", -1))       # the user's own
        with mock.patch.object(NMClient, "_assert_running_on_glib_loop_thread"):
            for server in ("192.0.2.9", SERVER):         # Proton has forgotten the first one
                NMClient._add_ipv4_route(active, server, "192.168.1.1")
            self.assertEqual(ways(), [("198.51.100.7", 0), (SERVER, 0), (SERVER, guard.BLOCK_TABLE)])
            NMClient._remove_ipv4_routes(active, SERVER)
        self.assertEqual(ways(), [("198.51.100.7", 0)])

    def test_ways_that_lead_to_another_router_go(self):
        """The profile was used here before, and WireGuard disconnected while its network was down."""
        guard.install(self.api)

        def card(*ways, gateway="10.77.0.1"):
            ip = NM.SettingIP4Config.new()
            profile = types.SimpleNamespace(get_setting_ip4_config=lambda: ip)
            active = types.SimpleNamespace(get_connection=lambda: profile, get_ip4_config=lambda: types.SimpleNamespace(
                get_gateway=lambda: gateway))
            ip.add_route(NM.IPRoute.new(2, "198.51.100.7", 32, "192.168.1.9", -1))       # the user's own
            for way in ways:
                NMClient._add_ipv4_route(active, *way)
            return types.SimpleNamespace(get_active_connection=lambda: active, routes=lambda: {
                ip.get_route(number).get_dest() for number in range(ip.get_num_routes())} - {"198.51.100.7"})

        def remove(device, server):
            NMClient._remove_ipv4_routes(device.get_active_connection(), server)
            changed.append(device)
            done = Future()
            done.set_result(None)
            return done
        changed = []
        with mock.patch.object(NMClient, "_assert_running_on_glib_loop_thread"):
            old, new, none = card(("192.0.2.9", "192.168.1.1")), card((SERVER, "10.77.0.1")), card()
            starting = types.SimpleNamespace(get_active_connection=lambda: types.SimpleNamespace(
                get_connection=lambda: None, get_ip4_config=lambda: None))
            proton = types.SimpleNamespace(_run_on_glib_loop_thread=lambda look: look(), remove_route_from_device=remove,
                                           get_physical_devices=lambda: [starting, old, new, none])
            with mock.patch.object(NMClient, "__new__", lambda cls: proton), self.assertLogs(guard.log, "WARNING"):
                asyncio.run(guard.remove_old_ways())
        self.assertEqual([device.routes() for device in (old, new, none)], [set(), {SERVER}, set()])
        self.assertEqual(changed, [old], "the other networks are left alone")

    def test_a_wifi_with_the_name_of_a_block_is_not_the_block(self):
        guard.install(self.api)
        wifi, block = (types.SimpleNamespace(
            get_id=lambda: "pvpn-killswitch", get_connection_type=lambda kind=kind: kind)
            for kind in ("802-11-wireless", "dummy"))
        other = types.SimpleNamespace(get_id=lambda: "pvpn-killswitch-ipv6", get_connection_type=lambda: "dummy")
        for found, right in (((wifi, other), None), ((wifi, other, block), block)):
            this = types.SimpleNamespace(
                _nm_client=types.SimpleNamespace(get_connections=lambda: found, get_active_connections=lambda: found),
                _run_on_glib_loop_thread=lambda function: types.SimpleNamespace(result=function))
            for client in (NMClient, OtherNMClient):
                self.assertIs(client.get_active_connection(this, "pvpn-killswitch"), right)
                self.assertIs(client.get_connection(this, "pvpn-killswitch"), right)

    def test_an_unknown_library_stays_as_it_is(self):
        def methods():
            return (Wireguard._set_dns, Protun._set_dns, OpenVPN._set_dns, NMClient.__dict__["_add_ipv4_route"],
                    *(getattr(client, name) for client in (NMClient, OtherNMClient)
                      for name in ("get_active_connection", "get_connection")),
                    *(getattr(module.KillSwitchConnection, name) for module in (wireguard_block, other_block)
                      for name in ("_generate_ipv4_settings", "_generate_ipv6_settings")))
        before = methods()
        class Unknown:
            pass

        class Changed(Protun):
            def _set_dns(self):
                pass
        for change in (mock.patch.object(NMClient, "_add_ipv4_route", classmethod(lambda cls, other: None)),
                       mock.patch.object(NMClient, "_remove_ipv4_routes", None),
                       mock.patch.object(OtherNMClient, "_run_on_glib_loop_thread", None),
                       mock.patch.object(Protun, "_set_dns", lambda self, more: None),
                       mock.patch.object(self.api._registry, "iter", lambda kind: iter([Wireguard, Unknown])),
                       mock.patch.object(self.api._registry, "iter", lambda kind: iter([Wireguard, Changed])),
                       mock.patch.object(NM.IPRoutingRule, "from_string", side_effect=ValueError),
                       *(mock.patch.object(NM.IPRoutingRule, "validate", lambda rule, family=family:
                                           rule.get_addr_family() == family and 1 / 0) for family in (2, 10))):
            with self.subTest(change.attribute), change, self.assertLogs(guard.log, "WARNING"):
                self.assertFalse(guard.install(self.api))
                self.assertEqual(guard.block_table(), 0)
            self.assertEqual(methods(), before)

    def test_the_methods_are_changed_only_once(self):
        self.assertTrue(guard.install(self.api))
        changed = Wireguard._set_dns
        self.assertTrue(guard.install(self.api))
        self.assertIs(Wireguard._set_dns, changed)
        self.assertEqual(guard.block_table(), guard.BLOCK_TABLE)

    def test_a_failure_later_on_gives_everything_back(self):
        guard.install(self.api)
        with mock.patch.object(guard, "_separate", side_effect=TypeError), self.assertLogs(guard.log, "WARNING"):
            ip, _ = self.tunnel(Wireguard, ipv6=False)
        self.assertEqual((ip.props.route_table, ip.get_num_routing_rules()), (0, 0))
        self.assertEqual(guard.block_table(), 0)
        guard.install(self.api)
        self.foreign.side_effect = RuntimeError
        with self.assertLogs(guard.log, "WARNING"):
            ip, _ = self.block(wireguard_block, KillSwitchConnectionHandler())
        self.assertEqual((ip.props.route_table, ip.get_num_routing_rules()), (0, 0))
        self.assertEqual(guard.block_table(), 0)
