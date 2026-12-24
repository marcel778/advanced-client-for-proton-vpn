# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The user's commands for events: when they run, what they are told, and how they end."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import qt_app, run_for, wait_for
from PySide6.QtCore import QProcess
from tunnel import automation, i18n
from tunnel.backend import Backend
from tunnel.config import AppConfig
from tunnel.demo_service import DemoService
from tunnel.history import History
from tunnel.latency import LatencyStore

BERLIN = {"server": "DE#1", "countryCode": "DE", "city": "Berlin", "ip": "198.51.100.1", "forwardedPort": 0}
ZURICH = {"server": "CH#2", "countryCode": "CH", "city": "Zurich", "ip": "", "forwardedPort": 0}
NOWHERE = {"server": "", "countryCode": "", "city": "", "ip": "", "forwardedPort": 0}


class ScriptCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_app()

    def setUp(self):
        self.b = self.make(History(path=None))
        self.said = []
        self.b.message.connect(lambda kind, text: self.said.append(text))

    def make(self, history):
        i18n.set_language("de")
        service = DemoService()
        self.addCleanup(service.shutdown)
        b = Backend(service, config=AppConfig(path=None), history=history, latency=LatencyStore(path=None))
        self.addCleanup(b._wifi.stop)
        self.addCleanup(b._automation.shutdown)
        return b


