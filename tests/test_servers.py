# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Countries, filters and profiles with Proton's own server list and made-up servers."""
import copy
import types
import unittest
from unittest import mock

try:
    from proton.vpn.session.servers import ServerFeatureEnum as F
    from proton.vpn.session.servers.logicals import ServerList
    from proton.vpn.session.servers.types import LogicalServer
    from tests.fake_proton import ProtonTest, server
    from tunnel.proton_service import NoServerError, ProtonService, _pick_best, _server_number, _stand_in
except ImportError:                        # Proton's libraries are not installed
    raise unittest.SkipTest("Proton VPN's Python libraries are not installed") from None

OFF = {"Status": 0}


class ServersTest(ProtonTest):
    async def app_with(self, *servers, tier=2):
        app = await self.start_app()
        app.offer(*servers, tier=tier)
        self.countries = {c["code"]: c for c in app.backend.countries}
        return app

    async def test_a_filter_finds_a_country_exactly_if_one_server_fits(self):
        servers = [server(1, "CH", Features=F.P2P), server(2, "CH", Features=F.SECURE_CORE, EntryCountry="SE"),
                   server(3, "DE", Features=F.P2P | F.STREAMING, **OFF), server(4, "DE"),
                   server(5, "NL", Features=F.TOR, Tier=2), server(6, "NL", Tier=0),
                   server(7, "FR", Features=F.SECURE_CORE | F.P2P), server(8, "FR", Features=F.TOR)]
        for tier in (0, 2):
            app = await self.app_with(*servers, tier=tier)
            for code, country in self.countries.items():
                for secure_core in (False, True):
                    for feature in ("", "p2p", "streaming", "tor"):
                        key = "_".join(x for x in ("secureCore" if secure_core else "", feature) if x)
                        try:
                            there = bool(_pick_best(app.api.server_list, code, feature, secure_core))
                        except NoServerError:
                            there = False
                        self.assertEqual(country[key] if key else not country["locked"], there, (tier, code, key))
            await app.close()

    async def test_maintenance_is_not_a_question_of_the_plan(self):
        await self.app_with(server(1, "IS", **OFF), server(2, "IS", Features=F.SECURE_CORE),
                            server(3, "NO", Tier=3), server(4, "SE", Tier=3), server(5, "SE", **OFF), server(6, "DE"),
                            server(7, "RO", Features=F.TOR))
        self.assertEqual({code: (c["locked"], c["maintenance"]) for code, c in self.countries.items()},
                         {"IS": (True, True), "NO": (True, False), "SE": (True, True), "DE": (False, False),
                          "RO": (True, False)})
        self.assertTrue(self.countries["IS"]["secureCore"], "reachable with the filter")

    async def test_features_are_not_worked_out_for_every_look_at_a_server(self):
        """Proton does it at every access, which takes noticeable time for thousands of servers."""
        app = await self.start_app()
        servers = [server(i, "US", Features=F.P2P if i % 2 else F.STREAMING) for i in range(50)]
        with mock.patch.object(LogicalServer, "features", new_callable=mock.PropertyMock, return_value=[]) as features:
            app.offer(*servers)
            rows = app.service.servers_for("US")
            self.assertEqual(sum(r["p2p"] for r in rows), 25)
            self.assertEqual(len(app.service.candidates(["US"], "streaming")), 25)
            self.assertEqual(len(app.service.latency_targets()), 3)
            _pick_best(app.api.server_list, "US", "p2p", False)
        features.assert_not_called()

    async def test_the_countries_on_the_map(self):
        await self.app_with(
            server(1, "CH", City="Zurich", Location={"Lat": 47.0, "Long": 8.0}, Load=30), server(2, "CH", City="Zurich", Load=10, **OFF),
            server(3, "CH", City="Geneva", Location={"Lat": 46.0, "Long": 6.0}, Load=20), server(4, "CH", City=None, Load=5, Tier=3),
            server(5, "CH", Features=F.SECURE_CORE, Location={"Lat": 60.0, "Long": 15.0}, City="Elsewhere", Load=1),
            server(6, "AT", Features=F.SECURE_CORE, Location={"Lat": 48.0, "Long": 16.0}), server(7, "DE"))
        self.assertEqual(list(self.countries), ["DE", "AT", "CH"], "Deutschland, Österreich, Schweiz")
        ch = self.countries["CH"]
        self.assertEqual([ch[k] for k in ("name", "load", "count", "cities")], ["Schweiz", 20, 5, 2])
        self.assertEqual((ch["lat"], ch["lon"]), ((47 + 50 + 46 + 50) / 4, (8 + 9 + 6 + 9) / 4), "without Secure Core")
        self.assertEqual([self.countries["AT"][k] for k in ("lat", "lon", "load")], [48.0, 16.0, -1])

    async def test_the_servers_of_a_country(self):
        app = await self.app_with(
            server(10, "CH", City="Zurich"), server(2, "CH", City="Zurich", Features=F.P2P | F.STREAMING, Load=33),
            server(3, "CH", City="Basel", Tier=3), server(4, "CH", City="", Features=F.TOR, **OFF),
            server(5, "CH", Features=F.SECURE_CORE, EntryCountry="SE", City="Basel"), server(1))
        rows = app.service.servers_for("ch")
        self.assertEqual([(r["name"], r["city"]) for r in rows], [
            ("CH#3", "Basel"), ("CH#4", "Weitere"), ("CH#2", "Zurich"), ("CH#10", "Zurich"),
            ("CH#5", "Secure Core über Schweden")])
        yes = {r["name"]: {key for key, value in r.items() if value is True} for r in rows}
        self.assertEqual(yes, {"CH#3": {"enabled", "locked"}, "CH#4": {"maintenance", "tor"}, "CH#10": {"enabled"},
                               "CH#2": {"enabled", "p2p", "streaming"}, "CH#5": {"enabled", "secureCore"}})
        self.assertEqual(rows[2]["load"], 33)
        self.assertEqual(app.service.servers_for("XX"), [])

    async def test_no_server_is_said_with_the_country(self):
        app = await self.app_with(server(1))
        for code, text in (("CH", r"Auswahl in Schweiz\.$"), ("", r"Auswahl\.$")):
            with self.assertRaisesRegex(NoServerError, text):
                _pick_best(app.api.server_list, code, "tor", False)

    async def test_which_servers_a_list_offers(self):
        app = await self.app_with(
            server(1, "CH"), server(2, "CH", Features=F.TOR, Load=7), server(3, "CH", **OFF), server(4, "CH", Tier=3),
            server(5, "CH", Features=F.SECURE_CORE), server(6, "DE", Features=F.P2P), server(7, "FR", Score=None))
        for entries, more, names in (
                ([], {}, ["CH#1", "DE#6", "FR#7"]), (["CH"], {}, ["CH#1"]), ([" ch ", "CH"], {}, ["CH#1"]),
                (["DE#6", "CH"], {}, ["DE#6", "CH#1"]), ([" ch#2 ", "CH#3", "CH#4", "CH#9"], {}, ["CH#2"]),
                (["CH"], {"feature": "tor"}, ["CH#2"]), (["CH", "DE#6"], {"secure_core": True}, ["CH#5", "DE#6"])):
            with self.subTest(entries, **more):
                self.assertEqual([c["name"] for c in app.service.candidates(entries, **more)], names)
        self.assertEqual(app.service.candidates(["CH#2", "FR#7"]), [
            {"name": "CH#2", "country": "CH", "load": 7, "score": 2.0},
            {"name": "FR#7", "country": "FR", "load": 20, "score": float("inf")}])
        self.assertEqual([app.service.server_usable(name) for name in ("CH#1", "ch#2", "CH#3", "CH#4", "CH#9")],
                         [True, True, False, False, False])

    def test_which_server_stands_in(self):
        def names(wanted, *others, tried=()):
            servers = ServerList.from_dict({"LogicalServers": [wanted, *others], "MaxTier": 2})
            found = _stand_in(servers, servers.logicals[0], dict.fromkeys(tried, 1))
            return found and found.name
        plain, p2p = server(1, City="A"), server(1, City="A", Features=F.P2P)
        there = server(4, City="A"), server(3, City="A", Features=F.P2P), server(2, City="B", Features=F.P2P), server(5, City="A")
        self.assertEqual(names(plain, *there), "DE#3", "the fastest in the city")
        self.assertEqual(names(plain, there[0], there[1], tried=["DE#3"]), "DE#4")
        self.assertEqual(names(plain, server(2, City="A"), there[1]), "DE#2", "P2P was not asked for")
        self.assertEqual(names(p2p, server(2, City="A"), there[0], server(5, City="B", Features=F.P2P)), "DE#5")
        self.assertEqual(names(plain, server(2, City="A", Score=9.0), there[0]), "DE#4")
        self.assertIsNone(names(plain, server(2, "CH")))
        self.assertEqual([_server_number(name) for name in ("CH#18-TOR", "CH-FREE")], [18, 0])

    async def test_which_servers_are_measured(self):
        def gone(number, *entries):
            return {"Servers": [{**server(number)["Servers"][0], "ID": str(i), "EntryIP": ip, "Status": status}
                                for i, (ip, status) in enumerate(entries)]}
        app = await self.app_with(
            *(server(number, Load=load) for number, load in ((1, 40), (2, 10), (3, 30), (4, 20))),
            server(5, Load=1, **OFF), server(6, Load=1, Tier=3), server(7, Load=1, Features=F.TOR),
            server(8, "CH", **gone(8, ("192.0.2.80", 0), ("", 1), ("192.0.2.81", 1))), server(9, "AT", **gone(9, ("192.0.2.90", 0))),
            server(10, "FR", **gone(10, ("", 1))))
        self.assertEqual(app.service.latency_targets(), [
            {"name": "DE#2", "country": "DE", "ip": "192.0.2.2", "load": 10},
            {"name": "DE#4", "country": "DE", "ip": "192.0.2.4", "load": 20},
            {"name": "DE#3", "country": "DE", "ip": "192.0.2.3", "load": 30},
            {"name": "CH#8", "country": "CH", "ip": "192.0.2.81", "load": 20}])

    def test_entry_and_ports_of_the_connection(self):
        service = ProtonService()
        self.addCleanup(service._runner.loop.close)
        self.assertEqual(service.connection_details(), {})
        service._connector = types.SimpleNamespace(current_connection=None)
        self.assertEqual(service.connection_details(), {})
        ports = types.SimpleNamespace(udp=[443, 88], tcp=[443], tls=[8443])
        for protocol, text in (("openvpn-udp", "UDP 443, 88"), ("openvpn-tcp", "TCP 443"), ("wireguard", "UDP 443"),
                               ("protun-udp", "UDP 443, 88"), ("protun-tcp", "TCP 443"), ("protun-tls", "TLS 8443"),
                               ("protun-smart", "UDP 443, 88, TCP 443, TLS 8443")):
            service._connector.current_connection = types.SimpleNamespace(
                protocol=protocol, server_ip="192.0.2.1",
                server=types.SimpleNamespace(openvpn_ports=ports, wireguard_ports=ports))
            self.assertEqual(service.connection_details(), {"entryIp": "192.0.2.1", "ports": text})
        ports.udp, ports.tls = [], None
        self.assertEqual(service.connection_details()["ports"], "TCP 443")
        service._connector.current_connection = types.SimpleNamespace(protocol=None, server=None, server_ip=None)
        self.assertEqual(service.connection_details(), {"entryIp": "", "ports": ""})

    async def test_a_profile_without_a_server_changes_no_setting(self):
        app = await self.start_app()
        before = copy.deepcopy(app.api.saved)
        app.service.connect_profile({"feature": "p2p", "netShield": 2, "portForwarding": True, "protocol": "openvpn-udp"})
        await app.until(lambda: app.backend.messages)
        self.assertEqual(app.backend.messages, [("error", "Kein Server passt zu dieser Auswahl.")])
        self.assertEqual(app.api.saved, before)

    async def test_a_profile_leaves_paid_settings_off_in_the_free_plan(self):
        app = await self.app_with(server(1, Tier=0), tier=0)
        app.api.saved.features.netshield = 0
        app.service.connect_profile({"netShield": 2, "portForwarding": True})
        await app.shows("connected")
        self.assertEqual((app.api.saved.features.netshield, app.api.saved.features.port_forwarding), (0, False))
        self.assertIn("kostenlosen Tarif", app.backend.messages[0][1])


