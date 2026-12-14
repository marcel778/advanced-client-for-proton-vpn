# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The problem report must not show who the user is."""
import os
import unittest
from pathlib import Path

from tests.helpers import ROOT
from tunnel import diagnostics


class MaskTest(unittest.TestCase):
    def test_public_ipv4_at_end_of_sentence(self):
        m = diagnostics.mask("WebRTC zeigt Webseiten deine echte Adresse 93.184.216.34.")
        self.assertNotIn("93.184.216.34", m)
        self.assertIn("<IPv4>.", m)

    def test_version_numbers_untouched(self):
        self.assertIn("1.2.3.4.5", diagnostics.mask("Version 1.2.3.4.5 bleibt"))

    def test_private_kept_public_masked(self):
        m = diagnostics.mask("an 10.2.0.1, dann 8.8.8.8, Ende")
        self.assertIn("10.2.0.1", m)
        self.assertNotIn("8.8.8.8", m)

    def test_paths(self):
        home = str(Path.home())
        m = diagnostics.mask(f'File "{ROOT}/tunnel/backend.py", line 3\nFile "{home}/.config/x"')
        self.assertIn("<app>/tunnel/backend.py", m)
        self.assertIn("~/.config/x", m)
        self.assertNotIn(home, m)

    def test_user_name(self):
        user = os.environ.get("USER", "")
        if len(user) < 3:
            self.skipTest("user name too short to be masked")
        self.assertNotIn(user, diagnostics.mask(f"owner {user} started"))

    def test_secrets(self):
        m = diagnostics.mask("Konto alice-example am Anschluss", secrets=["alice-example"])
        self.assertNotIn("alice-example", m)

