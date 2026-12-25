# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""What NetShield has blocked: the figures over all connections and the list of addresses."""
import asyncio
import json
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from tests.helpers import qt_app, settle
from tunnel import blocked_names, i18n, netshield_log
from tunnel.backend import Backend
from tunnel.blocked_names import BlockedNames, blocked_name
from tunnel.config import AppConfig
from tunnel.demo_service import DemoService
from tunnel.history import History
from tunnel.latency import LatencyStore
from tunnel.netshield_log import MAX_DAYS, MAX_NAMES, NetshieldLog
from tunnel.netshield_stats import parse_stats

SOA = [{"rr": {"key": {"class": 1, "type": 6, "name": "com"}}, "raw": "", "ifindex": 2}]


def note(code="2a"):
    """What Proton's DNS server adds for a blocked name, as systemd-resolved 259 passes it on."""
    return [{"rr": {"key": {"class": 1, "type": 16, "name": "explanation.invalid"}, "items": [f"Proton DNSBL/{code}"]},
             "raw": "C2V4cGxhbmF0aW9uB2ludmFsaWQAABAAAQAAKjAAEA9Qcm90b24gRE5TQkwvMWI=", "ifindex": 2}]


def lookup(name, kind=1, **more):
    """A blocked one, unless answer says something else."""
    return {"state": "rcode-failure", "rcode": 3, "question": [{"class": 1, "type": kind, "name": name}],
            "answer": note(), **more}


def numbers(ads, trackers=0, malware=0):
    return {"ads": ads, "trackers": trackers, "malware": malware, "savedBytes": 1}


class Folder(unittest.TestCase):
    def setUp(self):
        i18n.set_language("de")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)


