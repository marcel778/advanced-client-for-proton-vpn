# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Files the app writes: private permissions, damaged files, a safe single-instance lock."""
import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests import helpers  # noqa: F401  (project path)
from tunnel import config, files, single
from tunnel.backend import Backend
from tunnel.config import DEFAULTS, AppConfig
from tunnel.demo_service import DemoService
from tunnel.history import History
from tunnel.latency import LatencyStore
from tunnel.naming import APP_ID


def mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class ConfigFileTest(unittest.TestCase):
    def test_existing_file_becomes_private(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            path.write_text("{}")
            os.chmod(path, 0o644)
            AppConfig(path=path).set("rotateMinutes", 5)
            self.assertEqual(mode_of(path), 0o600)
            self.assertEqual(json.loads(path.read_text())["rotateMinutes"], 5)

    def test_a_saved_shortcut_with_shift_alone_is_not_used(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            for combo, used in ((0x02000000 | 0x41, DEFAULTS["shortcut"]), (0x01000038, 0x01000038)):      # Shift+A, F9
                path.write_text(json.dumps({"shortcut": combo}))
                settings = AppConfig(path=path)
                self.assertEqual((settings.get("shortcut"), settings.rescue()), (used, None), "and the file is not damaged")

    def test_new_folder_is_private(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "new" / "deeper" / "config.json"
            AppConfig(path=path).set("rotateMinutes", 1)
            self.assertEqual(mode_of(path.parent), 0o700)


class SettingsTest(unittest.TestCase):
    """What the settings accept, and how the lists in them change."""
    RULE = {"id": "r", "kind": "wifi", "name": "Home", "action": "none", "target": ""}
    PROFILE = {"id": "p", "name": "P", "icon": "", "country": "", "feature": "", "protocol": "", "netShield": -1}
    PAUSE = {"until": 5.0, "server": "DE#1", "country": "DE", "kind": "tor"}

    def test_values(self):
        good = {"rotateMinutes": (0, 5, 5.0, 2 ** 31 - 1), "fastestBy": ("proton", "latency"), "closeToTray": (False, True),
                "homeOf": ("", "DE"), "pause": ({}, self.PAUSE, {k: v for k, v in self.PAUSE.items() if k != "kind"},
                                                {**self.PAUSE, "kind": "secureCore"}),
                "favorites": ([], ["DE"]), "fromNewerVersion": (None, 5),
                "networkRules": [[self.RULE], [{**self.RULE, "kind": "ethernet", "open": True, "target": None}],
                                 [{**self.RULE, "kind": "mobile", "action": action} for action in ("connect", "profile", "list")]],
                "profiles": [[self.PROFILE], [{"id": "p", "name": "P"}]],
                "serverLists": [[{"id": "l", "name": "L", "entries": []}]]}
        bad = {"rotateMinutes": (-1, 2 ** 31, "5", True, None, float("nan")), "fastestBy": ("", "speed", 5), "closeToTray": (0, "no"),
               "homeOf": (None, 5), "pause": ([], {"until": 5}, {**self.PAUSE, "until": 0}, {**self.PAUSE, "until": "5"},
                                              {**self.PAUSE, "server": None}, {**self.PAUSE, "country": 5}, {**self.PAUSE, "kind": "p2p"}),
               "favorites": ("DE", {})}
        for key, values in good.items():
            for value in values:
                with self.subTest(key, value=value):
                    self.assertEqual(config._clean(key, value), value)
        for key, values in bad.items():
            for value in values:
                with self.subTest(key, value=value):
                    self.assertIsNone(config._clean(key, value))

    def test_entries(self):
        for key, entry, changes in (
                ("networkRules", self.RULE, ({"id": 5}, {"name": None}, {"kind": "vpn"}, {"action": ""}, {"open": 1}, {"target": 5})),
                ("profiles", self.PROFILE, ({"id": None}, {"name": 5}, {"icon": 5}, {"country": 5}, {"feature": []}, {"protocol": 5},
                                            {"netShield": None}, {"netShield": "1"})),
                ("serverLists", {"id": "l", "name": "L", "entries": ["DE"]}, ({"icon": 5}, {"entries": None}, {"entries": "DE"},
                                                                              {"entries": ["DE", 5]}))):
            bad = [{**entry, **change} for change in changes]
            for one in [*bad, 5, [], None]:
                with self.subTest(key, one=one):
                    self.assertEqual(config._clean(key, [entry, one, entry]), [entry, entry])
        self.assertEqual(config._clean("trustedNetworks", ["a", 5, None, "b"]), ["a", "b"])
        self.assertEqual(config._clean("scripts", {"connect": "true", "drop": None, "port": 5}), {"connect": "true"})

    def test_shortcuts_that_take_letters(self):
        shift, ctrl, alt, meta, f9 = 0x02000000, 0x04000000, 0x08000000, 0x10000000, 0x01000038
        for combo, taken in ((0x41, True), (shift | 0x41, True), (ctrl | 0x41, False), (alt | 0x41, False), (meta | shift | 0x41, False),
                             (f9, False), (shift | f9, False), (0x01000000, False), (DEFAULTS["shortcut"], False)):
            self.assertEqual(config.takes_letters(combo), taken, hex(combo))

    def test_lists(self):
        settings = AppConfig(path=None)
        first = settings.get("profiles")[0]
        settings.save_profile({**first, "name": "New name"})
        settings.save_profile({"id": "mine", "name": "Mine"})
        self.assertEqual([p["name"] for p in settings.get("profiles")], ["New name", "Torrent", "Maximaler Schutz", "Mine"])
        settings.delete_profile("p2p")
        self.assertEqual([p["id"] for p in settings.get("profiles")], [first["id"], "secure-core", "mine"])
        self.assertEqual(DEFAULTS["profiles"][0], first, "the default settings stay as they are")
        for code in ("CH", "FR", "DE", "US", "DE", "SE", "NL"):
            settings.add_recent(code)
        self.assertEqual(settings.get("recents"), ["NL", "SE", "DE", "US", "FR"])
        self.assertEqual([settings.toggle_favorite(code) for code in ("DE", "CH", "DE")], [["DE"], ["DE", "CH"], ["CH"]])
        self.assertIsNone(settings.get("unknown"))

    def test_every_change_is_saved(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            settings = AppConfig(path=path)
            for change in (lambda: settings.save_profile({"id": "mine", "name": "Mine"}), lambda: settings.delete_profile("p2p"),
                           lambda: settings.add_recent("DE"), lambda: settings.toggle_favorite("CH")):
                path.unlink(missing_ok=True)
                change()
                self.assertEqual(AppConfig(path=path)._data, settings._data)
            self.assertTrue(settings.set("language", "fr"))
            with mock.patch.object(os, "fsync", side_effect=OSError), self.assertLogs("tunnel.config", "WARNING"):
                self.assertFalse(settings.set("language", "es"))
            self.assertEqual(AppConfig(path=path).get("language"), "fr")

    def test_a_damaged_file_that_cannot_be_kept(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            path.write_text("{")
            settings = AppConfig(path=path)
            with mock.patch.object(config, "set_aside", side_effect=OSError), self.assertLogs("tunnel.config", "WARNING"):
                self.assertIsNone(settings.rescue())
            self.assertIsNone(settings.rescue(), "once is enough")
            self.assertEqual(path.read_text(), "{")


class PrivateFilesTest(unittest.TestCase):
    """History, speed tests and ping results say when and where somebody used the VPN."""

    def test_new_files_are_private(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "data"
            history = History(path=folder / "history.json")
            history.save()
            history.add_speedtest({"time": 1})
            LatencyStore(path=folder / "latency.json").save()
            self.assertEqual({p.name: mode_of(p) for p in folder.iterdir()},
                             {"history.json": 0o600, "speedtests.json": 0o600, "latency.json": 0o600})
            self.assertEqual(mode_of(folder), 0o700)

    def test_files_of_older_versions_become_private_at_the_start(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / APP_ID
            folder.mkdir(mode=0o755)
            for name, text in (("history.json", "[]"), ("speedtests.json", "[]"), ("latency.json", "{}")):
                (folder / name).write_text(text)
                os.chmod(folder / name, 0o644)
            History(path=folder / "history.json")
            LatencyStore(path=folder / "latency.json")
            self.assertEqual({mode_of(p) for p in folder.iterdir()}, {0o600})
            self.assertEqual(mode_of(folder), 0o700)

    def test_a_folder_that_is_not_the_apps_stays_open(self):
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o755)
            path = Path(d) / "history.json"
            path.write_text("[]")
            self.assertEqual(files.read_json(path, list), [])
            self.assertEqual((mode_of(d), mode_of(path)), (0o755, 0o600))
            with mock.patch.object(Path, "chmod", side_effect=PermissionError):
                self.assertEqual(files.read_json(path, list), [], "a file of somebody else can be read all the same")

    def test_what_an_interrupted_write_has_left_does_no_harm(self):
        with tempfile.TemporaryDirectory() as d:
            path, left, victim = Path(d, "history.json"), Path(d, "history.tmp"), Path(d, "victim")
            left.write_text("half of")
            os.chmod(left, 0o644)
            before = []

            def on_disk(fd):
                before.append((os.fstat(fd).st_size, stat.S_IMODE(os.fstat(fd).st_mode), path.exists()))
            with mock.patch.object(os, "fsync", on_disk):
                files.write_private(path, "new")
            self.assertEqual(before, [(3, 0o600, False)], "all of it is on the disk before it takes the name")
            victim.write_text("x")
            left.symlink_to(victim)
            with self.assertRaises(OSError):
                files.write_private(path, "newer")
            self.assertEqual((victim.read_text(), path.read_text(), left.is_symlink()), ("x", "new", False))

    def test_the_reason_of_a_failed_write_is_kept(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(os, "open", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                files.write_private(Path(d) / "history.json", "new")

    def test_failed_write_keeps_the_old_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "history.json"
            files.write_private(path, "old")
            with mock.patch.object(os, "fsync", side_effect=OSError(28, "No space left on device")):
                with self.assertRaises(OSError):
                    files.write_private(path, "new")
            self.assertEqual([p.name for p in Path(d).iterdir()], ["history.json"])
            self.assertEqual(path.read_text(), "old")


class DamagedFilesTest(unittest.TestCase):
    RULE = {"id": "r", "kind": "wifi", "name": "Cafe", "action": "connect", "target": ""}

    def setUp(self):
        helpers.qt_app()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.json"
        self.kept = Path(folder.name) / "config.damaged.json"

    def start(self):
        """Starts the app's backend with the settings file; returns it and what it tells the user."""
        service = DemoService()
        self.addCleanup(service.shutdown)
        backend = Backend(service, config=AppConfig(path=self.path), latency=LatencyStore(path=None),
                          history=History(path=self.path.with_name("history.json")))
        messages = []
        backend.message.connect(lambda kind, text: messages.append(text))
        with mock.patch("tunnel.dbus_api.DBusApi"), mock.patch.object(backend._wifi, "start"), \
                mock.patch("tunnel.desktop.refresh_installed"):
            backend.start_system_integration(shortcut=False)
        return backend, messages

    def test_the_first_start_finds_nothing_damaged(self):
        self.assertIsNone(files.read_json(self.path, dict))
        self.assertEqual(self.start()[1], [])

    def test_unreadable_settings_are_kept_and_told_once(self):
        for damaged in (b'{"wifiMode": "connect",}', b"", b"[]", b"\x00" * 40, b"\xff\xfe{", b"[" * 200_000):
            with self.subTest(damaged[:30]):
                self.path.write_bytes(damaged)
                backend, messages = self.start()
                self.assertEqual(self.kept.read_bytes(), damaged)
                self.assertEqual(backend.config_value("wifiMode"), DEFAULTS["wifiMode"])
                self.assertEqual([str(self.kept) in m for m in messages], [True])
                backend.setAppConfig("rotateMinutes", 15)
                self.assertEqual(self.start()[1], [], "only once")

    def test_apvc_leaves_a_damaged_file_to_the_app(self):
        self.path.write_text("{")
        self.assertEqual(AppConfig(path=self.path).get("language"), "en")
        self.assertEqual(self.path.read_text(), "{")

    def test_one_bad_entry_costs_only_itself(self):
        profile = {**DEFAULTS["profiles"][0], "id": "mine"}
        settings = {"wifiMode": "connect", "fromNewerVersion": [1], "shortcut": 2 ** 40, "rotateMinutes": 15,
                    "networkRules": [self.RULE, {**self.RULE, "kind": "avian"}, 5], "pause": {"until": "soon"},
                    "profiles": [profile, {**profile, "icon": 5}, {**profile, "netShield": "x"}],
                    "serverLists": [{"id": "l", "name": "L", "entries": ["DE"]}, {"id": "l", "name": "L"}],
                    "trustedNetworks": ["Home", None], "scripts": {"connect": "true", "drop": 1}}
        self.path.write_text(json.dumps(settings))
        backend, messages = self.start()
        self.assertEqual(len(messages), 1)
        self.assertEqual(json.loads(self.kept.read_text()), settings)
        for config in (backend._config, AppConfig(path=self.path)):
            self.assertEqual({k: config.get(k) for k in settings}, {
                **settings, "shortcut": DEFAULTS["shortcut"], "networkRules": [self.RULE], "pause": {},
                "profiles": [profile],
                "serverLists": settings["serverLists"][:1], "trustedNetworks": ["Home"],
                "scripts": {"connect": "true", "disconnect": "", "drop": "", "port": ""}})

    def test_full_disk_does_not_cost_the_readable_settings(self):
        text = json.dumps({"wifiMode": "connect", "networkRules": [self.RULE, 5]})
        self.path.write_text(text)
        with mock.patch.object(os, "fsync", side_effect=OSError(28, "No space left on device")):
            with mock.patch.object(os, "link", side_effect=OSError):       # not every file system can do that
                self.start()
            self.kept.replace(self.path)
            self.start()
        self.assertEqual((self.path.read_text(), self.kept.read_text()), (text, text))
        backend, messages = self.start()       # there is space again
        self.assertEqual((backend.config_value("wifiMode"), len(messages)), ("connect", 1))
        self.assertEqual(json.loads(self.path.read_text())["networkRules"], [self.RULE])
        self.assertEqual(self.kept.read_text(), text)

    def test_what_the_app_saves_is_accepted(self):
        backend, _ = self.start()
        backend.saveProfile({"name": "A", "country": "DE", "feature": "p2p", "netShield": 2.0, "portForwarding": None})
        backend.saveServerList({"name": "L", "entries": ["de"]})
        backend.addNetworkRule("mobile", "", "list", "x")
        backend.set_fake_wifi("Cafe", "")
        backend.addNetworkRule("wifi", "Cafe", "none", "")
        backend.trustCurrentNetwork()
        backend.keepPlainSignIn()
        backend._status["state"] = "connecting"
        with mock.patch.object(backend._service, "disconnect"):
            backend.automation.pause(5)
        backend.setAppConfig("rotateMinutes", 15.0)
        backend.setAppConfig("homeOf", "DE")
        saved = json.loads(self.path.read_text())
        self.assertTrue(saved["pause"] and saved["trustedOpen"] and saved["keepPlainSignIn"])
        self.assertTrue(saved["networkRules"][-1]["open"])
        self.assertEqual(self.start()[1], [])
        self.assertEqual(json.loads(self.path.read_text()), saved)

    def test_unreadable_history_is_kept(self):
        for name in ("history", "speedtests"):
            self.path.with_name(name + ".json").write_text('[{"start": 1')
        _, messages = self.start()
        self.assertEqual(len(messages), 1)
        for name in ("history", "speedtests"):
            kept = self.path.with_name(name + ".damaged.json")
            self.assertEqual(kept.read_text(), '[{"start": 1')
            self.assertIn(str(kept), messages[0])

    def test_odd_ping_results_are_ignored(self):
        path = self.path.with_name("latency.json")
        good = {"time": time.time() - 60, "network": "n", "servers": {"DE#1": 9.5, "DE#2": None}, "countries": {"DE": 9.5}}
        for change, fresh in (({}, True), ({"countries": []}, False), ({"time": float("inf")}, False),
                              ({"time": time.time() + 9e9}, False), ({"servers": 5}, False),
                              ({"servers": {"DE#1": 10 ** 400, "DE#2": "x"}}, True)):
            with self.subTest(str(change)[:50]):
                path.write_text(json.dumps({**good, **change}))
                store = LatencyStore(path=path)
                self.assertEqual(store.fresh, fresh)
                self.assertTrue(all(v is None or v == 9.5 for v in store.servers.values()))


class SingleInstanceTest(unittest.TestCase):
    NAME = "test.bus.Name"

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        env = {k: v for k, v in os.environ.items() if k != "XDG_RUNTIME_DIR"}
        env["XDG_CACHE_HOME"] = self.dir.name
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_lock_without_runtime_dir(self):
        lock = single.acquire(self.NAME)
        self.assertIsInstance(lock, int)
        self.addCleanup(os.close, lock)
        path = single._lock_path(self.NAME)
        self.assertTrue(str(path).startswith(self.dir.name))
        self.assertEqual(mode_of(path.parent), 0o700)
        self.assertIsNone(single.acquire(self.NAME), "second instance is blocked")

    def test_relative_cache_dir_is_ignored(self):
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "relative", "HOME": self.dir.name}):
            self.assertTrue(str(single.private_dir()).startswith(self.dir.name))

    def test_symlink_is_not_followed(self):
        os.close(single.acquire(self.NAME))
        path = single._lock_path(self.NAME)
        os.unlink(path)
        target = Path(self.dir.name) / "victim"
        target.write_text("x")
        os.symlink(target, path)
        self.assertEqual(single.acquire(self.NAME), single.NO_LOCK)
        self.assertEqual(target.read_text(), "x")

    def test_shared_runtime_dir_is_ignored(self):
        os.environ["XDG_RUNTIME_DIR"] = "/tmp"
        self.assertTrue(str(single.private_dir()).startswith(self.dir.name))

