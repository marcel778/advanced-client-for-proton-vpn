# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Speed test logic, without measuring anything."""
import socket
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import helpers  # noqa: F401  (project path)
from tunnel import speedtest


class EndlessResponse:
    """Its body never ends: it can only be read in portions."""
    reason = ""

    def __init__(self, status=200):
        self.status = status

    def read(self, amount):
        return b"x" * amount

    def getheader(self, _name, default):
        return default


class SpeedTestTest(unittest.TestCase):
    def test_rate_counts_the_phase_only(self):
        meter = speedtest._Meter(None, "download")
        meter.start -= 10                      # began 10 s ago, ended after one phase
        meter.end = meter.start + speedtest.PHASE_SECONDS
        meter.counted = 100_000_000
        expected = 100_000_000 * 8 / (speedtest.PHASE_SECONDS - speedtest.WARMUP) / 1e6
        self.assertAlmostEqual(meter.rate(), expected, delta=0.5)

    def test_http_error_raises(self):
        with self.assertRaises(speedtest.HTTPStatusError) as cm:
            speedtest._checked(EndlessResponse(429))
        self.assertIn("429", str(cm.exception))

    def test_an_answer_without_end_does_not_fill_the_memory(self):
        conn = mock.Mock(getresponse=EndlessResponse)
        with mock.patch.object(speedtest, "_connection", return_value=conn), \
                mock.patch.multiple(speedtest, PHASE_SECONDS=0.1, WARMUP=0.0):
            self.assertGreaterEqual(speedtest._ping(threading.Event())[0], 0)
            speedtest._upload(None, threading.Event())

    def streams(self, meter, fail_after):
        """Runs streams that count one block; those with a number in fail_after break after so many seconds."""
        waits = iter(fail_after)

        def worker():
            seconds = next(waits)
            meter.total += 1_000_000
            meter.counted += 1_000_000
            if seconds is not None:
                time.sleep(seconds)
                raise ConnectionResetError("gone")
        return speedtest._run_streams(worker, meter, threading.Event())

    def test_a_phase_fails_when_every_connection_breaks(self):
        with mock.patch.multiple(speedtest, PHASE_SECONDS=0.2, WARMUP=0.05):
            with self.assertRaises(ConnectionResetError):
                self.streams(speedtest._Meter(None, "download"), [0, 0, 0.01, 0.02])
            self.assertGreater(self.streams(speedtest._Meter(None, "download"), [0, 0, 0, None]), 0)

    def test_what_was_not_sent_yet_does_not_count(self):
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)
        sender = socket.create_connection(server.getsockname())
        self.addCleanup(sender.close)
        self.addCleanup(server.accept()[0].close)          # it never reads
        sender.setblocking(False)
        meter = speedtest._Meter(None, "upload")
        meter.uploads.append(SimpleNamespace(sock=sender))
        meter.start, meter.end = meter.start - 10, meter.start - 2
        try:
            while True:
                meter.add(sender.send(b"x" * 65536))
        except BlockingIOError:
            pass
        waiting = meter.unsent()
        self.assertGreater(waiting, 0)
        self.assertAlmostEqual(meter.rate(), (meter.counted - waiting) * 8 / 7 / 1e6, delta=0.01)

    def test_what_waited_at_the_end_of_the_warm_up_counts(self):
        with mock.patch.multiple(speedtest, PHASE_SECONDS=0.2, WARMUP=0.1):
            meter = speedtest._Meter(None, "upload")
            meter.counted = 1_000_000
            with mock.patch.object(meter, "unsent", side_effect=[300_000, 50_000]):
                rate = speedtest._run_streams(lambda: time.sleep(0.25), meter, threading.Event())
        self.assertAlmostEqual(rate, 1_250_000 * 8 / 0.1 / 1e6, delta=0.1)