class EventTest(ScriptCase):
    """Which commands run, in which order and with which values."""

    def make(self, history):
        b = super().make(history)
        self.runs = []                 # (event, state, server, address, port)
        patch = mock.patch.object(b._automation, "run_script", lambda event, st, test=False: self.runs.append(
            (event, st["state"], st["server"], st["ip"], st["forwardedPort"])))
        patch.start()
        self.addCleanup(patch.stop)
        return b

    def test_a_connection_lost_on_the_way_to_another_server(self):
        self.b.update_status(state="connected", **BERLIN)
        for state in ("connecting", "error", "connecting", "error"):
            self.b.update_status(state=state, **ZURICH)
        self.assertEqual(self.runs[1:], [("drop", "error", "DE#1", "198.51.100.1", 0)], "once, about the lost one")
        self.b.update_status(state="disconnected", **NOWHERE)
        self.b.update_status(state="disconnected", **NOWHERE)
        self.assertEqual(self.runs[2:], [("disconnect", "disconnected", "DE#1", "198.51.100.1", 0)])

    def test_a_change_of_server_is_no_drop(self):
        self.b.update_status(state="connected", **BERLIN)
        self.b.update_status(state="connecting", **ZURICH)
        self.b.update_status(state="connected", **{**ZURICH, "ip": "198.51.100.2"})
        self.b.update_status(state="connected", **BERLIN)              # found like that, without the way there
        self.assertEqual([run[0] for run in self.runs], ["connect"] * 3)

    def test_a_first_attempt_that_fails_is_no_drop(self):
        self.b.update_status(state="connecting", **ZURICH)
        self.b.update_status(state="error", **ZURICH)
        self.assertEqual(self.runs, [])
        self.b.update_status(state="disconnected", **NOWHERE)
        self.assertEqual(self.runs, [("disconnect", "disconnected", "CH#2", "", 0)])

    def test_the_command_for_connected_waits_for_the_address(self):
        self.b.update_status(state="connected", ipFromServer=True, **ZURICH)
        self.b.update_status(state="connected", ipFromServer=True, **{**ZURICH, "ip": "198.51.100.1", "forwardedPort": 4000})
        self.assertEqual(self.runs, [], "the server's own address is not the one websites see")
        self.b.update_status(ip="198.51.100.2", ipFromServer=False)
        self.assertEqual(self.runs, [("connect", "connected", "CH#2", "198.51.100.2", 4000),
                                     ("port", "connected", "CH#2", "198.51.100.2", 4000)])

    def test_with_tor_there_is_no_address_to_wait_for(self):
        self.b.update_status(state="connected", ipFromServer=False, **ZURICH)
        self.assertEqual([run[0] for run in self.runs], ["connect"])

    def test_a_server_that_reports_no_address(self):
        self.b._automation._address_wait.setInterval(50)
        self.b.update_status(state="connected", ipFromServer=True, **{**ZURICH, "forwardedPort": 4000})
        self.assertEqual(self.runs, [])
        self.assertTrue(wait_for(lambda: self.runs))
        self.assertEqual([run[0] for run in self.runs], ["connect", "port"])

    def test_no_command_for_connected_after_the_connection_has_ended(self):
        self.b._automation._address_wait.setInterval(50)
        self.b.update_status(state="connected", ipFromServer=True, **ZURICH)
        self.b.update_status(state="disconnected", **NOWHERE)
        run_for(150)
        self.assertEqual([run[0] for run in self.runs], ["disconnect"])

    def test_the_same_port_is_told_once(self):
        for port in (4000, 0, 4000, 5000):
            self.b.update_status(state="connected", **{**BERLIN, "forwardedPort": port})
        self.assertEqual([run[4] for run in self.runs if run[0] == "port"], [4000, 5000])

    def test_a_refused_change_of_server_is_no_new_connection(self):
        berlin = {**BERLIN, "forwardedPort": 4000}
        self.b.update_status(state="connected", **berlin)
        self.b._history._open["_since"] -= 60               # a minute later
        self.b._history.traffic(0, 0)
        self.b._history.traffic(700, 300)
        self.b.update_status(state="connecting", **ZURICH)
        self.b.update_status(state="connected", resumed=True, **berlin)
        self.assertEqual([run[0] for run in self.runs], ["connect", "port"], "the first ones")
        session, = self.b.stats["recent"]
        self.assertAlmostEqual(session["seconds"], 60, delta=2)
        self.assertEqual(session["bytes"], 1000)
        self.assertAlmostEqual(self.b.status["since"], session["start"], delta=1000)
        self.b.update_status(state="connecting", **ZURICH)
        self.b.update_status(state="connected", **berlin)
        self.assertEqual([run[0] for run in self.runs[2:]], ["connect", "port"], "a new one to the same server")

    def test_a_restart_of_the_app_is_no_new_connection(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.json"
            first = self.make(History(path=path))
            first.update_status(state="connected", **BERLIN)
            first._history._open["_since"] -= 60               # a minute later
            first._history._open.update(rx=700, tx=300)
            first.shutdown()

            again = self.make(History(path=path))
            again.update_status(state="connected", resumed=True, **BERLIN)
            self.assertEqual(self.runs, [])
            session, = again.stats["recent"]
            self.assertAlmostEqual(session["seconds"], 60, delta=2)
            self.assertAlmostEqual(again.status["since"], session["start"], delta=1000)
            again._history.traffic(5000, 5000)
            again._history.traffic(5010, 5010)
            self.assertEqual(again.stats["recent"][0]["bytes"], 1020)
            again.shutdown()

            other = self.make(History(path=path))
            other.update_status(state="connected", resumed=True, **{**ZURICH, "ip": "198.51.100.2"})
            self.assertEqual([run[0] for run in self.runs], ["connect"], "another server is a new connection")
            self.assertEqual(other.stats["sessions"], 2)


class ProcessTest(ScriptCase):
    """The commands themselves, run by /bin/sh."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "note"

    def start(self, command):
        self.b.setScript("connect", command.replace("FILE", str(self.file)))
        self.b.testScript("connect")

    def note(self):
        return self.file.read_text().strip() if self.file.exists() else ""

    def running(self, pid):
        try:
            return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
        except OSError:
            return False

    def test_the_time_limit_ends_what_the_command_has_started(self):
        with mock.patch.object(automation, "SCRIPT_TIMEOUT_MS", 400):
            self.start("sleep 30 & echo $! > FILE; wait")
        self.assertTrue(wait_for(lambda: self.said))
        self.assertIn("abgebrochen", self.said[0])
        self.assertTrue(wait_for(lambda: not self.running(self.note()), 1000))

    def test_a_running_command_ends_with_the_app(self):
        self.start("sleep 30 & echo $! > FILE; wait")
        self.assertTrue(wait_for(self.note))
        self.b._automation.shutdown()
        self.assertTrue(wait_for(lambda: not self.running(self.note()), 1000))

    def test_a_program_left_in_the_background_goes_on(self):
        self.start("(sleep 0.3; echo one; echo two; echo done > FILE) &")
        self.assertTrue(wait_for(lambda: self.said))
        self.b._automation.shutdown()
        self.assertTrue(wait_for(self.note, 3000), "ended by its own output or with the app")

    def test_a_failed_test_without_a_port_says_why(self):
        self.b.setScript("port", "echo nonsense; test \"$APVC_PORT\"")
        for port, said in ((0, "endete mit Fehler 1. Gerade ist kein Port weitergeleitet. nonsense"), (4711, "fehlerfrei")):
            self.said.clear()
            self.b.update_status(forwardedPort=port)
            self.b.testScript("port")
            self.assertTrue(wait_for(lambda: self.said))
            self.assertIn(said, self.said[0])

    def test_only_the_command_is_ended(self):
        with mock.patch.object(automation.os, "killpg", side_effect=OSError) as killpg:
            automation._end(QProcess())
            killpg.assert_not_called()             # it has no process id, and 0 stands for this program
            proc = mock.Mock(processId=lambda: 7)
            automation._end(proc)
        proc.kill.assert_called_once_with()

    def test_long_output_is_not_collected(self):
        self.start("head -c 5000000 /dev/zero | tr '\\0' x; echo; echo the end; echo > FILE; sleep 0.3")
        self.assertTrue(wait_for(self.file.exists))
        run_for(100)
        proc, = self.b._automation.findChildren(QProcess)
        self.assertLess(proc.bytesAvailable(), 100_000)
        self.assertTrue(wait_for(lambda: self.said))
        self.assertIn("the end", self.said[0])

    def test_a_command_that_cannot_start_leaves_nothing_behind(self):
        with mock.patch.object(os.path, "expanduser", return_value="/no/such/folder"):
            self.start("true")
        self.assertTrue(wait_for(lambda: self.said))
        self.assertIn("konnte nicht starten", self.said[0])
        self.assertTrue(wait_for(lambda: not self.b._automation.findChildren(QProcess), 1000))

    def test_what_the_command_is_told(self):
        names = "EVENT STATE SERVER COUNTRY CITY IP PORT PROTOCOL ENTRY_COUNTRY".split()
        self.b.setScript("connect", "echo " + ",".join(f"$APVC_{name}" for name in names) + "; pwd")
        status = {**BERLIN, "state": "connected", "protocol": "WireGuard", "entryCode": "SE"}
        with self.assertLogs(automation.script_log, "INFO") as logs:
            for port in (4000, 0):
                self.assertTrue(self.b._automation.run_script("connect", {**status, "forwardedPort": port}))
                self.assertTrue(wait_for(lambda: not self.b._automation._procs))
        text = "\n".join(record.getMessage() for record in logs.records if getattr(record, "private", False))
        self.assertEqual(text.splitlines(), [
            line for port in ("4000", "") for line in
            (f"[connect] connect,connected,DE#1,DE,Berlin,198.51.100.1,{port},WireGuard,SE", os.path.expanduser("~"))])
        self.assertEqual(self.said, [], "only a test and a failure are told")

    def test_what_a_test_and_a_failure_say(self):
        for command, words in (("echo first; echo second", ("lief fehlerfrei", "Ausgabe: second")), ("true", ("fehlerfrei.",)),
                               ("echo reason >&2; exit 3", ("„Verbunden“", "Fehler 3", "reason")), ("", ("kein Befehl",))):
            with self.subTest(command):
                self.said.clear()
                self.start(command)
                self.assertTrue(wait_for(lambda: self.said))
                for word in words:
                    self.assertIn(word, self.said[0])
        self.assertFalse(self.b._automation.run_script("connect", BERLIN))
        self.assertEqual(len(self.said), 1, "without a command there is nothing to say")
        self.assertTrue(wait_for(lambda: not self.b._automation.findChildren(QProcess), 1000), "nothing is left in memory")

    def test_only_the_end_of_the_output_is_kept(self):
        with mock.patch.object(automation, "OUTPUT_BYTES", 10):
            self.start("printf 'a long line of words'")
            self.assertTrue(wait_for(lambda: self.said))
        self.assertTrue(self.said[0].endswith("Ausgabe: e of words"), self.said[0])

    def test_nothing_runs_after_the_end_of_the_app(self):
        auto = self.b._automation
        auto._start_pause(automation.time.time() + 60)
        auto._address_wait.start()
        auto.shutdown()
        self.assertEqual([timer.isActive() for timer in (auto._pause_timer, auto._rotation_timer, auto._address_wait)],
                         [False] * 3)
