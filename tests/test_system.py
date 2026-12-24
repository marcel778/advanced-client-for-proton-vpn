# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The app and the rest of the computer: desktop entries, apvc and the D-Bus interface (on a
private bus), KRunner, the global shortcut, a second start."""
import io
import json
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import ROOT, qt_app, run_for, shorten_sleeps, wait_for
from tunnel import app, automation, cli, desktop, i18n, naming, shortcut, single
from tunnel.backend import Backend
from tunnel.config import AppConfig
from tunnel.dbus_api import XML, DBusApi, Failed
from tunnel.demo_service import DemoService
from tunnel.history import History
from tunnel.latency import LatencyStore

try:
    from gi.repository import Gio, GLib
except ImportError:
    Gio = GLib = None

NAME = "io.github.apvc.Test"
BUS_CONFIG = """<busconfig><type>session</type><listen>unix:dir={dir}</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*"/><allow receive_sender="*"/><allow own="*"/></policy></busconfig>"""


class TempHome(unittest.TestCase):
    """The user's folders in a temporary directory."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        patcher = mock.patch.dict(os.environ, {
            "HOME": str(self.tmp), "XDG_CONFIG_HOME": str(self.tmp / "config"),
            "XDG_DATA_HOME": str(self.tmp / "data"), "XDG_BIN_HOME": str(self.tmp / "bin")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def program_folder(self, name):
        """A copy of the app; desktop.py believes it runs from there."""
        folder = self.tmp / name
        if not folder.exists():
            (folder / "tunnel").mkdir(parents=True)
            for file in ("run.sh", "apvc", "tunnel/cli.py"):
                (folder / file).touch()
        for attr, file in (("RUN_SCRIPT", "run.sh"), ("CLI_SCRIPT", "apvc")):
            patcher = mock.patch.object(desktop, attr, folder / file)
            patcher.start()
            self.addCleanup(patcher.stop)
        return folder


class DesktopEntryTest(TempHome):
    KINDS = ("autostart", "menu", "cli")

    def enabled(self):
        return [kind for kind in self.KINDS if desktop.is_enabled(kind)]

    def test_moved_program_folder(self):
        old = self.program_folder("old")
        for kind in self.KINDS:
            desktop.set_enabled(kind, True)
        self.assertEqual(self.enabled(), list(self.KINDS))
        old.rename(self.tmp / "new place")
        self.program_folder("new place")
        self.assertEqual(self.enabled(), [], "they lead nowhere")
        desktop.refresh_installed()
        self.assertEqual(self.enabled(), list(self.KINDS))
        for kind in self.KINDS:
            desktop.set_enabled(kind, False)
        self.assertEqual(self.enabled(), [])
        self.assertFalse(desktop.cli_link().is_symlink())

    def test_command_of_a_moved_folder_can_be_switched(self):
        self.program_folder("old").rename(self.tmp / "new")
        for on in (True, False):
            desktop.cli_link().parent.mkdir(exist_ok=True)
            desktop.cli_link().unlink(missing_ok=True)
            desktop.cli_link().symlink_to(self.tmp / "old" / "apvc")
            self.program_folder("new")
            desktop.set_enabled("cli", on)
            self.assertEqual((desktop.is_enabled("cli"), desktop.cli_link().is_symlink()), (on, on))

    def test_what_belongs_to_others_stays(self):
        self.program_folder("one")
        for kind in self.KINDS:
            desktop.set_enabled(kind, True)
        edited = desktop.menu_file().read_text().replace("Icon=network-vpn", "Icon=my-icon")
        desktop.menu_file().write_text(edited)
        self.program_folder("two")
        desktop.refresh_installed()
        self.assertEqual(self.enabled(), [], "still those of the first copy")
        self.program_folder("one")
        self.assertEqual(self.enabled(), list(self.KINDS))
        self.assertEqual(desktop.menu_file().read_text(), edited)

        desktop.cli_link().unlink()
        desktop.cli_link().write_text("something else")
        with self.assertRaises(FileExistsError):
            desktop.set_enabled("cli", True)
        desktop.set_enabled("cli", False)
        self.assertEqual(desktop.cli_link().read_text(), "something else")

    def test_a_start_of_the_users_own_stays(self):
        folder = self.program_folder("app")
        entry = desktop.autostart_file()
        for command, on in ((f'sh -c "sleep 15; {folder}/run.sh"', True),       # keyrings and networks come late
                            (f'/bin/sh -c "{folder}/wait.sh; {folder}/run.sh"', True),
                            (f"env LANG=C {folder}/run.sh --hidden", True), (f'sh -c "cd {folder} && ./run.sh"', True),
                            ('sh -c "sleep 15; ~/app/run.sh"', True), ('sh -c "sleep 15; ~/other/run.sh"', False),
                            (f'sh -c "cd {folder}2 && ./run.sh"', False),
                            (f'sh -c "sleep 15; {self.tmp}/gone/run.sh"', False),
                            (f'sh -c "/mnt{folder}/run.sh"', False), (f'sh -c "{folder}/run.sh.old"', False)):
            with self.subTest(command=command):
                desktop.set_enabled("autostart", True)
                own = entry.read_text().replace(f"Exec={folder}/run.sh --hidden", "Exec = " + command)
                self.assertIn(command, own)
                entry.write_text(own)
                self.assertEqual(desktop.is_enabled("autostart"), on)
                desktop.refresh_installed()
                self.assertEqual(entry.read_text(), own)

    def test_the_installer_keeps_an_edited_menu_entry(self):
        self.program_folder("app")
        code = re.search(r'-c "(from tunnel import desktop[^"]*)"', (ROOT / "install.sh").read_text())[1]
        exec(code, {})                     # pylint: disable=exec-used
        self.assertTrue(desktop.is_enabled("menu"))
        edited = desktop.menu_file().read_text().replace("Icon=network-vpn", "Icon=my-icon")
        desktop.menu_file().write_text(edited)
        exec(code, {})                     # pylint: disable=exec-used
        self.assertEqual(desktop.menu_file().read_text(), edited)

    def test_entries_of_the_first_version_learn_all_languages(self):
        self.program_folder("app")
        for kind, name in (("autostart", "VPN-Client"), ("menu", "Client VPN")):       # German, French
            desktop.set_enabled(kind, True)
            file = desktop._file(kind)
            entry = file.read_text()
            comment = {"VPN-Client": "Proton VPN mit eigener Oberfläche",
                       "Client VPN": "Proton VPN avec sa propre interface"}[name]
            old = re.sub(r"\w+\[\w+\]=.*\n", "", entry)
            old = re.sub("(?m)^GenericName=.*", "GenericName=" + name, old)
            old = re.sub("(?m)^Comment=.*", "Comment=" + comment, old)
            for text, result in ((old, entry), (old.replace(comment, "My own"), None),
                                 (old + "Hidden=true\n", None)):
                file.write_text(text)
                desktop.refresh_installed()
                self.assertEqual(file.read_text(), result or text)

    def test_a_damaged_krunner_entry_is_repaired(self):
        desktop.set_enabled("krunner", True)
        desktop.krunner_file().write_bytes(b"\xff\xfe")
        desktop.refresh_installed()
        self.assertEqual(desktop.krunner_file().read_text(), desktop.krunner_entry())

    def test_autostart_switched_off_elsewhere(self):
        self.program_folder("app")
        entry = desktop.autostart_file()
        for off in (lambda text: text + "Hidden=true\n",
                    lambda text: text.replace("Autostart-enabled=true", "Autostart-enabled=false")):
            desktop.set_enabled("autostart", True)
            self.assertTrue(desktop.is_enabled("autostart"))
            entry.write_text(off(entry.read_text()))
            self.assertFalse(desktop.is_enabled("autostart"))

    def test_special_characters_in_the_path(self):
        for name in ("plain (1) & co", "100% mine", "Bob's", "$HOME", 'a "b"', "`x`"):
            folder = self.program_folder(name)
            desktop.set_enabled("autostart", True)
            self.assertTrue(desktop.is_enabled("autostart"), name)
            line = next(l for l in desktop.autostart_file().read_text().splitlines() if l.startswith("Exec="))
            args = desktop.exec_args(line[len("Exec="):])
            # neither KDE nor systemd starts a program with such a name, but /bin/sh does
            special = any(c in name for c in "%'$\"`")
            self.assertEqual(args, ["/bin/sh"] * special + [str(folder / "run.sh"), "--hidden"])

    def test_entry_of_an_earlier_version_with_special_characters(self):
        self.program_folder("Bob's 100%")
        desktop.set_enabled("autostart", True)
        good = desktop.autostart_file().read_text()
        desktop.autostart_file().write_text(good.replace("Exec=/bin/sh ", "Exec="))
        desktop.refresh_installed()
        self.assertEqual(desktop.autostart_file().read_text(), good)

    def test_descriptions_in_all_languages(self):
        self.program_folder("app")
        entry = desktop.desktop_entry(hidden=False)
        for line in ("GenericName=VPN client", "GenericName[de]=VPN-Client", "GenericName[fr]=Client VPN",
                     "Comment[es]="):
            self.assertIn("\n" + line, entry)

    def test_unusable_xdg_variables_count_as_not_set(self):
        for value in ("", "relative/folder"):
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": value, "XDG_DATA_HOME": value}):
                self.assertEqual(desktop.autostart_file().parent, self.tmp / ".config" / "autostart")
                self.assertEqual(naming.xdg_dir("XDG_DATA_HOME", ".local", "share"), self.tmp / ".local" / "share")


class AppTest(TempHome):
    """Backend, demo service and D-Bus interface, without a bus."""
    LANGUAGE = "en"

    @classmethod
    def setUpClass(cls):
        qt_app()
        shorten_sleeps(cls, 20)

    def setUp(self):
        super().setUp()
        self.config = AppConfig(path=None)
        self.config.set("language", self.LANGUAGE)
        self.config.set("wifiMode", "off")
        self.addCleanup(i18n.set_language, "de")
        self.start_app()
        self.addCleanup(lambda: self.service.shutdown())       # the one that runs then

    def start_app(self):
        self.service = DemoService()
        self.backend = Backend(self.service, config=self.config, history=History(path=None),
                               latency=LatencyStore(path=None))
        self.backend.apply_language()
        self.api = DBusApi(self.backend)
        self.backend._dbus = self.api
        self.messages = []
        self.backend.message.connect(lambda kind, text: self.messages.append(text))
        self.service.start()
        self.assertTrue(wait_for(lambda: self.backend.account["phase"] == "ready"))

    def state(self):
        return self.backend.status["state"]

    def connect(self):
        self.backend.connectCountry("CH")
        self.assertTrue(wait_for(lambda: self.state() == "connected"))


class RefusalTest(AppTest):
    def test_refusals_are_errors(self):
        self.backend.saveServerList({"name": "Gone", "entries": ["XX"]})
        for call in (lambda: self.api._m_Pause(5), self.api._m_Resume, self.api._m_Rotate,
                     lambda: self.api._m_Connect("list:Gone")):
            with self.assertRaises(automation.Failed):
                call()

    def test_what_is_missing_before_a_connect_is_named(self):
        self.addCleanup(self.backend.update_account, phase="ready")
        for phase, reason in (("login", "Not signed in"), ("error", "couldn't start"), ("loading", "isn't ready yet")):
            self.backend.update_account(phase=phase)
            with self.assertRaisesRegex(automation.Failed, reason):
                self.api._m_Connect("ch")

    def test_krunner_shows_a_refusal(self):
        for match_id in ("pause:15", "resume", "rotate"):
            self.messages.clear()
            invocation = mock.Mock()
            self.api._on_call(None, "", "/krunner", "org.kde.krunner1", "Run",
                              mock.Mock(unpack=lambda m=match_id: (m, "")), invocation)
            self.assertEqual(len(self.messages), 1, match_id)
            invocation.return_value.assert_called_once()

    def test_pause_while_reconnecting(self):
        self.connect()
        self.service.simulate_drop()
        self.assertTrue(wait_for(lambda: self.state() == "error" and self.backend.status["reconnectAt"]))
        self.api._m_Pause(5)
        self.assertTrue(wait_for(lambda: self.state() == "disconnected"))
        self.assertGreater(self.backend.status["pausedUntil"], 0)
        self.api._m_Resume()
        self.assertTrue(wait_for(lambda: self.state() == "connected"))

    def test_toggle_says_what_it_does(self):
        self.assertEqual(self.api._m_Toggle(), "Connecting to the fastest server…")
        self.assertTrue(wait_for(lambda: self.state() == "connected"))
        self.assertEqual(self.api._m_Toggle(), "Disconnecting the VPN…")
        self.assertTrue(wait_for(lambda: self.state() == "disconnecting"))
        self.assertEqual(self.api._m_Toggle(), "Disconnecting the VPN…")

    def test_disconnect_counts_before_the_connection_shows(self):
        self.assertEqual(self.api._m_Disconnect(), "The VPN is already disconnected.")
        with mock.patch.object(self.service, "disconnect") as disconnect:
            self.backend.connectCountry("CH")
            self.assertEqual((self.state(), self.backend.connect_pending), ("disconnected", True))
            self.assertEqual(self.api._m_Disconnect(), "Disconnecting the VPN…")
            disconnect.assert_called_once()

    def test_overlong_activation_token(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("XDG_ACTIVATION_TOKEN", None)
            shown = mock.Mock()
            self.backend.showWindowRequested.connect(shown)
            self.api._m_Activate("x" * 4200)
            self.assertNotIn("XDG_ACTIVATION_TOKEN", os.environ)
            self.api._m_Activate("kwin-7")
            self.assertEqual(os.environ["XDG_ACTIVATION_TOKEN"], "kwin-7")
            self.assertEqual(shown.call_count, 2)

    def test_demo_leaves_the_real_entries_alone(self):
        self.program_folder("app")
        desktop.krunner_file().parent.mkdir(parents=True)
        desktop.krunner_file().write_text("the real app's")
        with mock.patch.object(self.backend._wifi, "start"), mock.patch.object(DBusApi, "start"):
            self.backend.start_system_integration()
        self.assertEqual(desktop.krunner_file().read_text(), "the real app's")
        switches = (self.backend.setAutostart, self.backend.setMenuEntry, self.backend.setCli,
                    self.backend.setKrunner, self.backend.setShortcutEnabled)
        for switch in switches:
            switch(True)
        self.assertEqual(self.messages, ["Not available in demo mode."] * len(switches))
        self.assertFalse(self.backend.system["shortcutEnabled"])
        self.assertEqual([k for k in ("autostart", "menu", "cli") if desktop.is_enabled(k)], [])

    def test_other_names_before_similar_ones(self):
        self.backend.saveProfile({"name": "Work #1"})
        self.backend.saveProfile({"name": "Port"})
        self.backend.saveProfile({"name": "Germany"})
        self.backend.saveServerList({"name": "Liste: Test", "entries": ["DE"]})
        self.backend.saveServerList({"name": "Schnell", "entries": ["JP"]})
        for text, kind, label in (("Work #1", "profile", "Work #1"), ("port", "profile", "Port"),
                                  ("schnell", "list", "Schnell"), ("fastest", "fastest", ""), (" ", "fastest", ""),
                                  ("Liste: Test", "list", "Liste: Test"), ("germany", "country", "Germany"),
                                  ("de", "country", "Germany"), ("portu", "country", "Portugal")):
            found = self.api.resolve(text)
            self.assertEqual((found[0], found[2]), (kind, label), text)


@unittest.skipIf(GLib is None, "needs PyGObject")
class KRunnerTest(AppTest):
    def ids(self, query):
        return [match[0] for match in self.api._match(query)]

    def setUp(self):
        super().setUp()
        patcher = mock.patch("tunnel.dbus_api.is_enabled", return_value=True)
        self.enabled = patcher.start()
        self.addCleanup(patcher.stop)
        if not any(c["code"] == "AT" for c in self.backend.countries):
            self.skipTest("the demo has no Austria")

    def test_german_words_only_in_german(self):
        self.assertIn("country:AT", self.ids("vpn aus"))
        self.assertNotIn("disconnect", self.ids("vpn aus"))
        self.assertNotIn("pause:15", self.ids("vpn p"))
        self.assertEqual(self.ids("vpn off"), ["disconnect"])
        i18n.set_language("de")
        self.assertEqual(self.ids("vpn aus"), ["disconnect"])

    def test_country_code_and_minutes(self):
        self.assertEqual(self.ids("vpn gb"), self.ids("vpn uk"))
        self.assertEqual(self.ids("vpn gb"), ["country:UK"])
        self.assertEqual(self.ids("vpn pause ²"), ["pause:15"])
        self.assertEqual(self.ids("vpn pause 30"), ["pause:30"])
        self.assertEqual(self.ids("vpn pause " + "9" * 5000), ["pause:15"])

    def test_own_names_that_are_commands_too(self):
        for name in ("Pause", "Work #1", "Skip"):
            self.backend.saveProfile({"name": name})
        self.backend.saveServerList({"name": "IP", "entries": ["JP"]})
        own = {item["name"]: item["id"] for item in self.backend.profiles + self.backend.serverLists}
        self.assertEqual(self.ids("vpn pause"), ["pause:15", "profile:" + own["Pause"]])
        self.assertEqual(self.ids("vpn work #1"), ["server:WORK #1", "profile:" + own["Work #1"]])
        self.assertEqual(self.ids("vpn ip"), ["rotate", "list:" + own["IP"]])
        self.assertEqual(self.ids("vpn pause 30"), ["pause:30"])

    def test_waiting_to_reconnect_is_no_plain_error(self):
        state = {k: self.backend.status[k] for k in ("state", "server", "reconnectAt")}
        self.addCleanup(self.backend.update_status, **state)
        for reconnect_at, text, offered in ((1, "Interrupted, reconnecting… · DE#1", "disconnect"),
                                            (0, "Error · DE#1", "fastest")):
            self.backend.update_status(state="error", server="DE#1", reconnectAt=reconnect_at)
            match = self.api._match("vpn")[0]
            self.assertEqual((match[0], match[5]["subtext"].unpack()), (offered, text))

    def test_nothing_after_switching_it_off(self):
        self.enabled.return_value = False
        self.assertEqual(self.ids("vpn"), [])

    def test_help_has_a_description_for_every_example(self):
        entry = dict(l.split("=", 1) for l in desktop.krunner_entry().splitlines() if "=" in l)
        examples = entry["X-Plasma-Runner-Syntaxes"].split(",")
        for mark in ("", "[de]", "[fr]", "[es]"):
            texts = entry["X-Plasma-Runner-Syntax-Descriptions" + mark].split(",")
            self.assertEqual(len(texts), len(examples))
            self.assertTrue(all(texts))


@unittest.skipIf(GLib is None, "needs PyGObject")
class OldGLibTest(AppTest):
    def test_invocation_is_released_once(self):
        """Before GLib 2.84; PyGObject 3.49 to 3.51 do it themselves."""
        self.api._info = Gio.DBusNodeInfo.new_for_xml(XML)
        for version, released in (((3, 48, 2), 1), ((3, 50, 0), 0), ((3, 54, 0), 1)):
            conn = mock.Mock(spec=["register_object"])
            with mock.patch("gi.version_info", version):
                self.api._on_bus(conn, NAME)
            on_call = conn.register_object.call_args_list[0][0][2]
            invocation = mock.Mock()
            on_call(None, "", "/Client", "io.github.apvc.Client", "Status", None, invocation)
            invocation.return_value.assert_called_once()
            self.assertEqual(invocation._unref.call_count, released, version)
        self.api._conn = None


@unittest.skipIf(GLib is None or shutil.which("dbus-daemon") is None, "needs PyGObject and dbus-daemon")
class BusTest(AppTest):
    """apvc and others talk to the app over a private bus."""

    def setUp(self):
        super().setUp()
        config = self.tmp / "bus.conf"
        config.write_text(BUS_CONFIG.format(dir=self.tmp))
        daemon = subprocess.Popen(["dbus-daemon", f"--config-file={config}", "--print-address", "--nofork"],
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(daemon.stdout.close)
        self.addCleanup(daemon.wait)
        self.addCleanup(daemon.terminate)
        self.address = daemon.stdout.readline().strip()
        self.env = {**os.environ, "DBUS_SESSION_BUS_ADDRESS": self.address, "APVC_DBUS_NAME": NAME,
                    "PYTHONDONTWRITEBYTECODE": "1"}
        self.bus = self.new_connection()
        self.api._info = Gio.DBusNodeInfo.new_for_xml(XML)
        self.api._on_bus(self.bus, NAME)
        self.owner = Gio.bus_own_name_on_connection(self.bus, NAME, Gio.BusNameOwnerFlags.NONE,
                                                    self.api._on_name, self.api._on_lost)
        self.assertTrue(wait_for(lambda: self.api.owned))

    def new_connection(self):
        flags = Gio.DBusConnectionFlags
        bus = Gio.DBusConnection.new_for_address_sync(
            self.address, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)
        self.addCleanup(bus.close_sync, None)
        return bus

    def popen(self, *args, **kwargs):
        proc = subprocess.Popen([sys.executable, "-m", "tunnel.cli", *args], cwd=ROOT, env=self.env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
        self.addCleanup(proc.stderr.close)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc

    def apvc(self, *args):
        """(exit code, stdout, stderr); the app answers meanwhile."""
        proc = self.popen(*args)
        self.assertTrue(wait_for(lambda: proc.poll() is not None, 15000), f"apvc {args} does not end")
        return proc.returncode, proc.stdout.read(), proc.stderr.read()


class CliTest(BusTest):
    def test_connect_pause_and_rotate_wait_for_the_vpn(self):
        code, out, err = self.apvc("connect", "ch")
        self.assertEqual((code, self.state(), err), (0, "connected", ""))
        self.assertIn(self.backend.status["ip"], out)
        before = self.backend.status["server"]
        code, _, _ = self.apvc("rotate")
        self.assertEqual((code, self.state()), (0, "connected"))
        self.assertNotEqual(self.backend.status["server"], before)
        self.assertEqual(self.apvc("pause", "5")[0], 0)
        self.assertTrue(wait_for(lambda: self.state() == "disconnected"))
        code, _, _ = self.apvc("resume")
        self.assertEqual((code, self.state()), (0, "connected"))

    def test_failures_name_the_reason(self):
        self.assertEqual(self.apvc("rotate"), (1, "", "The VPN isn't connected.\n"))
        for server in self.service._servers["FR"]:
            server["enabled"] = False
        code, _, err = self.apvc("connect", "fr")
        self.assertEqual(code, 1)
        self.assertIn("No server available in France", err)

        async def no_answer(server):
            self.backend.update_status(state="connecting", **self.service._fields(server))
            self.backend.update_status(state="error", error="No answer.")
        with mock.patch.object(self.service, "_connect_to", no_answer):
            code, _, err = self.apvc("connect", "ch")
        self.assertEqual(code, 1)
        self.assertIn("No answer.", err)

    def test_failure_that_leaves_the_old_connection(self):
        self.connect()
        old = dict(self.backend.status)

        async def refused(server):
            self.backend.update_status(state="connecting", **self.service._fields(server))
            self.backend.update_status(**old)
            self.backend.error("Out of luck.")
        with mock.patch.object(self.service, "_connect_to", refused):
            code, _, err = self.apvc("connect", "de")
        self.assertEqual(code, 1)
        self.assertIn("Out of luck.", err)

    def test_names_do_not_control_the_terminal(self):
        """Proton's servers choose them. Accents and other scripts come out as they are."""
        good, bad = "Zürich الرياض 東京", "\x1b]0;title\x07\x9b31m\r\x7f\u202e\u2028"
        name = f"{good}{bad}\nProtected"

        def check(text, lines=1):
            self.assertIn(good, text)
            self.assertIn(" Protected", text, "a line break becomes a space")
            self.assertFalse(set(text) & (set(bad) - set("]0;title31m")), ascii(text))
            self.assertEqual(text.count("\n"), lines, "a name makes no line of its own")
        self.backend.update_countries([{**c, "name": name} for c in self.backend.countries[:1]])
        self.backend.saveServerList({"name": name, "entries": ["DE"]})
        self.backend.update_status(state="connected", server=name, countryName=name, city=name, protocol=name)
        for args, lines in ((["status"], 3), (["status", "--short"], 1), (["countries"], 1), (["lists"], 1)):
            with self.subTest(args):
                check(self.apvc(*args)[1], lines)
        for command in ("status", "countries", "lists"):
            with self.subTest(command, json=True):
                out = self.apvc(command, "--json")[1]
                check(out, out.count("\n"))
                self.assertIn(good, str(json.loads(out)))
        for args in (["watch"], ["watch", "--json"]):
            with self.subTest(args):
                proc = self.popen(*args)
                self.assertTrue(wait_for(lambda p=proc: self.first_line(p)))
                check(self.line)
                self.backend.update_status(server=name + args[-1])
                self.assertTrue(wait_for(lambda p=proc: self.first_line(p)))
                check(self.line)

        async def refused(_server):
            self.backend.error(name)

        async def failed(server):
            self.backend.update_status(state="connecting", **self.service._fields(server))
            self.backend.update_status(state="error", error=name)
        for answer in (refused, failed):
            with self.subTest(answer.__name__), mock.patch.object(self.service, "_connect_to", answer):
                code, _, err = self.apvc("connect", self.backend.countries[0]["code"])
                self.assertEqual(code, 1)
                check(err)
        with mock.patch.object(self.api, "_m_Disconnect", return_value=name):
            check(self.apvc("disconnect")[1])
        with mock.patch.object(self.api, "_m_Disconnect", side_effect=Failed(name)):
            check(self.apvc("disconnect")[2])

    def test_a_pause_meanwhile_ends_the_wait(self):
        async def no_answer(server):
            self.backend.update_status(state="connecting", **self.service._fields(server))
        with mock.patch.object(self.service, "_connect_to", no_answer):
            proc = self.popen("connect", "ch")
            self.assertTrue(wait_for(lambda: self.state() == "connecting"))
            self.api._m_Pause(5)
            self.assertTrue(wait_for(lambda: proc.poll() is not None))
        self.assertEqual(proc.returncode, 1)
        self.assertRegex(proc.stderr.read(), r"^VPN paused until \d\d:\d\d\n$")

    def test_watch_ends_with_the_app(self):
        proc = self.popen("watch")
        self.assertTrue(wait_for(lambda: self.first_line(proc)))
        self.assertIn("Unprotected", self.line)
        Gio.bus_unown_name(self.owner)
        self.assertTrue(wait_for(lambda: proc.poll() is not None))
        self.assertEqual(proc.returncode, cli.NOT_RUNNING)
        self.assertIn("isn't running", proc.stdout.read())

    def first_line(self, proc):
        if not select.select([proc.stdout], [], [], 0)[0]:
            return False
        self.line = proc.stdout.readline()
        return True

    def test_watch_ends_with_its_reader(self):
        proc = self.popen("watch")
        self.assertTrue(wait_for(lambda: self.first_line(proc)))
        proc.stdout.close()
        self.assertTrue(wait_for(lambda: proc.poll() is not None))
        self.assertEqual(proc.stderr.read(), "")

    def test_ends_quietly_with_its_reader(self):
        for command in ("countries", "help", "--help"):
            proc = self.popen(command)
            proc.stdout.close()
            self.assertTrue(wait_for(lambda: proc.poll() is not None))
            self.assertEqual((proc.returncode, proc.stderr.read()), (-signal.SIGPIPE, ""), command)

    def test_ends_quietly_with_ctrl_c(self):
        self.service._connect_to = mock.AsyncMock()        # never gets there
        for command, phase, call in (("connect", "ready", "_m_Connect"), ("start", "loading", "_m_Status")):
            self.backend.update_account(phase=phase)
            with mock.patch.object(self.api, call, side_effect=getattr(self.api, call)) as asked:
                proc = self.popen(command)
                self.assertTrue(wait_for(lambda: asked.called))
            proc.send_signal(signal.SIGINT)
            self.assertTrue(wait_for(lambda: proc.poll() is not None))
            self.assertEqual((proc.returncode, proc.stderr.read()), (-signal.SIGINT, ""), command)

    def test_start_waits_until_the_app_is_ready(self):
        self.backend.update_account(phase="loading")
        proc = self.popen("start")
        run_for(600)
        self.assertIsNone(proc.poll())
        self.backend.update_account(phase="ready")
        self.assertTrue(wait_for(lambda: proc.poll() is not None))
        self.assertEqual((proc.returncode, proc.stdout.read()), (0, "The app is running.\n"))
        self.backend.update_account(phase="login")
        code, _, err = self.apvc("start")
        self.assertEqual(code, 1)
        self.assertIn("Not signed in", err)

    def test_app_that_hangs(self):
        with mock.patch.object(cli, "DBUS_NAME", NAME), \
                mock.patch.object(cli, "_bus", return_value=self.new_connection()):
            with self.assertRaisesRegex(cli.AppError, "doesn't respond"):
                cli.call("Status", timeout=100)       # nobody answers: this test is the app

    def test_krunner_hears_of_the_switch(self):
        heard = []
        bus = self.new_connection()
        bus.signal_subscribe(None, "org.kde.kconfig.notify", "ConfigChanged", "/krunnerrc", None,
                             Gio.DBusSignalFlags.NONE, lambda *args: heard.append(args[5].unpack()))
        self.backend.update_account(demo=False)
        self.backend.setKrunner(True)
        self.assertTrue(desktop.is_enabled("krunner"))
        self.assertTrue(wait_for(lambda: heard))
        self.assertIn("Plugins", heard[0][0])

    def test_missing_package_gives_a_notification(self):
        shown = []
        info = Gio.DBusNodeInfo.new_for_xml(
            '<node><interface name="org.freedesktop.Notifications"><method name="Notify">'
            + "".join(f'<arg type="{t}" direction="in"/>' for t in ("s", "u", "s", "s", "s", "as", "a{sv}", "i"))
            + '<arg type="u" direction="out"/></method></interface></node>')

        def on_call(_conn, _sender, _path, _iface, _method, params, invocation):
            shown.append(params.unpack()[4])
            invocation.return_value(GLib.Variant("(u)", (1,)))
        register = getattr(self.bus, "register_object_with_closures2", self.bus.register_object)
        register("/org/freedesktop/Notifications", info.interfaces[0], on_call, None, None)
        Gio.bus_own_name_on_connection(self.bus, "org.freedesktop.Notifications", Gio.BusNameOwnerFlags.NONE,
                                       None, None)
        code = "import runpy, sys; sys.modules['PySide6'] = None; runpy.run_module('tunnel', run_name='__main__')"
        proc = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, env=self.env, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        self.assertTrue(wait_for(lambda: proc.poll() is not None))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("install.sh", shown[0])