class FiguresTest(Folder):
    def test_only_what_is_new_is_added(self):
        log = NetshieldLog()
        for source, n in (("a", 5), ("a", 5), ("a", 9), ("b", 3), ("b", 4), ("b", 1), ("b", 1), ("a", 2)):
            log.count(source, numbers(n))
        # a: 9, b: 4, b anew: 1, a anew: 2
        self.assertEqual(log.summary()["total"]["ads"], 16)
        self.assertEqual(log.summary()["today"], log.summary()["total"])

    def test_the_app_is_started_again_during_a_connection(self):
        log = NetshieldLog(self.folder)
        log.count("a", numbers(5, 2, 1))
        log.save()
        log.count("a", numbers(8, 2, 1))       # lost with a crash: the server still knows
        log = NetshieldLog(self.folder)
        self.assertTrue(log.count("a", numbers(9, 3, 1)))
        self.assertEqual([log.summary()["total"][k] for k in ("ads", "trackers", "malware", "sum")], [9, 3, 1, 13])

    def test_days(self):
        log = NetshieldLog(self.folder)
        today = date.today()
        for i in range(400, -1, -1):
            with mock.patch.object(netshield_log, "date", mock.Mock(today=lambda d=today - timedelta(days=i): d)):
                log.count(str(i), numbers(1))
        summary = log.summary()
        self.assertEqual((summary["today"]["ads"], summary["week"]["ads"], summary["total"]["ads"]), (1, 7, 401))
        self.assertEqual([d["ads"] for d in summary["days"]], [1] * 14)
        self.assertEqual([d["today"] for d in summary["days"]], [False] * 13 + [True])
        self.assertEqual(len(log._days), MAX_DAYS)
        log.save()
        self.assertEqual(NetshieldLog(self.folder).summary(), summary)

    def test_written_rarely_and_only_for_the_user(self):
        with mock.patch.object(netshield_log, "write_private", wraps=netshield_log.write_private) as write, \
                mock.patch.object(netshield_log.time, "monotonic", side_effect=range(0, 10**6, 30)):
            log = NetshieldLog(self.folder)
            for i in range(120):               # an hour
                log.count("a", numbers(i))
                log.add_names({"ads.example.com": (1, time.time(), "trackers")})
        self.assertLessEqual(write.call_count, 26)
        self.assertGreaterEqual(write.call_count, 8)
        self.assertEqual({p.name: p.stat().st_mode & 0o777 for p in self.folder.iterdir()},
                         {"netshield.json": 0o600, "netshield-names.json": 0o600})

    def test_damaged_files(self):
        good = {"days": {"2026-01-01": [1, 2, 3]}, "total": [1, 2, 3], "since": 5, "last": {"source": "a", "counts": [1, 2, 3]}}
        for text in ("[]", "{", '{"days": 5, "total": "x", "since": NaN, "last": []}',
                     '{"days": {"x": [1], "2026-01-01": ["a", -4, 1e99], "20260102": [1]}, "last": {"source": 4}}',
                     json.dumps({**good, "last": {"source": "a", "counts": None}})):
            with self.subTest(text):
                (self.folder / "netshield.json").write_text(text)
                (self.folder / "netshield-names.json").write_text('{"names": [["a.b", 1, 5, "ads"], ["c", 1], 4, [1, 1, 1, ""], ["d.e", 0, 1, ""], ["f.g", 1, NaN, ""], ["h.i", 1, 4, []]]}')
                with self.assertLogs("tunnel.netshield_log") if text in ("[]", "{") else mock.MagicMock():
                    log = NetshieldLog(self.folder)
                self.assertEqual(len(log.damaged), text in ("[]", "{"))
                log.summary()
                log.count("a", numbers(1))
                self.assertEqual(log.names(), [{"name": "h.i", "count": 1, "time": 4000, "kind": ""},
                                               {"name": "a.b", "count": 1, "time": 5000, "kind": "ads"}])

    def test_deleting(self):
        log = NetshieldLog(self.folder)
        log.count("a", numbers(5))
        log.add_names({"ads.example.com": (1, 5.0, "trackers")})
        log.save()
        log.clear_numbers()
        self.assertEqual((log.summary()["total"]["sum"], log.summary()["since"]), (0, 0))
        self.assertEqual(len(log.names()), 1)
        log = NetshieldLog(self.folder)
        log.count("a", numbers(6))
        self.assertEqual(log.summary()["total"]["sum"], 1, "the deleted ones must not come back")
        log.clear_names()
        log.save()
        self.assertEqual([p.name for p in self.folder.iterdir()], ["netshield.json"])
        with mock.patch.object(Path, "unlink", side_effect=OSError("read-only")), self.assertRaises(OSError):
            log.clear_numbers()
        self.assertEqual(log.summary()["total"]["sum"], 1)

    def test_a_full_disk_is_tried_again(self):
        log = NetshieldLog(self.folder)
        with mock.patch.object(netshield_log, "write_private", side_effect=OSError("full")), \
                self.assertLogs("tunnel.netshield_log", "WARNING"):
            log.count("a", numbers(5))
            log.save()
        log.save()
        self.assertEqual(NetshieldLog(self.folder).summary()["total"]["ads"], 5)


