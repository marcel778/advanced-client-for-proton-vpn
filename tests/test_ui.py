# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Using the window: keyboard, single and double clicks, the dialogs, small windows."""
import contextlib
import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from tests.helpers import qt_app, settle, wait_for
from tests.interface import InterfaceCase, evaluate, has, items, shown_items, spoken
from PySide6.QtCore import QCoreApplication, QEvent, QMetaObject, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from tunnel.shortcut import key_text

Key = Qt.Key
CONNECTS = ("connect_fastest", "connect_country", "connect_best", "connect_server", "connect_profile", "disconnect")


class FakeQBittorrent(http.server.BaseHTTPRequestHandler):
    """Its web interface: a wrong password is answered with 200 and "Fails.", a refusal with 403, settings
    that make no sense with 200."""
    password, open, port = "", False, 0

    def log_message(self, *_):
        pass

    def do_POST(self):
        cls, sent = type(self), urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        status, text, cookie = 200, "", ""
        if self.path.endswith("/auth/login"):
            right = (sent.get("username"), sent.get("password")) == (["admin"], [cls.password])
            text, cookie = ("Ok.", "SID=1; path=/") if right else ("Fails.", "")
        elif cls.open or self.headers.get("Cookie") == "SID=1":
            try:
                cls.port = json.loads(sent["json"][0])["listen_port"]
            except ValueError:
                pass
        else:
            status, text = 403, "Forbidden"
        self.send_response(status)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text.encode())


class FirstStartTest(InterfaceCase):
    """A window in which nothing has been changed yet."""

    def test_a_command_being_typed_survives_other_changes(self):
        def saved():
            return self.backend.appConfig["scripts"]["connect"]

        self.open_settings("automation")
        field = self.find("Verbunden")
        self.click(field)
        self.type("true")
        self.backend.setAppConfig("rotateMinutes", 30)
        self.assertEqual(field.property("text"), "true")
        self.key(Key.Key_Return)
        self.assertEqual(saved(), "true")
        self.key(Key.Key_Tab)                              # the cursor is elsewhere
        self.backend.setScript("connect", "echo")
        self.assertEqual(field.property("text"), "echo", "set from outside")