class StartTest(unittest.TestCase):
    def message(self, name, phase):
        with mock.patch.object(cli, "DBUS_NAME", name), mock.patch.object(cli, "start_app", return_value=phase), \
                mock.patch.object(cli, "set_language"), mock.patch.object(cli, "_end_quietly"), \
                mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(cli.main(["start"]), 1)
        return err.getvalue()

    def test_the_reason_is_named(self):
        run = shlex.quote(str(desktop.RUN_SCRIPT))
        self.assertIn(f"{run} --debug", self.message("io.github.apvc.Client", ""))
        self.assertIn(f"{run} --demo --debug", self.message(desktop.DEMO_DBUS_NAME, ""))
        self.assertIn("konnte nicht starten", self.message(NAME, "error"))

    def start(self, name, phases, exit_code=None):
        with mock.patch.object(cli, "DBUS_NAME", name), mock.patch.object(cli, "_phase", side_effect=phases), \
                mock.patch.object(cli.subprocess, "Popen") as popen:
            popen.return_value.poll.return_value = exit_code
            return cli.start_app(), popen.call_args[0][0][1:]

    def test_the_demo_is_started_under_its_name(self):
        self.assertEqual(self.start(desktop.DEMO_DBUS_NAME, ["", "ready"]), ("ready", ["--demo", "--hidden"]))
        self.assertEqual(self.start("io.github.apvc.Client", ["", "", "login"]), ("login", ["--hidden"]))

    def test_app_that_ends_at_once(self):
        begin = time.monotonic()
        self.assertEqual(self.start(NAME, ["", "", ""], exit_code=1)[0], "")
        self.assertLess(time.monotonic() - begin, 5)