class HomeTest(ProtonTest):
    async def test_an_account_without_name_plan_or_place(self):
        app = await self.start_app()
        account, home = app.api.account_data, ("homeIp", "homeCountry", "homeCountryCode", "homeIsp", "homeLat", "homeLon")
        self.assertEqual([app.backend.account[k] for k in ("name", "plan", "tier")], ["tester", "VPN Plus", 2])
        self.assertEqual([app.backend.account[k] for k in home], ["203.0.113.7", "Deutschland", "DE", "Example ISP", 51.0, 10.0])
        account.location, app.api.account_name = types.SimpleNamespace(Country="fr", Lat=0, Long=0), None
        for tier, plan in ((None, "Free"), (2, "Plus"), (3, "Proton"), (7, "")):
            account.max_tier, account.plan_title = tier, ""
            app.service._push_account()
            self.assertEqual([app.backend.account[k] for k in ("name", "plan", "tier")], ["", plan, tier or 0])
        self.assertEqual([app.backend.account[k] for k in home], ["", "Frankreich", "FR", "", 0.0, 0.0])
        account.location = None
        app.service._push_account()
        self.assertEqual([app.backend.account[k] for k in home], ["", "", "", "", 51.0, 10.0])

    async def test_the_protocol_goes_with_the_connection(self):
        app = await self.start_app()
        await app.connect()
        self.assertEqual(app.backend.status["protocolId"], "wireguard")
        app.service.disconnect()
        await app.shows("disconnected")
        self.assertEqual((app.backend.status["protocolId"], app.backend.status["protocol"]), ("", ""))

    async def test_the_location_follows_the_users_own_address(self):
        app = await self.start_app()
        app.offer(server(1), server(2, "FR", Location={"Lat": 48.0, "Long": 2.0}))
        home = ("homeCountry", "homeIsp", "homeLat", "homeLon")
        await app.connect()
        self.assertEqual([app.backend.account[k] for k in home], ["Deutschland", "Example ISP", 51.0, 10.0])
        self.protocols["wireguard"].seen_from = ("192.0.2.55", "FR")
        app.connection.answer()
        await app.until(lambda: app.backend.account["homeIp"] == "192.0.2.55")
        abroad = ["Frankreich", "", 48.0, 2.0]
        self.assertEqual([app.backend.account[k] for k in home], abroad)
        # Proton keeps address and country for the next start, with the provider and position from before
        app.api.account_data.location.IP, app.api.account_data.location.Country = "192.0.2.55", "FR"
        await app.service._load()
        self.assertEqual([app.backend.account[k] for k in home], abroad)
        app.api.account_data.location.Country = "DE"            # home again
        await app.service._load()
        self.assertEqual([app.backend.account[k] for k in home], ["Deutschland", "Example ISP", 51.0, 10.0])
        app.api.account_data.location.Country = "FR"            # signed in anew over there
        await app.service._load(signed_in=True)
        self.assertEqual([app.backend.account[k] for k in home], ["Frankreich", "Example ISP", 51.0, 10.0])


if __name__ == "__main__":
    unittest.main()
