# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Installed applications for split tunneling."""
import itertools
import os
import re
import shlex
import shutil

# like Proton: the flatpak command line without the "@@ %u @@" file forwarding
FLATPAK_RE = re.compile(r"^(.+?)(?:\s*@@|$)")


# Programs that only start another one: alone, their name would mean every app started that way.
HELPERS = re.compile(
    r"(sh|bash|dash|zsh|fish|python[\d.]*|pypy3?|perl[\d.]*|ruby[\d.]*|php[\d.]*|java|node|nodejs|gjs|mono|dotnet|electron\d*"
    r"|wine(64|-stable|-staging|-devel|-development)?|nice|ionice|nohup|setsid|firejail|gamemoderun"
    r"|gamescope|mangohud|prime-run|primusrun|optirun|flatpak)")
# A terminal is an app itself; with a command it is a helper like the ones above.
TERMINALS = re.compile(r"(konsole|xterm|gnome-terminal|kgx|xfce4-terminal|x-terminal-emulator)")
# These hand over to a program that is not their child, or get it another user's rights: it cannot be told.
OPENERS = ("xdg-open", "gtk-launch", "gio", "kioclient", "kioclient5", "kde-open", "exo-open", "systemd-run",
           "x-www-browser", "sensible-browser", "pkexec", "sudo", "kdesu", "snap")
MAX_ARGUMENT = 255      # bytes of each argument that Proton's service sees
ENV_OPTIONS_WITH_VALUE = ("-u", "--unset", "-C", "--chdir")


def _executable(app) -> str:
    """What Proton's service recognises the app by: it compares the beginning of the program's file and,
    for programs started later, of the whole command. "" if no such text means this app alone."""
    cmd = app.get_commandline() or ""
    if cmd.startswith("flatpak") or cmd.startswith("/usr/bin/flatpak"):
        match = FLATPAK_RE.search(cmd)
        return match.group(1).rstrip() if match else ""
    words = _command(cmd)
    if not words:
        return ""
    program, *args = words
    # /snap/bin/SNAP or /snap/bin/SNAP.APP: the programs of both run from /snap/SNAP/
    snap = re.match(r"/snap/bin/([\w\-]+)", program)
    if snap:
        return f"/snap/{snap.group(1)}/"
    name = os.path.basename(program)
    if name in OPENERS:
        return ""
    exe = program if "/" in program else shutil.which(program) or ""
    is_helper = HELPERS.fullmatch(name)
    if exe and (is_helper or TERMINALS.fullmatch(name)):
        # up to the first %u or the like, which the desktop fills in
        args = list(itertools.takewhile(lambda arg: not re.search("%[a-zA-Z]|^@@", arg), args))
        if is_helper and not args or any(len(os.fsencode(arg)) > MAX_ARGUMENT for arg in args):
            return ""
        return " ".join([exe, *args])
    return exe


def _command(cmd: str) -> list:
    """The words of an Exec line, without `env` and its settings in front."""
    try:
        parts = shlex.split(cmd)
    except ValueError:
        return []
    if parts and os.path.basename(parts[0]) == "env":
        parts = parts[1:]
        while parts:
            if parts[0] in ENV_OPTIONS_WITH_VALUE:
                parts = parts[2:]
            elif parts[0].startswith("-") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", parts[0]):
                parts = parts[1:]
            else:
                break
    return parts


def _rank(app) -> tuple:
    """Of several launchers of one program, the one that adds the least to it names it best:
    the browser, not a web app in it; Steam, not one of its games."""
    extra = [arg for arg in _command(app.get_commandline() or "")[1:] if not re.fullmatch("%[a-zA-Z]", arg)]
    return len(extra), (app.get_display_name() or "").lower()


def installed_apps() -> list:
    try:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
    except (ImportError, ValueError):
        return []
    apps, seen = [], set()
    for app in sorted(Gio.AppInfo.get_all(), key=_rank):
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