class EarlySignalTest(TempHome):
    """The signal comes before Qt's event loop runs. In a process of its own, without any bus."""

    def start(self, place, sig):
        """Runs the demo, which gets the signal where it calls place. Returns the exit code."""
        program = f"""if True:
            import os, runpy, sys, threading
            from tunnel import app, backend

            def called(*_, **__):
                threading.Timer(8, os._exit, [3]).start()
                os.kill(os.getpid(), {int(sig)})
            {place} = called
            sys.argv = ["tunnel", "--demo"]
            try:
                runpy.run_module("tunnel", run_name="__main__")
            except SystemExit as end:
                os._exit(end.code)"""
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "XDG_RUNTIME_DIR": str(self.tmp),
               "XDG_CACHE_HOME": str(self.tmp / "cache"), "APVC_DBUS_NAME": NAME,
               **{f"DBUS_{bus}_BUS_ADDRESS": f"unix:path={self.tmp}/no-bus" for bus in ("SESSION", "SYSTEM")}}
        return subprocess.run([sys.executable, "-c", program], cwd=ROOT, env=env, timeout=30, check=False,
                              stderr=subprocess.DEVNULL).returncode

    def test_logging_out_while_the_app_starts(self):
        self.assertEqual(self.start("backend.Backend.start_system_integration", signal.SIGTERM), 0, "3: it goes on running")

    def test_ctrl_c_while_the_window_loads(self):
        """In a function that Qt calls."""
        self.assertEqual(self.start("app.IconProvider.requestPixmap", signal.SIGINT), -signal.SIGINT, "3: it goes on running")


