# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Leak test and speed test logic, without measuring anything."""
import unittest

from tests import helpers  # noqa: F401  (project path)
from tunnel import leaktest, speedtest

SPLIT_INCLUDE = {"enabled": True, "available": True, "mode": "include", "apps": ["/usr/lib/firefox/firefox"]}


class LeakTestTest(unittest.TestCase):
    def test_app_outside_tunnel(self):
        self.assertTrue(leaktest.app_outside_tunnel(SPLIT_INCLUDE, 0))
        self.assertFalse(leaktest.app_outside_tunnel(SPLIT_INCLUDE, 1), "kill switch keeps it inside")
        self.assertFalse(leaktest.app_outside_tunnel({**SPLIT_INCLUDE, "mode": "exclude"}, 0))

    def test_webrtc_skipped_when_the_app_is_outside(self):
        c = leaktest.webrtc_check(True, {"v4": "1.2.3.4"}, home_ip="1.2.3.4", bypassing=[], outside=True)
        self.assertEqual(c["result"], "skip")

    def test_webrtc_fails_when_browsers_bypass(self):
        bypassing = leaktest.bypassing_browsers({**SPLIT_INCLUDE, "apps": ["/usr/bin/vlc"]}, 0)
        c = leaktest.webrtc_check(True, {"v4": "1.2.3.4"}, home_ip="1.2.3.4", bypassing=bypassing, outside=True)
        self.assertEqual(c["result"], "fail")


class FakeResponse:
    status, reason = 429, "Too Many Requests"

    def read(self, *_):
        return b"slow down"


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
            speedtest._checked(FakeResponse())
        self.assertIn("429", str(cm.exception))

