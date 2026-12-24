# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The pages before and after the main window: sign-in, waiting, the question about old sign-ins."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import settle, wait_for
from tests.interface import InterfaceCase, evaluate, items, shown_items
from PySide6.QtCore import QObject, Qt


class LoginPageTest(InterfaceCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.field = next(o for o in items(cls.win) if o.property("placeholderText") == "Passwort")

    def setUp(self):
        super().setUp()
        self.addCleanup(self.phase, "ready", busy=False)
        self.phase("login", busy=False, loginError="")

    def phase(self, name, **more):
        self.backend.update_account(phase=name, **more)
        settle()

    def fields(self):
        return evaluate(self.field, "[user.text, pass.text, code.text].join('/')")

    def shown(self, part):
        return any(part in str(o.property("text") or "") for o in shown_items(self.win.contentItem()))

    def test_the_form_is_empty_once_the_password_was_right(self):
        evaluate(self.field, "user.text = 'me'; pass.text = 'secret'")
        self.phase("login", busy=True)
        self.phase("login", busy=False, loginError="Wrong")
        self.assertEqual(self.fields(), "me/secret/")
        self.phase("twofa", loginError="")
        evaluate(self.field, "code.text = '123456'")
        with mock.patch.object(self.service, "cancel_login"):
            self.click(self.find("Zurück"))
        settle()
        self.assertEqual(self.fields(), "me/secret/", "only the code is gone")
        self.phase("loading")
        self.phase("error", loadError="Made up")           # loading failed
        self.phase("login")
        self.assertEqual(self.fields(), "//")

    def test_back_locks_the_form_until_the_old_sign_in_has_ended(self):
        evaluate(self.field, "user.text = 'me'; pass.text = 'secret'")
        self.phase("twofa")
        with mock.patch.object(self.service, "cancel_login") as cancel, mock.patch.object(self.service, "login") as login:
            self.click(self.find("Zurück"))
            cancel.assert_called_once_with()
            self.assertEqual((self.backend.account["phase"], self.backend.account["busy"]), ("login", True))
            evaluate(self.field, "submit()")
            login.assert_not_called()
            self.backend.update_account(busy=False)
            evaluate(self.field, "submit()")
            login.assert_called_once_with("me", "secret")
        self.phase("login", busy=False, loginError="Wrong")
        with mock.patch.object(self.service, "cancel_login") as cancel:
            self.backend.cancelLogin()                     # typing clears the error
            cancel.assert_not_called()
        self.assertEqual((self.backend.account["loginError"], self.backend.account["busy"]), ("", False))

    def test_the_way_through_protons_app(self):
        self.assertTrue(self.shown("starte diese App neu"))
        self.phase("twofa", securityKey=False)
        self.assertFalse(self.shown("offiziellen Proton-App"))
        self.phase("twofa", securityKey=True)
        self.assertTrue(self.shown("Sicherheitsschlüssel"))

    def test_signing_out_shows_the_waiting_page(self):
        self.phase("leaving")
        self.assertTrue(self.shown("Abmelden …"))
        self.assertFalse(self.shown("Schnell verbinden"))

    def test_old_sign_ins_are_deleted_on_request(self):
        dialog = self.win.findChild(QObject, "plainSignInDialog")
        config = self.backend._config
        self.addCleanup(config.set, "keepPlainSignIn", False)
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, XDG_CONFIG_HOME=folder):
            files = [Path(folder, "Proton", name) for name in
                     ("keyring-proton-sso-accounts.json", "keyring-proton-sso-account-me.json", "settings.json")]
            files[0].parent.mkdir()
            for file in files:
                file.write_text("{}")
            for button, left, kept in (("keepPlainSignIn", 3, True), ("deletePlainSignIn", 1, False)):
                with self.subTest(button):
                    config.set("keepPlainSignIn", False)
                    self.backend.update_account(plainSignIn=True)
                    self.assertTrue(wait_for(lambda: dialog.property("opened")))
                    self.click(dialog.findChild(QObject, button))
                    self.assertTrue(wait_for(lambda: not dialog.property("visible")))
                    self.assertEqual([len([f for f in files if f.exists()]), config.get("keepPlainSignIn")], [left, kept])
            self.assertTrue(files[2].exists())

    def test_a_question_in_front_of_the_form_has_the_keyboard(self):
        self.phase("starting")
        dialog = self.win.findChild(QObject, "plainSignInDialog")
        self.addCleanup(self.backend.update_account, plainSignIn=False)
        self.backend.update_account(plainSignIn=True)       # both come at once at the start
        self.phase("login")
        self.assertTrue(wait_for(lambda: dialog.property("opened")))
        self.type("me")
        self.assertEqual(self.fields(), "//")
        self.key(Qt.Key.Key_Escape)
        self.assertTrue(wait_for(lambda: not dialog.property("visible")))
        self.type("me")
        self.assertEqual(self.fields(), "me//")


if __name__ == "__main__":
    unittest.main()
