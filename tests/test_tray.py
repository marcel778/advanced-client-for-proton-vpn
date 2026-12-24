# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The tray menu: its entries, and that rebuilding it does not pile anything up."""
import json
import unittest
from unittest import mock

from tests.helpers import qt_app
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from tunnel import i18n
from tunnel.app import Tray
from tunnel.backend import Backend
from tunnel.cli import format_status
from tunnel.config import AppConfig
from tunnel.dbus_api import DBusApi, status_json
from tunnel.demo_service import DemoService
from tunnel.history import History
from tunnel.latency import LatencyStore
from tunnel.routes import DIVERTED_ADVICE
from tunnel.states import shown_state, state_label


class TrayTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        service = DemoService()
        self.addCleanup(service.shutdown)
        cfg = AppConfig(path=None)
        cfg.set("language", "de")
        cfg.set("profiles", [{"id": f"p{i}", "name": f"Profil {i}"} for i in range(8)])
        cfg.set("serverLists", [{"id": f"l{i}", "name": f"Liste {i}", "entries": ["DE"]} for i in range(8)])
        self.backend = Backend(service, config=cfg, history=History(path=None), latency=LatencyStore(path=None))
        self.backend._wifi.stop()          # no real nmcli here
        self.backend.apply_language()
        self.addCleanup(i18n.set_language, "de")
        self.tray = Tray(self.backend)
        self.addCleanup(self.tray._tray.hide)

    @staticmethod
    def texts(menu):
        return [a.text() for a in menu.actions() if not a.isSeparator()]

    def test_refreshing_keeps_the_number_of_objects(self):
        def refresh(times):
            for i in range(times):
                state = ("connected", "connecting", "error", "disconnected")[i % 4]
                self.backend.update_status(state=state, server="CH#4", countryCode="CH")
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            return len(self.tray._menu.findChildren(QObject))
        before = refresh(4)
        self.assertEqual(refresh(200), before)

    def test_every_state_has_its_words(self):
        for status, text in (({"state": "connecting"}, "Verbinde …"), ({"state": "disconnecting"}, "Trenne …"),
                             ({"state": "disconnected"}, "Nicht geschützt"),
                             ({"state": "disconnected", "pausedUntil": 9e12}, "Pausiert"),
                             ({"state": "connected", "reconnectAt": 1}, "Geschützt"),
                             ({"state": "error"}, "Fehler"),
                             ({"state": "error", "reconnectAt": 1}, "Unterbrochen, verbinde neu …")):
            self.assertEqual(state_label(shown_state(status), ""), text, status)

    def test_diverted_traffic_is_no_full_protection(self):
        messages = []
        self.backend.message.connect(lambda kind, text: messages.append((kind, text)))
        self.backend.update_status(state="connected", server="CH#4", countryCode="CH", ip="192.0.2.4")
        self.assertEqual(self.texts(self.tray._menu)[0], "Geschützt · CH#4")
        self.backend._leak = {**self.backend._leak, "checks": [{"id": "ip", "result": "ok"}]}
        for ranges in (["8.0.0.0/7"], ["8.0.0.0/7", "2000::/3"]):
            self.backend.update_status(diverted=ranges)
        self.assertEqual(self.texts(self.tray._menu)[0], "Nicht vollständig geschützt · CH#4")
        self.assertEqual(self.backend.leakTest["checks"], [])
        (kind, text), = messages
        self.assertEqual(kind, "warning")
        self.assertIn(DIVERTED_ADVICE, text)

        status = json.loads(status_json(self.backend))
        self.assertEqual((status["state"], status["diverted"]), ("connected", ["8.0.0.0/7", "2000::/3"]))
        self.assertTrue(format_status(status).startswith("Nicht vollständig geschützt"))
        self.assertIn(DIVERTED_ADVICE, format_status(status))
        self.assertEqual(format_status(status, short=True), "VPN: Nicht vollständig geschützt · CH#4")
        self.backend.update_account(phase="ready")
        with mock.patch("tunnel.dbus_api.is_enabled", return_value=True):
            self.assertIn("Nicht vollständig geschützt", str(DBusApi(self.backend)._match("vpn")))

        self.backend.update_status(diverted=[])
        self.assertTrue(format_status(json.loads(status_json(self.backend))).startswith("Geschützt"))

    def test_the_line_with_the_address(self):
        self.backend.update_status(state="connected", server="CH#4", ip="192.0.2.4", ipFromServer=True)
        status = json.loads(status_json(self.backend))
        self.assertIn("IP laut Server 192.0.2.4", format_status(status))
        self.backend.update_status(ip="192.0.2.5", ipFromServer=False)
        status = json.loads(status_json(self.backend))
        self.assertEqual((status["ip"], status["ipFromServer"]), ("192.0.2.5", False))
        self.assertIn("\nIP 192.0.2.5", format_status(status))

    def test_only_chosen_apps_are_protected(self):
        self.backend.update_split_tunneling(
            {"available": True, "enabled": True, "mode": "include", "apps": ["/usr/bin/vlc"]})
        self.backend.update_settings({"killSwitch": 1})
        self.backend.update_status(state="connected", server="CH#4", protocolId="wireguard")
        self.assertEqual(self.texts(self.tray._menu)[0], "Geschützt · CH#4")
        self.backend.update_settings({"killSwitch": 0})
        self.assertEqual(self.texts(self.tray._menu)[0], "Nur ausgewählte Apps geschützt · CH#4")
        status = json.loads(status_json(self.backend))
        self.assertEqual((status["state"], status["coverage"]), ("connected", "chosen"))
        for short in (False, True):
            self.assertIn("Nur ausgewählte Apps geschützt", format_status(status, short))
        self.backend.update_account(phase="ready")
        with mock.patch("tunnel.dbus_api.is_enabled", return_value=True):
            self.assertIn("Nur ausgewählte Apps geschützt", str(DBusApi(self.backend)._match("vpn")))
        self.backend.update_settings({"killSwitch": 1, "killSwitchInForce": 0})
        self.assertEqual(self.backend.coverage, "chosen", "Proton's app has switched it on for the next connection")
        self.backend.update_status(diverted=["8.0.0.0/7"])
        self.assertEqual(self.backend.coverage, "diverted", "the user has not chosen this")

    def test_the_app_still_runs_in_the_version_before_an_update(self):
        for state, line, short in (("connected", "Geschützt · CH#4", "VPN CH#4 · 192.0.2.4"),
                                   ("error", "Fehler · CH#4", "VPN: Fehler · CH#4"),
                                   ("disconnected", "Nicht geschützt", "VPN: Nicht geschützt")):
            self.backend.update_status(state=state, server="CH#4", countryCode="CH", ip="192.0.2.4")
            status = json.loads(status_json(self.backend))
            for later in ("coverage", "diverted", "ipFromServer", "phase"):
                del status[later]
            self.assertEqual(format_status(status).splitlines()[0], line)
            self.assertEqual(format_status(status, short=True), short)

    def test_programs_hear_of_a_change_of_the_kill_switch(self):
        self.backend._dbus = mock.Mock()
        self.backend.update_settings({"killSwitch": 1})
        self.backend._dbus.status_changed.assert_not_called()
        self.backend.update_status(state="connected", server="CH#4")
        self.backend._dbus.reset_mock()
        self.backend.update_settings({"killSwitch": 0})
        self.backend._dbus.status_changed.assert_called_once()

    def test_entries_beyond_the_sixth_are_in_a_submenu(self):
        chosen = []
        with mock.patch.object(self.backend, "connectProfile", chosen.append), \
                mock.patch.object(self.backend, "connectList", chosen.append):
            self.tray.refresh()
        actions = self.tray._menu.actions()
        texts = [a.text() for a in actions]
        for title, name in (("Profile", "Profil"), ("Serverlisten", "Liste")):
            start = texts.index(title) + 1
            self.assertEqual(texts[start:start + 7], [f"{name} {i}" for i in range(6)] + ["Weitere"])
            more = actions[start + 6].menu()
            self.assertEqual(self.texts(more), [f"{name} 6", f"{name} 7"])
            actions[start + 1].trigger()
            more.actions()[1].trigger()
        self.assertEqual(chosen, ["p1", "p7", "l1", "l7"])

    def test_names_keep_their_ampersand_and_underscore(self):
        self.backend.saveProfile({"id": "p0", "name": "R&D_1 & Co"})
        # Qt's D-Bus menu turns the first single & into _ and drops the others, and shows __ as _
        self.assertIn("R&&D__1 & Co", self.texts(self.tray._menu))


if __name__ == "__main__":
    unittest.main()
