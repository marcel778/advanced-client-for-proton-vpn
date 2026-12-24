# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The connection history: clock changes, how often it is written, clearing it."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import qt_app
from tunnel import history, i18n
from tunnel.backend import Backend
from tunnel.config import AppConfig
from tunnel.demo_service import DemoService
from tunnel.history import History
from tunnel.latency import LatencyStore

RESULT = {"time": 1_790_000_000, "down": 100.0, "up": 10.0, "ping": 9.0, "server": "", "country": "", "vpn": False}


class Clock:
    """The time of day and the time since the start of the computer."""

    def __init__(self, test, now=1_790_000_000.0):
        self.now, self.up = now, 1000.0
        for name, fn in (("time", lambda: self.now), ("clock_gettime", lambda _: self.up)):
            patcher = mock.patch.object(history.time, name, fn)
            patcher.start()
            test.addCleanup(patcher.stop)

    def run(self, seconds):
        self.now += seconds
        self.up += seconds


class ClockTest(unittest.TestCase):
    def session(self, clock, *steps):
        """steps: seconds that pass, or ("set", s) for a clock that is moved by s."""
        h = History(path=None)
        h.begin("CH#1", "CH", "Schweiz", "WireGuard")
        for step in steps:
            if isinstance(step, tuple):
                clock.now += step[1]
            else:
                clock.run(step)
        running = h.summary()["recent"][0]["seconds"]
        h.end()
        return running, [e["seconds"] for e in h.summary()["recent"]]

    def test_moved_clock_does_not_change_the_length(self):
        for start, steps in ((1_790_000_000.0, (20, ("set", -3600), 1780)), (1_790_000_000.0, (20, ("set", 3600), 1780)),
                             (100.0, (20, ("set", 1_790_000_000), 1780)), (1_790_000_000.0, (1800,))):
            with self.subTest(steps):
                self.assertEqual(self.session(Clock(self, start), *steps), (1800, [1800]))

    def test_written_every_ten_minutes_while_connected(self):
        clock = Clock(self)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(history, "write_private", wraps=history.write_private) as write:
            h = History(path=Path(d) / "history.json")
            h.begin("CH#1", "CH", "Schweiz", "WireGuard")
            h.traffic(0, 0)
            write.reset_mock()
            for _ in range(3600):
                clock.run(1)
                h.traffic(0, 0)
            self.assertIn(write.call_count, (5, 6))
            self.assertGreaterEqual(json.loads((Path(d) / "history.json").read_text())[0]["end"], clock.now - 601)


class StoredTest(unittest.TestCase):
    def test_two_weeks_with_a_new_server_every_15_minutes(self):
        clock = Clock(self)
        h = History(path=None)
        for _ in range(15 * 96):
            h.begin("CH#1", "CH", "Schweiz", "WireGuard")
            clock.run(900)
        h.end()
        self.assertEqual({day["seconds"] for day in h.summary()["days"][:-1]}, {86400})

    def test_only_the_session_that_was_running_goes_on(self):
        def quit_and_start(end=False, reboot=False):
            clock = Clock(self)
            with tempfile.TemporaryDirectory() as d:
                h = History(path=Path(d) / "history.json")
                h.begin("CH#1", "CH", "Schweiz", "WireGuard")
                clock.run(60)
                if end:
                    h.end()
                h.close()
                clock.run(30)
                if reboot:
                    clock.up = 20.0
                h = History(path=Path(d) / "history.json")
                started = h.resume("CH#1")
                return started and clock.now - started, h.summary()["recent"][0]["seconds"]
        self.assertEqual(quit_and_start(), (90, 90))
        self.assertEqual(quit_and_start(end=True), (0, 60), "disconnected before the app was quit")
        self.assertEqual(quit_and_start(reboot=True), (0, 60))

    def test_a_running_session_that_cannot_be_read_is_not_mixed_up(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "history.json"
            path.write_text(json.dumps([{"start": now - 9, "end": now - 5, "server": "CH#1"},
                                        {"start": "?", "end": now, "server": "CH#1", "running": True}]))
            self.assertEqual(History(path=path).resume("CH#1"), 0)


class DamagedEntriesTest(unittest.TestCase):
    def test_impossible_numbers_are_left_out(self):
        good = {"start": time.time() - 60, "end": time.time(), "server": "CH#1", "country": "CH", "rx": 5, "tx": 5}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "history.json"
            path.write_text(json.dumps([good, {**good, "rx": float("nan")}, {**good, "end": float("inf")},
                                        {**good, "end": 1e300}, {**good, "start": -5}, {**good, "rx": 10 ** 400}, 7]))
            (Path(d) / "speedtests.json").write_text(json.dumps([RESULT, {**RESULT, "time": float("nan")}, "x"]))
            h = History(path=path)
            self.assertEqual(h.summary()["sessions"], 3)
            self.assertEqual(h.summary()["weekBytes"], 20)
            self.assertEqual(len(h.speedtests()), 1)

    def test_entry_far_in_the_future_does_not_block(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "history.json"
            path.write_text(json.dumps([{"start": 0, "end": 9e10, "rx": 0, "tx": 0}] * 20))
            begun = time.process_time()
            self.assertEqual({day["seconds"] // 86400 for day in History(path=path).summary()["days"][1:-1]}, {20})
            self.assertLess(time.process_time() - begun, 1)


class ClearTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        i18n.set_language("de")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "history.json"
        history_ = History(path=self.path)
        history_.add_speedtest(RESULT)
        clock = Clock(self)
        history_.begin("CH#1", "CH", "Schweiz", "WireGuard")
        clock.run(60)
        history_.end()
        self.config = AppConfig(path=None)
        self.config.set("recents", ["CH", "IS"])
        service = DemoService()
        self.addCleanup(service.shutdown)
        self.backend = Backend(service, config=self.config, history=history_, latency=LatencyStore(path=None))
        self.addCleanup(self.backend._wifi.stop)
        self.messages = []
        self.backend.message.connect(lambda kind, text: self.messages.append(kind))

    def test_nothing_is_left(self):
        self.backend.clearHistory()
        self.assertEqual(list(self.path.parent.iterdir()), [])
        self.assertEqual((self.backend.stats["sessions"], self.backend.speedTest["results"]), (0, []))
        self.assertEqual((self.config.get("recents"), self.messages), ([], []))

    def test_running_connection_stays(self):
        self.backend.update_status(state="connected", server="IS#2", countryCode="IS")
        self.backend.clearHistory()
        self.assertEqual([e["server"] for e in self.backend.stats["recent"]], ["IS#2"])
        self.assertEqual(self.config.get("recents"), ["IS"])

    def test_works_on_a_full_disk(self):
        with mock.patch.object(os, "fsync", side_effect=OSError(28, "No space left on device")):
            self.backend.clearHistory()
        self.assertEqual(History(path=self.path).summary()["sessions"], 0)

    def test_failure_is_told(self):
        with mock.patch.object(Path, "unlink", side_effect=PermissionError(13, "Permission denied")):
            self.backend.clearHistory()
        self.assertEqual(self.messages, ["error"])
        self.assertEqual(self.backend.stats["sessions"], 1, "still shown, as it is still there")