class SecondStartTest(unittest.TestCase):
    def hand_over(self, show, taken=True, answers=()):
        answers, sleep = iter(answers), time.sleep
        with mock.patch.object(single.time, "sleep", lambda seconds: sleep(seconds / 10)), \
                mock.patch.object(single, "acquire", return_value=None), \
                mock.patch.object(single, "name_taken", return_value=taken), \
                mock.patch.object(single, "_activate", return_value=False), \
                mock.patch.object(single, "_answers", side_effect=lambda _name: next(answers, False)):
            return single.hand_over(NAME, show=show, wait=0.2)[0]

    def test_hanging_app_is_noticed_at_login_too(self):
        self.assertEqual(self.hand_over(show=False), "failed")
        self.assertEqual(self.hand_over(show=True), "failed")

    def test_no_false_alarm_while_the_other_one_starts(self):
        self.assertEqual(self.hand_over(show=False, answers=(False, True)), "running")
        self.assertEqual(self.hand_over(show=False, taken=False), "running", "no D-Bus name yet")

    def test_the_user_is_told(self):
        qt_app()
        self.addCleanup(i18n.set_language, "de")
        with mock.patch.object(single, "acquire", return_value=None), \
                mock.patch.object(single, "hand_over", return_value=("failed", None)), \
                mock.patch.object(single, "notify") as notify, \
                mock.patch("tunnel.diagnostics.install"), mock.patch("sys.stderr"):
            self.assertEqual(app.main(["--hidden"]), 1)
        notify.assert_called_once()


