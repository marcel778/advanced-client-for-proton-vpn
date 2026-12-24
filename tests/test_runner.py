# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Blocking work beside the asyncio loop: the app must be able to quit while it hangs."""
import asyncio
import socket
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests import helpers  # noqa: F401  (project path)
from tunnel.runner import AsyncRunner, daemon_job


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.runner = AsyncRunner()
        self.runner.start()
        self.addCleanup(self.runner.loop.close)
        self.addCleanup(self.runner.stop)

    def test_quitting_does_not_wait_for_blocked_threads(self):
        program = """if True:
            import asyncio, socket, threading, time
            from tunnel.runner import AsyncRunner, daemon_job
            blocked = threading.Semaphore(0)
            def hang(*_args):
                blocked.release()
                time.sleep(20)
            async def look_up():
                await asyncio.get_running_loop().getaddrinfo("example.com", 443)
            async def job():
                await daemon_job(hang)
            socket.getaddrinfo = hang
            runner = AsyncRunner()
            runner.start()
            for work in (look_up, job):
                runner.submit(work)
                blocked.acquire()
            runner.stop()"""
        root = Path(__file__).resolve().parent.parent
        self.assertEqual(subprocess.run([sys.executable, "-c", program], cwd=root, timeout=10, check=False).returncode, 0)

    def test_name_lookup(self):
        async def look_up():
            return await asyncio.get_running_loop().getaddrinfo("example.com", 443, type=socket.SOCK_STREAM)
        with mock.patch.object(socket, "getaddrinfo", lambda *args: args):
            self.assertEqual(self.runner.submit(look_up).result(5), ("example.com", 443, 0, socket.SOCK_STREAM, 0, 0))

    def test_error_reaches_the_caller(self):
        async def job():
            await daemon_job(int, "x")
        with self.assertLogs("tunnel.runner", "ERROR"), self.assertRaises(ValueError):
            self.runner.submit(job).result(5)

    def test_cancelled_while_running(self):
        started, release, crashes = threading.Event(), threading.Event(), []

        def hang():
            started.set()
            release.wait(5)

        async def job():
            await asyncio.wait_for(daemon_job(hang), 0.05)
        with mock.patch.object(threading, "excepthook", crashes.append), self.assertLogs("tunnel.runner", "ERROR"):
            with self.assertRaises((TimeoutError, asyncio.TimeoutError)):
                self.runner.submit(job).result(5)
            worker = [t for t in threading.enumerate() if t.daemon and "work" in t.name]
            self.assertTrue(worker)
            release.set()
            for thread in worker:
                thread.join(5)
        self.assertTrue(started.is_set())
        self.assertEqual(crashes, [])
