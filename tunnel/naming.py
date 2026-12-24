# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""The app's name, the user's folders, and names from outside."""
import os
import unicodedata
from pathlib import Path

APP_NAME = "Advanced Client for Proton VPN"
APP_ID = "advanced-client-for-proton-vpn"     # folders, .desktop file, KDE shortcut component


def xdg_dir(variable: str, *default: str) -> Path:
    """The folder an XDG variable names. Empty and relative values count as not
    set, as the XDG Base Directory Specification says; default is below $HOME."""
    value = os.environ.get(variable, "")
    return Path(value) if os.path.isabs(value) else Path.home().joinpath(*default)


def visible(name: str) -> str:
    """name with a mark in place of every line break, control character and invisible one.
    Anybody can choose the name of a network: line breaks would push the app's warning out of
    sight, others turn the direction of the text around, and a terminal carries out what is in
    them. Joiners stay, emoji and some scripts need them."""
    return "".join(ch if ch in "\u200c\u200d" or unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp")
                   else "\ufffd" for ch in name)