class FakeKde:
    """KDE's shortcut service as far as the app uses it: {action: [keys, active]}."""

    def __init__(self):
        self.actions = {}

    def call(self, method, _signature, *args):
        if method == "getGlobalShortcutsByKey":
            return ([(action, "", component, "", "", "", [], [])
                     for (component, action), (keys, _active) in self.actions.items() if args[0] in keys],)
        if method == "getComponent":
            return ("/component",)
        ident = args if method == "unregister" else tuple(args[0][:2])
        if method == "doRegister":
            self.actions.setdefault(ident, [None, False])
        elif method == "unregister":
            self.actions.pop(args)
        elif method == "setInactive":
            self.actions[ident][1] = False
        elif method == "setShortcut":
            _, keys, flags = args
            entry = self.actions[ident]
            if flags & 8:                                       # IsDefault: does not touch the key
                return (keys,)
            if entry[0] is None or flags & 4:                   # NoAutoloading: not the stored one
                taken = any(set(keys) & set(k or []) for i, (k, _a) in self.actions.items() if i != ident)
                entry[0] = [] if taken else keys
            entry[1] = entry[1] or bool(flags & 2)              # SetPresent
            return (entry[0],)
        return ()

    @property
    def mine(self):
        return self.actions[(shortcut.COMPONENT, shortcut.ACTION)]


