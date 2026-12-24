# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the app does with Proton's settings, with profiles and orders, and when it quits."""
import types
import unittest
from unittest import mock

try:
    from proton.vpn.core.settings import CustomDNSEntry
    from tests.fake_proton import ProtonTest, server
    from tunnel import proton_service, watch
    from tunnel.proton_service import ProtonService
except ImportError:                        # Proton's libraries are not installed
    raise unittest.SkipTest("Proton VPN's Python libraries are not installed") from None

ON, PERMANENT = 1, 2
NO_NETSHIELD = "NetShield ist aus, weil eigener DNS aktiv ist."
NO_OWN_DNS = "Eigener DNS ist aus, weil NetShield Protons DNS braucht."


class SettingsTest(ProtonTest):
    def set(self, app, killswitch=0, protocol="wireguard", dns=(), own_dns=False, **features):
        """What the settings file holds before the test."""
        saved = app.api.saved
        saved.killswitch, saved.protocol, saved.custom_dns.enabled = killswitch, protocol, own_dns
        saved.custom_dns.ip_list = [CustomDNSEntry.new_from_string(address) for address in dns]
        for name, value in {"netshield": 0, "port_forwarding": False, **features}.items():
            setattr(saved.features, name, value)

    async def change(self, app, key, value):
        """The user changes a setting; returns what is said about it."""
        app.backend.messages.clear()
        app.backend.settings.clear()
        app.service.save_setting(key, value)
        await app.idle()
        return [text for _, text in app.backend.messages]

    async def test_everything_the_window_shows(self):
        app = await self.start_app()
        self.set(app, killswitch=PERMANENT, protocol="protun-tls", dns=["192.0.2.53", "2001:db8:0:0::53", "192.0.2.54"], own_dns=True,
                 netshield=2, vpn_accelerator=False, port_forwarding=True, moderate_nat=True)
        app.api.saved.custom_dns.ip_list[2].enabled, app.api.saved.ipv6 = False, False
        await app.service._push_settings()
        self.assertEqual({entry["value"] for entry in app.backend.settings.pop("protocols")}, set(self.protocols))
        self.assertEqual(app.backend.settings, {
            "killSwitch": PERMANENT, "killSwitchInForce": 0, "protocol": "protun-tls", "protunAvailable": True,
            "protunPackage": proton_service.protocols.PROTUN_PACKAGE, "netShield": 2, "vpnAccelerator": False,
            "portForwarding": True, "moderateNat": True, "ipv6": False, "customDnsList": ["192.0.2.53", "2001:db8::53"],
            "customDns": {"enabled": True, "servers": ["192.0.2.53", "2001:db8::53", "192.0.2.54"]}})
        self.set(app, dns=["192.0.2.53"])
        await app.service._push_settings()
        self.assertEqual(app.backend.settings["customDnsList"], [], "it is off")

    async def test_netshield_and_an_own_dns_server_exclude_each_other(self):
        app = await self.start_app()
        for before, key, value, after, said in (
                ((1, False), "customDnsEnabled", True, (0, True), [NO_NETSHIELD]),
                ((0, False), "customDnsEnabled", True, (0, True), []),
                ((1, False), "customDnsEnabled", False, (1, False), []),
                ((0, True), "netShield", 2, (2, False), [NO_OWN_DNS]),
                ((0, True), "netShield", 0, (0, True), []),
                ((0, False), "netShield", 1, (1, False), []),
                ((1, False), "customDnsServers", [], (1, False), [])):
            with self.subTest(before, **{key: value}):
                self.set(app, dns=["192.0.2.53"], netshield=before[0], own_dns=before[1])
                self.assertEqual(await self.change(app, key, value), said)
                self.assertEqual((app.api.saved.features.netshield, app.api.saved.custom_dns.enabled), after)

    async def test_a_refused_setting_falls_back_in_the_window(self):
        app = await self.start_app()
        self.set(app, dns=["2001:db8::53"])
        text, = await self.change(app, "customDnsEnabled", True)
        self.assertIn("IPv4", text)
        self.assertFalse(app.backend.settings["customDns"]["enabled"])
        self.assertEqual(await self.change(app, "made up", 1), ["Unbekannte Einstellung: made up"])

    async def test_every_switch(self):
        app = await self.start_app()
        for key, saved in (("vpnAccelerator", lambda: app.api.saved.features.vpn_accelerator), ("ipv6", lambda: app.api.saved.ipv6),
                           ("portForwarding", lambda: app.api.saved.features.port_forwarding),
                           ("moderateNat", lambda: app.api.saved.features.moderate_nat)):
            for value in (True, False, True):
                self.assertEqual(await self.change(app, key, value), [])
                self.assertEqual((saved(), app.backend.settings[key]), (value, value), key)

    async def test_what_a_change_means_for_the_running_connection(self):
        app = await self.start_app()
        dns = "Der DNS-Server wechselt bei der nächsten Verbindung."
        cases = (("protocol", "openvpn-udp", ["Das neue Protokoll gilt ab der nächsten Verbindung."]),
                 ("customDnsServers", ["192.0.2.54"], [dns]), ("netShield", 1, [f"{NO_OWN_DNS} {dns}"]),
                 ("customDnsServers", ["192.0.2.55"], []), ("customDnsEnabled", True, [f"{NO_NETSHIELD} {dns}"]),
                 ("moderateNat", True, []))
        for connected in (False, True):
            self.set(app, dns=["192.0.2.53"], own_dns=True)
            if connected:
                await app.connect()
            for key, value, said in cases:
                with self.subTest(connected=connected, **{key: value}):
                    here = [text.replace(dns, "").strip() for text in said if "Protokoll" not in text]
                    self.assertEqual(await self.change(app, key, value), said if connected else [text for text in here if text])

    async def test_what_a_profile_changes(self):
        app = await self.start_app()
        cases = (
            ({}, {}, {}, []),
            ({}, {"netShield": 2, "portForwarding": True}, {"netshield": 2, "port_forwarding": True}, []),
            ({"netshield": 2, "port_forwarding": True}, {"netShield": 0, "portForwarding": False},
             {"netshield": 0, "port_forwarding": False}, []),
            ({"netshield": 2, "port_forwarding": True}, {"netShield": -1, "portForwarding": None}, {}, []),
            ({"own_dns": True}, {"netShield": 1}, {"netshield": 1, "own_dns": False}, [NO_OWN_DNS]),
            ({"own_dns": True, "netshield": 1}, {"netShield": 0}, {"netshield": 0}, []),
            ({"own_dns": True}, {"netShield": 0}, {}, []),
            ({}, {"protocol": "openvpn-udp"}, {"protocol": "openvpn-udp"}, []),
            ({}, {"protocol": "wireguard"}, {}, []),
            ({"netshield": 1, "port_forwarding": True}, {"netShield": 1, "portForwarding": True}, {}, []),
            ({}, {"protocol": "protun-tcp", "netShield": 1}, {"netshield": 1},
             ["Stealth (TCP) ist auf diesem System nicht verfügbar. Das Profil nutzt das eingestellte Protokoll."]))
        for before, profile, changes, said in cases:
            with self.subTest(before, **profile):
                app.backend.messages.clear()
                before = {"netshield": 0, "port_forwarding": False, "own_dns": False, "protocol": "wireguard", **before}
                self.set(app, dns=["192.0.2.53"], **before)
                with mock.patch.object(app.api, "save_settings", side_effect=app.api.save_settings) as save:
                    await app.service._apply_profile_settings(profile)
                self.assertEqual(save.called, bool(changes))
                saved = app.api.saved
                self.assertEqual({"netshield": saved.features.netshield, "port_forwarding": saved.features.port_forwarding,
                                  "own_dns": saved.custom_dns.enabled, "protocol": saved.protocol}, {**before, **changes})
                self.assertEqual([len(app.backend.messages), *(text.split(" ist ")[1] for _, text in app.backend.messages)],
                                 [len(said), *(text.split(" ist ")[1] for text in said)])

    async def test_a_profile_that_cannot_be_applied(self):
        app = await self.start_app()
        app.backend.settings.clear()
        with mock.patch.object(app.api, "save_settings", side_effect=[OSError("made up"), None]), self.assertRaises(OSError):
            await app.service._apply_profile_settings({"netShield": 2})
        self.assertEqual(app.backend.settings["netShield"], app.api.saved.features.netshield, "the window shows what is in force")

    async def test_a_profile_without_paid_features_says_nothing_in_the_free_plan(self):
        app = await self.start_app()
        app.offer(server(1, Tier=0), tier=0)
        for profile, told in (({"netShield": 0}, 0), ({"portForwarding": False}, 0), ({"netShield": 1}, 1), ({"portForwarding": True}, 2)):
            await app.service._apply_profile_settings(profile)
            self.assertEqual(len(app.backend.messages), told, profile)

    async def test_the_kill_switch_changed_in_the_other_app(self):
        app = await self.start_app()
        app.api.saved.killswitch = PERMANENT       # it has put up its block already
        app.service.refresh_settings()
        await app.until(lambda: app.backend.settings["killSwitch"] == PERMANENT)
        self.assertEqual((app.backend.settings["killSwitchInForce"], app.backend.messages), (PERMANENT, []))
        await app.connect()
        for setting, told in ((PERMANENT, 0), (ON, 1), (ON, 1), (PERMANENT, 1)):       # the last one is in force
            app.api.saved.killswitch = setting
            app.service.refresh_settings()
            await app.idle()
            self.assertEqual(app.backend.settings["killSwitch"], setting)
            self.assertEqual(len(app.backend.messages), told, setting)

    async def test_the_kill_switch_is_followed_without_the_watch(self):
        with mock.patch.object(watch, "LOOK_SECONDS", 60):
            app = await self.start_app(kill_switch=PERMANENT)
            await app.connect()
            app.api.saved.killswitch = 0
            app.service.disconnect()
            await app.until(lambda: not self.world.blocks)
            await app.shows("disconnected")
            app.api.saved.killswitch = PERMANENT
            app.service.refresh_settings()
            await app.until(lambda: app.backend.settings["killSwitch"] == PERMANENT)
            self.assertEqual(app.backend.settings["killSwitchInForce"], PERMANENT)


