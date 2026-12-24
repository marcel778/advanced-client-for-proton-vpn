# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Backend logic against the demo service, in a real Qt event loop."""
import threading
import time
import unittest
from unittest import mock

from tests.helpers import Orders, qt_app, run_for, settle, shorten_sleeps, wait_for
from PySide6.QtCore import Qt, QTimer
from tunnel import i18n
from tunnel.backend import Backend
from tunnel.config import DEFAULTS, AppConfig
from tunnel.demo_service import DemoService
from tunnel.history import History
from tunnel.latency import LatencyStore

CAFE = "Corner Café"                       # the Wi-Fi network the demo service reports


class Recorder:
    """Notes which connect/disconnect calls reach the service."""
    NAMES = ("connect_fastest", "connect_country", "connect_server", "connect_profile", "connect_best", "disconnect")

    def __init__(self, service):
        self.calls = []
        for name in self.NAMES:
            setattr(service, name, self._wrap(name, getattr(service, name)))

    def _wrap(self, name, orig):
        def call(*a, **k):
            self.calls.append(name)
            return orig(*a, **k)
        return call

    def connects(self):
        return [c for c in self.calls if c.startswith("connect")]


class BackendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_app()
        shorten_sleeps(cls, 20)

    def make(self, rules=None, connect_on_start=False, start=True):
        service = DemoService()
        cfg = AppConfig(path=None)
        cfg.set("language", "de")
        cfg.set("connectOnStart", connect_on_start)
        cfg.set("recents", ["JP"])
        cfg.set("networkRules", rules or [])
        cfg.set("wifiMode", "off")
        b = Backend(service, config=cfg, history=History(path=None), latency=LatencyStore(path=None))
        b.apply_language()
        b._wifi.stop()                     # no real nmcli here
        rec = Recorder(service)
        self.addCleanup(i18n.set_language, "de")
        self.addCleanup(service.shutdown)
        if start:
            service.start()                # account ready, then the demo Wi-Fi
            self.rest = Orders(service._runner).rest
            QTimer.singleShot(0, b.autoconnect_if_wanted)   # as the Proton service does
        return b, service, rec

    def connected(self):
        b, s, rec = self.make(connect_on_start=True)
        self.assertTrue(wait_for(lambda: b.status["state"] == "connected"), "demo connection")
        rec.calls.clear()
        return b, s, rec

    def test_addresses_a_dns_server_can_have(self):
        b, *_ = self.make(start=False)
        for address in ("9.9.9.9", " 2620:fe::fe ", "192.168.1.5", "fd00::5", "127.0.0.1"):
            self.assertEqual(b.checkDnsServer(address), "", address)
        for address in ("fe80::1%eth0", "2620:fe::fe%eth0", "fe80::1", "169.254.0.1", "0.0.0.0", "::", "224.0.0.1",
                        "ff02::1", "255.255.255.255"):
            self.assertIn("funktioniert nicht", b.checkDnsServer(address), address)
        self.assertIn("Keine gültige", b.checkDnsServer("9.9.9"))
        for address, hint in (("9.9.9.9", ""), ("10.2.0.1", ""), ("192.168.1.1", "Heimnetz"), ("9.9.9", "Funktioniert nicht")):
            self.assertIn(hint, b.dnsServerHint(address))
            self.assertEqual(bool(b.dnsServerHint(address)), bool(hint), address)

    # ---- start-up ----

    def test_start_profile_rule_wins(self):
        b, _, rec = self.make(rules=[{"id": "r1", "kind": "wifi", "name": CAFE, "action": "profile", "target": "p2p"}],
                              connect_on_start=True)
        self.assertTrue(wait_for(rec.connects))
        self.rest()
        self.assertEqual([c for c in rec.connects() if c != "connect_best"], ["connect_profile"])

    def test_start_disconnect_rule_blocks_connect_on_start(self):
        b, _, rec = self.make(rules=[{"id": "r1", "kind": "wifi", "name": "", "action": "disconnect", "target": ""}],
                              connect_on_start=True)
        self.assertTrue(wait_for(lambda: b.wifi["ssid"]))
        self.rest()
        self.assertEqual(rec.connects(), [])
        self.assertEqual(b.status["state"], "disconnected")

    def test_start_do_nothing_rule_blocks_connect_on_start(self):
        b, _, rec = self.make(rules=[{"id": "r1", "kind": "wifi", "name": "", "action": "none", "target": ""}],
                              connect_on_start=True)
        self.assertTrue(wait_for(lambda: b.wifi["ssid"]))
        self.rest()
        self.assertEqual(rec.connects(), [])
        self.assertEqual(b.status["state"], "disconnected")

    def test_start_without_rule_connects_once_to_last_country(self):
        _, _, rec = self.make(connect_on_start=True)
        self.assertTrue(wait_for(rec.connects))
        self.rest()
        self.assertEqual(rec.connects(), ["connect_country"])

    # ---- network rules ----

    def test_rule_for_another_network_does_not_rerun_the_current_one(self):
        b, _, rec = self.connected()
        b._config.set("networkRules", [{"id": "cur", "kind": "wifi", "name": CAFE, "action": "disconnect", "target": ""}])
        b._automation._turn = "acted"
        b.addNetworkRule("ethernet", "Office", "disconnect", "")
        self.rest()
        self.assertNotIn("disconnect", rec.calls)
        self.assertEqual(b.status["state"], "connected")

    def test_new_rule_for_the_current_network_acts_at_once(self):
        b, _, rec = self.connected()
        b._config.set("networkRules", [{"id": "cur", "kind": "wifi", "name": CAFE, "action": "disconnect", "target": ""}])
        b._automation._turn = "acted"
        b.addNetworkRule("wifi", CAFE, "none", "")
        b.addNetworkRule("wifi", CAFE, "disconnect", "")
        self.rest()
        self.assertIn("disconnect", rec.calls)

    def test_rule_connect_uses_the_fastest_server(self):
        b, _, rec = self.make()
        self.assertTrue(wait_for(lambda: b.account["phase"] == "ready"))
        self.rest()
        b._config.set("networkRules", [{"id": "c", "kind": "wifi", "name": "", "action": "connect", "target": ""}])
        b._automation.network_changed()
        rec.calls.clear()
        b._unseen = False
        b._check_wifi()
        self.rest()
        self.assertIn(rec.calls[:1], (["connect_fastest"], ["connect_server"]))
        self.assertNotIn("connect_country", rec.calls)

    def test_deliberate_disconnect_holds_for_the_same_wifi(self):
        b, _, _ = self.connected()
        b._config.set("wifiMode", "connect")
        b._user_disconnect()
        self.assertTrue(wait_for(lambda: b.status["state"] == "disconnected"))
        self.assertEqual(b._wifi_acted, CAFE)
        b._wifi._apply(CAFE, "", {"name": CAFE, "kind": "wifi", "device": "wlan1"})   # detail changes
        self.rest()
        self.assertEqual((b._wifi_acted, b.status["state"]), (CAFE, "disconnected"))
        b._wifi._apply("Other open", "", {"name": "Other open", "kind": "wifi", "device": "wlan1"})
        self.rest()
        self.assertEqual(b._wifi_acted, "Other open", "another Wi-Fi: the protection acts again")

    # ---- profiles ----

    def test_built_in_profile_keeps_its_source_name(self):
        b, _, _ = self.make(start=False)
        i18n.set_language("en")
        shown = next(p for p in b._get_profiles() if p["id"] == "secure-core")
        self.assertEqual(shown["name"], "Maximum protection")
        b.saveProfile({**shown, "portForwarding": False})
        source = next(p["name"] for p in DEFAULTS["profiles"] if p["id"] == "secure-core")
        stored = next(p for p in b._config.get("profiles") if p["id"] == "secure-core")
        self.assertEqual(stored["name"], source, "edited in English, stored under the German source")
        b.saveProfile({**shown, "name": "My Core"})
        stored = next(p for p in b._config.get("profiles") if p["id"] == "secure-core")
        self.assertEqual(stored["name"], "My Core", "a renamed built-in keeps the new name")

    # ---- language ----

    def test_language_switch_retranslates_status(self):
        b, _, _ = self.connected()
        error = "Die Netzwerkverbindung ist weggefallen."
        b._status = {**b._status, "entryCode": "CH", "entryName": "Schweiz", "error": error, "errorSource": error}
        b.setLanguage("en")
        self.assertEqual(b.status["entryName"], "Switzerland")
        self.assertEqual(b.account["homeCountry"], "Germany")
        self.assertEqual(b.status["error"], "The network connection dropped.")

    def test_no_error_is_left_after_disconnecting(self):
        b, s, _ = self.connected()
        b.setAppConfig("autoReconnect", False)
        s.simulate_drop()
        self.assertTrue(wait_for(lambda: b.status["error"]))
        b.disconnect()
        self.assertTrue(wait_for(lambda: b.status["state"] == "disconnected"))
        self.assertEqual((b.status["error"], b.status["errorSource"]), ("", ""))

    # ---- pause ----

    def test_toggle_during_a_pause_resumes_the_paused_server(self):
        b, _, rec = self.connected()
        server = b.status["server"]
        b.pause(5)
        self.assertTrue(wait_for(lambda: b.status["state"] == "disconnected"))
        rec.calls.clear()
        b.toggleConnection()
        self.rest()
        self.assertFalse(b._automation.paused)
        self.assertEqual(rec.calls[:1], ["connect_server"])
        self.assertTrue(wait_for(lambda: b.status["state"] == "connected"))
        self.assertEqual(b.status["server"], server)

    def test_pause_ends_by_wall_clock_after_suspend(self):
        b, _, rec = self.connected()
        b.pause(30)
        self.assertTrue(wait_for(lambda: b.status["state"] == "disconnected"))
        b._automation._paused_until = time.time() - 1      # the end passed while asleep
        rec.calls.clear()
        b._automation._check_rotation()
        self.rest()
        self.assertFalse(b._automation.paused)
        self.assertEqual(rec.calls[:1], ["connect_server"])

    def test_shift_alone_makes_no_global_shortcut(self):
        b, _, _ = self.make(start=False)
        before = b.system["shortcutText"]
        b.setShortcutKey(int(Qt.Key.Key_A), 0x02000000)
        self.assertEqual(b.system["shortcutText"], before)
        self.assertIn("Meta, Strg oder Alt", b.system["shortcutError"])
        b.setShortcutKey(int(Qt.Key.Key_A), 0x02000000 | 0x04000000)
        self.assertNotEqual(b.system["shortcutText"], before)

    # ---- views ----

    def test_the_connection_keeps_its_age_when_the_clock_is_corrected(self):
        b, _, _ = self.connected()
        start, clock = b.status["since"], time.time
        for ahead in (3600, -7200):
            with mock.patch("time.time", lambda ahead=ahead: clock() + ahead):
                b.clearHistory()                       # the history begins anew, the connection does not
                b._stats_timer.timeout.emit()
                self.assertAlmostEqual(b.status["since"], start + ahead * 1000, delta=500)
        b._stats_timer.timeout.emit()
        self.assertAlmostEqual(b.status["since"], start, delta=500)
        start = b.status["since"]
        b._stats_timer.timeout.emit()
        self.assertEqual(b.status["since"], start, "nothing was corrected")
        b.update_status(state="disconnected")
        with mock.patch("time.time", lambda: clock() + 3600):
            b.update_status(state="connected", server="DE#1")
            start = b.status["since"]
            b._stats_timer.timeout.emit()
            self.assertEqual(b.status["since"], start, "corrected before the connection began")

    def test_clear_history_tells_the_speed_test_view(self):
        b, _, _ = self.make(start=False)
        seen = []
        b.speedTestChanged.connect(lambda: seen.append(1))
        b.clearHistory()
        self.assertTrue(seen)

    def test_latency_goes_stale_without_a_new_measurement(self):
        b, _, _ = self.make(start=False)
        b._latency.servers = {"DE#1": 12.0}
        b._latency.time = time.time()
        b._get_latency()
        got = []
        b.latencyChanged.connect(lambda: got.append(1))
        b._check_ping_usable()
        self.assertFalse(got, "fresh measurement: no signal")
        b._latency.time = time.time() - 25 * 3600
        b._check_ping_usable()
        self.assertTrue(got)
        self.assertFalse(b.latency["fresh"])

    def test_a_measurement_does_not_report_every_server(self):
        b, s, _ = self.make()
        self.assertTrue(wait_for(lambda: b.account["phase"] == "ready"))
        targets = [{"name": f"DE#{i}", "country": "DE", "ip": str(i)} for i in range(400)]
        shown = []
        b.latencyChanged.connect(lambda: shown.append(b.latency["progress"]))
        with mock.patch.object(s, "latency_targets", return_value=targets), \
                mock.patch.object(s, "fake_ping", return_value=20.0):
            b.measureLatency()
            self.assertTrue(wait_for(lambda: not b.latency["running"]))
        self.assertEqual((b.latency["answered"], shown[0], shown[-1]), (400, 0, 1))
        self.assertTrue(10 < len(shown) < 25, shown)

    def test_ping_results_count_only_in_their_network(self):
        b, s, rec = self.make()
        self.assertTrue(wait_for(lambda: b.account["phase"] == "ready" and b.wifi["ssid"]))
        b.setAppConfig("fastestBy", "latency")
        b.set_fake_wifi("Home", "WPA2")
        b._latency.update({"JP#1": 5.0}, [{"name": "JP#1", "country": "JP"}], "Home")
        self.assertTrue(b.latency["fresh"])
        got = []
        b.latencyChanged.connect(lambda: got.append((b.latency["fresh"], b.latency["elsewhere"])))
        with mock.patch.object(s, "candidates", return_value=[{"name": "JP#1", "country": "JP", "load": 1}]):
            for network, call in (("Hotel", "connect_fastest"), ("Home", "connect_server")):
                b.set_fake_wifi(network, "WPA2")
                rec.calls.clear()
                b.quickConnect()
                self.assertEqual(rec.connects()[:1], [call], network)
        self.assertEqual(got, [(False, True), (True, False)], "the list of countries is told")
        b.set_fake_wifi("Hotel", "WPA2")
        b._latency.time -= 25 * 3600
        b._check_ping_usable()
        got.clear()
        b.set_fake_wifi("Home", "WPA2")
        self.assertEqual(got, [(False, False)], "only too old now, no longer from elsewhere")

    def test_connect_on_start_uses_the_ping_in_the_last_country(self):
        b, s, rec = self.make()
        self.assertTrue(wait_for(lambda: b.account["phase"] == "ready"))
        b.setAppConfig("fastestBy", "latency")
        b._latency.update({"JP#1": 5.0}, [{"name": "JP#1", "country": "JP"}], "")
        with mock.patch.object(s, "candidates", return_value=[{"name": "JP#1", "country": "JP", "load": 1}]):
            b.setAppConfig("connectOnStart", True)
            rec.calls.clear()
            b.autoconnect_if_wanted()
        self.assertEqual(rec.connects()[:1], ["connect_server"])

    # ---- measurements ----

    def test_a_ping_test_ends_when_the_vpn_connects(self):
        b, s, _ = self.make()
        self.assertTrue(wait_for(lambda: b.account["phase"] == "ready"))
        self.addCleanup(lambda: b._latency_cancel.set())
        with mock.patch.object(s, "fake_ping", lambda ip: time.sleep(0.3) or 9.0):
            b.measureLatency()
            b.update_status(state="connecting", server="DE#1")
            self.assertFalse(b.latency["running"])
            self.assertIn("VPN-Verbindung", b.latency["error"])
            run_for(800)                   # the last pings are back
        self.assertEqual((b.latency["measured"], b.latency["running"]), (0, False))
        self.assertIn("VPN-Verbindung", b.latency["error"])

    def test_a_ping_test_does_not_count_after_a_change_of_network(self):
        b, s, _ = self.make()
        self.assertTrue(wait_for(lambda: b.account["phase"] == "ready"))
        b.set_fake_wifi("Home", "WPA2")
        with mock.patch.object(s, "fake_ping", lambda ip: time.sleep(0.05) or 9.0):
            b.measureLatency()
            b.set_fake_wifi("Hotel", "WPA2")
            self.assertTrue(wait_for(lambda: not b.latency["running"]))
        self.assertIn("Netzwerk", b.latency["error"])
        self.assertEqual(b.latency["measured"], 0)

    def speed_test(self, b, s):
        """Starts one that hangs until the returned event is set, and then ends as if nothing had happened."""
        go_on = threading.Event()
        self.addCleanup(go_on.set)

        def run(progress, cancel):
            progress("download", 50.0, 0.5)
            go_on.wait(5)
            progress("upload", 50.0, 0.5)
            return {"ping": 9.0, "down": 50.0, "up": 5.0, "ip": ""}
        s.speedtest = run
        b.runSpeedTest()
        self.assertTrue(wait_for(lambda: b.speedTest["phase"] == "download"))
        return go_on

    def test_a_speed_test_ends_when_the_vpn_connection_changes(self):
        for change in ({"state": "error"}, {"server": "DE#2"}):
            with self.subTest(change):
                b, s, _ = self.connected()
                go_on = self.speed_test(b, s)
                b.update_status(load=33)
                self.assertTrue(b.speedTest["running"])
                b.update_status(**change)
                go_on.set()
                run_for(100)
                self.assertFalse(b.speedTest["running"])
                self.assertIn("VPN-Verbindung", b.speedTest["error"])
                self.assertEqual(b.speedTest["results"], [])

    def test_cancelling_a_speed_test_works_at_once(self):
        b, s, _ = self.connected()
        first = self.speed_test(b, s)
        b.cancelSpeedTest()
        self.assertEqual((b.speedTest["running"], b.speedTest["error"]), (False, ""))
        second = self.speed_test(b, s)
        first.set()
        run_for(100)
        self.assertEqual((b.speedTest["phase"], b.speedTest["results"]), ("download", []), "the old one is ignored")
        second.set()
        self.assertTrue(wait_for(lambda: not b.speedTest["running"]))
        self.assertEqual([r["down"] for r in b.speedTest["results"]], [50.0])

    def test_details_show_the_protocol_of_the_running_connection(self):
        b, s, _ = self.connected()
        before = b.connectionDetails()["ports"]
        s._settings["protocol"] = "openvpn-tcp"            # applies from the next connection
        self.assertEqual(b.connectionDetails()["ports"], before)

    def test_a_server_picked_while_disconnecting_is_not_shown_as_disconnected(self):
        b, _, _ = self.connected()
        states = ["connected"]
        b.statusChanged.connect(lambda: b.status["state"] == states[-1] or states.append(b.status["state"]))
        b.disconnect()
        self.assertTrue(wait_for(lambda: "disconnecting" in states))
        b.connectServer("CH#5")
        self.assertTrue(wait_for(lambda: "connecting" in states and states[-1] == "connected"))
        self.assertEqual(states, ["connected", "disconnecting", "connecting", "connected"])

    # ---- kill switch ----

    def test_kill_switch_can_only_be_switched_on_while_disconnected(self):
        b, _, _ = self.connected()
        messages = []
        b.message.connect(lambda kind, _text: messages.append(kind))
        b.setSetting("killSwitch", 1)
        self.rest()
        self.assertEqual((b.settings["killSwitch"], messages), (0, ["warning"]))
        b.disconnect()
        self.assertTrue(wait_for(lambda: b.status["state"] == "disconnected"))
        b.setSetting("killSwitch", 1)
        self.assertTrue(wait_for(lambda: b.settings["killSwitch"] == 1))
        b.quickConnect()
        self.assertTrue(wait_for(lambda: b.status["state"] == "connected"))
        for value in (2, 0):                               # on already: every other choice is possible
            b.setSetting("killSwitch", value)
            self.assertTrue(wait_for(lambda: b.settings["killSwitch"] == value))

    def test_quitting_asks_when_the_internet_stays_blocked(self):
        b, service, _ = self.make(start=False)
        seen = []
        service.disconnect = lambda: seen.append("disconnect")
        b.quitQuestion.connect(lambda: seen.append("question"))
        b.quitRequested.connect(lambda: seen.append("quit"))
        for kill_switch, state, expected in (
                (0, "error", "quit"), (1, "connected", "quit"), (1, "disconnected", "quit"), (1, "error", "question"),
                (1, "connecting", "question"), (2, "connected", "quit"), (2, "disconnected", "question")):
            with self.subTest(kill_switch=kill_switch, state=state):
                b._settings["killSwitchInForce"], b._status["state"] = kill_switch, state
                seen.clear()
                b.requestQuit()
                self.assertEqual(seen, [expected])
        b._status["state"] = "disconnecting"
        for kill_switch, ending, expected in ((0, False, "quit"), (1, True, "quit"), (1, False, "question"),
                                              (2, True, "question")):        # not ending: to another server
            with self.subTest(kill_switch=kill_switch, ending=ending):
                b._settings["killSwitchInForce"], b._ending = kill_switch, ending
                seen.clear()
                b.requestQuit()
                self.assertEqual(seen, [expected])
        b._settings["killSwitchInForce"], b._status["state"] = 1, "disconnected"
        for order, expected in ((lambda: b._connect(lambda: None), "question"), (b._user_disconnect, "quit"),
                                (lambda: b._connect(lambda: None), "question"),
                                (b.connect_refused, "quit")):
            order()                  # the state on the screen follows a moment later
            seen.clear()
            b.requestQuit()
            self.assertEqual(seen, [expected])
        b._status["state"] = "disconnecting"
        b._user_disconnect()
        b._connect(lambda: None)
        b.connect_refused()          # the disconnect goes on
        self.assertTrue(b.ending)
        b._connect(lambda: None)
        b.update_status(state="disconnected")
        b.connect_refused()
        self.assertFalse(b.ending)
        seen.clear()
        b.quit(False)
        b.quit(True)
        self.assertEqual(seen, ["quit", "disconnect", "quit"])

    # ---- a connection lost before the start ----

    def lost(self, rules=None, **config):
        """What happens to it: the calls that reach the service, and the kinds of messages."""
        b, service, rec = self.make(rules=rules, start=False)
        for key, value in {"autoReconnect": True, **config}.items():
            b._config.set(key, value)
        service.restore_lost = lambda: rec.calls.append("restore")
        service.keep_trying = lambda: None
        service.disconnect = lambda: rec.calls.append("disconnect")
        service.connect_country = lambda _code: rec.calls.append("connect")
        messages = []
        b.message.connect(lambda kind, _text: messages.append(kind))
        b._status["state"], b._account["phase"] = "error", "ready"
        b.lost_before_start()
        self.assertEqual((rec.calls, messages), ([], []), "the network is not known yet")
        b.set_fake_wifi(CAFE, "")
        settle()
        return rec.calls, messages

    def test_a_connection_lost_before_the_start_comes_back(self):
        self.assertEqual(self.lost(), (["restore"], []))

    def test_a_connection_lost_before_the_start_is_explained(self):
        self.assertEqual(self.lost(autoReconnect=False), ([], ["warning"]))

    def test_an_order_nothing_comes_of_does_not_replace_what_waits_since_the_start(self):
        """The network may come before the answer to it, or after that."""
        for lost, network_first in ((False, False), (False, True), (True, False), (True, True)):
            with self.subTest(lost=lost, network_first=network_first):
                b, service, rec = self.make(connect_on_start=not lost, start=False)
                b._config.set("autoReconnect", True)
                service.restore_lost = lambda rec=rec: rec.calls.append("restore")
                service.keep_trying = lambda: None
                service.connect_country = lambda _code, rec=rec: rec.calls.append("connect")
                b._status["state"], b._account["phase"] = "error" if lost else "disconnected", "ready"
                b.lost_before_start()
                b.autoconnect_if_wanted()
                b._connect(lambda: None)
                steps = [b.connect_refused, lambda b=b: b.set_fake_wifi(CAFE, "")]
                for step in reversed(steps) if network_first else steps:
                    self.assertEqual(rec.calls, [])
                    step()
                settle()
                self.assertEqual(rec.calls, ["restore" if lost else "connect"])

    def test_an_order_that_gets_through_replaces_what_waits_since_the_start(self):
        for lost in (False, True):
            with self.subTest(lost=lost):
                b, service, rec = self.make(connect_on_start=not lost, start=False)
                service.restore_lost = service.connect_country = lambda *_, rec=rec: rec.calls.append("too much")
                b._status["state"], b._account["phase"] = "error" if lost else "disconnected", "ready"
                b.lost_before_start()
                b.autoconnect_if_wanted()
                b._connect(lambda: None)
                b.update_status(state="connecting")
                b.update_status(state="error")
                b.set_fake_wifi(CAFE, "")
                settle()
                self.assertEqual(rec.calls, [])

    def test_a_rule_without_vpn_lifts_the_block(self):
        rule = {"id": "r1", "kind": "wifi", "name": CAFE, "action": "none", "target": "", "open": True}
        self.assertEqual(self.lost(rules=[rule]), (["disconnect"], []))

    def test_connect_on_start_comes_before_the_lost_connection(self):
        self.assertEqual(self.lost(connectOnStart=True), (["connect"], []))
