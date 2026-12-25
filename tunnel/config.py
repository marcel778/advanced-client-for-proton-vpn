# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Settings that belong to this app itself (not to Proton's VPN settings)."""
import contextlib
import copy
import json
import logging
import os
from pathlib import Path

from .files import number, read_json, set_aside, write_private
from .i18n import N_
from .naming import APP_ID, xdg_dir

log = logging.getLogger(__name__)

CONFIG_DIR = xdg_dir("XDG_CONFIG_HOME", ".config") / APP_ID
CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULTS = {
    # user interface language: en, de, fr or es (see i18n.LANGUAGES)
    "language": "en",
    "favorites": [],
    "recents": [],
    "connectOnStart": False,
    "closeToTray": True,
    "reduceMotion": False,
    "autoReconnect": True,
    # the user wants to keep sign-ins that lie in plain text files (see wallet.py)
    "keepPlainSignIn": False,
    # profiles: one click connects with these targets and settings
    "profiles": [
        {"id": "streaming-us", "name": N_("Streaming USA"), "icon": "media-playback-start",
         "country": "US", "feature": "streaming", "secureCore": False,
         "protocol": "", "netShield": -1, "portForwarding": None},
        {"id": "p2p", "name": N_("Torrent"), "icon": "folder-download",
         "country": "", "feature": "p2p", "secureCore": False,
         "protocol": "", "netShield": -1, "portForwarding": True},
        {"id": "secure-core", "name": N_("Maximaler Schutz"), "icon": "security-high",
         "country": "", "feature": "", "secureCore": True,
         "protocol": "", "netShield": 2, "portForwarding": None},
    ],
    # WLAN protection: off | notify | connect; scope: open (unencrypted only) | untrusted
    "wifiMode": "notify",
    "wifiScope": "open",
    "trustedNetworks": [],
    # those of them that had no password when they were trusted
    "trustedOpen": [],
    # NetShield counter: asks the VPN server's local agent (experimental, off by default)
    "netshieldStats": False,
    # list of the addresses NetShield blocks: the desktop asks for the administrator's password (see blocked_names.py)
    "netshieldNames": False,
    # global shortcut (Qt key combination, default Meta+Alt+V)
    "shortcutEnabled": False,
    "shortcut": 0x10000000 | 0x08000000 | 0x56,
    # "Fastest": by Proton's server score, or by the measured ping plus load
    "fastestBy": "proton",
    # a running pause, so it outlives the app: {"until": epoch s, "server", "country",
    # "kind": "secureCore", "tor" or "", "network": [kind, name, open] it was begun in}
    "pause": {},
    # Proton's session follows the user abroad only with address and country. This is the country
    # that its provider and position still belong to ("" = the country named there)
    "homeOf": "",
    # IP rotation: switch to another server in the same country every n minutes (0 = off)
    "rotateMinutes": 0,
    # event scripts: shell commands run on these events ("" = none)
    "scripts": {"connect": "", "disconnect": "", "drop": "", "port": ""},
    # own server lists: {"id", "name", "icon", "entries": ["DE", "CH", "NL#12", ...]}
    "serverLists": [],
    # network rules: {"id", "kind": wifi|ethernet|mobile, "name": "" (any) or a
    # Wi-Fi or connection name, "action": connect|profile|list|disconnect|none, "target": id,
    # "open": True if made in this very network while it had no password}
    "networkRules": [],
}

# Ctrl, Alt and Meta as Qt::KeyboardModifier values. A global shortcut needs one of them:
# with Shift alone it would take a capital letter from every program.
SHORTCUT_MODIFIERS = 0x04000000 | 0x08000000 | 0x10000000
FIRST_SPECIAL_KEY = 0x01000000        # Qt::Key values from here on type nothing (Escape, F1 ...)
SCRIPT_EVENTS = ("connect", "disconnect", "drop", "port")
RULE_ACTIONS = ("connect", "profile", "list", "disconnect", "none")


def takes_letters(combo: int) -> bool:
    """Whether a key combination would be missing in every program as a global shortcut."""
    return not combo & SHORTCUT_MODIFIERS and combo & 0x01ffffff < FIRST_SPECIAL_KEY


# fields of the entries of these lists that must be a text if they are set
ENTRY_TEXTS = {
    "profiles": ("icon", "country", "feature", "protocol"),
    "serverLists": ("icon",),
    "networkRules": ("target",),
}