class ShortcutTest(AppTest):
    KEY, OTHER = 0x18000056, 0x1400004B      # Meta+Alt+V, Meta+Ctrl+K

    def setUp(self):
        super().setUp()
        self.kde = FakeKde()
        for name, value in (("_call", lambda _self, *args: self.kde.call(*args)),
                            ("_listen", lambda self, _path: setattr(self, "_connected_path", "/component"))):
            patcher = mock.patch.object(shortcut.GlobalShortcut, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.backend.update_account(demo=False)

    def quit_and_start_again(self):
        self.backend.shutdown()
        self.assertFalse(self.kde.mine[1], "other programs get the key while the app does not run")
        self.start_app()
        self.backend.update_account(demo=False)
        with mock.patch.object(self.backend._wifi, "start"), mock.patch.object(DBusApi, "start"), \
                mock.patch.object(desktop, "refresh_installed"):
            self.backend.start_system_integration()

    def test_key_works_and_survives_a_restart(self):
        self.backend.setShortcutEnabled(True)
        self.assertEqual(self.kde.mine, [[self.KEY], True])
        self.quit_and_start_again()
        self.assertEqual((self.kde.mine, self.backend.system["shortcutError"]), ([[self.KEY], True], ""))

    def test_own_key_is_not_taken(self):
        """KDE still has the app's entry, but the app's settings are new."""
        self.kde.actions[(shortcut.COMPONENT, shortcut.ACTION)] = [[self.KEY], False]
        self.backend.setShortcutEnabled(True)
        self.assertEqual((self.kde.mine, self.backend.system["shortcutError"]), ([[self.KEY], True], ""))

    def test_changes_in_system_settings_are_taken_over(self):
        self.backend.setShortcutEnabled(True)
        self.kde.mine[0] = [self.OTHER]
        self.quit_and_start_again()
        self.assertEqual((self.kde.mine, self.backend.config_value("shortcut")), ([[self.OTHER], True], self.OTHER))
        self.kde.mine[0] = []
        self.quit_and_start_again()
        self.assertEqual((self.backend.system["shortcutEnabled"], self.backend.system["shortcutError"]), (False, ""))
        self.assertEqual(self.kde.actions, {}, "as when it is switched off in the app")

    def test_a_stored_key_that_types_a_letter_is_replaced(self):
        self.backend.setShortcutEnabled(True)
        self.kde.mine[0] = [0x02000000 | 0x41]      # Shift+A
        self.quit_and_start_again()
        self.assertEqual((self.kde.mine, self.backend.config_value("shortcut")), ([[self.KEY], True], self.KEY))

    def test_key_of_another_program(self):
        self.kde.actions[("kwin", "Overview")] = [[self.KEY], True]
        self.backend.setShortcutEnabled(True)
        self.assertIn("already", self.backend.system["shortcutError"])
        self.backend._apply_shortcut(keep=True)
        self.assertIn("already", self.backend.system["shortcutError"])

    def test_a_service_that_does_not_answer_is_not_a_taken_key(self):
        from gi.repository import GLib
        with mock.patch.object(self.kde, "call", side_effect=GLib.Error("Timeout was reached")):
            self.backend.setShortcutEnabled(True)
        self.assertIn("isn't running", self.backend.system["shortcutError"])
        self.backend.setShortcutEnabled(True)
        self.assertEqual((self.kde.mine, self.backend.system["shortcutError"]), ([[self.KEY], True], ""))


if __name__ == "__main__":
    unittest.main()