class NamesTest(Folder):
    def test_names_have_a_limit_and_an_order(self):
        log = NetshieldLog(self.folder)
        for i in range(MAX_NAMES + 50):
            log.add_names({f"n{i}.example.com": (1, 1000.0 + i, "trackers")})
        log.add_names({"n100.example.com": (2, 9000.0, "ads")})
        names = log.names()
        self.assertEqual(len(names), MAX_NAMES)
        self.assertEqual(names[0], {"name": "n100.example.com", "count": 3, "time": 9000000, "kind": "ads"})
        self.assertEqual([n["name"] for n in log.names(limit=2)], ["n100.example.com", f"n{MAX_NAMES + 49}.example.com"])
        log.add_names({"late.example.com": (1, 9500.0, "trackers")})
        self.assertEqual([n["name"] for n in log.names(True, 2)], ["n100.example.com", "late.example.com"])
        names = log.names()
        self.assertNotIn("n49.example.com", [n["name"] for n in names])
        log.save()
        self.assertEqual(NetshieldLog(self.folder).names(), names)

    def test_what_counts_as_blocked(self):
        no = ("", "")
        for message, expected in (
                (lookup("Ads.Example.com."), ("ads.example.com", "ads")), (lookup("a.example.com", 28), ("a.example.com", "ads")),
                (lookup("a.example.com", 65, answer=note("1b")), ("a.example.com", "malware")),
                (lookup("a.example.com", answer=SOA + note("2b")), ("a.example.com", "trackers")),
                (lookup("a.example.com", answer=note("3a")), ("a.example.com", "")),       # adult content: not asked for here
                (lookup("typo.example.com", answer=SOA), no), (lookup("a.example.com", answer=[]), no),
                (lookup("a.example.com", answer=[{"rr": {"key": {"type": 16}, "items": None}}, {}]), no),
                (lookup("own-note.example.com", 16, state="success", rcode=0), no),
                ({"state": "rcode-failure", "answer": note()}, no), ({"state": "timeout"}, no), ({"ready": True}, no)):
            with self.subTest(message):
                self.assertEqual(blocked_name(message), expected)

    def test_the_same_kinds_as_the_counter(self):
        for code, kind in blocked_names.KIND_OF.items():
            self.assertEqual(parse_stats({"status": {"features-statistics": {"netshield-level": {f"DNSBL/{code}": 7}}}})[kind], 7)
        self.assertEqual(set(blocked_names.KIND_OF.values()), set(netshield_log.KINDS))


class ListeningTest(Folder):
    """With a made-up systemd-resolved."""

    def listen(self, *connections, filtering=lambda: True, during=None):
        """connections: for each connection the messages it sends; None at the end keeps it open."""
        states, got, asked = [], {}, []
        path = str(self.folder / "resolve")
        todo = list(connections)

        async def serve(reader, writer):
            asked.append(json.loads((await reader.readuntil(b"\0"))[:-1])["parameters"]["allowInteractiveAuthentication"])
            messages = todo.pop(0)
            for m in messages:
                if m is None:
                    await reader.read()
                else:
                    writer.write((m if isinstance(m, bytes) else json.dumps(m, separators=(",", ":")).encode()) + b"\0")
            await writer.drain()
            writer.close()

        def on_names(names):
            for name, (count, _, _) in names.items():
                got[name] = got.get(name, 0) + count

        async def main():
            server = await asyncio.start_unix_server(serve, path) if connections else None
            names = BlockedNames(on_names, states.append, filtering, path)
            await names.start()
            await (during(names) if during else asyncio.sleep(0.15))
            await names.stop()
            if server:
                server.close()
        real = asyncio.sleep
        with mock.patch.object(blocked_names.asyncio, "sleep", lambda s: real(min(s, 0.01) if s == 2 else s)):
            asyncio.run(main())
        return states, got, asked

    ready = {"parameters": {"ready": True}, "continues": True}

    @staticmethod
    def report(*args, **more):
        return {"parameters": lookup(*args, **more), "continues": True}

    def test_reports(self):
        messages = [self.ready, self.report("ads.example.com"), self.report("ads.example.com", 28),
                    self.report("typo.example.com", answer=SOA), self.report("b.example.com", answer=note("1b")),
                    {"parameters": {"state": "success", "rcode": 0}, "continues": True}, None]
        self.assertEqual(self.listen(messages), (["asking", "running", "off"], {"ads.example.com": 1, "b.example.com": 1}, [True]))
        self.assertEqual(self.listen(messages, filtering=lambda: False)[1], {})

    def test_no_password(self):
        for error in blocked_names.REFUSED:
            self.assertEqual(self.listen([{"error": error}])[0], ["asking", "refused", "off"])

    def test_not_possible_here(self):
        self.assertEqual(self.listen()[0], ["unsupported", "off"])
        self.assertEqual(self.listen([{"error": blocked_names.UNKNOWN[0]}])[0], ["asking", "unsupported", "off"])

    def test_resolved_restarts(self):
        """Goes on without a question if the password still counts, else says so: no window that comes by itself."""
        a, b = self.report("a.example.com"), self.report("b.example.com")
        states, got, asked = self.listen([self.ready, a], [self.ready, b, None])
        self.assertEqual((states, got, asked), (["asking", "running", "running", "off"], {"a.example.com": 1, "b.example.com": 1}, [True, False]))
        states, _, asked = self.listen([self.ready, a], [{"error": blocked_names.REFUSED[0]}])
        self.assertEqual((states, asked), (["asking", "running", "lost", "off"], [True, False]))

    def test_nonsense_ends_it(self):
        self.assertEqual(self.listen([b"{nonsense"])[0], ["asking", "lost", "off"])
        self.assertEqual(self.listen([b"x" * (blocked_names.MAX_MESSAGE * 3)])[0], ["asking", "lost", "off"])

    def test_started_twice_asks_once(self):
        async def twice(names):
            await asyncio.sleep(0.05)
            await names.start()
            await asyncio.sleep(0.05)
        self.assertEqual(self.listen([self.ready, None], during=twice)[2], [True])

    def test_a_flood_stays_small(self):
        waiting = BlockedNames(lambda names: None, lambda state: None, lambda: True)

        async def flood():
            for i in range(blocked_names.MAX_WAITING * 4):
                waiting._note(f"n{i}.example.com", "ads")
            self.assertEqual(len(waiting._waiting), blocked_names.MAX_WAITING)
            await waiting.stop()
        asyncio.run(flood())

    def test_both_halves_in_two_deliveries_are_one_attempt(self):
        log = NetshieldLog()
        log.add_names({"a.example.com": (1, 100.0, "trackers")})
        log.add_names({"a.example.com": (1, 100.5, "trackers")})
        log.add_names({"a.example.com": (1, 200.0, "trackers")})
        self.assertEqual(log.names()[0]["count"], 2)


