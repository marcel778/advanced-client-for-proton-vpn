# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""install.sh, run.sh and apvc in a copy of the project folder, with stand-ins for Python,
pip and sudo: nothing is installed or downloaded."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import ROOT

# Stands for the system's Python and, copied by "-m venv", for the one in .venv. Files next
# to the script say what it can do; every call is noted in $CALLS.
PYTHON = """#!/bin/bash
here="$(dirname "$0")"
echo "$here: $*" >> "$CALLS"
case "$*" in
    *"-m venv"*) mkdir -p .venv/bin .venv/lib
                 cp "$0" .venv/bin/python
                 echo "include-system-site-packages = true" > .venv/pyvenv.cfg
                 touch .venv/bin/{fits,has-pip} ;;
    *purelib*) [ -e "$here/fits" ] ;;
    *"importlib.metadata"*) echo "$CORE" ;;
    *"import proton"*) [ ! -e "$here/no-proton" ] ;;
    *"import venv"*) [ ! -e "$here/no-ensurepip" ] ;;
    *"pip --version"*) [ -e "$here/has-pip" ] ;;
    *ensurepip*) touch "$here/has-pip" ;;
    *"pip install"*--force-reinstall*) touch "$here/complete" ;;
    *"pip install"*) [ -e "$here/broken-off" ] || touch "$here/complete" ;;
    *QtQml*) [ -e "$here/complete" ] ;;
    *) true ;;
esac
"""


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class ScriptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.app = self.tmp / "my apps" / "client"
        self.app.mkdir(parents=True)
        for name in ("install.sh", "run.sh", "apvc", "requirements.txt"):
            shutil.copy(ROOT / name, self.app)
        self.bin = self.tmp / "bin"          # first in PATH
        self.system = self.tmp / "the system"
        self.python = self.script(self.system / "python3", PYTHON)
        self.sudo_ok = self.script(self.bin / "sudo", '#!/bin/sh\necho "sudo: $*" >> "$CALLS"\n')
        self.calls = self.tmp / "calls"
        self.calls.touch()
        os_release = self.tmp / "os-release"
        os_release.write_text("ID=debian\n")
        self.breeze = self.tmp / "icons" / "breeze" / "index.theme"
        self.breeze.parent.mkdir(parents=True)
        self.breeze.touch()
        self.env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.tmp), "CALLS": str(self.calls),
                    "SYSPY": str(self.python), "OS_RELEASE": str(os_release), "ICONS": str(self.tmp / "icons")}

    def script(self, path, text):
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text)
        path.chmod(0o755)
        return path

    def run_script(self, path, *args, cwd=None, **env):
        return subprocess.run([str(path), *args], cwd=cwd or self.tmp, env={**self.env, **env}, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30, check=False)

    def install(self, *args, **env):
        return self.run_script(self.app / "install.sh", *args, **env)

    def make_venv(self, *files):
        """A .venv as an earlier run left it behind."""
        (self.app / ".venv" / "bin").mkdir(parents=True)
        shutil.copy(self.python, self.app / ".venv" / "bin" / "python")
        (self.app / ".venv" / "pyvenv.cfg").write_text("include-system-site-packages = true\n")
        for name in files:
            (self.app / ".venv" / "bin" / name).touch()
        return self.app / ".venv" / "bin"


