# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Translations: one word for one thing (the list is in CONTRIBUTING.md), and plural forms."""
import re
import unittest

from tests import helpers  # noqa: F401  (project path)
from tunnel import i18n

# What crept in before -> what the app says instead. German is checked in the source texts.
AVOID = {
    "de": {r"Taskleiste": "Systembereich", r"Leak-Test": "Leakage-Test", r"Skript": "Befehl",
           r"Computer": "Rechner", r"Home-Ordner": "persönlicher Ordner",
           r"Protons (eigene )?App\b": "die offizielle Proton-App", r"\bIhr(e[mnrs]?)?\b|\bIhnen\b": "du"},
    "en": {r"[Ll]eakage": "leak test", r"[Ss]plit tunneling": "Split Tunneling", r"[Pp]ort forwarding": "Port Forwarding",
           r"\bcannot\b|\b(do|does|did|is|are|could|will) not\b": "the short form, such as can't",
           r"\bswitch(ed)? (on|off)\b": "turn on, turn off", r"Cancelled": "Canceled"},
    "fr": {r"(?i)\b(tu|te|toi|ton|ta|tes)\b|\w+e-(le|la|les)\b": "vous", r"\bapps?\b(?!})": "application",
           r"\b(vraie|véritable) adresse": "adresse réelle", r"application officielle Proton|application de Proton": "application officielle de Proton",
           r" [:;?!»]|« | %(?![\dn])": "a non-breaking space (U+00A0) there"},
    "es": {r"(?i)\busted(es)?\b": "tú", r"(?i)(?<!menú de )\baplicaci(ón|ones)\b": "app", r"\bequipo\b": "ordenador",
           r"\bel VPN\b": "la VPN", r"\bla terminal\b": "el terminal", r" …": "… without a space"},
}


def texts(code):
    """Every text of the language with its German source."""
    for source, value in i18n.load_catalog("en" if code == "de" else code).items():
        for text in [source] if code == "de" else value.values() if isinstance(value, dict) else [value]:
            yield source, text


class TranslationsTest(unittest.TestCase):
    def test_one_word_for_one_thing(self):
        for code in i18n.LANGUAGES:
            avoid = {r"(?!Kill Switch)(?i:kill[ -]switch)": "Kill Switch", **AVOID.get(code, {})}
            for source, text in texts(code):
                for pattern, instead in avoid.items():
                    found = re.search(pattern, text)
                    self.assertIsNone(found, f"{code}: use {instead!r} in {text!r} ({source!r})")

    def test_french_uses_the_singular_for_zero(self):
        self.addCleanup(i18n.set_language, i18n.language())
        for code, expected in (("fr", ["0 application", "1 application", "2 applications"]),
                               ("en", ["0 apps", "1 app", "2 apps"]), ("de", ["0 Apps", "1 App", "2 Apps"])):
            i18n.set_language(code)
            self.assertEqual([i18n.tr("{n} Apps", n=n) for n in range(3)], expected)


if __name__ == "__main__":
    unittest.main()
