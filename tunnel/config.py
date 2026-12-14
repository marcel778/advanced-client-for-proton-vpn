# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Settings that belong to this app itself (not to Proton's VPN settings)."""
import copy
import json
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

from .i18n import N_
from .naming import APP_ID

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_ID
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
    # NetShield counter: asks the VPN server's local agent (experimental, off by default)
    "netshieldStats": False,
    # global shortcut (Qt key combination, default Meta+Alt+V)
    "shortcutEnabled": False,
    "shortcut": 0x10000000 | 0x08000000 | 0x56,
    # "Fastest": by Proton's server score, or by the measured ping plus load
    "fastestBy": "proton",
    # IP rotation: switch to another server in the same country every n minutes (0 = off)
    "rotateMinutes": 0,
    # event scripts: shell commands run on these events ("" = none)
    "scripts": {"connect": "", "disconnect": "", "drop": "", "port": ""},
    # own server lists: {"id", "name", "icon", "entries": ["DE", "CH", "NL#12", ...]}
    "serverLists": [],
    # network rules: {"id", "kind": wifi|ethernet|mobile, "name": "" (any) or a
    # connection name, "action": connect|profile|list|disconnect|none, "target": id}
    "networkRules": [],
}

SCRIPT_EVENTS = ("connect", "disconnect", "drop", "port")
RULE_ACTIONS = ("connect", "profile", "list", "disconnect", "none")


def _valid(key, value) -> bool:
    """Whether a loaded value has the type the rest of the app relies on."""
    default = DEFAULTS.get(key)
    if key not in DEFAULTS:
        return True                       # unknown key (newer version): keep
    if key == "profiles":
        return isinstance(value, list) and all(
            isinstance(p, dict) and isinstance(p.get("id"), str) and isinstance(p.get("name"), str)
            for p in value)
    if key == "serverLists":
        return isinstance(value, list) and all(
            isinstance(l, dict) and isinstance(l.get("id"), str) and isinstance(l.get("name"), str)
            and isinstance(l.get("entries"), list) and all(isinstance(e, str) for e in l["entries"])
            for l in value)
    if key == "networkRules":
        return isinstance(value, list) and all(
            isinstance(r, dict) and isinstance(r.get("id"), str) and r.get("kind") in ("wifi", "ethernet", "mobile")
            and isinstance(r.get("name"), str) and r.get("action") in RULE_ACTIONS
            and isinstance(r.get("target", ""), str)
            for r in value)
    if key == "scripts":
        return isinstance(value, dict) and all(isinstance(v, str) for v in value.values())
    if key == "fastestBy":
        return value in ("proton", "latency")
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        return isinstance(value, int) and not isinstance(value, bool)
    if isinstance(default, list):
        return isinstance(value, list) and all(isinstance(v, str) for v in value)
    return isinstance(value, type(default))


class AppConfig:
    def __init__(self, path: Path = CONFIG_FILE):
        """path=None keeps the settings in memory only (demo mode, screenshot tool)."""
        self._path = path
        self._data = copy.deepcopy(DEFAULTS)
        if path is None:
            return
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(loaded, dict):
            return
        for key, value in loaded.items():
            if _valid(key, value):
                self._data[key] = value
            else:
                log.warning("Ignoring invalid value for %r in %s", key, path)

    def get(self, key):
        value = self._data.get(key, DEFAULTS.get(key))
        if key == "scripts":
            return {**DEFAULTS["scripts"], **value}
        return value

    def set(self, key, value):
        self._data[key] = value
        self.save()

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

    def save(self):
        """Never raises: callers sit in the middle of state handling."""
        if self._path is None:
            return
        # only for the user: the file holds script commands and network names
        try:
            self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                os.fchmod(fh.fileno(), 0o600)     # an older file may have been 0644
                fh.write(json.dumps(self._data, indent=2))
            tmp.replace(self._path)
        except OSError as exc:
            log.warning("Could not save the settings: %s", exc)
