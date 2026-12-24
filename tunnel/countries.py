# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Localized country names from the system's iso-codes package."""
import gettext
import json
import unicodedata
from functools import lru_cache

from . import i18n

ISO_JSON = "/usr/share/iso-codes/json/iso_3166-1.json"


@lru_cache(maxsize=1)
def _english_names() -> dict:
    try:
        with open(ISO_JSON, encoding="utf-8") as f:
            data = json.load(f)["3166-1"]
    except OSError:
        return {}
    return {c["alpha_2"]: c.get("common_name", c["name"]) for c in data}


@lru_cache(maxsize=8)
def _translation(lang: str):
    return gettext.translation("iso_3166-1", languages=[lang], fallback=True)


# Proton uses "UK" for the United Kingdom, iso-codes uses "GB".
_ALIASES = {"UK": "GB", "EL": "GR"}
# short everyday names where iso-codes has long ones, per UI language
_OVERRIDES = {
    "en": {"GB": "United Kingdom", "US": "United States", "XK": "Kosovo"},
    "de": {"GB": "Großbritannien", "US": "USA", "XK": "Kosovo"},
    "fr": {"GB": "Royaume-Uni", "US": "États-Unis", "XK": "Kosovo"},
    "es": {"GB": "Reino Unido", "US": "Estados Unidos", "XK": "Kosovo"},
}


def iso_code(code: str) -> str:
    code = code.upper()
    return _ALIASES.get(code, code)


def country_name(code: str) -> str:
    """Returns the country name in the app's language."""
    code = iso_code(code)
    lang = i18n.language()
    overrides = _OVERRIDES.get(lang, _OVERRIDES["en"])
    if code in overrides:
        return overrides[code]
    english = _english_names().get(code)
    if not english:
        return code
    return english if lang == "en" else _translation(lang).gettext(english)


def sort_key(name: str) -> str:
    """Sorts Österreich with the O and États-Unis with the E."""
    return "".join(c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c)).casefold()


# Secure Core entry servers sit in these cities (Proton's own data has no coordinates for them).
SECURE_CORE_ENTRIES = {"CH": (47.37, 8.54), "IS": (64.15, -21.94), "SE": (59.33, 18.07)}


PROTECTION = {"secureCore": "Secure Core", "tor": "Tor"}     # chosen for more protection: never replaced by less


def protection(features) -> str:
    """The key in PROTECTION for a server with these features, "" for an ordinary one."""
    return next((key for key in PROTECTION if key in (features or [])), "")


def entry_fields(entry: str, exit_code: str) -> dict:
    """Status fields for the Secure Core entry country, empty when there is none."""
    entry, exit_code = (entry or "").upper(), (exit_code or "").upper()
    if entry and entry != exit_code and entry in SECURE_CORE_ENTRIES:
        lat, lon = SECURE_CORE_ENTRIES[entry]
        return {"entryCode": entry, "entryName": country_name(entry), "entryLat": lat, "entryLon": lon}
    return {"entryCode": "", "entryName": "", "entryLat": 0.0, "entryLon": 0.0}