class OrdersTest(ProtonTest):
    async def test_the_ways_to_choose_a_server(self):
        app = await self.start_app()
        app.offer(server(1, "CH"), server(2, "DE"), server(3, "DE", Features=4), server(4, "SE", Features=1))
        for order, name in ((app.service.connect_fastest, "CH#1"), (lambda: app.service.connect_country("de"), "DE#2"),
                            (lambda: app.service.connect_server("DE#3"), "DE#3"),
                            (lambda: app.service.connect_best("", "", True), "SE#4"),
                            (lambda: app.service.connect_best("DE", "p2p", False), "DE#3"),
                            (lambda: app.service.connect_profile({"country": "DE", "feature": "p2p"}), "DE#3")):
            app.backend.states.clear()
            order()
            await app.until(lambda: app.backend.states[-1:] == ["connected"])
            self.assertEqual(app.backend.status["server"], name)

    async def test_a_protocol_that_is_gone_is_replaced(self):
        app = await self.start_app(protocol="protun-tcp")
        await app.connect()
        self.assertEqual((app.connection.protocol, app.api.saved.protocol, app.backend.settings["protocol"]), ("wireguard",) * 3)
        (kind, text), = app.backend.messages
        self.assertIn("nicht verfügbar. Die App verbindet mit WireGuard", text)

    async def test_the_click_shows_while_something_else_has_to_end_first(self):
        app = await self.start_app()
        async with app.service._order_lock:
            netshield = app.api.saved.features.netshield
            app.service.connect_profile({"country": "CH", "netShield": 0 if netshield else 2})
            await app.shows("connecting")
            self.assertEqual((app.backend.status["server"], self.world.count("start")), ("CH#3", 0))
            app.service.connect_server("DE#2")     # an order that is overtaken starts nothing
            await app.until(lambda: app.backend.status["server"] == "DE#2")
        await app.shows("connected")
        self.assertEqual([call for call in self.world.calls if call[0] == "start"], [("start", "DE#2")])
        self.assertEqual(app.api.saved.features.netshield, netshield, "nor does its profile change a setting")

    async def test_wireguard_replaces_another_protocol_without_a_kill_switch(self):
        app = await self.start_app(protocol="openvpn-udp")
        await app.connect()
        app.api.saved.protocol = "wireguard"
        app.service.connect_server("DE#2")
        await app.until(lambda: app.connection.server_name == "DE#2" and app.backend.status["state"] == "connected")
        self.assertEqual((app.connection.protocol, app.backend.messages), ("wireguard", []))

    async def test_orders_before_the_start_is_through(self):
        app = self.make_app()
        app.service.connect_server("DE#1")
        app.service.disconnect()
        app.service.retry_now()
        app.service.keep_trying()
        app.service.refresh_settings()
        app.service.save_setting("ipv6", False)
        await app.until(lambda: len(app.backend.messages) == 3)
        self.assertEqual(app.backend.messages, [("error", "Die App ist noch nicht bereit.")] * 3)
        self.assertEqual(self.world.calls, [])

    async def test_when_a_setting_is_applied_at_once(self):
        """In every other state it is only saved, so the block of the change under way stays."""
        app = await self.start_app()
        for kind, reconnection, before, after, in_force, at_once in (
                ("Connected", None, ON, ON, ON, True), ("Disconnected", None, ON, 0, ON, True),
                ("Disconnected", "next", ON, 0, ON, False), ("Connecting", None, ON, 0, ON, False),
                ("Disconnecting", None, ON, 0, ON, False), ("Error", None, ON, 0, ON, True),
                ("Error", None, ON, ON, ON, False), ("Error", None, 0, ON, 0, False), ("Error", None, ON, 0, 0, False)):
            state = type(kind, (), {"context": types.SimpleNamespace(reconnection=reconnection, kill_switch_setting=in_force)})()
            connector = types.SimpleNamespace(current_state=state, is_connected=kind == "Connected")
            old, new = (types.SimpleNamespace(killswitch=setting) for setting in (before, after))
            with self.subTest(kind, reconnection=reconnection, change=(before, after), in_force=in_force), \
                    mock.patch.object(app.service, "_connector", connector):
                self.assertIs(app.service._may_apply(old, new), at_once)

    async def test_an_error_ends_the_waiting(self):
        app = await self.start_app()
        self.assertFalse(app.backend.account["busy"])
        app.backend.update_account(busy=True)
        app.service._on_error(ValueError("made up"))
        self.assertEqual((app.backend.account["busy"], app.backend.messages), (False, [("error", "made up")]))

    async def test_a_new_address_of_the_user(self):
        app = await self.start_app()
        keys = ("homeIp", "homeIsp", "homeCountryCode", "homeLat")
        for ip, country, isp, shown in (("192.0.2.55", None, "", ["192.0.2.55", "", "DE", 51.0]),
                                        ("192.0.2.56", "DE", "Other ISP", ["192.0.2.56", "Other ISP", "DE", 51.0]),
                                        ("192.0.2.57", "CH", None, ["192.0.2.57", "", "CH", 50.0])):
            app.service._show_home(ip, country, isp)
            self.assertEqual([app.backend.account[key] for key in keys], shown)
        app.service._show_home("192.0.2.58", "AT")
        self.assertEqual(app.backend.config["homeOf"], "DE", "the country Proton's session was made in")

    def test_when_wireguard_has_to_wait_for_a_disconnect(self):
        service = ProtonService()
        self.addCleanup(service._runner.loop.close)
        for wanted, kill_switch, kind, reconnection, before, wait in (
                ("wireguard", ON, "Connected", None, "openvpn-udp", True), ("wireguard", ON, "Disconnected", "next", "openvpn-udp", True),
                ("wireguard", 0, "Connected", None, "openvpn-udp", False), ("wireguard", ON, "Connected", None, "wireguard", False),
                ("openvpn-udp", ON, "Connected", None, "protun-tls", False), ("wireguard", ON, "Disconnected", None, "openvpn-udp", False)):
            state = type(kind, (), {"context": types.SimpleNamespace(
                reconnection=reconnection, connection=types.SimpleNamespace(protocol=before))})()
            service._connector = types.SimpleNamespace(current_state=state)
            self.assertIs(service._must_disconnect_first(wanted, types.SimpleNamespace(killswitch=kill_switch)), wait)

    def test_when_the_kill_switch_blocks(self):
        for kind, blocking in (("Error", {ON, PERMANENT}), ("Disconnected", {PERMANENT})):
            for setting in (None, 0, ON, PERMANENT):
                state = type(kind, (), {"context": types.SimpleNamespace(kill_switch_setting=setting)})()
                self.assertIs(ProtonService._is_blocked(state), setting in blocking, (kind, setting))


