# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Proton's VPN settings (kill switch, protocol, NetShield ...), shared with its own app through one file."""
import logging
import threading
import time

from proton.vpn.core.settings import Settings, SettingsPersistence

log = logging.getLogger(__name__)


def follow_file(api):
    """Turns the settings object of Proton's library (api: its entry point) into the kind below."""
    persistence = getattr(api, "_settings_persistence", None)
    if isinstance(persistence, SharedSettings):
        return
    if type(persistence) is not SettingsPersistence or not hasattr(Settings, "default"):
        log.warning("This version of Proton's library keeps its settings in a way this app does not know")
        return
    persistence.__class__ = SharedSettings
    persistence._file_lock = threading.Lock()


class SharedSettings(SettingsPersistence):
    """Proton's library reads the file once and keeps the copy: what the other app changes later would not
    count here, and the next change would write the old values back. This one looks into the file every time."""

    _file_lock = None        # Proton calls both methods below from several threads

    def get(self, user_tier):
        with self._file_lock:
            raw = self._cache_handler.load()
            if raw is None and self._cache_handler.exists:      # the other app is writing it right now
                time.sleep(0.05)
                raw = self._cache_handler.load()
            if raw is not None:
                try:
                    self._settings, self._settings_are_default = Settings.from_dict(raw, user_tier), False
                except Exception as exc:  # pylint: disable=broad-except
                    if self._settings is None:
                        raise
                    log.warning("Unusable settings file, going on with the last settings: %r", exc)
            elif self._settings_are_default:
                self._settings = Settings.default(user_tier)    # they depend on the plan, known after the sign-in
            return self._settings

    def save(self, settings):
        with self._file_lock:
            super().save(settings)
