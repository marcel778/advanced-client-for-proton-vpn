# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the main window shows and what its map, filters and big buttons do."""
import time
import unittest
from unittest import mock

from tests.helpers import qt_app, run_for, settle, wait_for
from tests.interface import InterfaceCase, evaluate, has, items, shown_items, spoken
from PySide6.QtCore import QCoreApplication, QMetaObject, QObject, QPointF, Qt
from PySide6.QtGui import QExposeEvent, QRegion, QWindow
from PySide6.QtTest import QTest
from tunnel import __version__, leaktest
from tunnel.app import WindowWatcher

CONNECTS = ("connect_fastest", "connect_country", "connect_best", "connect_server")


class WindowTest(InterfaceCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sidebar = cls.win.findChild(QObject, "sidebar")
        cls.search = next(o for o in items(cls.win) if o.property("placeholderText") == "Land suchen")
        cls.countries = cls.backend.countries
        cls.account = cls.backend.account

    def setUp(self):
        super().setUp()
        self.calls = []
        for name in CONNECTS:
            patch = mock.patch.object(self.service, name, lambda *a, _n=name: self.calls.append((_n, *a)))
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.reset)

    def reset(self):
        for name, value in (("tab", 0), ("openCode", ""), ("feature", ""), ("secureCore", False)):
            self.sidebar.setProperty(name, value)
        self.search.setProperty("text", "")
        self.map.setVisible(False)
        if self.settings.property("visible"):
            self.close(self.settings)
        self.backend.setLanguage("de")
        self.backend.update_countries(self.countries)
        self.backend.update_account(**self.account)
        self.backend.update_settings({"killSwitch": 0, "netShield": 2, "portForwarding": False,
                                      "moderateNat": False, "vpnAccelerator": True})
        self.show_state("disconnected", server="", countryCode="", pausedUntil=0, reconnectAt=0, error="")

    def use_map(self):
        self.map.setOpacity(0)             # it works like this too, and no time goes into its pictures
        self.map.setVisible(True)

    def show_state(self, state, **values):
        self.backend.update_status(state=state, **values)
        self.draw()

    def change(self, code, **values):
        """Something else is true of a country."""
        self.backend.update_countries([{**c, **values} if c["code"] == code else c for c in self.countries])

    def texts(self, root=None):
        self.draw()
        return {o.property("text") for o in shown_items(root or self.win.contentItem()) if o.property("text")}

    def row(self, name):
        self.draw()
        return next(o for o in shown_items(self.sidebar) if spoken(o) == name and has(o, "lit"))

    # ---- the filters ----

    def test_the_big_buttons_and_the_map_keep_to_the_filter(self):
        self.use_map()
        self.backend.set_fake_wifi("Corner Café", "")
        self.sidebar.setProperty("secureCore", True)
        self.click(self.find("Schnellsten Secure-Core-Server"))
        self.click(self.find("Verbinden"))                     # in the warning about the Wi-Fi
        self.map.countryPicked.emit("FR")
        self.show_state("connected", server="CH#5", countryCode="CH")
        self.click(self.find("Schnellsten Secure-Core-Server"))
        everywhere = ("connect_best", "", "", True)
        self.assertEqual(self.calls, [everywhere, everywhere, ("connect_best", "FR", "", True), everywhere])
        self.calls.clear()
        self.sidebar.setProperty("secureCore", False)
        self.click(self.find("Schnellster Server"))
        self.map.countryPicked.emit("FR")
        self.assertEqual(self.calls, [("connect_fastest",), ("connect_country", "FR")])

    def test_filters_that_no_server_fits(self):
        self.sidebar.setProperty("secureCore", True)
        self.sidebar.setProperty("feature", "p2p")
        self.assertIn("Kein Land hat Server mit dieser Kombination.", self.texts(self.sidebar))
        self.assertIn("Secure-Core-P2P-Länder · 0", self.texts(self.sidebar))
        button = self.find("Schnellsten Secure-Core-P2P-Server")
        self.assertFalse(button.isEnabled())
        self.backend.update_account(tier=0)
        self.assertIn("Nur mit Plus", self.texts(self.sidebar))

    def test_an_empty_tab_says_why(self):
        star, recent = ("Markiere Länder mit dem Stern, dann erscheinen sie hier.",
                        "Hier stehen die Länder, mit denen du zuletzt verbunden warst.")
        nothing = "Kein Land hat Server mit dieser Kombination."
        self.addCleanup(self.backend._config.set, "recents", self.backend._config.get("recents"))
        self.addCleanup(self.backend._config.set, "favorites", self.backend._config.get("favorites"))
        for codes, texts in (([], (star, recent)), (["CH"], (nothing, nothing))):
            self.backend._config.set("recents", codes)
            self.backend._config.set("favorites", codes)
            self.backend.appConfigChanged.emit()
            self.backend.favoritesChanged.emit()
            self.sidebar.setProperty("secureCore", True)
            self.sidebar.setProperty("feature", "tor")
            for tab, text in enumerate(texts, 1):
                self.sidebar.setProperty("tab", tab)
                self.assertIn(text, self.texts(self.sidebar))

    def test_a_server_page_without_servers_says_why(self):
        notes = {"Kein Server in diesem Land passt zum Filter.", "Dieses Land hat zurzeit keine Server."}
        self.sidebar.setProperty("secureCore", True)
        self.sidebar.setProperty("openCode", "FR")
        self.assertEqual(self.texts(self.sidebar) & notes, set())
        servers = self.service.servers_for("FR")
        for left, secure_core, note in ((servers, True, "Kein Server in diesem Land passt zum Filter."),
                                        ([], False, "Dieses Land hat zurzeit keine Server.")):
            self.sidebar.setProperty("secureCore", secure_core)
            with mock.patch.object(self.service, "servers_for",
                                   lambda code, left=left: [{**s, "secureCore": False} for s in left]):
                self.change("FR", load=1 + len(left))       # a new list while the page is open
                self.assertEqual(self.texts(self.sidebar) & notes, {note})
                shown = next(o for o in shown_items(self.sidebar) if o.property("text") == note)
                self.assertTrue(self.rect(self.sidebar).contains(self.rect(shown)))
        self.change("FR")
        self.assertEqual(self.texts(self.sidebar) & notes, set())

    def test_a_country_in_maintenance(self):
        self.change("IS", locked=True, maintenance=True, load=-1)
        self.assertIn("In Wartung", self.texts(self.row("Island")))
        self.assertNotIn("Nur mit Plus", self.texts())
        tips = [o.property("text") for o in items(self.map) if has(o, "delay") and "Island" in (o.property("text") or "")]
        self.assertEqual(tips, ["Island · In Wartung"])
        list_dialog = self.win.findChild(QObject, "listDialog")
        self.assertIn("IS", [c["value"] for c in evaluate(list_dialog, "countryChoices").toVariant()])
        # its Secure Core servers may work all the same
        self.change("IS", locked=True, maintenance=True, load=-1, secureCore=True)
        self.sidebar.setProperty("secureCore", True)
        self.sidebar.setProperty("openCode", "IS")
        self.click(self.find("Schnellsten Secure-Core-Server", self.sidebar))
        self.assertEqual(self.calls, [("connect_best", "IS", "", True)])

    def test_the_search_needs_no_accents(self):
        def found(text):
            self.search.setProperty("text", text)
            settle()
            return [c["code"] for c in evaluate(self.sidebar, "filteredCountries").toVariant()]
        for text in ("Österreich", "osterreich", " OSTERR", "at"):
            self.assertIn("AT", found(text), text)
        self.assertEqual(found("grossbrit"), ["UK"])
        self.backend.setLanguage("fr")
        self.assertEqual(found("etats-unis"), ["US"])
        self.assertEqual(found("Norvege"), ["NO"])

    # ---- the free plan ----

    def test_the_free_plan_has_no_netshield(self):
        def usable(label):
            return self.find(label, self.settings.property("contentItem")).isEnabled()
        self.backend.update_settings({"netShield": 1, "portForwarding": True, "moderateNat": True, "vpnAccelerator": False})
        self.assertIn("NetShield: Malware", self.texts())
        self.backend.update_account(tier=0)
        self.assertIn("NetShield aus", self.texts())
        self.open_settings("netshield")
        self.assertEqual([usable(x) for x in ("Aus", "Malware", "Malware, Werbung und Tracker")], [True, False, False])
        self.settings.setProperty("page", "connection")
        for name, key, default in (("Port Forwarding", "portForwarding", False), ("Moderate NAT", "moderateNat", False),
                                   ("VPN Accelerator", "vpnAccelerator", True)):
            self.assertTrue(usable(name), "left over from before: goes back to Proton's default")
            self.click(self.find(name, self.settings.property("contentItem")))
            self.assertTrue(wait_for(lambda k=key, d=default: self.backend.settings[k] is d))
            self.assertFalse(usable(name))

    def test_a_profile_offers_only_countries_it_can_reach(self):
        dialog = self.win.findChild(QObject, "profileDialog")
        box = next(o for o in items(dialog.property("contentItem"))
                   if has(o, "stored") and evaluate(o, "model")[0]["label"] == "Schnellstes Land")

        def offered(profile):
            evaluate(dialog, f"profile = {profile}")
            return [c["value"] for c in evaluate(box, "model") if c["value"]]
        self.change("DE", locked=True, p2p=False)
        self.assertNotIn("DE", offered("({})"))
        self.assertIn("FR", offered("({})"))
        self.assertNotIn("DE", offered("({ feature: 'p2p' })"))
        self.assertEqual(offered("({ feature: 'p2p', secureCore: true })"), [])

    # ---- the state of the connection ----

    def test_the_permanent_kill_switch_is_not_called_visible(self):
        blocked = "Internet durch den Kill Switch gesperrt, bis das VPN verbindet"
        for kill_switch in (0, 1, 2):
            self.backend.update_settings({"killSwitch": kill_switch})
            for paused in (0, 4_000_000_000_000):
                self.show_state("disconnected", pausedUntil=paused)
                shown = self.texts()
                self.assertEqual(blocked in shown, kill_switch == 2)
                self.assertEqual(any("IP-Adresse ist sichtbar" in t for t in shown), kill_switch != 2)

    def test_the_marked_country_has_the_colour_of_the_state(self):
        colours = {name: evaluate(self.sidebar, f"String(Theme.{name}Bg)") for name in ("green", "amber", "red")}
        self.search.setProperty("text", "Schweiz")
        for state, reconnect_at, colour, badge in (
                ("connecting", 0, "amber", False), ("connected", 0, "green", True), ("disconnecting", 0, "amber", False),
                ("error", 4_000_000_000_000, "amber", False), ("error", 0, "red", False)):
            self.show_state(state, server="CH#5", countryCode="CH", reconnectAt=reconnect_at)
            row = self.row("Schweiz")
            self.assertEqual(row.property("color").name(), colours[colour], (state, reconnect_at))
            self.assertEqual([o.property("active") for o in shown_items(row) if has(o, "code")], [badge], state)
        self.sidebar.setProperty("openCode", "CH")
        self.draw()
        self.assertEqual(self.row("CH#5").property("color").name(), colours["red"])
        self.assertEqual([o.property("active") for o in shown_items(self.sidebar) if has(o, "code") and has(o, "active")], [False])
        self.sidebar.setProperty("openCode", "")
        self.sidebar.setProperty("tab", 3)
        self.addCleanup(self.backend._config.set, "serverLists", self.backend.serverLists)
        self.backend.saveServerList({"name": "Alpen", "entries": ["CH"]})
        icons = [o.property("color").name() for o in shown_items(self.row("Alpen")) if has(o, "size") and has(o, "color")]
        self.assertIn(evaluate(self.sidebar, "String(Theme.redText)").lower(), icons)

    # ---- the map ----

    def rect(self, o):
        return o.mapRectToScene(o.boundingRect())

    def test_a_click_beside_the_dots_connects_to_nothing(self):
        """The legend and a zoom button at its limit lie over the map."""
        self.use_map()
        self.show_state("connected", server="CH#5", countryCode="CH", lat=47.4, lon=8.5)
        self.assertTrue(wait_for(lambda: "verschlüsselt" in self.texts(self.map)))
        legend = next(o for o in shown_items(self.map) if o.property("text") == "verschlüsselt")
        self.map.setProperty("camZoom", 14)
        self.draw()
        button = self.find("Hineinzoomen (Mausrad oder Strg++)")
        self.assertFalse(button.isEnabled())
        picked = []
        self.map.countryPicked.connect(picked.append)
        for item in (legend, button):
            point = self.center(item)
            # the map is moved until a dot is right there
            dot = next(o for o in items(self.map) if has(o, "isVia") and evaluate(o, "modelData.code") == "FR")
            evaluate(self.map, "animateCam = false")
            for _ in range(2):
                at = dot.mapToScene(QPointF(9, 9))
                evaluate(self.map, f"camX += ({at.x() - point.x()}) / s; camY += ({at.y() - point.y()}) / s")
            self.assertTrue(dot.isVisible())
            self.assertTrue(self.rect(dot).contains(point))
            QTest.mouseMove(self.win, point)
            run_for(300)                   # longer than the hint of a dot needs to come up
            self.assertFalse(any("Klick verbindet" in t for t in self.texts()))
            self.press_at(point)
            self.assertEqual(picked, [])
        # beside them it does
        evaluate(self.map, "camX += 100 / s; camY += 100 / s")
        self.press_at(self.center(dot))
        self.assertEqual(picked, ["FR"])
        # without a server for the filter too, a message then says so; a country the plan lacks does nothing
        self.change("FR", locked=True, tor=False)
        self.press_at(self.center(dot))
        self.assertEqual(picked, ["FR"])
        self.sidebar.setProperty("feature", "tor")
        self.press_at(self.center(dot))
        self.assertEqual(picked, ["FR", "FR"])

    def test_quick_zoom_steps_add_up(self):
        def zoom(*factors):
            for factor in factors:
                before = self.map.property("camZoom")
                evaluate(self.map, f"zoomAt({factor}, width / 2, viewCenterY, true)")
                self.assertTrue(wait_for(lambda b=before: self.map.property("camZoom") != b), "on its way")

        def stops_at(value):
            wait_for(lambda: round(self.map.property("camZoom"), 2) == value, 3000)
            run_for(50)
            self.assertEqual(round(self.map.property("camZoom"), 2), value)
        evaluate(self.map, "camZoom = 1")
        self.backend.setAppConfig("reduceMotion", False)
        self.addCleanup(self.backend.setAppConfig, "reduceMotion", True)
        zoom(1.5, 1.5, 1.5)
        stops_at(3.38)
        zoom(1.5, 1 / 1.5)
        stops_at(3.38)

    def test_the_zoom_icons_are_in_the_middle(self):
        self.use_map()
        for name in ("Hineinzoomen (Mausrad oder Strg++)", "Herauszoomen (Mausrad oder Strg+−)"):
            button = self.find(name)
            icon = next(o for o in shown_items(button) if has(o, "source"))
            self.assertEqual((button.width(), self.rect(icon).center()), (32, self.rect(button).center()))

    # ---- texts and movement ----

    def test_no_old_text_stays_after_a_change_of_language(self):
        b, results = self.backend, [leaktest.check("ip", "ok", "Alles gut")]
        b.update_leak_test(results)
        b._speed = {**b._speed, "error": "Der Test ist fehlgeschlagen"}
        b._latency_state = {**b._latency_state, "error": "Kein Server hat geantwortet"}
        b._shortcut_error = "Schon belegt"
        b.update_netshield(error="Der VPN-Server liefert gerade keine Zahlen.")
        b.update_account(loginError="Die Anmeldung ist fehlgeschlagen.")
        with mock.patch.object(self.service, "run_leak_test"):
            b.runLeakTest()
        token = b.leak_generation
        b.setLanguage("en")
        self.assertEqual((b.speedTest["error"], b.latency["error"], b.system["shortcutError"], b.netshield["error"],
                          b.account["loginError"]), ("",) * 5)
        self.assertEqual((b.leakTest["checks"], b.leakTest["running"]), ([], False))
        b.update_leak_test(results, token=token)
        self.assertEqual(b.leakTest["checks"], [], "the answer of the test that was running")

    def test_the_dns_servers_follow_the_language(self):
        self.addCleanup(self.service.save_setting, "customDnsServers", [])
        self.service.save_setting("customDnsServers", ["192.168.1.5", "fe80::1%eth0"])
        self.assertTrue(wait_for(lambda: self.backend.settings["customDns"]["servers"]))
        self.open_settings("connection")
        evaluate(self.settings.findChild(QObject, "dnsToggle"), "dnsField.text = '9.9.9'; addDns.clicked()")

        def german():
            shown = [str(o.property("text")) for o in shown_items(self.settings.property("contentItem"))]
            return [text for text in ("Heimnetz", "Funktioniert nicht", "Keine gültige") if any(text in t for t in shown)]
        self.assertEqual(len(german()), 3)
        self.backend.setLanguage("en")
        self.assertEqual(german(), [])

    def test_the_free_plan_says_why_a_switch_is_locked(self):
        self.open_settings("connection")

        def hints(text):
            return sum(text in str(o.property("text")) for o in shown_items(self.settings.property("contentItem")))
        for tier, expected in ((2, (0, 0)), (0, (2, 1))):
            self.backend.update_account(tier=tier)
            self.draw()
            self.assertEqual((hints("Nur mit Plus."), hints("Ausschalten geht nur mit Plus.")), expected)

    def test_measuring_does_not_read_the_list_of_countries_again(self):
        """Each time, all countries are converted for the interface."""
        latency, before = self.backend._latency, self.backend._latency.countries
        self.addCleanup(self.backend.latencyChanged.emit)
        self.addCleanup(setattr, latency, "countries", before)
        latency.countries = {c["code"]: 10.0 + i for i, c in enumerate(self.countries)}
        page = next(o for o in items(self.settings.property("contentItem")) if has(o, "ranked"))
        self.addCleanup(vars(self.backend).update, _countries=vars(self.backend).pop("_countries"))
        with mock.patch.object(type(self.backend), "_countries", mock.PropertyMock(return_value=self.countries),
                               create=True) as read:
            self.backend.latencyChanged.emit()
        self.assertEqual(read.call_count, 0)
        self.assertEqual(evaluate(page, "ranked.map(r => r.name).join()"), ",".join(c["name"] for c in self.countries))

    def test_a_change_of_language_right_after_a_search_logs_nothing(self):
        """The rows the search has replaced are translated once more on their way out (see tearDown)."""
        self.backend.languageChanged.connect(self.engine.retranslate)       # as main() does
        self.addCleanup(self.backend.languageChanged.disconnect, self.engine.retranslate)
        for text in ("Norwegen", ""):
            self.search.setProperty("text", text)
        self.backend.setLanguage("fr")
        settle()

    def test_nothing_moves_in_a_window_nobody_sees(self):
        def steps(item, name):
            seen = set()
            for _ in range(5):
                run_for(60)
                seen.add(item.property(name))
            return len(seen)
        self.backend.setAppConfig("reduceMotion", False)
        self.addCleanup(self.backend.setAppConfig, "reduceMotion", True)
        self.addCleanup(self.backend.set_window_shown, True)
        self.use_map()
        self.show_state("connected", server="CH#5", countryCode="CH", lat=47.4, lon=8.5)
        self.assertTrue(wait_for(lambda: self.map.property("arcProgress") == 1))
        ring = next(o for o in shown_items(self.map) if has(o, "ringColor"))
        moving = [(self.map, "packetPhase"), (ring, "grow")]
        for shown in (True, False):
            self.backend.set_window_shown(shown)
            for item, name in moving:
                self.assertEqual(steps(item, name) > 2, shown, (name, shown))
        self.backend.update_account(phase="loading")
        dot = next(o for o in shown_items(self.win.contentItem()) if has(o, "dotColor")).childItems()[0]
        self.assertEqual(steps(dot, "opacity"), 1)
        self.backend.set_window_shown(True)
        self.assertGreater(steps(dot, "opacity"), 2)


    def test_the_map_stands_still_while_another_window_is_in_use(self):
        self.backend.setAppConfig("reduceMotion", False)
        self.addCleanup(self.backend.setAppConfig, "reduceMotion", True)
        self.use_map()

        def moves():
            before = self.map.property("clock")
            run_for(300)
            return self.map.property("clock") > before
        other = QWindow()
        self.addCleanup(other.deleteLater)
        other.show()
        for window, moving in ((self.win, True), (other, False), (self.win, True)):
            window.requestActivate()
            self.assertTrue(wait_for(window.isActive))
            self.assertEqual(moves(), moving)
        other.hide()

    def test_the_map_moves_in_few_steps(self):
        """Each step draws the whole window again: as many as the screen has pictures cost a quarter of a core."""
        self.backend.setAppConfig("reduceMotion", False)
        self.addCleanup(self.backend.setAppConfig, "reduceMotion", True)
        self.use_map()
        self.show_state("connected", server="CH#5", countryCode="CH", lat=47.4, lon=8.5)
        self.assertTrue(wait_for(lambda: self.map.property("arcProgress") == 1))
        ring = next(o for o in shown_items(self.map) if has(o, "ringColor"))
        steps, together = [], []
        self.map.packetPhaseChanged.connect(lambda: steps.append(self.map.property("packetPhase")))
        ring.growChanged.connect(lambda: together.append(self.map.property("clock")))
        began, started = self.map.property("clock"), time.monotonic()
        run_for(1000)
        most = 30 * (time.monotonic() - started)        # planned are 20 in a second
        passed = self.map.property("clock") - began
        self.assertTrue(3 < len(steps) <= most, (len(steps), most))
        self.assertTrue(set(together) and len(set(together)) <= most, "the ring takes its steps with the packets")
        moved = (steps[-1] - steps[0]) % 1
        self.assertAlmostEqual(moved, passed / self.map.property("packetDuration"), delta=0.05)