class BackendTest(Folder):
    def setUp(self):
        super().setUp()
        self.app = qt_app()
        service = DemoService()
        self.backend = Backend(service, config=AppConfig(path=None), history=History(path=self.folder / "history.json"),
                               latency=LatencyStore(path=None))
        self.addCleanup(self.backend.shutdown)
        self.addCleanup(self.backend.deleteLater)
        service._backend = self.backend

    def test_kept_next_to_the_history(self):
        b = self.backend
        b.update_status(state="connected", server="CH#1")
        b.update_netshield(source="node", available=True, **numbers(4))
        self.assertEqual(b.netshieldLog["total"]["ads"], 4)
        b.update_status(state="disconnected")
        self.assertEqual(json.loads((self.folder / "netshield.json").read_text())["total"], [4, 0, 0])
        b.clearNetshieldNumbers()
        self.assertEqual(b.netshieldLog["total"]["sum"], 0)

    def test_nothing_is_kept_after_the_list_was_switched_off(self):
        b, late = self.backend, {"late.example.com": (1, 5.0, "trackers")}
        b.add_blocked_names(late)
        self.assertEqual(b.blockedNames, {"state": "off", "count": 0})
        b.setNetshieldNames(True)
        settle()
        b.add_blocked_names(late)
        self.assertEqual((b.blockedNames, len(b.listBlockedNames(False, 10))), ({"state": "running", "count": 1}, 1))
        b.clearBlockedNames()
        self.assertEqual((b.blockedNames["count"], b.listBlockedNames(True, 10)), (0, []))

    def test_deleting_fails(self):
        shown = []
        self.backend.message.connect(lambda kind, text: shown.append((kind, text)))
        with mock.patch.object(Path, "unlink", side_effect=OSError("read-only")), self.assertLogs("tunnel.backend", "WARNING"):
            self.backend.clearBlockedNames()
        self.assertEqual([k for k, _ in shown], ["error"])

    def test_in_memory_history_writes_nothing(self):
        self.assertIsNone(History(path=None).folder)
        with mock.patch.object(netshield_log, "write_private") as write:
            log = NetshieldLog(None)
            log.count("a", numbers(1))
            log.save()
        write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