def _entry_ok(key, entry) -> bool:
    if key not in ENTRY_TEXTS:
        return isinstance(entry, str)
    if (not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) for k in ("id", "name"))
            or not all(isinstance(entry.get(k), (str, type(None))) for k in ENTRY_TEXTS[key])):
        return False
    if key == "profiles":
        return number(entry.get("netShield", -1)) is not None
    if key == "serverLists":
        return isinstance(entry.get("entries"), list) and all(isinstance(e, str) for e in entry["entries"])
    return (entry.get("kind") in ("wifi", "ethernet", "mobile") and entry.get("action") in RULE_ACTIONS
            and isinstance(entry.get("open", False), bool))


def _clean(key, value):
    """value without what the rest of the app could not work with, None if nothing is left."""
    if key not in DEFAULTS:
        return value                      # unknown key (newer version): keep
    kind = type(DEFAULTS[key])
    if kind is int:
        return int(value) if number(value) is not None and 0 <= value < 2 ** 31 else None
    if type(value) is not kind or (key == "fastestBy" and value not in ("proton", "latency")):
        return None
    if kind is list:
        return [entry for entry in value if _entry_ok(key, entry)]
    if key == "pause":
        ok = (number(value.get("until"), 0) > 0 and all(isinstance(value.get(k), str) for k in ("server", "country"))
              and value.get("kind", "") in ("", "secureCore", "tor")
              and isinstance(value.get("network", []), list) and len(value.get("network", [])) in (0, 3))
        return value if ok or not value else None
    if kind is dict:                      # the event scripts
        return {k: v for k, v in value.items() if isinstance(v, str)}
    return value


class AppConfig:
    def __init__(self, path: Path = CONFIG_FILE):
        """path=None keeps the settings in memory only (demo mode, screenshot tool)."""
        self._path = path
        self._data = copy.deepcopy(DEFAULTS)
        self._damaged = False
        if path is None:
            return
        try:
            loaded = read_json(path, dict) or {}
        except ValueError as exc:
            log.warning("Using the default settings: %s", exc)
            self._damaged = True
            return
        for key, value in loaded.items():
            clean = _clean(key, value)
            if key == "shortcut" and clean is not None and takes_letters(clean):
                continue                  # chosen in an older version: the default again
            if clean != value:
                log.warning("Ignoring invalid values for %r in %s", key, path)
                self._damaged = True
            if clean is not None:
                self._data[key] = clean

    def rescue(self):
        """Keeps a damaged settings file under another name and writes what was
        readable anew. Returns the kept file, None if there was no damage. Not
        done while loading: `apvc` loads the settings too, but only the app can
        tell the user."""
        if not self._damaged:
            return None
        self._damaged = False
        try:
            kept = set_aside(self._path)
        except OSError as exc:
            log.warning("Could not keep the damaged settings file: %s", exc)
            return None
        if not self.save():      # full disk: leave the old file in place too, what is readable in it is still needed
            with contextlib.suppress(OSError):
                os.link(kept, self._path)
        return kept

    def get(self, key):
        value = self._data.get(key, DEFAULTS.get(key))
        if key == "scripts":
            return {**DEFAULTS["scripts"], **value}
        return value

    def set(self, key, value) -> bool:
        self._data[key] = value
        return self.save()

    def save_profile(self, profile: dict) -> list:
        profiles = [p for p in self.get("profiles") if p.get("id") != profile.get("id")]
        index = next((i for i, p in enumerate(self.get("profiles")) if p.get("id") == profile.get("id")),
                     len(profiles))
        profiles.insert(index, profile)
        self._data["profiles"] = profiles
        self.save()
        return profiles

    def delete_profile(self, profile_id: str) -> list:
        self._data["profiles"] = [p for p in self.get("profiles") if p.get("id") != profile_id]
        self.save()
        return self._data["profiles"]

    def add_recent(self, code: str):
        recents = [c for c in self._data["recents"] if c != code]
        self._data["recents"] = [code] + recents[:4]
        self.save()

    def toggle_favorite(self, code: str) -> list:
        favs = self._data["favorites"]
        self._data["favorites"] = [c for c in favs if c != code] if code in favs else favs + [code]
        self.save()
        return self._data["favorites"]

    def save(self) -> bool:
        """Never raises: callers sit in the middle of state handling. Returns whether it worked."""
        if self._path is not None:
            try:
                write_private(self._path, json.dumps(self._data, indent=2))
            except OSError as exc:
                log.warning("Could not save the settings: %s", exc)
                return False
        return True