class InstallTest(ScriptTest):
    def test_first_run(self):
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("Done.", done.stdout)
        self.assertIn("-r requirements.txt", self.calls.read_text())
        self.assertIn("set_enabled('menu', True)", self.calls.read_text())

    def test_a_newer_library_of_proton_is_reported(self):
        for version, warned in (("5.1.2", False), ("5.12.0", False), ("7.0.0", True), ("10.0", True), ("", False)):
            done = self.install(CORE=version)
            self.assertEqual(done.returncode, 0, done.stdout)
            self.assertEqual(f"has version {version}" in done.stdout, warned, version)

    def test_installation_that_broke_off_is_repaired(self):
        venv = self.make_venv("fits", "has-pip", "broken-off")
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertTrue((venv / "complete").exists(), "installed again, not just called complete")

    def test_venv_of_an_older_python_is_created_again(self):
        venv = self.make_venv("complete")
        (venv / "old").touch()
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertFalse((venv / "old").exists())

    def test_venv_that_cannot_load_protons_libraries_is_created_again(self):
        venv = self.make_venv("fits", "has-pip", "complete", "no-proton")
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertFalse((venv / "no-proton").exists())

    def test_venv_without_pip(self):
        self.make_venv("fits")
        (self.system / "no-ensurepip").touch()
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertRegex(self.calls.read_text(), "sudo: .*python3-venv")      # brings ensurepip

    def test_another_python_in_path_is_not_used(self):
        self.script(self.bin / "python3", '#!/bin/sh\necho "other: $*" >> "$CALLS"\nexit 1\n')
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertNotIn("other:", self.calls.read_text())

    @unittest.skipUnless(os.path.exists("/usr/sbin/ldconfig") and "libxcb-cursor.so.0" in subprocess.run(
        ["/usr/sbin/ldconfig", "-p"], stdout=subprocess.PIPE, text=True, check=False).stdout, "needs libxcb-cursor")
    def test_ldconfig_outside_the_users_path(self):
        self.install()
        self.assertNotIn("sudo", self.calls.read_text())

    def test_user_who_may_not_install_packages(self):
        self.script(self.bin / "sudo", "#!/bin/sh\nexit 1\n")
        (self.system / "no-ensurepip").touch()
        done = self.install()
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stdout, "Could not install: python3-venv.*\n.*ask an administrator")

    def test_icons_of_a_desktop_other_than_plasma(self):
        self.breeze.unlink()
        for system, command in (("ID=ubuntu", "apt-get install -y breeze-icon-theme"),
                                ("ID=fedora", "dnf install -y breeze-icon-theme"),
                                ("ID=arch", "pacman -S --needed --noconfirm breeze-icons")):
            Path(self.env["OS_RELEASE"]).write_text(system + "\n")
            self.calls.write_text("")
            done = self.install()
            self.assertEqual(done.returncode, 0, done.stdout)
            self.assertIn(f"sudo: {command}\n", self.calls.read_text())
            self.assertNotIn("icon theme is missing", done.stdout)

    def test_missing_icons_do_not_end_the_installation(self):
        self.breeze.unlink()
        self.script(self.bin / "ldconfig", "#!/bin/sh\necho libxcb-cursor.so.0\n")
        for system, sudo in (("ID=debian", "exit 1"), ("ID=other", 'echo "sudo: $*" >> "$CALLS"')):
            Path(self.env["OS_RELEASE"]).write_text(system + "\n")
            self.script(self.bin / "sudo", f"#!/bin/sh\n{sudo}\n")
            done = self.install()
            self.assertEqual(done.returncode, 0, done.stdout)
            self.assertIn("icon theme is missing", done.stdout)
            self.assertIn("Done.", done.stdout)
        self.assertNotIn("sudo", self.calls.read_text(), "which package manager is not known")
        self.assertNotIn("Installing the Breeze", done.stdout)

    def test_help_from_another_folder(self):
        done = self.run_script("client/install.sh", "--help", cwd=self.app.parent)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("--dry-run", done.stdout)


class StartScriptTest(ScriptTest):
    def test_run_finds_its_folder(self):
        self.script(self.bin / "python3", '#!/bin/sh\npwd\n')
        link = self.tmp / "start"
        link.symlink_to(self.app / "run.sh")
        self.assertEqual(self.run_script(link).stdout.strip(), str(self.app))
        (self.tmp / "elsewhere" / "client").mkdir(parents=True)
        done = self.run_script("client/run.sh", cwd=self.app.parent, CDPATH=str(self.tmp / "elsewhere"))
        self.assertEqual(done.stdout.strip(), str(self.app))

    def test_protons_service_knows_the_app(self):
        """Its split tunneling lets the app reach the VPN server by this word in the command."""
        self.script(self.bin / "python3", '#!/bin/sh\necho "$@"\n')
        self.assertEqual(self.run_script(self.app / "run.sh", "--hidden").stdout.strip(),
                         "-X protonvpn-app -m tunnel --hidden")
        real = subprocess.run([sys.executable, "-X", "protonvpn-app", "-c", "print('starts')"], text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30, check=False)
        self.assertEqual(real.stdout, "starts\n")

    def test_apvc_loads_nothing_from_the_current_folder(self):
        (self.app / "tunnel").symlink_to(ROOT / "tunnel")
        cwd = self.tmp / "downloads"
        cwd.mkdir()
        for name in ("gi", "json", "argparse", "tunnel"):
            (cwd / f"{name}.py").write_text("print('from the current folder')\nraise SystemExit(9)\n")
        link = self.bin / "apvc"
        link.symlink_to(self.app / "apvc")
        for path in ("", ":/x", "/x:"):
            done = self.run_script(link, "status now", cwd=cwd, PYTHONPATH=path, PYTHONDONTWRITEBYTECODE="1")
            self.assertEqual(done.returncode, 2, done.stdout)       # apvc's own answer: no such command
            self.assertIn("status now", done.stdout)

    def test_apvc_with_python_3_10(self):
        """It knows no option -P."""
        self.script(self.bin / "python3", '#!/bin/sh\necho "$1"\n')
        self.assertEqual(self.run_script(self.app / "apvc", "status").stdout.strip(), "-c")


if __name__ == "__main__":
    unittest.main()