class QuitTest(ProtonTest):
    async def test_quitting_ends_a_tunnel_whose_server_has_not_answered(self):
        app = await self.start_app(protocol="protun-tls")
        self.protocols["protun-tls"].answers = False
        app.service.connect_server("DE#1")
        await app.until(lambda: app.state == "Connected")
        await app.service._finish_connection()
        self.assertEqual((self.world.tunnel, self.world.blocks), (None, set()))

    def test_every_part_is_ended_even_if_one_fails(self):
        parts = ["reconnector", "connection", "counter", "refresher"]
        for failing, ended in ((None, parts), ("connection", parts), ("counter", parts), ("refresher", parts)):
            with self.subTest(failing=failing):
                service, done = ProtonService(), []

                def part(name, done=done, failing=failing):
                    async def end():
                        done.append(name)
                        if name == failing:
                            raise OSError("made up")
                    return end
                service._runner.start()
                loop = service._runner.loop
                service._reconnector = types.SimpleNamespace(aclose=part("reconnector"))
                service._finish_connection, service._stop_stats, service._stats_task = part("connection"), part("counter"), object()
                service._api = types.SimpleNamespace(refresher=types.SimpleNamespace(disable=part("refresher")))
                service.shutdown()
                self.assertEqual((done, loop.is_running()), (ended, False))
                if not loop.is_closed():
                    loop.close()


if __name__ == "__main__":
    unittest.main()
