# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The app stays small."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tunnel import memory


class CompilerTest(unittest.TestCase):
    """Proton's library imports bcc for its version, which would load clang and LLVM."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.package = Path(folder.name) / "bcc"
        self.package.mkdir()
        self.write("__init__.py", "from .version import __version__\nclass BPF: pass\nwhole = True\n")
        self.write("version.py", "__version__ = '0.35.0'\n")
        self.write("table.py", "rows = 7\n")
        patches = (mock.patch.dict(sys.modules), mock.patch.object(sys, "path", [folder.name]))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        for name in [n for n in sys.modules if n.partition(".")[0] == "bcc"]:
            del sys.modules[name]

    def write(self, name, text):
        (self.package / name).write_text(text, encoding="utf-8")

    def test_the_version_is_there_without_the_package(self):
        memory.skip_compiler()
        from bcc import __version__ as version
        self.assertEqual(version, "0.35.0")
        self.assertNotIn("whole", vars(sys.modules["bcc"]))

    def test_whoever_needs_more_gets_the_whole_package(self):
        memory.skip_compiler()
        from bcc import BPF
        self.assertEqual(BPF.__module__, "bcc")
        self.assertTrue(sys.modules["bcc"].whole)

    def test_a_part_of_the_package_can_be_loaded(self):
        memory.skip_compiler()
        from bcc.table import rows
        self.assertEqual(rows, 7)

    def test_a_package_that_is_loaded_already_stays(self):
        import bcc
        memory.skip_compiler()
        self.assertIs(sys.modules["bcc"], bcc)

    def test_a_missing_package_stays_missing(self):
        with mock.patch.object(sys, "path", []):
            memory.skip_compiler()
            with self.assertRaises(ImportError):
                import bcc  # noqa: F401

    def test_a_package_made_otherwise_is_loaded_as_before(self):
        (self.package / "version.py").unlink()
        self.write("__init__.py", "__version__ = '9'\n")
        memory.skip_compiler()
        self.assertNotIn("bcc", sys.modules)
        import bcc
        self.assertEqual(bcc.__version__, "9")


class PoolTest(unittest.TestCase):
    def test_works_with_this_c_library_and_with_others(self):
        memory.set_up()
        memory.give_back()
        for libc in (mock.Mock(spec=[]), None):
            with mock.patch.object(memory, "_libc", return_value=libc, side_effect=None if libc else OSError):
                memory.set_up()
                memory.give_back()


if __name__ == "__main__":
    unittest.main()