class SettingsOnDemandTest(InterfaceCase):
    """The settings are the largest part of the window: they are built when somebody opens them."""

    settings_needed = False

    def test_they_come_with_the_first_opening_and_stay(self):
        def find():
            return self.win.findChild(QObject, "settings")
        self.assertIsNone(find())
        QMetaObject.invokeMethod(self.win, "closeSettings")      # signed out before anybody opened them
        self.backend.update_account(phase="login")
        self.backend.update_account(phase="ready")
        settle()
        self.assertIsNone(find())
        evaluate(self.win, "openSettings('leak')")
        settle()
        first = find()
        self.assertTrue(first.property("visible"))
        self.assertEqual(first.property("page"), "leak")
        self.assertEqual(first.findChild(QObject, "versionText").property("text"), "Version " + __version__)
        QMetaObject.invokeMethod(self.win, "closeSettings")
        self.assertTrue(wait_for(lambda: not first.property("visible")))
        evaluate(self.win, "openSettings('')")
        settle()
        self.assertEqual(len([o for o in self.win.findChildren(QObject, "settings")]), 1)
        self.assertEqual(find().property("page"), "leak")


class WatcherTest(unittest.TestCase):
    """On Wayland a minimised window only stops to be exposed."""

    def test_freed_memory_goes_back_once_the_window_is_gone(self):
        qt_app()
        window, backend = QWindow(), mock.Mock()
        with mock.patch("tunnel.memory.give_back") as give_back:
            watcher = WindowWatcher(window, backend)
            watcher._tidy.setInterval(20)
            watcher._look()
            self.assertTrue(wait_for(lambda: give_back.called))
            run_for(80)
            self.assertEqual(give_back.call_count, 1, "once, not again and again")
        window.deleteLater()

    def test_the_window_is_seen_only_while_it_is_exposed(self):
        qt_app()

        class Window(QWindow):
            exposed = False

            def isExposed(self):  # noqa: N802 (Qt API)
                return self.exposed

        window, backend = Window(), mock.Mock()
        watcher = WindowWatcher(window, backend)

        def said():
            return backend.set_window_shown.call_args.args[0]
        self.assertFalse(said(), "started in the tray")
        window.show()
        for exposed in (True, False, True):
            window.exposed = exposed
            QCoreApplication.sendEvent(window, QExposeEvent(QRegion()))
            self.assertEqual(said(), exposed)
        window.showMinimized()
        self.assertFalse(said())
        window.showNormal()
        self.assertTrue(said())
        window.hide()
        self.assertFalse(said())
        del watcher
        window.deleteLater()


if __name__ == "__main__":
    unittest.main()
