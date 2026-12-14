# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Installed applications for split tunneling (same rules as Proton's GTK app)."""
import os
import re
import shlex
import shutil

# like Proton: the flatpak command line without the "@@ %u @@" file forwarding
FLATPAK_RE = re.compile(r"^(.+?)(?:\s*@@|$)")


def _executable(app) -> str:
    cmd = app.get_commandline() or ""
    if cmd.startswith("flatpak") or cmd.startswith("/usr/bin/flatpak"):
        match = FLATPAK_RE.search(cmd)
        return match.group(1).rstrip() if match else ""
    if cmd.startswith("/snap/bin/"):
        match = re.search(r"/snap/bin/([\w\-.]*)", cmd)
        return f"/snap/{match.group(1)}/" if match else ""
    exe = _program(cmd)
    if exe and "/" not in exe:
        exe = shutil.which(exe) or ""
    return exe


SHELLS = ("sh", "bash", "dash", "zsh")
ENV_OPTIONS_WITH_VALUE = ("-u", "--unset", "-C", "--chdir")


def _program(cmd: str) -> str:
    """The program an Exec line really starts: not `env` in front of it, and
    nothing at all for `sh -c ...` wrappers, where it cannot be told. (Taking
    the first word would list such apps as /usr/bin/env or /bin/sh and tunnel
    every program started that way.)"""
    try:
        parts = shlex.split(cmd)
    except ValueError:
        return ""
    if parts and os.path.basename(parts[0]) == "env":
        parts = parts[1:]
        while parts:
            if parts[0] in ENV_OPTIONS_WITH_VALUE:
                parts = parts[2:]
            elif parts[0].startswith("-") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", parts[0]):
                parts = parts[1:]
            else:
                break
    if not parts or os.path.basename(parts[0]) in SHELLS:
        return ""
    return parts[0]


def installed_apps() -> list:
    try:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
    except (ImportError, ValueError):
        return []
    apps, seen = [], set()
    # sorted first, so which of several launchers of one program is listed
    # does not depend on the order Gio happens to return them in
    for app in sorted(Gio.AppInfo.get_all(), key=lambda a: (a.get_display_name() or "").lower()):
        if not app.should_show():
            continue
        if (app.get_id() or "") in ("proton.vpn.app.gtk.desktop", "advanced-client-for-proton-vpn.desktop"):
            continue
        exe = _executable(app)
        if not exe or exe in seen:
            continue
        seen.add(exe)
        icon = app.get_icon()
        icon_name = ""
        if icon is not None:
            names = getattr(icon, "get_names", None)
            if names:
                icon_name = (names() or [""])[0]
            elif hasattr(icon, "get_file"):
                icon_name = icon.get_file().get_path() or ""
        apps.append({"name": app.get_display_name(), "path": exe, "icon": icon_name})
    return sorted(apps, key=lambda a: a["name"].lower())
