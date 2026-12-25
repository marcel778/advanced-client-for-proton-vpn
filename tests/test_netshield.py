# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The NetShield counter when there are no numbers (nothing is asked over the network)."""
import asyncio
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tests import helpers  # noqa: F401  (project path)
from tunnel import i18n, netshield_stats, proton_service

NUMBERS = {"ads": 1, "trackers": 2, "malware": 3, "savedBytes": 4}


class FakeBackend:
    def __init__(self):
        self.status = {"state": "connected"}
        self.settings = {"netShield": 2}
        self.netshield = {"available": False, "error": ""}
        self.wanted, self.names = True, False

    def config_value(self, key):
        return key == "netshieldStats" and self.wanted or key == "netshieldNames" and self.names

    def update_netshield(self, source="", **values):
        self.netshield.update(values)


class NetshieldTest(unittest.TestCase):
    def setUp(self):
        i18n.set_language("de")
        self.service = proton_service.ProtonService()
        self.addCleanup(self.service.shutdown)
        self.backend = self.service._backend = FakeBackend()
        creds = types.SimpleNamespace(certificate_pem="", get_ed25519_sk_pem=lambda: "")
        self.service._connector = types.SimpleNamespace(
            current_connection=types.SimpleNamespace(server_domain="node.invalid"),
            credentials=types.SimpleNamespace(pubkey_credentials=creds))

    def rounds(self, *results):
        """Runs the loop with these answers of the server; returns the pauses before each round."""
        pauses = []

        async def sleep(seconds):
            if len(pauses) == len(results):
                raise asyncio.CancelledError
            pauses.append(seconds)

        with mock.patch.object(proton_service, "fetch_stats", mock.AsyncMock(side_effect=results)), \
                mock.patch.object(proton_service.asyncio, "sleep", sleep):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(self.service._stats_loop())
        return pauses

    def test_no_numbers_waits_and_logs_once_per_reason(self):
        with self.assertLogs("tunnel.proton_service", "INFO") as logs:
            pauses = self.rounds(*[ConnectionRefusedError("refused")] * 4, TimeoutError(), NUMBERS, TimeoutError())
        self.assertEqual(pauses, [5] + [proton_service.STATS_INTERVAL] * 6)
        self.assertEqual(len(logs.output), 3)

    def test_new_connection_is_asked_soon(self):
        with self.assertLogs("tunnel.proton_service", "INFO"):
            self.rounds(TimeoutError())
        self.assertEqual(self.backend.netshield, {"available": False, "error": "Der VPN-Server liefert gerade keine Zahlen."})
        self.backend.status = {"state": "disconnected"}
        self.assertEqual(self.rounds(NUMBERS, NUMBERS), [proton_service.STATS_INTERVAL, 5])

    def test_nobody_is_asked_without_a_reason(self):
        everything = {"state": "connected"}, {"netShield": 2}, True, self.service._connector.current_connection
        for number, value in ((None, None), (0, {"state": "connecting"}), (1, {"netShield": 0}), (2, False), (3, None)):
            for shown in ({"available": True, "error": ""}, {"available": False, "error": "made up"}):
                now = [value if i == number else good for i, good in enumerate(everything)]
                self.backend.status, self.backend.settings, self.backend.wanted, self.service._connector.current_connection = now
                self.backend.netshield, self.service._stats_failure = dict(shown), "made up"
                fetch = mock.AsyncMock(return_value=NUMBERS)
                with self.subTest(number, **shown), mock.patch.object(proton_service, "fetch_stats", fetch):
                    asyncio.run(self.service.refresh_netshield_stats())
                    self.assertEqual(self.backend.netshield,
                                     {"available": True, "error": "", **NUMBERS} if number is None else {"available": False, "error": ""})
                    self.assertEqual((fetch.called, self.service._stats_failure), (number is None, ""))
        self.service._connector = None
        asyncio.run(self.service.refresh_netshield_stats())

    def test_the_password_is_asked_for_once_and_only_while_netshield_filters(self):
        start = self.service._blocked_names.start = mock.AsyncMock()
        stop = self.service._blocked_names.stop = mock.AsyncMock()
        b = self.backend
        self.rounds(NUMBERS)
        b.names = True
        for status, settings in (({"state": "connecting"}, {"netShield": 2}), ({"state": "connected"}, {"netShield": 0}),
                                 ({"state": "connected"}, {"netShield": 2, "customDns": {"enabled": True}})):
            b.status, b.settings = status, settings
            self.rounds(NUMBERS, NUMBERS)
        start.assert_not_called()
        b.settings = {"netShield": 2, "customDns": {"enabled": False}}
        self.rounds(NUMBERS, NUMBERS, NUMBERS)
        start.assert_awaited_once()
        asyncio.run(self.service._watch_names(True))       # the user wants to be asked again
        self.assertEqual((start.await_count, stop.await_count), (2, 0))
        asyncio.run(self.service._watch_names(False))
        self.assertEqual((start.await_count, stop.await_count), (2, 1))

    def test_library_is_found_where_python_has_it(self):
        with tempfile.TemporaryDirectory() as d:
            lib = Path(d) / "local_agent.abi3.so"
            lib.write_bytes(b"\0-----BEGIN CERTIFICATE-----\\nAAAA\\n-----END CERTIFICATE-----\0")
            spec = types.SimpleNamespace(origin=str(lib), has_location=True)
            with mock.patch.object(netshield_stats, "_ca_cache", None), \
                    mock.patch("importlib.util.find_spec", return_value=spec):
                self.assertEqual(netshield_stats.proton_ca_pem(),
                                 "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----")

    def test_key_is_written_only_to_a_private_folder(self):
        written = []
        context = mock.Mock(load_cert_chain=lambda _cert, key: written.append(Path(key)))
        with tempfile.TemporaryDirectory() as d:
            for runtime in ("", "relative", d + "/missing"):
                with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": runtime, "XDG_CACHE_HOME": d}), \
                        mock.patch.object(netshield_stats.ssl, "SSLContext", return_value=context), \
                        mock.patch.object(netshield_stats, "proton_ca_pem", return_value=""), \
                        mock.patch.object(netshield_stats.asyncio, "open_connection", side_effect=OSError("stop")), \
                        self.subTest(runtime=runtime), self.assertRaisesRegex(OSError, "stop"):
                    asyncio.run(netshield_stats.fetch_stats("node.invalid", "", ""))
                self.assertIn(Path(d), written.pop().parents)

    def test_missing_library_does_not_blame_the_server(self):
        for found in ({"return_value": None}, {"side_effect": ModuleNotFoundError("proton")}):
            with mock.patch.object(netshield_stats, "_ca_cache", None), \
                    mock.patch("importlib.util.find_spec", **found), \
                    self.assertLogs("tunnel.proton_service", "INFO"):
                self.service._stats_failure = ""
                asyncio.run(self.service.refresh_netshield_stats())
            self.assertIn("installierten Version", self.backend.netshield["error"])
