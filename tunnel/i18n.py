# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""User interface languages.

The source texts in the code are German. Each other language has a catalog
`tunnel/i18n/<code>.json` that maps the German text to the translation, so a
missing entry shows German instead of nothing.

- Python: `tr("Verbinde mit {name} …", name=x)` translates at the moment of the call.
  Texts in module constants are marked with `N_("…")` and translated where they are
  shown, with `tr(CONSTANT)`.
- QML: `qsTr("…")`, with `.arg()` for values. A QTranslator backed by the same
  catalog serves it, and `engine.retranslate()` refreshes every binding.
- Plurals: the catalog value may be {"one": "…", "other": "…"}; Python passes
  `n=`, QML `qsTr("%n Server", "", count)`.

Nothing here needs a QApplication, so the `apvc` command can use it too.
"""
import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

CATALOG_DIR = Path(__file__).resolve().parent / "i18n"
SOURCE = "de"
DEFAULT = "en"
# code -> name of the language in that language, in menu order
LANGUAGES = {"en": "English", "de": "Deutsch", "fr": "Français", "es": "Español"}
# Qt.locale()/QLocale names for numbers and dates
LOCALES = {"en": "en_GB", "de": "de_DE", "fr": "fr_FR", "es": "es_ES"}
ZERO_IS_SINGULAR = {"fr"}   # "0 serveur", but "0 servers"

_language = SOURCE
_catalog: dict = {}


def N_(text: str) -> str:
    """Marks a text for translation without translating it (for constants)."""
    return text


def language() -> str:
    return _language


def locale_name() -> str:
    return LOCALES.get(_language, "en_GB")


def normalize(code) -> str:
    code = (code or "").split("_")[0].split("-")[0].lower()
    return code if code in LANGUAGES else DEFAULT


def load_catalog(code: str) -> dict:
    # de.json holds only the plural forms of the German source texts
    try:
        with open(CATALOG_DIR / f"{code}.json", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        log.warning("No catalog for %s: %s", code, exc)
        return {}
    # empty strings are untranslated entries of the template
    return {k: v for k, v in data.items() if v and not k.startswith("@")}


def set_language(code) -> str:
    """Switches the language for all later tr() calls; returns the code used."""
    global _language, _catalog
    code = normalize(code)
    _catalog = load_catalog(code)
    _language = code
    return code


def lookup(text: str, n=None) -> str:
    value = _catalog.get(text)
    if isinstance(value, dict):
        one = n == 1 or n == 0 and _language in ZERO_IS_SINGULAR
        value = value.get("one" if one else "other") or value.get("other")
    return value if isinstance(value, str) and value else text


def tr(text: str, n=None, **values) -> str:
    """Translates `text`; `{name}` fields are filled from `values`, `{n}` from n."""
    out = lookup(text, n)
    if n is not None:
        values.setdefault("n", n)
    if values:
        try:
            return out.format(**values)
        except (KeyError, IndexError, ValueError):
            log.warning("Bad translation for %r: %r", text, out)
            return text.format(**values)
    return out


def qt_translator():
    """A QTranslator that serves qsTr() in QML from the current catalog."""
    from PySide6.QtCore import QTranslator

    class CatalogTranslator(QTranslator):
        def translate(self, context, source, disambiguation=None, n=-1):
            if source not in _catalog:
                return None   # not translated: Qt keeps the German source
            return lookup(source, n if n is not None and n >= 0 else None)

        def isEmpty(self):
            return False

    return CatalogTranslator()