class UiTest(InterfaceCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sidebar = cls.win.findChild(QObject, "sidebar")
        cls.search = next(o for o in items(cls.win) if o.property("placeholderText") == "Land suchen")
        cls.list_dialog = cls.win.findChild(QObject, "listDialog")
        cls.profile_dialog = cls.win.findChild(QObject, "profileDialog")

    def setUp(self):
        super().setUp()
        self.calls = []
        self.messages = []
        for name in CONNECTS:
            real = getattr(self.service, name)
            patch = mock.patch.object(self.service, name, lambda *a, _n=name, _r=real: (self.calls.append((_n, *a)), _r(*a)))
            patch.start()
            self.addCleanup(patch.stop)
        self.search.forceActiveFocus()
        self.backend.message.connect(self.note)
        self.addCleanup(self.backend.message.disconnect, self.note)
        self.addCleanup(self.reset)

    def note(self, kind, text):
        self.messages.append(text)

    def reset(self):
        for popup in (self.settings, self.list_dialog, self.profile_dialog):
            if popup.property("visible"):
                self.close(popup)
        evaluate(self.win, "toast.opacity = 0")        # it covers what is behind it
        self.assertTrue(wait_for(lambda: not evaluate(self.win, "toast.visible")))
        for name, value in (("tab", 0), ("openCode", ""), ("feature", ""), ("secureCore", False)):
            self.sidebar.setProperty(name, value)
        self.backend.update_account(phase="ready")
        self.win.setWidth(1140)
        self.win.setHeight(740)
        self.search.setProperty("text", "")
        if self.backend.status["state"] != "disconnected":
            self.backend.disconnect()
        self.reach("disconnected")

    def reach(self, state):
        self.assertTrue(wait_for(lambda: self.backend.status["state"] == state), state)
        self.draw()

    async def connect_without_end(self, _server):
        self.backend.update_status(state="connecting")

    @contextlib.contextmanager
    def new_connection(self):
        """Something in here connects."""
        before = self.backend.status["since"]        # it may be connected already
        yield
        self.assertTrue(wait_for(lambda: self.backend.status["since"] not in (0, before)))
        self.reach("connected")

    def connect_to(self, server):
        with self.new_connection():
            self.backend.connectServer(server)
        self.calls.clear()

    def cut_texts(self, root=None):
        self.draw()
        return [o.property("text") for o in shown_items(root or self.win.contentItem()) if o.property("truncated")]

    def tab_to(self, name, limit=60):
        for _ in range(limit):
            self.key(Key.Key_Tab)
            if spoken(self.focus()) == name:
                return
        self.fail(f"Tab does not reach {name!r}")

    # ---- a hidden item does not get the keyboard ----

    def test_typing_in_the_main_window_starts_no_sign_in(self):
        field = next(o for o in items(self.win) if o.property("placeholderText") == "Passwort")
        with mock.patch.object(self.service, "login") as login:
            evaluate(field, "user.forceActiveFocus()")
            for _ in range(2):
                self.type("Schweiz")
                self.key(Key.Key_Return)
            self.assertEqual(evaluate(field, "user.text + pass.text"), "")
            self.backend.login("somebody", "secret")
            self.search.forceActiveFocus()
            self.assertFalse(login.called)
            # on its own page the form works with the keyboard alone
            self.backend.update_account(phase="login")
            self.draw()
            self.type("me")
            self.key(Key.Key_Return)
            self.type("secret")
            self.key(Key.Key_Return)
            login.assert_called_once_with("me", "secret")
            self.backend.update_account(phase="twofa", busy=False)
            self.assertEqual(spoken(self.focus()), "Bestätigungscode")
            self.backend.update_account(phase="login")
            self.assertEqual(spoken(self.focus()), "Benutzername oder E-Mail")
        with mock.patch.object(self.service, "submit_2fa") as submit:
            self.backend.submitTwoFactor("123456")
            self.assertFalse(submit.called)
            self.backend.update_account(phase="twofa", busy=False)
            self.backend.submitTwoFactor("123456")
            submit.assert_called_once_with("123456")
        self.backend.update_account(busy=False)
        evaluate(field, "user.text = pass.text = ''")

    def test_space_does_not_press_a_button_that_was_hidden_since(self):
        self.click(self.find("Schnell verbinden"))
        self.reach("connected")
        self.calls.clear()
        self.key(Key.Key_Space)
        self.assertEqual(self.calls, [])
        self.click(self.find("Trennen"))
        self.reach("disconnected")
        self.connect_to("CH#5")
        self.key(Key.Key_Space)
        self.assertEqual(self.calls, [])

    def test_keys_do_not_press_what_was_clicked_last(self):
        self.sidebar.setProperty("openCode", "DE")
        button = self.find("Schnellsten Server verbinden")
        self.click(button)
        self.reach("connected")
        self.assertEqual(self.focus(), button)
        self.calls.clear()
        self.key(Key.Key_Space, Key.Key_Return, Key.Key_Enter)
        self.look_away()
        self.key(Key.Key_Space)
        self.assertEqual(self.calls, [])
        self.key(Key.Key_Tab, Key.Key_Backtab, Key.Key_Space)
        self.assertEqual(self.calls, [("connect_country", "DE")], "the keyboard went there by itself")
        self.key(Key.Key_Space)
        self.assertEqual(self.calls, [("connect_country", "DE")], "once")

        self.addCleanup(self.backend.setAppConfig, "autoReconnect", True)
        self.open_settings("connection")
        self.click(self.find("Automatisch wiederverbinden"))
        self.key(Key.Key_Space, Key.Key_Return)
        self.assertFalse(self.backend.appConfig["autoReconnect"])
        self.key(Key.Key_Tab, Key.Key_Backtab, Key.Key_Space)
        self.assertTrue(self.backend.appConfig["autoReconnect"])

    def test_a_page_chosen_with_the_mouse_stays(self):
        self.tab_to("Länder")
        self.click(self.find("Profile"))
        self.key(Key.Key_Space)
        self.assertEqual(self.sidebar.property("tab"), 3, "the keyboard has left the other one")
        self.look_away()
        self.assertEqual(self.sidebar.property("tab"), 3)
        self.open_settings("connection")
        self.close(self.settings)
        self.assertEqual(self.sidebar.property("tab"), 3)
        self.key(Key.Key_Tab)
        self.assertEqual(spoken(self.focus()), "Profile", "Tab goes on from there")
        self.key(Key.Key_Left)
        self.assertEqual(self.sidebar.property("tab"), 2)

        self.open_settings("connection")
        self.key(Key.Key_Tab, Key.Key_Down)
        self.click(self.find("App", self.settings.property("contentItem")))
        self.look_away()
        self.assertEqual(self.settings.property("page"), "app")
        self.key(Key.Key_Tab, Key.Key_Down)
        self.close(self.settings)
        self.click(self.find("Kill Switch aus"))
        self.assertEqual((self.settings.property("page"), self.focus().property("marked")), ("connection", None))

    def test_a_shortcut_can_have_an_arrow_key(self):
        self.addCleanup(self.backend.setShortcutKey, Key.Key_V, 0x18000000)     # Meta+Alt
        self.open_settings("app")
        box = next(o for o in shown_items(self.win.contentItem()) if has(o, "recording"))
        for key, modifier in ((Key.Key_Left, Qt.KeyboardModifier.MetaModifier),
                              (Key.Key_Right, Qt.KeyboardModifier.AltModifier),
                              (Key.Key_Return, Qt.KeyboardModifier.MetaModifier)):
            self.click(box)
            QTest.keyClick(self.win, key, modifier)
            text = key_text(modifier.value | key.value)      # in the language of this computer
            self.assertEqual((self.backend.system["shortcutText"], box.property("recording")), (text, False))
        for key in (Key.Key_Left, Key.Key_Space, Key.Key_Return):
            self.click(box)
            self.backend._shortcut_error = ""
            self.key(key)
            self.assertIn("Nimm mindestens eine Taste", self.backend.system["shortcutError"])
            self.assertFalse(box.property("recording"))
        self.click(box)
        self.key(Key.Key_Escape, Key.Key_Tab, Key.Key_Backtab)
        self.backend._shortcut_error = ""
        self.hold(Key.Key_Return, "\r")
        self.assertEqual((box.property("recording"), self.backend.system["shortcutError"]), (True, ""), "the key that started it")
        self.key(Key.Key_Escape)

    def test_a_settings_page_that_was_left_gets_no_keys(self):
        self.addCleanup(self.backend.setAppConfig, "autoReconnect", True)
        self.open_settings("connection")
        self.click(self.find("Automatisch wiederverbinden"))
        self.settings.setProperty("page", "diagnostics")
        before = self.backend.appConfig["autoReconnect"]
        self.key(Key.Key_Space)
        self.assertEqual(self.backend.appConfig["autoReconnect"], before)

        self.settings.setProperty("page", "app")
        shortcut = self.backend.system["shortcutText"]
        self.click(self.find("Tastenkürzel: " + shortcut))
        self.settings.setProperty("page", "history")
        self.draw()
        QTest.keyClick(self.win, Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.backend.system["shortcutText"], shortcut)

        self.settings.setProperty("page", "automation")
        self.click(self.find("Getrennt"))
        self.type("true")
        self.settings.setProperty("page", "leak")
        self.type("xyz")
        self.assertEqual(self.backend.appConfig["scripts"]["disconnect"], "true", "saved, without what was typed later")
        self.backend.setScript("disconnect", "")

    def test_the_search_field_gets_no_text_while_it_is_not_shown(self):
        for place in ("Profile", "Belgien"):
            self.search.forceActiveFocus()
            self.click(self.find(place))
            self.type("abc")
            self.key(Key.Key_Down, Key.Key_Return)
            self.assertEqual(self.search.property("text"), "", place)
            self.assertEqual(self.sidebar.property("openCode"), "BE" if place == "Belgien" else "")
            self.sidebar.setProperty("tab", 0)

    # ---- double clicks ----

    def hold(self, key, text):
        """X11 sends a release with each repeated press."""
        press, release = QEvent.Type.KeyPress, QEvent.Type.KeyRelease
        for kind, repeated in ((press, False), (release, True), (press, True), (release, True), (press, True), (release, False)):
            QCoreApplication.sendEvent(self.win, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier, text, repeated))
            settle()

    def test_double_click_on_connect_does_not_cancel(self):
        def begun(state):
            return lambda: self.backend.status["state"] != state
        self.double_click(self.center(self.find("Schnell verbinden")), begun("disconnected"))
        self.assertEqual(self.calls, [("connect_fastest",)])
        self.reach("connected")
        with mock.patch.object(self.service, "_connect_to", self.connect_without_end):
            self.double_click(self.center(self.find("Schnellster Server")), begun("connected"))
            self.assertEqual(self.calls, [("connect_fastest",)] * 2)
            self.click(self.find("Abbrechen"))
        self.assertEqual(self.calls[-1], ("disconnect",), "a single click works at once")

    def test_a_switch_turns_once(self):
        self.addCleanup(self.backend.setAppConfig, "autoReconnect", True)
        self.open_settings("connection")
        switch = self.find("Automatisch wiederverbinden")
        turns = []
        switch.toggled.connect(lambda: turns.append(switch.property("checked")))
        self.double_click(self.center(switch))
        self.assertEqual(turns, [False])
        self.click(switch)
        self.assertEqual(turns, [False, True], "a click after a double click counts")
        self.key(Key.Key_Tab, Key.Key_Backtab)
        self.hold(Key.Key_Return, "\r")
        self.assertEqual(turns, [False, True, False], "a key that is held down is one press")
        self.assertFalse(self.backend.appConfig["autoReconnect"])
        self.hold(Key.Key_Space, " ")
        self.assertEqual(turns, [False, True, False, True])
        self.close(self.settings)
        chip, clicks = self.find("Streaming"), []
        chip.clicked.connect(lambda: clicks.append(1))
        evaluate(chip, "forceActiveFocus(Qt.TabFocusReason)")
        self.hold(Key.Key_Space, " ")
        self.assertEqual(len(clicks), 1)
        self.sidebar.setProperty("feature", "")

    def test_double_click_removes_one_entry(self):
        for name in ("A", "B", "C"):
            self.backend.saveServerList({"name": name, "entries": ["DE"]})
        self.addCleanup(lambda: [self.backend.deleteServerList(item["id"]) for item in self.backend.serverLists])
        self.open_settings("servers")
        self.double_click(self.center(self.find("A entfernen")))
        self.assertEqual([item["name"] for item in self.backend.serverLists], ["B", "C"])

    def test_double_click_beside_a_dialog_only_closes_it(self):
        self.connect_to("CH#5")
        self.open_settings("connection")
        self.double_click(QPoint(1040, self.center(self.find("Trennen")).y()))
        self.assertFalse(self.settings.property("visible"))
        self.assertEqual(self.calls, [])

    def test_double_click_opens_a_dialog_or_menu(self):
        self.connect_to("CH#5")
        details = self.win.findChild(QObject, "detailsDialog")
        menu = next(o for o in items(self.win) if o.property("text") == "Pause")
        while not has(menu, "focusReason"):
            menu = menu.parentItem()

        def visible(popup):
            return evaluate(menu, "pauseMenu.visible") if popup is menu else popup.property("visible")
        beside = QPoint(self.win.width() - 5, 5)
        for tab, name, popup in ((0, "Einstellungen", self.settings), (0, "Kill Switch aus", self.settings),
                                 (0, "Details", details), (0, "Pause", menu), (3, "Neues Profil", self.profile_dialog),
                                 (3, "Neue Serverliste", self.list_dialog)):
            with self.subTest(name):
                self.sidebar.setProperty("tab", tab)
                at = self.center(self.find(name))
                self.double_click(at, lambda popup=popup: visible(popup))
                self.assertTrue(visible(popup))
                QTest.mousePress(self.win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, beside)
                self.assertFalse(visible(popup), "a click beside it closes it at once")
                QTest.mouseRelease(self.win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, beside)
                self.draw()
        self.sidebar.setProperty("tab", 0)
        self.open_settings("connection")
        combo = self.win.findChild(QObject, "protocolCombo")
        self.double_click(self.center(combo), lambda: evaluate(combo, "popup.visible"))
        self.assertTrue(evaluate(combo, "popup.visible"))
        self.click(combo)
        self.assertFalse(evaluate(combo, "popup.visible"))
        self.assertEqual(self.calls, [])

    def test_double_click_opens_the_app_picker(self):
        self.addCleanup(self.backend.setSplitTunneling, {"enabled": self.backend.splitTunneling["enabled"]})
        self.backend.setSplitTunneling({"enabled": True})
        self.assertTrue(wait_for(lambda: self.backend.splitTunneling["enabled"]))
        self.open_settings("split")
        picker = next(o for o in items(self.settings) if o.inherits("QQuickPopup") and o.property("width") == 420)
        self.double_click(self.center(self.find("App hinzufügen")), lambda: picker.property("visible"))
        self.assertTrue(picker.property("visible"))
        self.close(picker)

    def test_double_click_on_a_country_only_opens_its_page(self):
        self.double_click(self.center(self.find("Belgien")))
        self.assertEqual(self.sidebar.property("openCode"), "BE")
        self.assertEqual(self.calls, [])

    def test_every_click_on_a_zoom_button_counts(self):
        self.map.setVisible(True)
        self.addCleanup(self.map.setVisible, False)
        self.map.setProperty("camZoom", 2)
        button = self.find("Hineinzoomen (Mausrad oder Strg++)")
        seen = []
        button.clicked.connect(lambda: seen.append(1))
        self.double_click(self.center(button))
        self.assertEqual(len(seen), 2)

    # ---- the server in use ----

    def test_choosing_the_server_in_use_changes_nothing(self):
        self.connect_to("CH#5")
        self.sidebar.setProperty("openCode", "CH")
        self.draw()
        self.click(self.find("CH#5"))
        self.assertEqual(self.calls, [])
        self.click(self.find("CH#6"))
        self.assertEqual(self.calls, [("connect_server", "CH#6")])

    def test_the_active_country_connects_again_only_for_a_reason(self):
        def press():
            self.calls.clear()
            row = next(o for o in shown_items(self.sidebar) if spoken(o) == "Schweiz")
            row.forceActiveFocus()
            button = next(o for o in shown_items(row) if o.property("text") in ("Aktiv", "Verbinden") and hasattr(o, "clicked"))
            label = button.property("text")
            self.click(button)
            return label, self.calls

        self.type("Schweiz")           # in the search field
        self.connect_to("CH#5")
        self.assertEqual(press(), ("Aktiv", []))
        self.sidebar.setProperty("feature", "p2p")
        self.draw()
        with self.new_connection():
            self.assertEqual(press(), ("Verbinden", [("connect_best", "CH", "p2p", False)]))
        self.sidebar.setProperty("feature", "")
        self.backend.update_status(state="error", error="x", reconnectAt=0)
        self.assertEqual(press(), ("Verbinden", [("connect_country", "CH")]))

    # ---- keyboard and screen readers ----

    def stops(self):
        """Everything Tab reaches, once around, and whether it shows that it has the keyboard."""
        found, marks = [], []
        for _ in range(80):
            self.key(Key.Key_Tab)
            item = self.focus()
            if item in found:
                return found, marks
            found.append(item)
            marks.append(item.property("marked"))
        self.fail("Tab does not come back to the start")

    def test_tab_reaches_everything_and_everything_has_a_name(self):
        self.backend.saveServerList({"id": "near", "name": "Nah", "entries": ["DE"]})
        self.addCleanup(self.backend.deleteServerList, "near")
        expected = {"": ["Land suchen", "Länder", "P2P", "Argentinien", "Argentinien als Favorit", "Verbinden",
                         "Einstellungen", "Schnell verbinden", "Kill Switch aus"],
                    "connection": ["Verbindung", "Aus", "Dauerhaft", "Automatisch wiederverbinden", "Protokoll", "Schließen"],
                    "servers": ["Server und Ping", "Ping", "Nah bearbeiten", "Nah entfernen"],
                    "networks": ["VPN verbinden", "Netz", "Hinzufügen"], "app": ["Sprache · Language", "Tastenkürzel"],
                    "automation": ["15 min", "Port geändert", "Transmission"], "diagnostics": ["Alles", "Protokoll der App", "Exportieren …"],
                    "netshield": [], "split": [], "leak": [], "speed": [], "history": [], "account": []}
        for page, names in expected.items():
            with self.subTest(page or "main window"):
                if page:
                    self.open_settings(page)
                stops, marks = self.stops()
                spoken_names = [spoken(o) for o in stops]
                self.assertNotIn("", spoken_names)
                self.assertEqual([n for n in names if n not in spoken_names], [])
                self.assertNotIn(False, marks)

    def test_the_keyboard_works_a_choice(self):
        self.addCleanup(self.backend.setSetting, "killSwitch", 0)
        self.open_settings("connection")
        self.tab_to("Aus")
        self.key(Key.Key_Right, Key.Key_Right)
        self.assertEqual(spoken(self.focus()), "Dauerhaft")
        self.assertEqual(self.backend.settings["killSwitch"], 0, "moving there chooses nothing")
        self.key(Key.Key_Space)
        self.assertTrue(wait_for(lambda: self.backend.settings["killSwitch"] == 2))
        self.key(Key.Key_Left, Key.Key_Return)
        self.assertTrue(wait_for(lambda: self.backend.settings["killSwitch"] == 1))
        self.key(Key.Key_Escape)
        self.assertTrue(wait_for(lambda: not self.settings.property("visible")))

    def test_the_arrow_keys_go_through_the_settings_and_show_what_has_the_focus(self):
        self.open_settings("connection")
        self.key(Key.Key_Tab, Key.Key_Down, Key.Key_Down)
        self.assertEqual(self.settings.property("page"), "automation")
        self.tab_to("Transmission")
        page = self.focus()
        while not has(page, "contentY"):
            page = page.parentItem()
        top = self.focus().mapToItem(page, 0, 0).y()
        self.assertTrue(0 <= top <= page.height() - self.focus().height(), top)

    def test_the_keyboard_connects_to_a_country_and_a_server(self):
        self.key(Key.Key_Down, Key.Key_Home, Key.Key_Down)
        self.assertEqual(spoken(self.focus()), "Australien")
        self.key(Key.Key_Tab, Key.Key_Space)
        self.assertEqual(list(self.backend.favorites), ["AU"])
        self.key(Key.Key_Space)
        self.key(Key.Key_Tab, Key.Key_Return)
        self.assertEqual(self.calls, [("connect_country", "AU")])
        self.reach("connected")
        self.key(Key.Key_Down, Key.Key_Return)
        self.draw()
        self.assertEqual(self.sidebar.property("openCode"), "BE")
        self.assertEqual(spoken(self.focus()), "Schnellsten Server verbinden")
        self.key(Key.Key_Tab, Key.Key_Down, Key.Key_Return)
        self.assertEqual(self.calls[-1], ("connect_server", "BE#2"))
        self.key(Key.Key_Escape)
        self.assertEqual((self.sidebar.property("openCode"), spoken(self.focus())), ("", "Belgien"))

    def test_tab_goes_down_the_page_of_profiles_and_lists(self):
        self.backend.saveServerList({"id": "near", "name": "Nah", "entries": ["DE"]})
        self.addCleanup(self.backend.deleteServerList, "near")
        first, new = self.backend.profiles[0]["name"], "Zuletzt gespeichert"
        self.click(self.find("Profile"))
        order = ["Profil bearbeiten", "Neues Profil", "Nah", "Liste bearbeiten", "Neue Serverliste"]
        for _ in range(2):             # also when the list was filled again
            self.tab_to(first)
            self.key(Key.Key_Tab)
            seen = [spoken(self.focus())]
            for _ in order[1:]:
                self.key(Key.Key_Tab)
                seen.append(spoken(self.focus()))
            self.assertEqual(seen, order)
            self.backend.saveProfile({"id": "new", "name": new})
            self.addCleanup(self.backend.deleteProfile, "new")

    def test_a_profile_and_a_list_rest_after_they_were_pressed(self):
        self.backend.saveServerList({"id": "near", "name": "Nah", "entries": ["DE"]})
        self.addCleanup(self.backend.deleteServerList, "near")
        self.click(self.find("Profile"))

        def orders():
            return [call[0] for call in self.calls if call[0] != "connect_best"]      # what the demo makes of a profile
        away_and_back = (Key.Key_Tab, Key.Key_Backtab)
        for name, order, again in ((self.backend.profiles[0]["name"], "connect_profile", (Key.Key_Down, Key.Key_Up)),
                                   (self.backend.profiles[0]["name"], "connect_profile", away_and_back),
                                   ("Nah", "connect_server", away_and_back)):
            for first in (Key.Key_Space, Key.Key_Return):
                with self.subTest(name=name, first=first, again=again):
                    self.tab_to(name)
                    self.calls.clear()
                    self.key(first, Key.Key_Space, Key.Key_Return)      # while it connects
                    self.assertEqual(orders(), [order])
                    self.reach("connected")
                    self.key(Key.Key_Space, Key.Key_Return, Key.Key_Enter)
                    self.look_away()
                    self.key(Key.Key_Space)
                    self.assertEqual(orders(), [order])
                    self.key(*again, first)
                    self.assertEqual(orders(), [order] * 2, "the keyboard went there by itself")

    def test_the_country_box_of_a_list_adds_only_what_was_chosen(self):
        self.edit_list("Eins", [])
        self.tab_to("Land hinzufügen …")
        box = self.focus()

        def entries():
            return evaluate(self.list_dialog, "entries.join()")
        self.key(Key.Key_Up, Key.Key_Down)
        self.assertEqual((evaluate(box, "popup.visible"), entries()), (True, ""))
        self.key(Key.Key_Down, Key.Key_Return)
        self.assertEqual((evaluate(box, "popup.visible"), entries()), (False, "AU"))
        self.key(Key.Key_Down, Key.Key_Return)         # opened, but nothing chosen
        self.assertEqual((evaluate(box, "popup.visible"), entries()), (False, "AU"))

    def test_a_click_shows_no_frame(self):
        button = self.find("Einstellungen")
        self.click(button)
        self.close(self.settings)
        self.assertFalse(button.property("marked"))
        self.key(Key.Key_Tab)
        self.assertTrue(self.focus().property("marked"))

    # ---- dialogs ----

    def server_field(self):
        return next(o for o in items(self.win) if o.property("placeholderText") == "Server, z. B. CH#4")

    def edit_list(self, name, entries, typed=""):
        evaluate(self.list_dialog, f"edit({{ id: '', name: {name!r}, icon: '', entries: {entries!r} }})")
        self.server_field().setProperty("text", typed)
        self.assertTrue(wait_for(lambda: self.list_dialog.property("opened")))

    def test_a_typed_server_is_saved_with_the_list(self):
        self.addCleanup(lambda: [self.backend.deleteServerList(item["id"]) for item in self.backend.serverLists])
        self.edit_list("Eins", ["DE"], "ch#2")
        self.click(self.find("Speichern"))
        self.assertEqual([item["entries"] for item in self.backend.serverLists], [["DE", "CH#2"]])
        self.edit_list("Zwei", [], "CH#3")
        self.key(Key.Key_Return)           # in the name field, with nothing else in the list
        self.assertEqual(self.backend.serverLists[-1]["entries"], ["CH#3"])
        for wrong in ("CH3", "XX#99"):
            self.edit_list("Drei", ["DE"], wrong)
            self.click(self.find("Speichern"))
            self.assertTrue(self.list_dialog.property("visible"))
            self.assertNotEqual(evaluate(self.server_field(), "serverError.text"), "")
        self.assertEqual(len(self.backend.serverLists), 2)

    def test_enter_saves_no_list_without_a_name(self):
        self.edit_list("", ["DE"])
        self.key(Key.Key_Return)
        self.assertEqual(list(self.backend.serverLists), [])
        self.assertTrue(self.list_dialog.property("visible"))

    def test_a_long_list_leaves_the_buttons_in_the_window(self):
        self.win.setWidth(900)
        self.win.setHeight(600)
        self.edit_list("Lang", [f"CH#{i}" for i in range(60)])
        for name in ("Lang", "Speichern"):
            y = self.center(self.focus() if name == "Lang" else self.find(name)).y()
            self.assertTrue(0 < y < 600, (name, y))

    def test_the_buttons_of_the_profile_dialog_stay_in_a_low_window(self):
        self.addCleanup(self.win.setMinimumHeight, self.win.minimumHeight())
        self.win.setMinimumHeight(0)
        self.win.setHeight(480)
        evaluate(self.profile_dialog, "edit(null)")
        self.draw()
        for name in ("Abbrechen", "Speichern"):
            self.assertTrue(0 < self.center(self.find(name)).y() < 480, name)
        self.tab_to("Aus")                                # NetShield, then port forwarding
        self.tab_to("Aus")
        self.assertTrue(0 < self.center(self.focus()).y() < self.center(self.find("Speichern")).y() - 20)

    def test_the_scroll_bar_of_the_profile_dialog_takes_no_width(self):
        """Otherwise a text can wrap, unwrap and wrap again without end, and the app hangs."""
        content, widths = self.profile_dialog.property("contentItem"), []
        self.addCleanup(self.win.setMinimumHeight, self.win.minimumHeight())
        self.win.setMinimumHeight(0)
        evaluate(self.profile_dialog, "edit(null)")
        for height in (740, 480):
            self.win.setHeight(height)
            self.draw()
            widths.append([evaluate(content, f"{item}.width") for item in ("fieldCol", "nameField")])
        self.assertEqual(widths, [widths[0]] * 2)
        self.assertEqual(*widths[0])

    def test_the_profile_dialog_shows_what_is_no_longer_available(self):
        def shows(profile):
            QMetaObject.invokeMethod(self.profile_dialog, "close")
            evaluate(self.profile_dialog, f"edit({profile})")
            self.draw()
            return {o.property("displayText") for o in shown_items(self.win.contentItem()) if o.inherits("QQuickComboBox")}

        self.assertEqual(shows("null"), {"Schnellstes Land", "Wie eingestellt"})
        self.assertEqual(shows("{ id: 'x', name: 'X', country: 'NZ', protocol: 'protun-gone' }"),
                         {"Neuseeland (nicht verfügbar)", "protun-gone (nicht verfügbar)"})
        self.assertEqual(shows("{ id: 'x', name: 'X', country: 'CH', protocol: 'wireguard' }"),
                         {"Schweiz", "WireGuard (UDP)"})

    def test_a_command_is_kept_when_the_app_ends_while_it_is_typed(self):
        self.addCleanup(self.backend.setScript, "connect", "")
        self.open_settings("automation")
        self.tab_to("Verbunden")
        self.type("notify-send hi")
        self.assertEqual(self.backend.appConfig["scripts"]["connect"], "", "not while it is typed")
        qt_app().aboutToQuit.emit()
        self.assertEqual(self.backend.appConfig["scripts"], {"connect": "notify-send hi", "disconnect": "", "drop": "", "port": ""})

    def test_a_template_leaves_an_own_command_alone(self):
        self.addCleanup(self.backend.setScript, "port", "")
        self.backend.setScript("port", "my-script")
        self.open_settings("automation")
        self.tab_to("Transmission")
        self.key(Key.Key_Space)
        self.assertEqual(self.backend.appConfig["scripts"]["port"], "my-script")
        self.assertIn("Leere das Feld zuerst", self.messages[-1])
        self.backend.setScript("port", "")
        self.click(self.find("Transmission"))
        self.click(self.find("qBittorrent"))
        self.assertIn("listen_port", self.backend.appConfig["scripts"]["port"], "one template replaces another")
        old_ones = [p["old"] for p in evaluate(self.find("qBittorrent"), "page.presets").toVariant() if "old" in p]
        self.assertEqual(len(old_ones), 2)
        for old in old_ones:
            self.backend.setScript("port", old)
            self.assertTrue(self.shows("älteren Vorlage"))
            self.assertEqual(self.shows("Achtung"), "curl" in old, "it needs an open qBittorrent as well")
            self.click(self.find("Transmission"))
            self.assertNotEqual(self.backend.appConfig["scripts"]["port"], old)
            self.assertFalse(self.shows("älteren Vorlage"))

    def shows(self, text):
        return any(text in (o.property("text") or "") for o in shown_items(self.win.contentItem()))

    def test_the_template_that_needs_an_open_qbittorrent_warns(self):
        self.addCleanup(self.backend.setScript, "port", "")
        self.open_settings("automation")
        self.tab_to("qBittorrent")
        self.key(Key.Key_Space)
        self.assertTrue(self.shows("qbittorrent-password"))
        self.assertFalse(self.shows("Achtung"))
        self.key(Key.Key_Tab, Key.Key_Space)
        self.assertTrue(self.shows("Achtung"))

    @unittest.skipUnless(shutil.which("curl"), "curl is not installed")
    def test_the_qbittorrent_templates_notice_a_refusal(self):
        self.open_settings("automation")
        with_password, without, transmission = [
            p["command"] for p in evaluate(self.find("qBittorrent"), "page.presets").toVariant()]
        server = http.server.HTTPServer(("127.0.0.1", 0), FakeQBittorrent)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        FakeQBittorrent.password = "made up & odd=ä"
        with tempfile.TemporaryDirectory() as home:
            def run(command, port="4711"):
                FakeQBittorrent.port = 0
                command = command.replace("localhost:8080", f"localhost:{server.server_port}")
                env = {"PATH": f"{home}:{os.environ['PATH']}", "HOME": home, "APVC_PORT": port,
                       "http_proxy": "http://127.0.0.1:9"}           # must not get the password
                done = subprocess.run(["/bin/sh", "-c", command], env=env, capture_output=True, text=True, timeout=30)
                self.output = done.stderr
                return done.returncode == 0, FakeQBittorrent.port

            file = Path(home, ".config", "qbittorrent-password")
            self.assertEqual(run(with_password), (False, 0), "no file")
            self.assertRegex(self.output, r"^.*qbittorrent-password.*\n$", "the reason, and nothing after it")
            file.parent.mkdir()
            file.write_text(FakeQBittorrent.password + "\n")      # editors end the line
            self.assertEqual(run(with_password), (True, 4711))
            self.assertEqual(run(with_password, port=""), (False, 0))
            self.assertRegex(self.output, r"^.*APVC_PORT.*\n$")
            file.write_text("wrong")
            self.assertEqual(run(with_password), (False, 0))
            self.assertEqual(run(without), (False, 0))
            FakeQBittorrent.open = True
            self.assertEqual(run(without), (True, 4711))
            self.assertEqual(run(without, port=""), (False, 0))
            remote = Path(home, "transmission-remote")           # looks at http_proxy and no_proxy as curl does
            remote.write_text("""#!/bin/sh
                curl -fsS -d "json={\\"listen_port\\":$2}" http://localhost:%d/api/v2/app/setPreferences""" % server.server_port)
            remote.chmod(0o755)
            self.assertEqual(run(transmission), (True, 4711))

    # ---- the window ----

    def test_small_windows_cut_no_message(self):
        self.win.setWidth(900)
        self.win.setHeight(600)
        for status in ({"state": "error", "error": "Zu viele Geräte gleichzeitig verbunden. Trenne eins und versuch es erneut."},
                       {"state": "disconnected", "pausedUntil": time.time() * 1000 + 600_000},
                       {"state": "disconnected", "pausedUntil": 0}):
            self.backend.update_status(**status)
            self.draw()
            self.assertEqual(self.cut_texts(), [])

    def test_the_name_of_an_open_network_is_shown_in_full(self):
        self.win.setWidth(900)
        self.win.setHeight(600)
        name = "Hotel Goldene Aussicht Gastnetz5"       # no network name is longer
        self.addCleanup(self.backend.set_fake_wifi, *(self.backend.wifi[k] for k in ("ssid", "security")))
        self.backend.set_fake_wifi(name, "")
        self.draw()
        self.assertTrue(any(name in (o.property("text") or "") for o in shown_items(self.win.contentItem())))
        self.assertEqual(self.cut_texts(), [])

    def test_a_profile_shows_all_its_settings(self):
        self.sidebar.setProperty("tab", 3)
        self.draw()
        shown = [o.property("text") or "" for o in shown_items(self.sidebar)]
        self.assertTrue(any(text.endswith("NetShield: alles") for text in shown), shown)
        self.assertEqual(self.cut_texts(self.sidebar), [])

    def test_a_long_text_stays_in_its_button(self):
        self.sidebar.setProperty("feature", "streaming")
        self.sidebar.setProperty("secureCore", True)
        self.sidebar.setProperty("openCode", "CH")
        self.draw()
        button = self.find("Schnellsten Secure-Core-Streaming-Server")
        label = next(o for o in shown_items(button) if o.property("text") == button.property("text") and o is not button)
        end = label.mapToItem(button, QPointF(label.property("paintedWidth"), 0)).x()
        self.assertLessEqual(end, button.width() - button.property("rightPadding") + 1)
        self.assertFalse(label.property("truncated"))

    def test_wide_letters_stay_in_their_box(self):
        """Every system has its own font."""
        def widen(start, root):
            text = next(o for o in shown_items(root) if (o.property("text") or "").startswith(start))
            evaluate(text, "font.letterSpacing = 4")
            self.addCleanup(evaluate, text, "font.letterSpacing = 0")
            self.draw()
            box = text.parentItem()
            while not box.inherits("QQuickRectangle"):
                box = box.parentItem()
            place = text.mapToItem(box, QPointF(0, 0))
            self.assertGreaterEqual(place.x(), 0)
            self.assertGreaterEqual(place.y(), 0)
            self.assertLessEqual(place.x() + text.property("paintedWidth"), box.width())
            self.assertLessEqual(place.y() + text.property("paintedHeight"), box.height())

        self.connect_to("CH#5")
        self.backend.update_status(forwardedPort=51234)
        self.open_settings("automation")
        widen("Trage ihn", self.settings.property("contentItem"))
        self.addCleanup(self.backend.update_account, phase="ready")
        self.backend.update_account(phase="twofa")
        self.draw()
        widen("Gib den Code", self.win.contentItem())

    def test_a_disabled_button_looks_disabled(self):
        """Its icon too: buttons with nothing else have no background."""
        self.addCleanup(self.backend.setScript, "connect", "")
        self.backend.setScript("connect", "true")
        self.open_settings("automation")
        runs = [o for o in shown_items(self.settings.property("contentItem")) if spoken(o) == "Jetzt testweise ausführen"]
        self.assertEqual({o.isEnabled() for o in runs}, {True, False})
        for run in runs:
            opacity = run.opacity() * run.property("contentItem").opacity()
            self.assertEqual(opacity == 1, run.isEnabled())

    def test_a_long_error_stays_on_its_page(self):
        self.addCleanup(self.backend.update_leak_test, [])
        self.backend.update_leak_test([], error="Something went wrong here. " * 8)
        self.open_settings("leak")
        page = [o for o in shown_items(self.settings.property("contentItem")) if o.inherits("QQuickText")]
        self.assertTrue(any("went wrong" in o.property("text") for o in page))
        for o in page:
            self.assertLess(o.mapToScene(QPointF(0, 0)).x() + o.property("paintedWidth"), self.win.width(), o.property("text"))

    def test_saving_the_problem_report_is_answered_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder, "x" * 200))
            self.backend.exportReport(path)
            self.backend.exportReport(folder)             # not a file
        settle()
        self.assertEqual(len(self.messages), 2)
        self.assertIn(path, self.messages[0])
        self.assertTrue(self.messages[1].startswith("Konnte nicht speichern"))
        evaluate(self.win, f"toast.show('info', {self.messages[0]!r})")
        self.assertLess(evaluate(self.win, "toastText.paintedWidth"), self.win.width() - 100)

    def test_two_answers_to_one_click_are_both_shown(self):
        evaluate(self.win, "toast.since = 0")          # what an earlier test has shown is over
        for key, value in (("netShield", self.backend.settings["netShield"]), ("customDnsServers", [])):
            self.addCleanup(self.service.save_setting, key, value)
        for key, value in (("netShield", 0), ("customDnsServers", ["9.9.9.9"]), ("customDnsEnabled", True)):
            self.service.save_setting(key, value)
        profile = {"id": "x", "name": "X", "country": "CH", "feature": "", "secureCore": False,
                   "protocol": "protun-gone", "netShield": 2, "portForwarding": None}
        self.service.connect_profile(profile)
        self.assertTrue(wait_for(lambda: len(self.messages) == 2))
        self.assertEqual(evaluate(self.win, "toast.text").split("\n"), self.messages)
        self.assertEqual(evaluate(self.win, "toast.kind"), "info")
        for kind in ("error", "info", "info"):
            self.backend.notify(f"{kind} text", kind)
        self.draw()
        self.assertEqual(evaluate(self.win, "toast.text").split("\n"), [self.messages[1], "error text", "info text"])
        self.assertEqual(evaluate(self.win, "toast.kind"), "error")
        evaluate(self.win, "toast.since -= 1000")
        self.backend.notify("later")
        self.draw()
        self.assertEqual(evaluate(self.win, "[toast.kind, toast.text].join()"), "info,later")

    def test_a_network_rule_shows_what_it_does(self):
        self.win.setWidth(900)
        self.win.setHeight(600)
        self.backend.addNetworkRule("mobile", "Hotel Goldene Aussicht Gastnetz", "connect", "")
        self.addCleanup(lambda: [self.backend.deleteNetworkRule(r["id"]) for r in self.backend.appConfig["networkRules"]])
        self.open_settings("networks")
        action = next(o for o in items(self.settings.property("contentItem")) if spoken(o) == "Dann")
        action.setProperty("currentIndex", 1)                    # a profile, with a second box for which one
        self.addCleanup(action.setProperty, "currentIndex", 0)
        self.draw()
        self.assertEqual(self.cut_texts(self.settings.property("contentItem")), [])

    def test_details_do_not_run_into_each_other(self):
        self.connect_to("CH#5")
        ports = "UDP 443, 88, 1224, 51820, 500, 4500, TCP 443"
        dialog = self.win.findChild(QObject, "detailsDialog")
        with mock.patch.object(self.service, "connection_details", lambda: {"ports": ports, "entryIp": "198.51.100.75"}):
            QMetaObject.invokeMethod(dialog, "open")
            self.draw()
        text = {o.property("text"): o for o in shown_items(self.win.contentItem())}
        end = text[ports].mapToScene(QPoint(0, 0)).x() + text[ports].property("contentWidth")
        self.assertLess(end, text["198.51.100.75"].mapToScene(QPoint(0, 0)).x())
        self.close(dialog)

    def test_showing_the_window_keeps_it_maximised(self):
        self.addCleanup(self.win.showNormal)
        for state in (QQuickWindow.Visibility.Maximized, QQuickWindow.Visibility.FullScreen):
            self.win.setVisibility(state)
            self.backend.requestShowWindow()
            self.assertEqual(self.win.visibility(), state)
            self.win.hide()
            self.backend.requestShowWindow()
            self.assertEqual(self.win.visibility(), state)
            self.win.showMinimized()
            self.backend.requestShowWindow()
            self.assertEqual(self.win.visibility(), state)


if __name__ == "__main__":
    unittest.main()
