# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Files the app writes: private permissions, a safe single-instance lock."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import helpers  # noqa: F401  (project path)
from tunnel import single
from tunnel.config import AppConfig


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

    def test_new_folder_is_private(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "new" / "deeper" / "config.json"
            AppConfig(path=path).set("rotateMinutes", 1)
            self.assertEqual(mode_of(path.parent), 0o700)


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
        self.assertTrue(str(single._private_dir()).startswith(self.dir.name))

