# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Profiles and server lists are found by name, in the terminal and by KRunner: each name leads to one of them."""
import contextlib
import io
import unittest
from unittest import mock

from tests.helpers import qt_app
from tunnel import cli, i18n
from tunnel.backend import Backend
from tunnel.config import AppConfig
from tunnel.dbus_api import DBusApi, Failed
from tunnel.demo_service import DemoService
from tunnel.history import History
from tunnel.latency import LatencyStore


class TargetTest(unittest.TestCase):
    def make(self, profiles=(), lists=()):
        qt_app()
        service = DemoService()
        self.addCleanup(service.shutdown)
        cfg = AppConfig(path=None)
        cfg.set("language", "de")
        cfg.set("profiles", list(profiles))
        cfg.set("serverLists", list(lists))
        b = Backend(service, config=cfg, history=History(path=None), latency=LatencyStore(path=None))
        b._wifi.stop()                     # no real nmcli here
        b.apply_language()
        self.addCleanup(i18n.set_language, "de")
        return b, DBusApi(b)

    def test_a_second_entry_of_the_same_name_gets_a_number(self):
        b, api = self.make()
        for name in ("Arbeit", "Arbeit", "arbeit", "Privat"):
            b.saveProfile({"name": name})
            b.saveServerList({"name": name, "entries": ["DE"]})
        for items, kind in ((b.profiles, "profile"), (b.serverLists, "list")):
            self.assertEqual([i["name"] for i in items], ["Arbeit", "Arbeit (2)", "arbeit (3)", "Privat"])
            self.assertEqual(api.resolve(f"{kind}:Arbeit (2)")[1], items[1]["id"])
        b.saveProfile(dict(b.profiles[1], feature="p2p"))
        self.assertEqual(b.profiles[1]["name"], "Arbeit (2)", "an entry keeps its own name")

    def test_names_that_exist_twice_already_are_ambiguous(self):
        twice = [{"id": "aa", "name": "Arbeit", "entries": ["DE"]}, {"id": "bb", "name": "Arbeit", "entries": ["CH"]}]
        _, api = self.make(twice, twice)
        for target in ("profil:arbeit", "liste:arbeit", "arbeit"):
            with self.assertRaises(Failed) as caught:
                api.resolve(target)
            self.assertIn("Arbeit (aa), Arbeit (bb)", str(caught.exception))
        self.assertEqual(api.resolve("liste:bb"), ("list", "bb", "Arbeit"))

    def test_the_list_of_countries_says_what_is_wrong_with_one(self):
        b, api = self.make()
        b.update_countries([{"code": code, "name": code, "load": load, "locked": load < 0, "maintenance": maintenance}
                            for code, load, maintenance in (("DE", 12, False), ("IS", -1, True), ("NO", -1, False))])
        out = io.StringIO()
        with mock.patch.object(cli, "call", lambda method, *args: getattr(api, "_m_" + method)(*args)), \
                mock.patch.object(cli, "set_language"), mock.patch.object(cli, "_end_quietly"), \
                contextlib.redirect_stdout(out):
            cli.main(["countries"])
        self.assertEqual(out.getvalue().splitlines(), ["DE  DE  12 %", "IS  IS (In Wartung)", "NO  NO (gesperrt)"])


if __name__ == "__main__":
    unittest.main()
