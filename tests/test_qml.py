# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The interface with the demo service, without a screen: names as plain text, the
"current network" button, the DNS list under quick clicks, log and history page."""
import copy
import json
import logging
import subprocess
import sys
from datetime import date, timedelta
from unittest import mock

from tests.helpers import settle, wait_for
from tests.interface import InterfaceCase, evaluate, has, items, shown_items
from PySide6.QtCore import QMetaObject, QObject, QPointF, Qt
from PySide6.QtGui import QWindow
from PySide6.QtTest import QTest
from tunnel import history, leaktest
from tunnel.app import QML_DIR
from tunnel.netshield_log import NetshieldLog

EVIL = '<b>Evil</b><br><img src="http://127.0.0.1:9/x">'    # a Wi-Fi name with markup


def texts_containing(root, needle):
    return [o for o in items(root) if (o.inherits("QQuickText") or o.inherits("QQuickTextEdit"))
            and needle in str(o.property("text") or "")]


def shown_texts(root, needle):
    return [o for o in shown_items(root) if needle in str(o.property("text") or "")]


def plain(o):
    return evaluate(o, "textFormat === Text.PlainText") is True


class QmlTest(InterfaceCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.backend._log_timer.setInterval(10)

    def test_nothing_goes_wrong_while_loading(self):
        self.assertEqual(self.load_warnings, [])

    def test_a_signal_from_python_can_show_the_first_tooltip(self):
        """In a process of its own: loading the tooltip then would freeze it for good."""
        program = """if True:
            import os
            from tests.interface import InterfaceCase, evaluate
            from PySide6.QtCore import QObject
            from tests.helpers import qt_app
            from tunnel.i18n import qt_translator
            translator = qt_translator()
            qt_app().installTranslator(translator)
            InterfaceCase.setUpClass()
            evaluate(InterfaceCase.win.findChild(QObject, "sidebar"), "ToolTip.show('x')")
            os._exit(0)"""
        done = subprocess.run([sys.executable, "-c", program], cwd=QML_DIR.parents[1], timeout=30, check=False)
        self.assertEqual(done.returncode, 0)

    def test_every_key_of_a_standard_shortcut_works(self):
        """KDE has two for quitting: as "sequence" Qt takes only the first one and complains."""
        for path in QML_DIR.glob("*.qml"):
            self.assertNotIn("sequence: StandardKey", path.read_text(encoding="utf-8"), path.name)

    def test_every_settings_page_opens(self):
        pages = [p["key"] for p in evaluate(self.settings, "pages").toVariant()]
        self.assertGreater(len(pages), 10)
        for page in pages:
            with self.subTest(page):
                self.open_settings(page)
                self.assertEqual(self.qml_warnings(), [])

    def test_wifi_name_is_shown_as_plain_text(self):
        self.backend.set_fake_wifi(EVIL, "")
        self.open_settings("networks")
        hits = texts_containing(self.win, "<b>Evil")
        self.assertGreaterEqual(len(hits), 2, "banner and settings card")
        self.assertTrue(all(plain(o) for o in hits))
        self.assertTrue(all(int(o.property("lineCount") or 1) == 1 for o in hits), "no <br> line break")

    def test_rule_row_is_plain_text(self):
        self.backend.addNetworkRule("wifi", EVIL, "none", "")
        self.open_settings("networks")
        rows = [o for o in texts_containing(self.win, "<b>Evil") if "→" in str(o.property("text"))]
        self.assertTrue(rows)
        self.assertTrue(all(plain(o) for o in rows))

    def test_a_rule_for_a_cable_says_where_it_applies(self):
        """The name NetworkManager gives a wired network belongs to the network card."""
        self.addCleanup(self.backend._wifi._apply, "", "", None)
        self.open_settings("networks")
        for kind, hint in (("wifi", False), ("ethernet", True), ("mobile", False)):
            self.backend._wifi._apply("", "", {"name": "Wired connection 1", "kind": kind, "device": "x"})
            self.draw()
            QMetaObject.invokeMethod(self.find("Aktuelles"), "clicked")
            self.draw()
            self.assertEqual(bool(shown_texts(self.win.contentItem(), "an jeder Netzwerkdose")), hint, kind)

    def test_every_name_is_plain_text(self):
        """Names come from network operators, Proton, other programs or the user."""
        b, tag = self.backend, "<b>x</b>"
        config = {key: copy.deepcopy(b._config.get(key)) for key in
                  ("profiles", "serverLists", "networkRules", "trustedNetworks")}
        before = (copy.deepcopy(b._countries), b._account, b._status, b._latency.network, b._latency.time,
                  self.service.servers_for)

        def restore():
            for key, value in config.items():
                b._config.set(key, value)
            b._countries, b._account, b._status, b._latency.network, b._latency.time, self.service.servers_for = before
            for signal in (b.countriesChanged, b.accountChanged, b.statusChanged, b.latencyChanged, b.appConfigChanged):
                signal.emit()
            self.draw()
        self.addCleanup(restore)
        b._config.set("profiles", [{"id": "p", "name": tag, "icon": "bookmarks", "country": "", "feature": "",
                                    "secureCore": False, "protocol": "", "netShield": -1, "portForwarding": None}])
        b._config.set("serverLists", [{"id": "l", "name": tag, "icon": "bookmarks", "entries": [tag]}])
        b._config.set("networkRules", [{"id": "r", "kind": "wifi", "name": tag, "action": "none", "target": ""}])
        b._config.set("trustedNetworks", [tag])
        b._latency.network, b._latency.time = tag, 1.0         # shown at every start, however old
        b._account = {**b._account, "name": tag, "plan": tag}
        servers = self.service.servers_for(b._countries[0]["code"])[:2]
        self.service.servers_for = lambda code: [{**s, "name": tag, "city": tag, "load": tag} for s in servers]
        b._countries = [{**c, "name": tag, "code": tag} for c in b._countries[:2]]
        b.set_fake_wifi(tag, tag)
        for signal in (b.countriesChanged, b.accountChanged, b.latencyChanged, b.appConfigChanged):
            signal.emit()
        sidebar = self.win.findChild(QObject, "sidebar")
        wrong = set()

        def look():
            self.draw()
            hits = texts_containing(self.win, tag)
            self.assertTrue(hits)
            wrong.update(str(o.property("text")) for o in hits if not plain(o))
        b._status = {**b._status, "state": "connected", "server": tag, "countryCode": tag, "countryName": tag, "city": tag,
                     "entryCode": tag, "entryName": tag, "protocol": tag, "ip": tag}
        b.statusChanged.emit()
        look()
        b._status = {**b._status, "state": "error", "error": tag}
        b.statusChanged.emit()
        sidebar.setProperty("tab", 3)                          # profiles and lists
        look()
        sidebar.setProperty("openCode", b._countries[0]["code"])
        look()
        sidebar.setProperty("openCode", "")
        self.warnings[:] = [w for w in self.warnings if "QString to int" not in w]     # the bar wants a number
        self.assertEqual(wrong, set())

    def test_the_servers_of_a_country_reach_the_sidebar_as_one_text(self):
        """Thousands of them one by one would stop the window for a moment."""
        rows = [{**s, "city": "Zürich \u2028\"東京\""} for s in self.service.servers_for("CH")]
        with mock.patch.object(self.service, "servers_for", return_value=rows):
            self.assertIsInstance(self.backend.servers("CH"), str)
            shown = evaluate(self.win.findChild(QObject, "sidebar"), "JSON.stringify(serverList('CH'))")
        self.assertTrue(rows)
        self.assertEqual(json.loads(shown), rows)

    def test_wifi_warning_without_a_banner(self):
        """Signed out there is no main view with its banner."""
        self.backend.message.emit("wifi", "A warning")
        self.draw()
        self.assertFalse([o for o in items(self.win.contentItem()) if o.property("text") == "A warning"])
        account = self.backend._account
        self.addCleanup(self.backend.update_account, **account)
        self.backend.update_account(phase="login")
        self.backend.message.emit("wifi", "A warning")
        self.assertTrue(wait_for(lambda: shown_texts(self.win.contentItem(), "A warning")))

    def test_current_network_button(self):
        self.open_settings("networks")

        button = next(o for o in items(self.settings) if o.property("text") == "Aktuelles")
        self.backend._wifi._apply("", "", {"name": "br0", "kind": "other", "device": "br0"})
        self.draw()
        self.assertFalse(button.isVisible(), "hidden for a kind no rule can have")
        self.backend._wifi._apply("", "", {"name": "Cable 1", "kind": "ethernet", "device": "enp1s0"})
        self.draw()
        self.assertTrue(button.isVisible(), "shown for Ethernet")

    def test_dns_list_survives_quick_clicks(self):
        self.open_settings("connection")
        page = self.settings.findChild(QObject, "dnsToggle")
        shown = evaluate(page, "dnsRow.send(['9.9.9.9', '1.1.1.1', '8.8.8.8']); "
                               "dnsRow.send(dnsRow.servers.filter(x => x !== '9.9.9.9')); "
                               "dnsRow.send(dnsRow.servers.filter(x => x !== '1.1.1.1')); "
                               "JSON.stringify(dnsRow.servers)")
        self.assertEqual(shown, '["8.8.8.8"]', "the view builds on the pending list")
        self.assertTrue(wait_for(lambda: self.backend.settings["customDns"]["servers"] == ["8.8.8.8"]))
        self.assertTrue(wait_for(lambda: evaluate(page, "dnsRow.pending === null")), "pending copy cleared once confirmed")

    def test_which_address_is_shown(self):
        QMetaObject.invokeMethod(self.win.findChild(QObject, "detailsDialog"), "open")

        def shown(**status):
            self.backend.update_status(state="connected", server="CH#4", **status)
            self.draw()
            labels = ("IP laut Server", "Neue IP", "Ausgangs-IP")
            return {(o.property("label"), o.property("value"), o.property("copyable")) for o in shown_items(self.win.contentItem())
                    if o.property("label") in labels and o.property("copyable") is not None}
        self.assertEqual(shown(ip="192.0.2.4", ipFromServer=True, features=[]), {("IP laut Server", "192.0.2.4", True)})
        self.assertEqual(shown(ip="192.0.2.5", ipFromServer=False),
                         {("Neue IP", "192.0.2.5", True), ("Ausgangs-IP", "192.0.2.5", True)})
        self.assertEqual(shown(ip="", features=["tor"]),
                         {("Neue IP", "Tor-Ausgang, wechselt", False), ("Ausgangs-IP", "Tor-Ausgang, wechselt", False)})

    def test_own_dns_servers_say_what_they_are_good_for(self):
        self.open_settings("connection")
        switch = self.settings.findChild(QObject, "dnsToggle")

        def shown(*servers):
            evaluate(switch, f"dnsRow.send({list(servers)})")
            self.assertTrue(wait_for(lambda: self.backend.settings["customDns"]["servers"] == list(servers)))
            self.draw()
            rows = {str(o.property("text")): str(o.property("sub")) for o in shown_items(self.win.contentItem())
                    if o.property("removable") is not None}
            return [rows[s] for s in servers]
        self.backend.setSetting("customDnsEnabled", False)
        self.assertEqual(shown("2620:fe::fe"), [""])
        self.assertFalse(switch.property("enabled"), "never asked without an IPv4 server")
        self.assertEqual(shown("2620:fe::fe", "9.9.9.9"), ["", "Wird zuerst gefragt"])
        self.assertTrue(switch.property("enabled"))
        home, old = shown("192.168.1.5", "fe80::1%eth0")
        self.assertIn("Heimnetz", home)
        self.assertIn("Funktioniert nicht", old)

    def test_kill_switch_is_locked_while_connected(self):
        self.open_settings("connection")

        def locked():
            return {evaluate(o, "enabled") for o in shown_items(self.win.contentItem()) if str(o.property("label") or "") == "Dauerhaft"}
        self.backend.update_status(state="connected")
        self.draw()
        self.assertEqual(locked(), {False})
        self.backend.update_status(state="disconnected")
        self.draw()
        self.assertEqual(locked(), {True})

    def set_split_tunneling(self, **values):
        self.backend.update_split_tunneling(
            {"available": True, "enabled": True, "mode": "include", "apps": ["/usr/bin/vlc"], **values})
        self.draw()

    def test_split_tunneling_is_locked_unless_disconnected(self):
        self.addCleanup(self.set_split_tunneling, enabled=False, mode="exclude", apps=[])
        self.addCleanup(self.backend.update_status, state="disconnected", pausedUntil=0)
        self.open_settings("split")
        self.set_split_tunneling()
        for state, paused, free in (("disconnected", 0, True), ("connecting", 0, False), ("connected", 0, False),
                                    ("disconnecting", 0, False), ("error", 0, False), ("disconnected", 9e12, True)):
            self.backend.update_status(state=state, pausedUntil=paused)
            self.draw()
            self.assertEqual({evaluate(o, "enabled") for o in shown_items(self.win.contentItem())
                              if str(o.property("label") or "") == "Nur diese"}, {free}, state)
            self.assertEqual(self.button("App hinzufügen").property("enabled"), free, state)
            self.assertEqual(bool(shown_texts(self.win.contentItem(), "Trenne zuerst")), not free, state)
            self.assertTrue(shown_texts(self.win.contentItem(), "danach neu."), state)

    def test_split_tunneling_warns_about_the_protocol(self):
        self.addCleanup(self.backend.update_settings, dict(self.backend.settings))
        self.addCleanup(self.set_split_tunneling, enabled=False, mode="exclude", apps=[])
        self.open_settings("split")
        self.set_split_tunneling()
        for protocol, warned in (("openvpn-tcp", True), ("wireguard", False)):
            self.backend.update_settings({"protocol": protocol})
            self.draw()
            self.assertEqual(bool(shown_texts(self.win.contentItem(), "Nimm WireGuard (UDP)")), warned, protocol)

    def test_the_status_card_says_what_gets_out(self):
        self.addCleanup(self.backend.update_settings, {"killSwitch": self.backend.settings["killSwitch"]})
        self.addCleanup(self.set_split_tunneling, enabled=False, mode="exclude", apps=[])
        self.addCleanup(self.backend.update_status, state="disconnected", pausedUntil=0, error="", blocked=False,
                        protocolId="", noNames=False)
        blocked, until_vpn = "gesperrt, bis das VPN wieder", "gesperrt, bis das VPN verbindet"
        open_, visible = "läuft jetzt ohne VPN.", "echte IP-Adresse ist sichtbar"
        no_names = open_ + " Webseiten öffnen sich meist erst"
        self.set_split_tunneling()
        for kill_switch, status, text in (
                (0, {"state": "connected", "protocolId": "wireguard"}, "Nur ausgewählte Apps geschützt"),
                (1, {"state": "connected"}, "Geschützt"),
                (0, {"state": "error", "error": "Es ging nicht"}, open_),
                (0, {"state": "error", "blocked": True}, blocked),
                (1, {"state": "error", "blocked": False}, open_),            # networking was switched off
                (0, {"state": "error", "noNames": True}, no_names),
                (2, {"state": "error"}, until_vpn),
                (1, {"state": "disconnected"}, open_),                       # the app gave up
                (1, {"state": "disconnected", "error": ""}, visible),
                (2, {"state": "disconnected"}, until_vpn),
                (2, {"state": "disconnected", "pausedUntil": 9e12}, until_vpn),
                (0, {"state": "disconnected"}, visible)):
            self.backend.update_settings({"killSwitch": kill_switch})
            self.backend.update_status(**status)
            self.draw()
            texts = [str(o.property("text")) for o in shown_texts(self.win.contentItem(), "")]
            shown = {t for t in (blocked, until_vpn, open_, visible, "Nur ausgewählte Apps geschützt")
                     if any(t in x for x in texts)} | {"Geschützt"}.intersection(texts)
            if any(no_names in x for x in texts):
                shown = shown - {open_} | {no_names}
            self.assertEqual(shown, {text}, (kill_switch, status))

    def test_the_status_card_says_that_no_names_are_found(self):
        self.addCleanup(self.backend.update_status, state="disconnected", staleDns=False)
        for state in ("disconnected", "connected", "error"):
            for stale in (True, False):
                self.backend.update_status(state=state, staleDns=stale)
                self.draw()
                self.assertEqual(bool(shown_texts(self.win.contentItem(), "systemctl restart NetworkManager")), stale)

    def test_quit_question(self):
        dialog = self.win.findChild(QObject, "quitDialog")
        for kill_switch, can_disconnect in ((1, True), (2, False)):
            self.backend.update_settings({"killSwitch": kill_switch})
            self.backend.update_status(state="error" if kill_switch == 1 else "disconnected")
            self.draw()
            self.backend.requestQuit()
            self.assertTrue(wait_for(lambda: dialog.property("opened")))
            self.assertEqual(evaluate(dialog.findChild(QObject, "quitDisconnect"), "visible"), can_disconnect)
            self.backend.update_status(state="connecting")
            settle()
            self.assertTrue(dialog.property("opened"))
            self.backend.update_status(state="connected")
            self.assertTrue(wait_for(lambda: not dialog.property("visible")), "nothing is blocked any more")
        # disconnected with apvc, or the kill switch switched off in Proton's own app
        for change in (lambda: self.backend.update_status(state="disconnected"),
                       lambda: self.backend.update_settings({"killSwitch": 0})):
            self.backend.update_settings({"killSwitch": 1})
            self.backend.update_status(state="error")
            self.backend.requestQuit()
            self.assertTrue(wait_for(lambda: dialog.property("opened")))
            change()
            self.assertTrue(wait_for(lambda: not dialog.property("visible")), "the internet is open")
        # another server was ordered, and nothing comes of that
        self.backend.update_settings({"killSwitch": 1})
        for state in ("connected", "disconnected"):
            self.backend.update_status(state=state)
            self.backend._connect(lambda: None)
            self.backend.requestQuit()
            self.assertTrue(wait_for(lambda: dialog.property("opened")))
            self.backend.update_status(state=state)
            settle()
            self.assertTrue(dialog.property("opened"), "the order is still on its way")
            self.backend.connect_refused()
            self.assertTrue(wait_for(lambda: not dialog.property("visible")), state)
        self.backend.update_status(state="disconnected")

    def test_the_quit_question_names_a_way_out_that_is_there(self):
        dialog, phase = self.win.findChild(QObject, "quitDialog"), self.backend.account["phase"]
        self.addCleanup(self.backend.update_settings, {"killSwitch": self.backend.settings["killSwitch"]})
        self.addCleanup(self.backend.update_account, phase=phase)
        self.backend.update_settings({"killSwitch": 2})
        for phase in ("ready", "login", "twofa", "error"):
            with self.subTest(phase):
                self.backend.update_account(phase=phase)
                self.draw()
                self.backend.requestQuit()
                self.assertTrue(wait_for(lambda: dialog.property("opened")))
                question = dialog.property("contentItem")
                self.assertEqual(bool(shown_texts(question, "in den Einstellungen")), phase == "ready")
                self.assertEqual(bool(shown_texts(question, "Kill Switch ausschalten")), phase != "ready")
                self.assertEqual(self.button("Kill Switch ausschalten") is not None, phase != "ready")
                self.close(dialog)

    def test_signing_out_is_asked_first(self):
        dialog = self.win.findChild(QObject, "logoutDialog")
        with mock.patch.object(self.service, "logout") as logout:
            self.open_settings("account")
            QMetaObject.invokeMethod(self.button("Abmelden"), "click")
            self.assertTrue(wait_for(lambda: dialog.property("opened")))
            logout.assert_not_called()
            QMetaObject.invokeMethod(dialog.findChild(QObject, "logoutConfirmed"), "click")
            self.assertTrue(wait_for(lambda: not dialog.property("visible")))
        logout.assert_called_once()

    def test_a_permanent_kill_switch_can_be_lifted_without_the_settings(self):
        phase, settings = self.backend.account["phase"], dict(self.backend.settings)
        try:
            for other in ("login", "error"):
                self.backend.update_account(phase=other)
                for kill_switch, blocked in ((0, True), (1, False), (1, other == "login")):
                    self.backend.update_account(blocked=blocked)
                    self.backend.update_settings({**settings, "killSwitch": kill_switch})
                    self.draw()
                    self.assertIsNone(self.button("Kill Switch ausschalten"), other)
                self.backend.update_settings({**settings, "killSwitch": 2})
                self.draw()
                with mock.patch.object(self.service, "save_setting") as save:
                    QMetaObject.invokeMethod(self.button("Kill Switch ausschalten"), "click")
                    self.backend.setSetting("killSwitch", 2)
                    self.backend.setSetting("netShield", 0)
                save.assert_called_once_with("killSwitch", 0)
            self.backend.fail_start("Prüfe dein Netz", blocked=True)        # after a drop, by the setting "on"
            self.backend.update_settings({**settings, "killSwitch": 1})
            self.draw()
            self.assertIsNotNone(self.button("Kill Switch ausschalten"))
            self.assertTrue(shown_texts(self.win.contentItem(), "zuletzt abgebrochen"))
            self.assertFalse(shown_texts(self.win.contentItem(), "Prüfe dein Netz"), "it is not to blame")
        finally:
            self.backend.update_settings(settings)
            self.backend.update_account(phase=phase, blocked=False, loadError="")
            self.draw()

    def test_the_settings_are_read_again_when_the_window_comes_up(self):
        other = QWindow()
        self.addCleanup(other.close)
        other.show()
        other.requestActivate()
        self.assertTrue(wait_for(lambda: not self.win.isActive(), 2000))
        with mock.patch.object(self.service, "refresh_settings") as refresh:
            self.win.requestActivate()
            self.assertTrue(wait_for(lambda: refresh.called, 2000))
        refresh.assert_called_once()

    def test_the_reason_for_giving_up_stays_in_the_status_card(self):
        for state in ("error", "disconnected"):
            self.backend.update_status(state=state, error="Es ging nicht")
            self.draw()
            self.assertTrue(shown_texts(self.win.contentItem(), "Es ging nicht"), state)
        self.backend.update_status(error="")
        self.draw()
        self.assertFalse(texts_containing(self.win, "Es ging nicht"))

    def button(self, text):
        """The visible button with this text, or None."""
        return next((o for o in shown_items(self.win.contentItem()) if o.inherits("QQuickAbstractButton")
                     and str(o.property("text") or "") == text), None)

    def log_view(self):
        self.open_settings("diagnostics")
        return next(o for o in shown_items(self.win.contentItem()) if o.inherits("QQuickTextEdit") and o.property("readOnly"))

    def log(self, text):
        """The next entry; returns once the log view has been told."""
        logging.getLogger("tunnel").info(text)
        self.assertTrue(wait_for(lambda: not self.backend._log_dirty))
        self.draw()

    def test_marked_log_text_survives_new_lines(self):
        self.log("first line")
        view = self.log_view()
        evaluate(view, "select(0, 8)")
        marked = view.property("selectedText")
        self.assertEqual(len(marked), 8)
        self.log("second line")
        self.assertEqual(view.property("selectedText"), marked)
        self.assertNotIn("second line", view.property("text"))
        evaluate(view, "deselect()")
        self.assertIn("second line", view.property("text"), "caught up")
        evaluate(view, "select(0, 8)")
        self.win.hide()
        settle()
        self.win.show()
        self.assertTrue(wait_for(lambda: self.backend.windowShown))
        self.assertEqual(view.property("selectedText"), marked, "nothing new while the window was in the tray")

    def test_marking_starts_where_the_mouse_goes_down(self):
        letters = " abcdefghijklmnopqrstuvwxyz"
        for i in range(6):
            self.log(f"line {i}" + letters)
        view = self.log_view()
        self.draw()

        def at(x):          # in the last line
            return view.mapToScene(QPointF(x, view.height() - 5)).toPoint()

        def mark(before_moving=lambda: None):
            QTest.mousePress(self.win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(150))
            before_moving()
            for x in (180, 210, 240):
                QTest.mouseMove(self.win, at(x))
                settle()
            QTest.mouseRelease(self.win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(240))
            settle()
            return view.property("selectedText")
        marked = mark()
        self.assertTrue(5 < len(marked) < 30, marked)
        self.log("new A" + letters)
        self.assertEqual(len(mark()), len(marked), "with new lines waiting")
        self.press_at(at(150))
        self.assertIn("new A", view.property("text"), "a click brings them")
        self.assertEqual(len(mark(lambda: self.log("new B" + letters))), len(marked), "with one coming in between")
        self.press_at(at(150))
        cursor = view.property("cursorPosition")
        self.assertGreater(cursor, 0)
        self.log("new C" + letters)
        self.assertIn("new C", view.property("text"))
        self.assertEqual(view.property("cursorPosition"), cursor, "Shift and a click mark from there")

    def test_the_keyboard_scrolls_the_log(self):
        for i in range(80):
            self.log(f"line {i}")
        text = self.log_view()
        view = text.parentItem().parentItem()
        for _ in range(30):
            self.key(Qt.Key.Key_Tab)
            if self.focus() == text:
                break
        self.assertEqual(self.focus(), text, "Tab reaches it")
        end = view.property("contentHeight") - view.height()
        self.assertGreater(end, 200)
        for key, there in ((Qt.Key.Key_Home, 0), (Qt.Key.Key_Up, 0), (Qt.Key.Key_Down, 40), (Qt.Key.Key_PageDown, view.height()),
                           (Qt.Key.Key_PageUp, 40), (Qt.Key.Key_End, end), (Qt.Key.Key_PageDown, end), (Qt.Key.Key_Up, end - 40)):
            self.key(key)
            self.assertAlmostEqual(view.property("contentY"), there, delta=1, msg=key)
        self.log("a new one")
        self.assertAlmostEqual(view.property("contentY"), end - 40, delta=1, msg="reading goes on")
        self.key(Qt.Key.Key_Tab)
        self.assertNotEqual(self.focus(), text, "Tab leaves it")

    def test_log_view_is_short_and_rests_while_hidden(self):
        for i in range(700):
            logging.getLogger("tunnel").info("line %d", i)
        self.log("line 700")
        view = self.log_view()
        self.assertEqual(len(view.property("text").splitlines()), 500)
        self.win.hide()
        try:
            settle()
            with mock.patch.object(self.backend._log, "text", wraps=self.backend._log.text) as text:
                self.log("while hidden")
                text.assert_not_called()
        finally:
            self.win.show()
        self.assertTrue(wait_for(lambda: "while hidden" in view.property("text")))

    def test_report_can_be_copied_without_a_working_account(self):
        phase = self.backend.account["phase"]
        try:
            for other in ("error", "login"):
                with self.subTest(other):
                    self.backend.update_account(phase=other)
                    self.draw()
                    button = self.button("Problembericht kopieren")
                    self.assertIsNotNone(button)
                    with mock.patch.object(self.backend, "copyText") as copy:
                        evaluate(button, "clicked()")
                    self.assertIn("== Protokoll", copy.call_args[0][0])
        finally:
            self.backend.update_account(phase=phase)
            self.draw()

    def test_netshield_page(self):
        log, b = NetshieldLog(), self.backend
        with mock.patch.object(b, "_netshield_log", log):
            b.setNetshieldNames(True)
            self.addCleanup(b.setNetshieldNames, False)
            self.open_settings("netshield")
            self.assertTrue(wait_for(lambda: b.blockedNames["state"] == "running"))
            page = self.win.findChild(QObject, "shieldPage")
            for name in ("Zahlen löschen", "Liste löschen", "Mitlesen starten"):
                self.assertIsNone(self.button(name))
            b.update_netshield(source="a", available=False, ads=5, trackers=2, malware=0)
            b.add_blocked_names({f"n{i}.example.com": (i, 1000.0 + i, "ads") for i in range(1, 31)})
            self.draw()
            rows = lambda: evaluate(page, "names.map(n => n.name).join()").split(",")  # noqa: E731
            self.assertEqual((len(rows()), rows()[0]), (10, "n30.example.com"))
            b.add_blocked_names({"n1.example.com": (1, 5000.0, "ads")})
            self.assertEqual(rows()[0], "n1.example.com")
            evaluate(self.button("Häufigste"), "clicked()")
            self.assertEqual(rows()[0], "n30.example.com")
            evaluate(self.button("Mehr zeigen"), "clicked()")
            self.assertEqual(len(rows()), 30)
            self.draw()
            self.assertIsNone(self.button("Mehr zeigen"))
            for period, ads in (("Heute", 5), ("7 Tage", 5), ("Insgesamt", 5)):
                evaluate(self.button(period), "clicked()")
                self.assertEqual(evaluate(page, "figures.ads"), ads)
            for state in ("refused", "lost", "off"):
                b.update_blocked_names(state)
                self.draw()
                self.assertIsNotNone(self.button("Mitlesen starten"), state)
            evaluate(self.button("Mitlesen starten"), "clicked()")
            self.assertTrue(wait_for(lambda: b.blockedNames["state"] == "running"))
            evaluate(self.button("Zahlen löschen"), "clicked()")
            evaluate(self.button("Liste löschen"), "clicked()")
            self.draw()
            self.assertEqual((log.summary()["total"]["sum"], log.names()), (0, []))
            self.assertIsNone(self.button("Liste löschen"))

    def test_a_page_that_goes_on_shows_it(self):
        log, b = NetshieldLog(), self.backend
        with mock.patch.object(b, "_netshield_log", log):
            b.netshieldLogChanged.emit()
            b.blockedNamesChanged.emit()
            self.open_settings("netshield")
            page = self.win.findChild(QObject, "shieldPage")
            fade = page.findChild(QObject, "pageFade")
            bar = lambda: evaluate(page, "ScrollBar.vertical.visible && ScrollBar.vertical.policy === ScrollBar.AlwaysOn")  # noqa: E731
            self.assertEqual((page.property("scrolls"), bar(), fade.property("visible")), (False, False, False))
            b.update_netshield(source="a", available=False, ads=5, trackers=2, malware=0)
            b.setNetshieldNames(True)
            self.addCleanup(b.setNetshieldNames, False)
            b.add_blocked_names({f"n{i}.example.com": (1, 1000.0 + i, "malware") for i in range(6)})
            self.draw()
            self.assertEqual((page.property("scrolls"), bar(), fade.property("visible")), (True, True, True))
            page.setProperty("contentY", page.property("contentHeight") - page.property("height"))
            self.draw()
            self.assertFalse(fade.property("visible"))
            at = page.property("contentY")
            b.add_blocked_names({"new.example.com": (1, 2000.0, "")})
            self.draw()
            self.assertEqual(page.property("contentY"), at, "a new address must not move the page")
        b.netshieldLogChanged.emit()
        b.blockedNamesChanged.emit()

    def test_history_page(self):
        self.open_settings("diagnostics")
        with mock.patch.object(self.backend._history, "summary", wraps=self.backend._history.summary) as summary:
            self.open_settings("history")
            summary.assert_called()        # its figures depend on today's date
        page = self.win.findChild(QObject, "historyPage")

        def shows(days):
            day = (date.today() + timedelta(days=days)).isoformat()
            return wait_for(lambda: evaluate(page, "days.find(d => d.today).date") == day)

        def later(days):
            return mock.patch.object(history, "date", mock.Mock(wraps=date, today=lambda: date.today() + timedelta(days=days)))
        self.win.hide()
        with later(5):
            self.win.show()
            self.assertTrue(shows(5), "back from the tray")
        timer = next(o for o in items(page) if o.inherits("QQmlTimer"))
        self.assertEqual(timer.property("interval"), 60000)
        timer.setProperty("interval", 20)
        for days in (6, 7, 8):
            with later(days):
                self.assertTrue(shows(days), "midnight in an open window")
        timer.setProperty("interval", 60000)
        self.assertIsNotNone(self.button("Verlauf löschen"))
        self.assertEqual(self.backend.status["state"], "disconnected")
        self.backend.clearHistory()
        self.draw()
        self.assertIsNone(self.button("Verlauf löschen"), "nothing left to clear")
        self.backend._config.set("recents", ["CH"])
        self.backend.appConfigChanged.emit()
        self.draw()
        self.assertIsNotNone(self.button("Verlauf löschen"), "the recent countries are left to clear")

    def test_age_of_the_ping_after_the_tray(self):
        self.open_settings("servers")
        page = next(o for o in shown_items(self.win.contentItem()) if has(o, "now") and has(o, "focusItem"))
        self.win.hide()
        page.setProperty("now", 0)
        self.win.show()
        self.assertTrue(wait_for(lambda: page.property("now") > 0))

    def test_leak_test_button(self):
        chip = self.win.findChild(QObject, "leakChip")

        def shown(**results):
            rows = {"ip": "ok", "dns": "ok", "ipv6": "ok", "webrtc": "ok", **results}
            self.backend.update_leak_test([leaktest.check(i, result, "") for i, result in rows.items()])
            return str(chip.property("label")), chip.property("on")
        self.assertEqual(shown(), ("Kein Leck", True))
        self.assertEqual(shown(webrtc="warn"), ("Leakage-Test: bitte prüfen", False))
        width = self.win.width()
        self.win.setWidth(self.win.minimumWidth())
        self.draw()
        chips = chip.parentItem()
        self.assertLessEqual(chips.mapToScene(chips.childrenRect().bottomRight()).x(), self.win.width(), "all in the window")
        self.win.setWidth(width)
        self.assertEqual(shown(ip="skip", dns="skip", ipv6="skip", webrtc="skip"), ("Leakage-Test unvollständig", False))
        self.assertEqual(shown(dns="fail"), ("Leck gefunden", False))

        # without VPN a click only opens the page, which says what the test sends
        QMetaObject.invokeMethod(chip, "clicked")
        self.assertEqual(self.settings.property("page"), "leak")
        self.assertFalse(self.backend.leakTest["running"])
