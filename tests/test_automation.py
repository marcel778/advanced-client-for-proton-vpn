# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the app does by itself: connect, retry, follow the network rules, pause, change
the IP address, and tell the user about it."""
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from tests.helpers import Orders, qt_app, run_for, wait_for
from PySide6.QtCore import QObject, Signal
from tunnel import app, automation, backend, demo_service, i18n
from tunnel.backend import Backend
from tunnel.config import AppConfig
from tunnel.history import History
from tunnel.latency import LatencyStore

HOME = {"name": "Home", "kind": "wifi", "device": "wlan0"}
CAFE = {"name": "Cafe", "kind": "wifi", "device": "wlan0"}


class Service(demo_service.DemoService):
    """The demo service in fast motion, signed out until sign_in(), with attempts that fail."""

    def __init__(self):
        super().__init__()
        self.fails = 0                 # so many of the next attempts fail
        self.asked = []                # what was connected
        self.tunnel = False            # a VPN interface exists

    def start(self):
        with mock.patch.object(self._backend, "update_account"), mock.patch.object(self._backend, "set_fake_wifi"):
            super().start()

    def sign_in(self):
        self._backend.update_account(phase="ready")

    async def _connect_to(self, server):
        fields = self._fields(server)
        self.asked.append(server["name"])
        self._backend.update_status(state="connecting", **fields)
        await asyncio.sleep(0.01)
        if self._current is not server:
            return
        if self.fails:
            self.fails -= 1
            self._reconnector.connection_lost()
            self._backend.update_status(state="error", error="No answer.")
            if not self._reconnector.is_waiting:
                self._backend.connection_failed("No answer.")
            return
        self._backend.update_status(state="connected", **fields)
        self._reconnector.connection_up()

    def disconnect(self):
        self._reconnector.user_action()
        self._current = None

        async def run():
            self._backend.update_status(state="disconnecting")
            await asyncio.sleep(0.01)
            self._backend.update_status(state="disconnected", server="", countryCode="")
        self._runner.submit(run)

    def tunnel_exists(self):
        return self.tunnel or super().tunnel_exists()

    def read_traffic(self):
        return 0, 0


def rule(action, target="", name="", **more):
    return {"id": f"{name}-{action}", "kind": "wifi", "name": name, "action": action, "target": target, **more}


class AutomationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_app()

    def make(self, network=HOME, security="WPA2", ready=True, config=None, **settings):
        self.service = Service()
        self.config = config or AppConfig(path=None)
        for key, value in {"language": "de", "wifiMode": "off", **settings}.items():
            self.config.set(key, value)
        self.b = b = Backend(self.service, config=self.config, history=History(path=None),
                             latency=LatencyStore(path=None))
        b.apply_language()
        self.addCleanup(i18n.set_language, "de")
        self.addCleanup(self.service.shutdown)
        self.addCleanup(b._automation.shutdown)      # its timers would go on in the tests after this one
        self.said = []                 # (kind, text)
        b.message.connect(lambda kind, text: self.said.append((kind, text)))
        self.service.start()
        self.rest = Orders(self.service._runner).rest
        self.rest()
        if network:
            self.join(network, security)
        if ready:
            self.sign_in()
        return b

    def sign_in(self):
        self.service.sign_in()
        self.b.autoconnect_if_wanted()             # as the Proton service does
        self.rest()

    def join(self, network, security="WPA2"):
        self.b._wifi._apply(network["name"] if network else "", security if network else "", network)

    def state(self, wanted, ms=4000):
        self.assertTrue(wait_for(lambda: self.b.status["state"] == wanted, ms), self.b.status["state"])

    def connected(self, *args, **kwargs):
        b = self.make(*args, **kwargs)
        b.connectServer("DE#1")
        self.state("connected")
        self.service.asked.clear()
        self.said.clear()
        return b

    def texts(self, kind):
        return [text for k, text in self.said if k == kind]

    # ---- a failed automatic attempt ----

    def test_every_automatic_connection_is_tried_again(self):
        def start():
            self.make(connectOnStart=True, ready=False)
            self.service.fails = 1
            self.sign_in()

        def protection():
            self.make(wifiMode="connect")
            self.service.fails = 1
            self.join(CAFE, "")

        def by_rule(action, target):
            def join():
                self.make(networkRules=[rule(action, target, "Cafe")],
                          serverLists=[{"id": "l", "name": "L", "entries": ["CH"]}])
                self.service.fails = 1
                self.join(CAFE)
            return join

        def rotation():
            self.connected()
            self.service.fails = 1
            self.b.rotateNow()

        def pause():
            self.connected()
            self.b.pause(5)
            self.state("disconnected")
            self.service.fails = 1
            self.b.resume()

        for name, begin in {"start": start, "protection": protection, "rule": by_rule("connect", ""),
                            "profile": by_rule("profile", "p2p"), "list": by_rule("list", "l"),
                            "rotation": rotation, "pause": pause}.items():
            with self.subTest(name):
                begin()
                self.state("error")
                self.assertTrue(self.b.status["reconnectAt"])
                self.b.retryNow()
                self.state("connected")
                self.assertTrue(self.texts("warning"), "said that it failed")

    def test_the_users_own_attempt_is_not_tried_again(self):
        self.make()
        self.service.fails = 1
        self.b.connectServer("DE#1")
        self.state("error")
        self.rest()
        self.assertFalse(self.b.status["reconnectAt"])
        self.assertEqual(self.said, [("error", "Keine VPN-Verbindung: No answer. Verbinde neu oder trenne.")])

    def test_without_automatic_reconnection_the_failure_is_reported(self):
        self.make(wifiMode="connect", autoReconnect=False)
        self.service.fails = 1
        self.join(CAFE, "")
        self.state("error")
        self.rest()
        self.assertEqual(self.texts("error"), ["Das VPN konnte nicht von selbst verbinden. No answer. Verbinde neu oder trenne."])
        self.assertEqual(len(self.service.asked), 1)
        self.b.retryNow()
        self.b.connectServer("DE#1")
        self.state("connected")
        self.b.connection_failed("Too many devices.", advise=False)
        self.rest()
        self.assertEqual(self.texts("error")[1:], ["Keine VPN-Verbindung: Too many devices."])

    # ---- start-up ----

    def test_connect_on_start_waits_for_a_usable_network(self):
        b = self.make(network=None, connectOnStart=True)
        b._wifi._apply("", "", None)
        self.rest()
        self.assertEqual(self.service.asked, [])
        self.join(HOME)
        self.state("connected")

    def test_connect_on_start_follows_the_rule_of_a_late_network(self):
        b = self.make(network=None, connectOnStart=True, networkRules=[rule("none", name="Home")])
        b._wifi._apply("", "", None)
        self.rest()
        self.join(HOME)
        self.rest()
        self.assertEqual(self.service.asked, [])
        self.join(None)
        self.join(CAFE)
        self.rest()
        self.assertEqual(self.service.asked, [], "the start is over")

    def test_retries_end_in_a_network_without_vpn(self):
        self.make(wifiMode="connect", networkRules=[rule("none", name="Home")], network=None)
        self.service.fails = 1
        self.join(CAFE, "")
        self.state("error")
        self.join(HOME)
        self.state("disconnected")
        self.assertFalse(self.b.status["reconnectAt"])

    def test_last_country_without_a_server_is_skipped(self):
        for recents, expected in ((["XX", "CH"], "CH"), (["XX"], None)):
            with self.subTest(recents=recents):
                self.make(connectOnStart=True, recents=recents)
                self.state("connected")
                if expected:
                    self.assertEqual(self.b.status["countryCode"], expected)

    def test_a_failed_start_is_reported_once(self):
        text = {"login": "Du bist nicht angemeldet, das VPN ist aus.",
                "error": "Die App konnte nicht starten, das VPN ist aus."}
        for phase in text:
            with self.subTest(phase):
                b = self.make(ready=False, connectOnStart=True)
                for _ in range(2):                         # tried again by itself
                    b.update_account(phase="starting")
                    b.update_account(phase=phase)
                self.assertEqual(self.said, [("warning", text[phase])])

    def test_a_failed_start_is_quiet_when_nothing_is_expected_or_the_vpn_is_on(self):
        self.make(ready=False).update_account(phase="login")
        self.assertEqual(self.said, [])
        b = self.make(ready=False, connectOnStart=True)
        self.service.tunnel = True                         # left on by the last run
        b.update_account(phase="error")
        self.assertEqual(self.said, [])

    def test_a_closed_keyring_is_always_reported(self):
        b = self.make(ready=False)
        self.service.tunnel = True                         # left on by the last run, and nobody looks after it
        for _ in range(2):
            b.fail_start(RuntimeError("Loader: couldn't find an acceptable implementation for keyring."))
            b.update_account(phase="starting")
        (kind, text), = self.said
        self.assertEqual(kind, "error")
        self.assertIn("Die App konnte nicht starten. Der Schlüsselbund", text)
        self.assertEqual(b.account["loadError"], text.partition("starten. ")[2])

    def test_nothing_connects_while_signing_out(self):
        b = self.connected(wifiMode="connect")
        self.join(CAFE, "")
        for phase, asked in (("leaving", 0), ("ready", 1)):         # "ready": it did not work, the protection is back
            b.update_account(phase=phase)
            self.service.disconnect()
            self.state("disconnected")
            self.rest()
            self.assertEqual(len(self.service.asked), asked, phase)
            self.assertEqual(bool(self.said), phase == "ready", self.said)      # nothing to warn of yet

    def test_open_wifi_is_reported_while_signed_out(self):
        for rules in ([], [rule("connect")]):
            with self.subTest(rules=rules):
                b = self.make(ready=False, wifiMode="connect", networkRules=rules)
                b.update_account(phase="login")
                self.said.clear()
                self.join(CAFE, "")
                b.update_account(busy=False)
                self.assertEqual(self.texts("wifi"), ["Du bist in einem offenen WLAN „Cafe“ ohne VPN-Schutz."])
                self.sign_in()
                self.state("connected")

    # ---- network rules ----

    def test_rule_noticed_while_disconnecting_is_not_lost(self):
        b = self.connected(networkRules=[rule("connect", name="Cafe")])
        b.update_status(state="disconnecting")
        self.join(CAFE)
        self.rest()
        self.assertEqual(self.service.asked, [])
        b.update_status(state="disconnected")
        self.assertTrue(wait_for(lambda: self.service.asked))

    def test_rule_noticed_right_after_the_click_on_disconnect_is_not_lost(self):
        for r in (rule("connect", name="Cafe"), rule("list", "l", "Cafe")):
            with self.subTest(r["action"]):
                b = self.connected(networkRules=[r], serverLists=[{"id": "l", "name": "L", "entries": ["CH"]}])
                b.disconnect()
                self.assertEqual(b.status["state"], "connected", "the state does not show it yet")
                self.join(CAFE)
                self.assertTrue(wait_for(lambda: self.service.asked))
                self.state("connected")

    def test_an_order_that_comes_to_nothing_does_not_cost_a_network_its_vpn(self):
        """The user has just clicked on a server when the network changes, and Proton refuses it."""
        for settings, network, security in ((dict(networkRules=[rule("connect", name="Cafe")]), CAFE, "WPA2"),
                                            (dict(wifiMode="connect"), CAFE, "")):
            with self.subTest(**settings):
                b = self.make(**settings)
                with mock.patch.object(self.service, "connect_server"):
                    b.connectServer("GONE#1")
                    self.join(network, security)
                run_for(20)
                self.assertEqual(self.service.asked, [], "the user's order goes first")
                b.update_status(state="disconnected")
                b.connect_refused()
                self.state("connected")

    def test_a_rule_asks_for_its_target_once(self):
        """Also if it is only known a moment later whether the network is open."""
        b = self.make(networkRules=[rule("profile", "streaming-us", "Cafe")])
        with mock.patch.object(self.service, "connect_profile") as connect:
            b._wifi._apply("", "", CAFE)
            self.join(CAFE)
        self.assertEqual((connect.call_count, len(self.said)), (1, 1), self.said)

    def test_a_list_without_a_free_server_does_not_hold_up_the_protection(self):
        self.make(network=None, wifiMode="connect", networkRules=[rule("list", "none", "Home")],
                  serverLists=[{"id": "none", "name": "None", "entries": ["XX"]}])
        self.join(HOME)
        self.join(CAFE, "")
        self.state("connected")

    def test_what_each_rule_does_and_says(self):
        lists = [{"id": "other", "name": "O", "entries": ["US"]}, {"id": "l", "name": "Near", "entries": ["CH"]}]
        cafe = "WLAN „Cafe“: "
        for r, asked, text in (
                (rule("connect", name="Cafe"), 1, cafe + "Regel verbindet das VPN."),
                (rule("profile", "p2p", "Cafe"), 1, cafe + "Regel verbindet mit Profil „Torrent“."),
                (rule("list", "l", "Cafe"), 1, cafe + "Regel verbindet mit Liste „Near“."),
                (rule("profile", "gone", "Cafe"), 0, cafe + "Das Profil der Regel gibt es nicht mehr."),
                (rule("list", "gone", "Cafe"), 0, cafe + "Die Serverliste der Regel gibt es nicht mehr."),
                (rule("none", name="Cafe"), 0, None), (rule("disconnect", name="Cafe"), 0, None),
                ({**rule("connect", name="Cafe"), "kind": "ethernet"}, 0, None)):
            with self.subTest(r):
                b = self.make(networkRules=[r], serverLists=lists)
                self.join(CAFE)
                self.rest()
                self.assertEqual((len(self.service.asked), [t for _, t in self.said if t.startswith(cafe)]),
                                 (asked, [text] if text else []))
                if r["action"] == "list" and asked:
                    self.assertTrue(self.service.asked[0].startswith("CH"))
                applies = r["kind"] == "wifi"
                b._automation.network_changed()
                self.assertIs(b._automation.apply_rules(b._wifi.network, True, True), applies, "the protection stays quiet")
                self.assertIs(b._automation.apply_rules(b._wifi.network, False, True), applies)
                self.assertIs(b._automation.apply_rules(b._wifi.network, True, False),
                              applies and r["action"] in ("none", "disconnect"), "the protection may warn")

    def test_a_connecting_rule_leaves_a_pause_alone(self):
        for action, target in (("connect", ""), ("profile", "p2p")):
            b = self.connected(networkRules=[rule(action, target, "Cafe")])
            b.pause(5)
            self.state("disconnected")
            self.join(CAFE)
            self.rest()
            self.assertEqual((self.service.asked, b._automation.paused), ([], True))
            self.assertTrue(b._automation.apply_rules(b._wifi.network, True, True))

    def test_a_connecting_rule_does_not_hurry_the_next_attempt(self):
        b = self.make(networkRules=[rule("connect", name="Cafe")])
        b.update_status(state="error", reconnectAt=int(time.time() * 1000) + 60_000)
        self.join(CAFE)
        self.rest()
        self.assertEqual(self.service.asked, [])

    def test_disconnect_rule_lifts_the_block_of_a_failed_connection(self):
        b = self.make(networkRules=[rule("disconnect", name="Cafe")])
        b.update_status(state="error")
        self.join(CAFE)
        self.state("disconnected")

    def test_a_rule_that_waits_does_not_undo_a_later_disconnect(self):
        b = self.connected(networkRules=[rule("connect", name="Cafe")])
        b.update_status(state="disconnecting")     # on the way to another server
        self.join(CAFE)
        b.disconnect()
        self.state("disconnected")
        self.rest()
        self.assertEqual((b.status["state"], self.service.asked), ("disconnected", []))

    def test_disconnect_rule_noticed_while_the_app_reconnects(self):
        b = self.connected(networkRules=[rule("disconnect", name="Home")], network=CAFE)
        b.update_status(state="disconnecting")
        self.join(HOME)
        b.update_status(state="connecting")
        self.state("disconnected")

    def test_rule_with_a_target_changes_over(self):
        lists = [{"id": "l", "name": "L", "entries": ["CH"]}]
        for r, country in ((rule("list", "l", "Cafe"), "CH"), (rule("profile", "streaming-us", "Cafe"), "US")):
            with self.subTest(r["action"]):
                self.connected(networkRules=[r], serverLists=lists)
                self.join(CAFE)
                self.assertTrue(wait_for(lambda: self.b.status["countryCode"] == country))
                for state in ("connecting", "connected"):
                    self.state(state)
                    self.join(None)
                    self.join(CAFE)
                self.rest()
                self.assertEqual(len(self.service.asked), 1, "its target is in use: no second change")

    def test_rule_noticed_right_after_the_app_began_to_connect(self):
        """The state does not show yet that the protection has asked for a connection."""
        rules = [rule("disconnect", name="Home"), rule("profile", "streaming-us", "Work")]
        for network, state, country in (("Home", "disconnected", ""), ("Work", "connected", "US")):
            with self.subTest(network):
                b = self.make(wifiMode="connect", networkRules=rules)
                self.join(CAFE, "")
                self.assertEqual(b.status["state"], "disconnected")
                self.join({**HOME, "name": network})
                self.assertTrue(wait_for(lambda: self.service.asked))
                self.state("connected" if country else "disconnecting")
                self.state(state)
                self.assertEqual(b.status["countryCode"], country)

    def test_app_start_with_the_vpn_on_is_no_change_of_network(self):
        b = self.make(network=None, ready=False, networkRules=[rule("profile", "streaming-us")])
        b.update_status(state="connected", server="DE#1", countryCode="DE")
        self.join(HOME)
        self.sign_in()
        self.rest()
        self.assertEqual(self.service.asked, [])
        self.join(CAFE)
        self.assertTrue(wait_for(lambda: self.b.status["countryCode"] == "US"))

    def test_second_look_after_a_failed_attempt(self):
        with mock.patch.object(backend, "SECOND_LOOK_MS", 150):
            for settings in ({"wifiMode": "connect"}, {"networkRules": [rule("connect", name="Cafe")]}):
                with self.subTest(settings=settings):
                    b = self.make(**settings)
                    self.service.fails = 1
                    self.join(CAFE, "")
                    self.state("error")
                    b.disconnect()                         # to reach the login page
                    self.state("disconnected")
                    self.state("connected")                # by itself
                    b.disconnect()
                    self.state("disconnected")
                    run_for(300)
                    self.assertEqual(b.status["state"], "disconnected", "out of a working connection it is final")

    def test_second_look_when_the_attempt_gets_no_answer(self):
        """The usual click behind a login page: the app is still connecting."""
        def moved():                                       # with the VPN on, and it does not come back there
            self.connected(wifiMode="connect")
            self.join(CAFE, "")
            self.b.update_status(state="connecting")
            return self.b

        def joined():
            b = self.make(wifiMode="connect")
            with mock.patch.object(self.service, "_connect_to", mock.AsyncMock()):
                self.join(CAFE, "")
                run_for(20)
            b.update_status(state="connecting")
            return b

        def by_hand():
            b = self.make(network=CAFE, security="", wifiMode="connect")
            self.state("connected")
            self.join(HOME)
            self.join(CAFE, "")
            b.connectServer("DE#1")
            b.update_status(state="connecting")
            return b

        def rotation():
            b = self.connected(network=CAFE, security="", wifiMode="connect")
            b.rotateNow()
            b.update_status(state="connecting")
            return b

        for begin, looks_again in ((joined, True), (moved, True), (by_hand, False), (rotation, False)):
            with self.subTest(begin.__name__), mock.patch.object(backend, "SECOND_LOOK_MS", 150):
                b = begin()
                self.said.clear()
                b.disconnect()
                self.assertEqual(self.texts("info"), ["Die App prüft dieses Netz in etwa zwei Minuten noch einmal."]
                                 if looks_again else [])
                self.state("disconnected")
                run_for(300)
                self.assertEqual(b.status["state"], "connected" if looks_again else "disconnected")

    def test_disconnect_rule_is_reported_on_the_desktop(self):
        self.connected(networkRules=[rule("disconnect", name="Cafe")])
        self.join(CAFE)
        self.state("disconnected")
        self.assertEqual(self.texts("warning"), ["WLAN „Cafe“: Regel trennt das VPN."])

    def test_rule_matches_connection_and_wifi_name(self):
        b = self.make(networkRules=[rule("connect", name="Office")])
        for connection, ssid, applies in (("Office", "Office", True), ("netplan-wlp1s0-Office", "Office", True),
                                          ("Office", "Other", True), ("Office ", "Office ", True),
                                          ("Office 2", "Office 2", False)):
            with self.subTest(connection=connection):
                network = {"name": connection, "ssid": ssid, "kind": "wifi", "open": False}
                self.assertEqual(b._automation.rule_for(network) is not None, applies)

    def test_deleted_target_leaves_a_connecting_rule(self):
        lists = [{"id": "l", "name": "Nah", "entries": ["CH"]}]
        b = self.make(serverLists=lists, networkRules=[rule("list", "l", "A"), rule("profile", "p2p", "B"),
                                                       rule("disconnect", name="C")])
        b.deleteServerList("l")
        b.deleteProfile("p2p")
        b.deleteProfile("streaming-us")                    # no rule uses it
        self.assertEqual([(r["name"], r["action"], r["target"]) for r in self.config.get("networkRules")],
                         [("A", "connect", ""), ("B", "connect", ""), ("C", "disconnect", "")])
        self.assertEqual([t.split(" ist ")[0] for t in self.texts("warning")], ["„Nah“", "„Torrent“"])

    def test_taking_back_trust_or_a_rule_acts_at_once(self):
        cases = {
            "trust": ({"trustedNetworks": ["Cafe"], "trustedOpen": ["Cafe"]}, lambda b: b.untrustNetwork("Cafe")),
            "rule": ({"networkRules": [rule("none", name="Cafe", open=True)]}, lambda b: b.deleteNetworkRule("Cafe-none")),
            "general rule left": ({"wifiMode": "off", "networkRules": [rule("none", name="Cafe", open=True), rule("connect")]},
                                  lambda b: b.deleteNetworkRule("Cafe-none")),
        }
        for name, (settings, take_back) in cases.items():
            with self.subTest(name):
                b = self.make(network=CAFE, security="", **{"wifiMode": "connect", **settings})
                b.untrustNetwork("Elsewhere")
                b.deleteNetworkRule("elsewhere")
                self.rest()
                self.assertEqual(self.service.asked, [])
                take_back(b)
                self.state("connected")

    def test_deleted_disconnect_rule_leaves_the_network_to_the_protection(self):
        b = self.connected(wifiMode="connect", networkRules=[rule("disconnect", name="Cafe", open=True)])
        self.join(CAFE, "")
        self.state("disconnected")
        self.rest()
        self.assertEqual(self.service.asked, [])
        b.deleteNetworkRule("Cafe-disconnect")             # the rule disconnected, not the user
        self.state("connected")

    # ---- open networks ----

    def test_open_network_with_the_name_of_a_protected_one(self):
        for security in ("", "OWE"):
            with self.subTest(security=security):
                b = self.connected(wifiMode="connect", trustedNetworks=["Home"],
                                   networkRules=[rule("disconnect", name="Home")], network=CAFE)
                self.join(HOME, security)
                self.rest()
                self.assertEqual(b.status["state"], "connected", "the rule is for the protected network")
                self.assertTrue(b.wifi["risky"])
                self.join(HOME, "WPA2")
                self.state("disconnected")

    def test_network_not_known_to_have_a_password(self):
        """NetworkManager names the connection, but its list has no Wi-Fi in use."""
        b = self.make(network=None, networkRules=[rule("disconnect", name="Home"), rule("connect", name="Cafe")])
        for network, action in ((HOME, None), (CAFE, "connect")):
            b._wifi._apply("", "", network)
            self.assertEqual((b._automation.rule_for(b._wifi.network) or {}).get("action"), action)
        self.join(HOME)
        self.assertEqual(b._automation.rule_for(b._wifi.network)["action"], "disconnect")

    def test_trust_and_rules_made_in_an_open_network(self):
        b = self.make(network=CAFE, security="", wifiMode="notify")
        self.assertTrue(b.wifi["risky"])
        b.trustCurrentNetwork()
        self.assertEqual((b.wifi["risky"], b.wifi["trusted"]), (False, True))
        b.addNetworkRule("wifi", " Cafe ", "none", "")
        self.assertEqual(b.wifi["rule"]["name"], "Cafe")
        b.addNetworkRule("wifi", "Hotel", "none", "")
        self.assertNotIn("open", self.config.get("networkRules")[-1], "not this network")
        b.untrustNetwork("Cafe")
        self.assertEqual((self.config.get("trustedNetworks"), self.config.get("trustedOpen")), ([], []))

    def test_a_rule_that_could_not_connect_acts_once_nothing_is_in_its_way(self):
        def way(free):
            b = self.connected(network=HOME, networkRules=[rule("profile", "p2p", "Cafe")])
            b.update_settings({**b.settings, "killSwitch": 1})
            asked = []
            with mock.patch.object(self.service, "connect_profile",
                                   lambda profile: (asked.append(profile["id"]), b.connect_refused(disconnect_first=True))):
                self.join(CAFE)
                self.rest()
                self.assertEqual((asked, b.origin), (["p2p"], ""), "the connection is still the user's")
                self.join(CAFE)
                self.rest()
                self.assertEqual(asked, ["p2p"], "not again while the kill switch is in its way")
            free(b)
            self.assertTrue(wait_for(lambda: b.origin == "profile:p2p", 3000))
            self.state("connected")
        with self.subTest("kill switch off"):
            way(lambda b: b.update_settings({**b.settings, "killSwitch": 0}))
        with self.subTest("disconnected"):
            way(lambda b: b.disconnect())

    def test_a_refused_rule_does_not_count_in_the_next_network(self):
        b = self.connected(networkRules=[rule("profile", "p2p", "Cafe"), rule("connect", name="Home")],
                           network={**HOME, "name": "Work"})
        with mock.patch.object(self.service, "connect_profile", lambda profile: b.connect_refused(disconnect_first=True)):
            self.join(CAFE)
            self.rest()
        self.join(HOME)
        b.disconnect()
        self.state("disconnected")
        self.rest()
        self.assertEqual(self.service.asked, [], "the user has decided in this network")

    # ---- pause ----

    def restart(self, **more):
        """The app ends and starts again with the same settings."""
        self.b._automation.shutdown()
        self.make(config=self.config, **more)

    def test_how_long_a_pause_lasts(self):
        b = self.make()
        with self.assertRaises(automation.Failed):
            b._automation.pause(5)
        b.update_status(state="error")             # and the app does not try again
        with self.assertRaises(automation.Failed):
            b._automation.pause(5)
        b = self.connected()
        for asked, minutes in ((0, 1), (30, 30), (5000, 24 * 60)):         # the later ones extend it
            b.pause(asked)
            until = time.time() + minutes * 60
            self.assertAlmostEqual(b.status["pausedUntil"], until * 1000, delta=3000)
            self.assertAlmostEqual(b._automation._pause_timer.remainingTime(), minutes * 60_000, delta=3000)
            self.assertAlmostEqual(self.config.get("pause")["until"], until, delta=3)
            self.assertEqual(self.config.get("pause")["server"], "DE#1")
            self.state("disconnected")
        self.config.set("pause", {**self.config.get("pause"), "until": time.time() + 10 ** 7})
        self.restart()
        self.assertAlmostEqual(self.b.status["pausedUntil"], (time.time() + 24 * 3600) * 1000, delta=3000)

    def test_the_vpn_comes_back_when_the_pause_is_over(self):
        b = self.connected()
        b.pause(5)
        self.state("disconnected")
        b._automation.check_pause()
        self.assertTrue(b._automation.paused, "it is not over yet")
        b._automation._start_pause(time.time() + 0.05)
        self.state("connected")
        self.assertEqual((self.service.asked, b.origin, b.status["pausedUntil"]), (["DE#1"], "pause", 0))
        with self.assertRaises(automation.Failed):
            b._automation.resume()

    def test_where_the_vpn_comes_back(self):
        for target, usable, call in (({"server": "DE#1", "country": "DE"}, True, ("connectServer", "DE#1")),
                                     ({"server": "DE#1", "country": "DE"}, False, ("connectCountry", "DE")),
                                     ({"server": "", "country": ""}, True, ("quickConnect",))):
            b = self.make()
            with self.subTest(target, usable=usable), mock.patch.object(b, "server_usable", return_value=usable):
                b._automation._pause_target = target
                b._automation._start_pause(time.time() + 60)
                with mock.patch.object(b, call[0]) as connect:
                    b.resume()
                connect.assert_called_once_with(*call[1:], origin="pause")

    def test_a_pause_that_ends_without_a_free_server_says_so(self):
        b = self.connected()
        b.pause(5)
        b._automation._pause_target = {"server": "gone", "country": "DE", "kind": "tor"}
        b._automation._paused_until = time.time() - 1
        self.state("disconnected")
        self.said.clear()
        with mock.patch.object(b, "pick_server", return_value=""):
            b._automation.check_pause()
        self.assertEqual(len(self.texts("error")), 1)
        self.assertFalse(b._automation.paused)

    def test_ending_a_pause(self):
        b = self.connected()
        b.endPause()
        self.assertEqual(self.said, [], "there is none")
        b.pause(5)
        self.state("disconnected")
        b.endPause()
        self.assertEqual(self.texts("info"), ["Pause beendet. Das VPN bleibt getrennt."])
        self.assertEqual((b._automation.paused, self.config.get("pause")), (False, {}))

    def test_a_pause_that_is_over_after_a_sleep(self):
        """The timer of the pause stood still meanwhile."""
        with mock.patch.object(automation, "ROTATION_CHECK_MS", 30):
            b = self.connected()
        b.pause(5)
        self.state("disconnected")
        b._automation._pause_timer.stop()
        b._automation._paused_until = time.time() - 1
        self.state("connected")

    def test_a_pause_lasts_no_longer_when_the_clock_is_set_back(self):
        b = self.connected()
        b.pause(5)
        self.state("disconnected")
        b._automation._start_pause(time.time() + 0.1)
        b._automation._paused_until += 7200
        self.state("connected")

    def test_a_pause_survives_a_report_from_before_it(self):
        """The connection came back by itself just as the user clicked on "Pause"."""
        b = self.connected()
        self.service._reconnector.connection_lost()
        b.update_status(state="error", reconnectAt=1)
        self.rest()
        b.pause(5)
        b.update_status(state="connected", server="DE#1")
        self.assertTrue(b._automation.paused)
        self.state("disconnected")
        self.assertTrue(b._automation.paused)
        self.assertFalse(b.ending)

    def test_what_the_app_does_by_itself_leaves_an_order_to_connect_alone(self):
        """The user has just clicked on a server, and the window does not show it yet."""
        for paused in (False, True):
            with self.subTest(paused=paused):
                b = self.connected(rotateMinutes=15)
                if paused:
                    b.pause(5)
                    self.state("disconnected")
                    b._automation._paused_until = 1
                b._automation._rotated_at = 0
                b.connectServer("CH#1")
                b._automation._check_rotation()
                b._automation.check_pause()
                self.assertTrue(b.connect_pending)
                self.state("connecting")
                self.state("connected")
                self.rest()
                self.assertEqual((self.service.asked, b._automation.paused), (["CH#1"], False))

    def test_the_end_of_the_connection_before_does_not_answer_an_order(self):
        """Clicked while the VPN was going off, in an open Wi-Fi."""
        b = self.connected(wifiMode="connect", network=CAFE, security="")
        self.rest()
        self.service.asked.clear()
        b.disconnect()
        self.state("disconnecting")
        b._forget_wifi()                                   # the protection could act again
        with mock.patch.object(self.service, "connect_server"):
            b.connectServer("CH#1")
            b.update_status(state="connecting", ahead=True)      # shown at once, the VPN is still going off
            self.state("disconnected")
            self.rest()
        self.assertTrue(b.connect_pending)
        self.assertEqual(self.service.asked, [])
        b.disconnect()                                     # now this is the last order
        self.assertFalse(b.connect_pending)

    def test_a_pause_goes_on_until_a_refused_order_is_answered(self):
        b = self.connected()
        b.pause(5)
        self.state("disconnected")
        b._automation._paused_until = 1
        with mock.patch.object(self.service, "connect_server"):
            b.connectServer("CH#1")
        b._automation.check_pause()
        self.assertTrue(b._automation.paused)
        b.update_status(state="disconnected")
        b.connect_refused()
        b._automation.check_pause()
        self.state("connected")
        self.assertEqual(self.service.asked, ["DE#1"])

    def test_no_pause_is_left_when_the_vpn_is_on_at_the_start(self):
        self.make()
        self.config.set("pause", {"until": time.time() + 600, "server": "DE#1", "country": "DE"})
        self.make(config=self.config, ready=False)
        self.b.update_status(state="connected", server="DE#1", countryCode="DE")
        self.sign_in()
        self.assertEqual((self.b._automation.paused, self.config.get("pause")), (False, {}))

    def test_a_pause_outlives_the_app(self):
        b = self.connected()
        b.pause(5)
        self.state("disconnected")
        self.restart(connectOnStart=True)
        self.assertTrue(self.b._automation.paused)
        self.assertEqual(self.service.asked, [])
        self.config.set("pause", {**self.config.get("pause"), "until": time.time() - 60})
        self.restart(network=None)
        self.rest()
        self.assertEqual(self.service.asked, [], "no network yet")
        self.join(HOME)
        self.state("connected")
        self.assertEqual(self.service.asked, ["DE#1"])
        self.assertIn("Pause vorbei, das VPN verbindet wieder.", self.texts("info"))
        self.assertEqual(self.config.get("pause"), {})

    def test_a_pause_goes_on_in_the_network_it_was_begun_in(self):
        """The app is started again there: nothing was joined, so its rule does not end the pause."""
        rules = [rule("disconnect", name="Home"), rule("disconnect", name="Work")]
        for late in (False, True):                         # the computer finds the network only after the start
            for network, goes_on in ((HOME, True), ({**HOME, "name": "Work"}, False)):
                with self.subTest(network["name"], late=late):
                    b = self.make(networkRules=rules)
                    b.connectServer("DE#1")                # by hand, in spite of the rule
                    self.state("connected")
                    b.pause(5)
                    self.state("disconnected")
                    self.restart(network=None if late else network)
                    if late:
                        self.join(None)
                        self.join(network)
                        run_for(20)
                    self.assertEqual((self.b._automation.paused, bool(self.config.get("pause"))), (goes_on,) * 2)
                    self.assertEqual(bool(self.texts("warning")), not goes_on)
                    if goes_on:
                        self.b._automation._paused_until = 1
                        self.b._automation.check_pause()
                        self.state("connected")
                        self.join(None)
                        self.join(network)                 # now it was joined
                        self.state("disconnected")

    def test_a_rule_met_during_the_pause_says_where_it_ends(self):
        lists = [{"id": "l", "name": "L", "entries": ["CH"]}, {"id": "none", "name": "None", "entries": ["XX"]}]
        cases = ((rule("list", "l", "Cafe"), "CH"), (rule("profile", "streaming-us", "Cafe"), "US"),
                 (rule("list", "none", "Cafe"), "DE"), (rule("list", "gone", "Cafe"), "DE"),
                 (rule("connect", name="Cafe"), "DE"), (rule("none", name="Cafe"), "DE"))
        for r, country in cases:
            for restart in (False, True):
                with self.subTest(r["id"], target=r["target"], restart=restart):
                    b = self.connected(networkRules=[r], serverLists=lists)
                    b.pause(5)
                    self.state("disconnected")
                    self.join(CAFE)
                    if restart:
                        self.restart(network=CAFE)
                        b = self.b
                    run_for(20)
                    self.assertEqual((self.service.asked, b._automation.paused), ([], True))
                    b.resume()
                    self.state("connected")
                    run_for(20)
                    self.assertEqual((b.status["countryCode"], len(self.service.asked)), (country, 1))

    def test_the_users_choice_ends_the_turn_of_a_rule_met_during_the_pause(self):
        for choose, country in ((lambda b: b.connectServer("DE#1"), "DE"), (lambda b: b.disconnect(), ""),
                                (lambda b: b.endPause(), "")):
            with self.subTest(country=country):
                b = self.connected(networkRules=[rule("profile", "streaming-us", "Cafe")])
                b.pause(5)
                b.update_status(state="disconnected")
                self.join(CAFE)
                choose(b)
                self.state("connected" if country else "disconnected")
                b.update_account(busy=False)               # looks at the rules again
                run_for(50)
                self.assertEqual((b.status["countryCode"], b._automation.paused), (country, False))

    def test_disconnecting_during_a_pause_helps_a_vpn_that_does_not_go_off(self):
        """Proton takes up a step that has failed only with the next order."""
        for name in ("disconnect", "endPause"):
            with self.subTest(name):
                b = self.connected()
                with mock.patch.object(self.service, "disconnect"):
                    b.pause(5)
                b.update_status(state="disconnecting")
                getattr(b, name)()
                self.state("disconnected")
                self.assertFalse(b._automation.paused)

    def test_ending_a_pause_that_is_over_leaves_the_vpn_alone(self):
        b = self.connected()
        with mock.patch.object(self.service, "disconnect") as disconnect:
            b.endPause()                                   # from a menu that was still open
        disconnect.assert_not_called()

    def test_a_late_report_of_the_connection_before_does_not_end_the_pause(self):
        b = self.connected()
        b.pause(5)
        self.state("disconnected")
        with mock.patch.object(self.service, "connect_server"), mock.patch.object(self.service, "disconnect"):
            b.connectServer("CH#1")                        # does not show yet
            b.pause(5)
        b.update_status(state="connecting", server="CH#1")
        self.assertTrue(b._automation.paused)

    def test_connecting_right_after_the_pause_began_ends_it(self):
        b = self.connected()
        b.pause(5)
        b.connectServer("CH#1")
        self.assertEqual(b.status["state"], "connected", "the state does not show the disconnect yet")
        self.assertTrue(wait_for(lambda: b.status["server"] == "CH#1"))
        self.assertFalse(b._automation.paused)

    def test_after_a_pause_the_protection_is_the_same_or_none(self):
        for kind, name in (("secureCore", "Secure Core"), ("tor", "Tor")):
            for resume in ("resume", "toggleConnection"):
                with self.subTest(f"{kind} {resume}"):
                    b = self.make()
                    code, wanted = next((code, s["name"]) for code, servers in self.service._servers.items()
                                        for s in servers if s[kind] and sum(x[kind] for x in servers) > 1)
                    b.connectServer(wanted)
                    self.state("connected")
                    b.pause(5)
                    self.state("disconnected")
                    self.restart()                 # the kind of server is remembered, too
                    b = self.b
                    alike = {s["name"]: s for s in self.service._servers[code] if s[kind]}
                    alike[wanted]["enabled"] = False
                    getattr(b, resume)()
                    self.state("connected")
                    self.assertIn(b.status["server"], [s["name"] for s in alike.values() if s["enabled"]])
                    b.pause(5)
                    self.state("disconnected")
                    for s in alike.values():
                        s["enabled"] = False
                    self.service.asked.clear()
                    self.said.clear()
                    getattr(b, resume)()
                    self.rest()
                    self.assertEqual((self.service.asked, b.status["pausedUntil"]), ([], 0))
                    text, = self.texts("warning")
                    self.assertIn(name, text)

    def test_a_late_report_of_an_attempt_does_not_end_the_pause(self):
        b = self.connected()
        b.update_status(state="error", reconnectAt=int(time.time() * 1000) + 1000)
        b.pause(5)
        b.update_status(state="connecting")                # begun just before the click
        self.state("disconnected")
        self.assertTrue(b._automation.paused)
        for state in ("connecting", "connected"):          # with Proton's app, say
            b.update_status(state=state, server="DE#1", countryCode="DE")
        self.assertFalse(b._automation.paused)

    def test_disconnecting_right_after_connecting_out_of_a_pause(self):
        b = self.connected()
        b.pause(5)
        self.state("disconnected")
        with mock.patch.object(self.service, "connect_server"), \
                mock.patch.object(self.service, "disconnect") as disconnect:
            b.connectServer("DE#1")                        # does not show yet
            b.disconnect()
        disconnect.assert_called_once()
        self.assertFalse(b._automation.paused)

    def test_a_command_is_not_in_the_list_of_processes(self):
        """Every user of the computer can read that list, and a command may hold a password."""
        b = self.make()
        b.setScript("connect", "tr '\\0' ' ' < /proc/$$/cmdline  # hunter2")
        b.testScript("connect")
        self.assertTrue(wait_for(lambda: any("/bin/sh -c" in text for text in self.texts("info"))))
        self.assertNotIn("hunter2", "".join(self.texts("info")))

    def test_signing_out_ends_the_pause(self):
        b = self.connected()
        b.pause(5)
        self.state("disconnected")
        b.update_account(phase="login")
        self.assertEqual((b.status["pausedUntil"], b._automation._pause_timer.isActive()), (0, False))
        self.assertEqual(self.config.get("pause"), {})

    def test_proton_ending_the_sign_in_ends_the_pause(self):
        ended = "Deine Sitzung bei Proton ist abgelaufen."
        b = self.connected(wifiMode="connect", rotateMinutes=15)
        self.join(CAFE, "")
        b.pause(5)
        self.state("disconnected")
        self.service.signed_in = lambda: False
        self.said.clear()
        b.session_ended()
        self.assertEqual((b.status["pausedUntil"], self.config.get("pause")), (0, {}))
        b._automation.check_pause()
        b.update_account(busy=False)
        run_for(50)
        self.assertEqual([(kind, text.partition(" Melde")[0]) for kind, text in self.said], [("error", ended)])
        self.join(None)
        self.join(CAFE, "")
        self.assertEqual(self.texts("wifi"), ["Du bist in einem offenen WLAN „Cafe“ ohne VPN-Schutz."])

        b.update_status(state="connected", server="DE#1", countryCode="DE")      # the VPN itself goes on
        self.said.clear()
        b.pause(5)                                         # it could not come back
        b.rotateNow()
        self.assertEqual([text.partition(" Melde")[0] for text in self.texts("warning")], [ended] * 2)
        self.assertEqual((b.status["state"], self.service.asked), ("connected", []))

        for phase in ("leaving", "login", "ready"):        # signed in again: all begins anew
            b.update_account(phase=phase)
            if phase == "leaving":
                b.update_status(state="disconnected", server="")
                del self.service.signed_in
        self.state("connected")

    def test_a_pause_that_ends_during_a_signed_out_session_says_only_that(self):
        b = self.connected()
        b.pause(5)
        self.state("disconnected")
        self.service.signed_in = lambda: False
        self.said.clear()
        b.resume()
        self.assertEqual((len(self.said), b._automation.paused), (1, False), self.said)

    def test_a_pause_that_ends_while_signing_out_waits_for_the_outcome(self):
        b = self.connected()
        b.pause(5)
        self.state("disconnected")
        b._automation._paused_until = time.time() - 1
        b.update_account(phase="leaving")
        b._automation.check_pause()
        self.assertTrue(b._automation.paused)
        b.update_account(phase="ready")            # signing out has failed
        b._automation.check_pause()
        self.state("connected")

    def test_disconnect_rule_ends_a_pause_begun_elsewhere(self):
        b = self.connected(network=CAFE, networkRules=[rule("disconnect", name="Home")])
        b.pause(5)
        self.state("disconnected")
        self.join(HOME)
        self.assertFalse(b._automation.paused)
        self.assertIn("WLAN „Home“: Regel beendet die Pause, das VPN bleibt getrennt.", self.texts("warning"))
        b.connectServer("DE#1")                            # by hand, in spite of the rule
        self.state("connected")
        b.update_account(busy=False)                       # one of many reasons to look at the rules again
        self.rest()
        self.assertEqual(b.status["state"], "connected")
        b.pause(5)
        self.state("disconnected")
        self.rest()
        self.assertTrue(b._automation.paused)

    # ---- IP rotation ----

    def test_rotation_keeps_secure_core_and_tor(self):
        b = self.connected()
        for features, wanted in ((["p2p", "tor"], ("tor", False)), (["secureCore", "p2p"], ("p2p", True)),
                                 (["streaming"], ("streaming", False)), ([], ("", False))):
            b.update_status(features=features)
            self.rest()
            with mock.patch.object(b, "pick_server", return_value="") as pick:
                b.rotateNow()
            self.assertEqual((pick.call_args.kwargs["feature"], pick.call_args.kwargs["secure_core"]), wanted)

    def test_rotation_starts_anew_after_a_sleep(self):
        b = self.connected(rotateMinutes=15)
        b._automation._rotated_at = b._automation._checked_at = time.time() - 8 * 3600
        b._automation._check_rotation()
        b._automation._check_rotation()
        self.rest()
        self.assertEqual(self.service.asked, [])
        b._automation._rotated_at = 0
        b._automation._check_rotation()
        self.assertTrue(wait_for(lambda: self.service.asked))

    def test_the_address_goes_on_changing_after_the_clock_was_set_back(self):
        b = self.connected(rotateMinutes=15)
        b._status["since"] = int((time.time() + 7200) * 1000)
        b._automation._rotated_at = b._automation._checked_at = time.time() + 7200
        with mock.patch.object(b._automation, "rotate") as rotate:
            b._automation._check_rotation()
            rotate.assert_not_called()                     # the interval begins anew
            b._automation._rotated_at -= 16 * 60
            b._automation._check_rotation()
            rotate.assert_called_once()
            rotate.reset_mock()
            b._automation._checked_at += 1                 # a small correction does not matter
            b._automation._check_rotation()
            rotate.assert_called_once()

    def test_when_the_address_changes(self):
        b = self.connected(rotateMinutes=15)
        auto, now = b._automation, time.time()
        for minutes, state, ago, online, paused, due in (
                (15, "connected", 16, True, False, True), (15, "connected", 14, True, False, False),
                (0, "connected", 16, True, False, False), (15, "connecting", 16, True, False, False),
                (15, "connected", 16, False, False, False), (15, "connected", 16, True, True, False)):
            with self.subTest(minutes=minutes, state=state, ago=ago, online=online, paused=paused), \
                    mock.patch.object(auto, "rotate") as rotate, mock.patch.object(backend.Backend, "online", online), \
                    mock.patch.object(auto, "check_pause"):
                self.config.set("rotateMinutes", minutes)
                b._status["state"] = state
                auto._rotated_at, auto._paused_until = now - ago * 60, now + 60 if paused else 0.0
                auto._check_rotation()
                self.assertEqual(rotate.called, due)

    def test_without_another_server_the_address_stays_for_a_while(self):
        b = self.connected(rotateMinutes=15)
        b._automation._rotated_at = 0
        with mock.patch.object(b, "pick_server", return_value="") as pick:
            b._automation._check_rotation()
            b._automation._check_rotation()
            pick.assert_called_once()
            b.rotateNow()
        self.assertEqual((self.service.asked, self.said), ([], [("warning", "Kein anderer Server in Deutschland frei, die IP bleibt.")]))

    def test_a_new_address_does_not_change_who_asked_for_the_connection(self):
        """The rule for this network finds its target in use."""
        b = self.connected()
        for origin, after in (("", "rotation"), ("profile:p2p", "profile:p2p")):
            b._origin = origin
            b.rotateNow()
            self.assertEqual(b.origin, after)
            self.assertIn("Neue IP-Adresse: wechsle zu ", self.said[-1][1])

    def test_no_rotation_right_after_a_disconnect(self):
        b = self.connected()
        b.disconnect()
        self.assertEqual(b.status["state"], "connected", "the state does not show it yet")
        b.rotateNow()
        self.state("disconnected")
        self.assertEqual(self.service.asked, [])
        b.connectServer("DE#1")
        self.state("connected")
        b.rotateNow()
        self.assertTrue(wait_for(lambda: len(self.service.asked) == 2))

    def test_rotation_does_not_go_back_soon(self):
        b = self.make()
        servers = [{"name": f"DE#{i}", "country": "DE", "load": 1, "score": i} for i in range(200)]
        for count, latency in ((200, "proton"), (200, "latency"), (4, "proton")):
            with self.subTest(count=count, by=latency):
                self.service.candidates = lambda *a, n=count: servers[:n]
                self.config.set("fastestBy", latency)
                b._latency.servers, b._latency.time = {"DE#1": 5.0, "DE#2": 6.0, "DE#3": 7.0}, time.time()
                b._automation._last_servers.clear()
                picked = ["DE#0"]
                with mock.patch.object(b, "connect_server_quietly", lambda name, origin: picked.append(name)):
                    for _ in range(60):
                        b._status = {**b._status, "state": "connected", "server": picked[-1], "countryCode": "DE"}
                        b._automation.rotate()
                gap = min(count - 1, 20)
                for i, name in enumerate(picked):
                    self.assertNotIn(name, picked[max(0, i - gap):i])


class Messages(QObject):
    message = Signal(str, str)


class TrayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_app()

    def shown(self, active, kind, text):
        out = []
        tray = SimpleNamespace(_window=SimpleNamespace(isVisible=lambda: True, isActive=lambda: active),
                               _tray=SimpleNamespace(showMessage=lambda _title, body, *_: out.append(body)))
        app.Tray._on_message(tray, kind, text)
        return out

    def test_covered_window_gets_desktop_notifications(self):
        self.assertEqual(self.shown(False, "warning", "Dropped"), ["Dropped"])
        self.assertEqual(self.shown(True, "warning", "Dropped"), [])
        self.assertEqual(self.shown(False, "info", "Not important"), [])
        self.assertEqual(self.shown(False, "restored", "Now via DE#2"), ["Now via DE#2"])

    def test_a_name_cannot_put_a_link_into_a_notification(self):
        body, = self.shown(False, "wifi", 'Wi-Fi <a href="http://x.example">Login</a>')
        self.assertNotIn("<", body)

    def test_tray_that_comes_up_late(self):
        for answers, expected in (([False, False, True], "found"), ([False] * 5, "given up")):
            with self.subTest(expected), mock.patch.object(app, "QSystemTrayIcon") as icon:
                icon.isSystemTrayAvailable.side_effect = answers
                seen = []
                source = Messages()
                late = app.LateTray(source, interval_ms=5, looks=5)
                source.message.emit("warning", "Signed out")
                late.found.connect(lambda: seen.append("found"))
                late.given_up.connect(lambda: seen.append("given up"))
                self.assertTrue(wait_for(lambda: seen, 2000))
                run_for(50)
                self.assertEqual(seen, [expected])
                source.message.emit("warning", "Later")
                self.assertEqual(list(late.missed), [("warning", "Signed out")], "for the tray to show")
