# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Autostart, application-menu and KRunner entries (freedesktop .desktop
files), and the `apvc` command in ~/.local/bin."""
import os
import re
from pathlib import Path

from .i18n import tr
from .naming import APP_ID, APP_NAME

PROJECT_DIR = Path(__file__).resolve().parents[1]
RUN_SCRIPT = PROJECT_DIR / "run.sh"
CLI_SCRIPT = PROJECT_DIR / "apvc"
# session bus name of the running app (tests and demos may use another one)
DBUS_NAME = os.environ.get("APVC_DBUS_NAME", "io.github.apvc.Client")
KRUNNER_PATH = "/krunner"


def _config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))


def autostart_file() -> Path:
    return _config_home() / "autostart" / f"{APP_ID}.desktop"


def menu_file() -> Path:
    return _data_home() / "applications" / f"{APP_ID}.desktop"


def krunner_file() -> Path:
    return _data_home() / "krunner" / "dbusplugins" / f"{APP_ID}.desktop"


def cli_link() -> Path:
    return Path(os.environ.get("XDG_BIN_HOME", Path.home() / ".local" / "bin")) / "apvc"


def krunner_entry() -> str:
    return "\n".join([
        "[Desktop Entry]",
        f"Name={APP_NAME}",
        "Comment=" + tr("VPN verbinden, trennen und pausieren: tippe „vpn“"),
        "Icon=network-vpn",
        "Type=Service",
        "X-KDE-ServiceTypes=Plasma/Runner",
        f"X-KDE-PluginInfo-Name={APP_ID}",
        f"X-KDE-PluginInfo-Author={APP_NAME}",
        "X-KDE-PluginInfo-Version=1.0",
        "X-KDE-PluginInfo-License=GPL-3.0-or-later",
        "X-KDE-PluginInfo-EnabledByDefault=true",
        "X-Plasma-API=DBus",
        "X-Plasma-API-Minimum-Version=2.0",
        f"X-Plasma-DBusRunner-Service={DBUS_NAME}",
        f"X-Plasma-DBusRunner-Path={KRUNNER_PATH}",
        "X-Plasma-Request-Actions-Once=true",
        "X-Plasma-Runner-Syntaxes=vpn,vpn :q:,vpn pause",
    ]) + "\n"


def exec_quote(arg: str) -> str:
    """One argument of an Exec line, quoted as the Desktop Entry Specification
    wants it (not as a shell does): double quotes only, with `"`, backtick, `$`
    and backslash escaped inside them, `%` doubled because it starts a field
    code, and every backslash doubled once more because Exec is a string value.
    """
    text = arg.replace("%", "%%")
    if re.search(r"""[\s"'\\><~|&;$*?#()`]""", text):
        text = '"' + re.sub(r'(["`$\\])', r"\\\1", text) + '"'
    return text.replace("\\", "\\\\")


def desktop_entry(hidden: bool) -> str:
    exec_line = exec_quote(str(RUN_SCRIPT)) + (" --hidden" if hidden else "")
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={APP_NAME}",
        "GenericName=" + tr("VPN-Client"),
        "Comment=" + tr("Proton VPN mit eigener Oberfläche"),
        f"Exec={exec_line}",
        "Icon=network-vpn",
        "Terminal=false",
        "Categories=Network;Security;",
        "Keywords=VPN;Proton;WireGuard;",
        f"StartupWMClass={APP_ID}",
    ]
    if hidden:
        lines += ["X-KDE-autostart-after=panel", "X-GNOME-Autostart-enabled=true"]
    return "\n".join(lines) + "\n"


def is_enabled(kind: str) -> bool:
    if kind == "cli":
        link = cli_link()
        try:
            return link.is_symlink() and link.resolve() == CLI_SCRIPT.resolve()
        except OSError:
            return False
    return _file(kind).exists()


def _file(kind: str) -> Path:
    return {"autostart": autostart_file, "menu": menu_file, "krunner": krunner_file}[kind]()


def set_enabled(kind: str, on: bool):
    if kind == "cli":
        link = cli_link()
        if on:
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink() or link.exists():
                if not is_enabled("cli"):
                    raise FileExistsError(tr("{path} gibt es schon", path=link))
                return
            link.symlink_to(CLI_SCRIPT)
        elif is_enabled("cli"):
            link.unlink()
        return
    path = _file(kind)
    if on:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = krunner_entry() if kind == "krunner" else desktop_entry(hidden=kind == "autostart")
        path.write_text(text, encoding="utf-8")
    else:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def refresh_installed():
    """Rewrites installed entries, so they follow changes of this file."""
    for kind in ("krunner",):
        try:
            if is_enabled(kind) and _file(kind).read_text(encoding="utf-8") != krunner_entry():
                set_enabled(kind, True)
        except OSError:
            pass
