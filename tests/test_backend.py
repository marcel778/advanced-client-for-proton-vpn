# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Backend logic against the demo service, in a real Qt event loop."""
import time
import unittest

from tests.helpers import qt_app, run_for, wait_for
from PySide6.QtCore import QTimer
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
        b._wifi.known = False
        rec = Recorder(service)
        self.addCleanup(i18n.set_language, "de")
        self.addCleanup(service.shutdown)
        if start:
            service.start()                # account ready, then the demo Wi-Fi
            QTimer.singleShot(0, b.autoconnect_if_wanted)   # as the Proton service does
        return b, service, rec

    def connected(self):
        b, s, rec = self.make(connect_on_start=True)
        self.assertTrue(wait_for(lambda: b.status["state"] == "connected"), "demo connection")
        rec.calls.clear()
        return b, s, rec

    # ---- start-up ----

    def test_start_profile_rule_wins(self):
        b, _, rec = self.make(rules=[{"id": "r1", "kind": "wifi", "name": CAFE, "action": "profile", "target": "p2p"}],
                              connect_on_start=True)
        run_for(800)
        self.assertEqual([c for c in rec.connects() if c != "connect_best"], ["connect_profile"])

    def test_start_disconnect_rule_blocks_connect_on_start(self):
        b, _, rec = self.make(rules=[{"id": "r1", "kind": "wifi", "name": "", "action": "disconnect", "target": ""}],
                              connect_on_start=True)
        run_for(2500)
        self.assertEqual(rec.connects(), [])
        self.assertEqual(b.status["state"], "disconnected")

    def test_start_do_nothing_rule_blocks_connect_on_start(self):
        b, _, rec = self.make(rules=[{"id": "r1", "kind": "wifi", "name": "", "action": "none", "target": ""}],
                              connect_on_start=True)
        run_for(2500)
        self.assertEqual(rec.connects(), [])
        self.assertEqual(b.status["state"], "disconnected")

    def test_start_without_rule_connects_once_to_last_country(self):
        _, _, rec = self.make(connect_on_start=True)
        run_for(800)
        self.assertEqual(rec.connects(), ["connect_country"])

    # ---- network rules ----

    def test_rule_for_another_network_does_not_rerun_the_current_one(self):
        b, _, rec = self.connected()
        b._config.set("networkRules", [{"id": "cur", "kind": "wifi", "name": CAFE, "action": "disconnect", "target": ""}])
        b._automation._rule_acted = ("wifi", CAFE)
        b.addNetworkRule("ethernet", "Office", "disconnect", "")
        run_for(200)
        self.assertNotIn("disconnect", rec.calls)
        self.assertEqual(b.status["state"], "connected")

    def test_new_rule_for_the_current_network_acts_at_once(self):
        b, _, rec = self.connected()
        b._config.set("networkRules", [{"id": "cur", "kind": "wifi", "name": CAFE, "action": "disconnect", "target": ""}])
        b._automation._rule_acted = ("wifi", CAFE)
        b.addNetworkRule("wifi", CAFE, "none", "")
        b.addNetworkRule("wifi", CAFE, "disconnect", "")
        run_for(200)
        self.assertIn("disconnect", rec.calls)

    def test_rule_connect_uses_the_fastest_server(self):
        b, _, rec = self.make()
        run_for(800)
        b._config.set("networkRules", [{"id": "c", "kind": "wifi", "name": "", "action": "connect", "target": ""}])
        b._automation.network_changed()
        rec.calls.clear()
        b._autoconnect_pending = False
        b._check_wifi()
        run_for(300)
        self.assertIn(rec.calls[:1], (["connect_fastest"], ["connect_server"]))
        self.assertNotIn("connect_country", rec.calls)

    def test_deliberate_disconnect_holds_for_the_same_wifi(self):
        b, _, _ = self.connected()
        b._config.set("wifiMode", "connect")
        b._user_disconnect()
        self.assertTrue(wait_for(lambda: b.status["state"] == "disconnected"))
        self.assertEqual(b._wifi_acted, CAFE)
        b._wifi._apply(CAFE, "", {"name": CAFE, "kind": "wifi", "device": "wlan1"})   # detail changes
        run_for(300)
        self.assertEqual((b._wifi_acted, b.status["state"]), (CAFE, "disconnected"))
        b._wifi._apply("Other open", "", {"name": "Other open", "kind": "wifi", "device": "wlan1"})
        run_for(300)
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

    def test_deleting_a_profile_drops_its_rules(self):
        b, _, _ = self.make(start=False)
        b._config.set("networkRules", [{"id": "x", "kind": "wifi", "name": "A", "action": "profile", "target": "p2p"},
                                       {"id": "y", "kind": "wifi", "name": "B", "action": "disconnect", "target": ""}])
        b.deleteProfile("p2p")
        self.assertEqual([r["id"] for r in b._config.get("networkRules")], ["y"])

    # ---- language ----

    def test_language_switch_retranslates_status(self):
        b, _, _ = self.connected()
        error = "Die Netzwerkverbindung ist weggefallen."
        b._status = {**b._status, "entryCode": "CH", "entryName": "Schweiz", "error": error, "errorSource": error}
        b.setLanguage("en")
        self.assertEqual(b.status["entryName"], "Switzerland")
        self.assertEqual(b.account["homeCountry"], "Germany")
        self.assertEqual(b.status["error"], "The network connection dropped.")

    # ---- pause ----

    def test_toggle_during_a_pause_resumes_the_paused_server(self):
        b, _, rec = self.connected()
        server = b.status["server"]
        b.pause(5)
        self.assertTrue(wait_for(lambda: b.status["state"] == "disconnected"))
        rec.calls.clear()
        b.toggleConnection()
        run_for(300)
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
        run_for(300)
        self.assertFalse(b._automation.paused)
        self.assertEqual(rec.calls[:1], ["connect_server"])

    # ---- views ----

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
        b._check_latency_age()
        self.assertFalse(got, "fresh measurement: no signal")
        b._latency.time = time.time() - 25 * 3600
        b._check_latency_age()
        self.assertTrue(got)
        self.assertFalse(b.latency["fresh"])

    def test_details_show_the_protocol_of_the_running_connection(self):
        b, s, _ = self.connected()
        before = b.connectionDetails().get("protocolId")
        s._settings["protocol"] = "openvpn-tcp"            # applies from the next connection
        self.assertEqual(b.connectionDetails().get("protocolId"), before)

