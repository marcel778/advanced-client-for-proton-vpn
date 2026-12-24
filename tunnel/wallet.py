# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""The system keyring (KWallet, GNOME Keyring), where Proton's library keeps the sign-in.

If it is locked or missing, the library would quietly use plain text files instead: the start
would look as if nobody were signed in, and a new sign-in, tokens and VPN key included, would
stay readable on the disk."""
import os
from pathlib import Path

from .i18n import N_
from .naming import xdg_dir

OVERRIDES = "PROTON_LOADER_OVERRIDES"     # Proton's way to choose a store, separated by spaces
CLOSED = N_("Der Schlüsselbund, der Passwortspeicher deines Systems, ist gesperrt oder fehlt. "
            "Entsperre ihn und versuch es noch einmal.")


def _choice() -> list:
    return os.environ.get(OVERRIDES, "").split()


def require():
    """Call this before the first use of Proton's library: a closed keyring is an error from then on.
    Only who asks for the text files by name (see the README) gets them."""
    if not {"keyring=json", "keyring=-json"} & set(_choice()):
        os.environ[OVERRIDES] = " ".join([*_choice(), "keyring=-json"])


def is_closed(exc: BaseException) -> bool:
    """Whether Proton's library failed because the keyring is locked or missing."""
    return (type(exc).__name__ in ("KeyringLocked", "KeyringError")
            or isinstance(exc, RuntimeError) and "keyring" in str(exc).lower())


def plain_files() -> list[Path]:
    """Sign-ins that Proton's library once wrote to plain text files, if they are not wanted."""
    if "keyring=json" in _choice():
        return []
    return sorted((xdg_dir("XDG_CONFIG_HOME", ".config") / "Proton").glob("keyring-proton-sso-*.json"))
