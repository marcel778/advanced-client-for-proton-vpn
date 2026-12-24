# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Autostart, application-menu and KRunner entries (freedesktop .desktop
files), and the `apvc` command in ~/.local/bin."""
import logging
import os
import re
from pathlib import Path

from . import i18n
from .i18n import N_, tr
from .naming import APP_ID, APP_NAME, xdg_dir

log = logging.getLogger(__name__)

PROJECT_DIR = Path(__file__).resolve().parents[1]
RUN_SCRIPT = PROJECT_DIR / "run.sh"
CLI_SCRIPT = PROJECT_DIR / "apvc"
# session bus name of the running app (tests and demos may use another one)
DBUS_NAME = os.environ.get("APVC_DBUS_NAME", "io.github.apvc.Client")
DEMO_DBUS_NAME = "io.github.apvc.Demo"
KRUNNER_PATH = "/krunner"


def _config_home() -> Path:
    return xdg_dir("XDG_CONFIG_HOME", ".config")


def _data_home() -> Path:
    return xdg_dir("XDG_DATA_HOME", ".local", "share")


def autostart_file() -> Path:
    return _config_home() / "autostart" / f"{APP_ID}.desktop"


def menu_file() -> Path:
    return _data_home() / "applications" / f"{APP_ID}.desktop"


def krunner_file() -> Path:
    return _data_home() / "krunner" / "dbusplugins" / f"{APP_ID}.desktop"


def cli_link() -> Path:
    return xdg_dir("XDG_BIN_HOME", ".local", "bin") / "apvc"


def _in_all_languages(key: str, *texts: str) -> list:
    """One line per language of the app; the desktop picks its own. English is the one
    without a mark. Several texts make a list, separated by commas."""
    lines = []
    for code in i18n.LANGUAGES:
        catalog = i18n.load_catalog(code)
        mark = "" if code == i18n.DEFAULT else f"[{code}]"
        lines.append(f"{key}{mark}=" + ",".join(catalog.get(t, t) for t in texts))
    return lines


def krunner_entry() -> str:
    return "\n".join([
        "[Desktop Entry]",
        f"Name={APP_NAME}",
        *_in_all_languages("Comment", N_("VPN verbinden, trennen und pausieren: Tippe „vpn“")),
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
        # KRunner asks the app only for input that starts with one of dbus_api.KEYWORDS
        "X-Plasma-Runner-Match-Regex=(?i)^(vpn|apvc|proton)",
        "X-Plasma-Runner-Min-Letter-Count=3",
        "X-Plasma-Runner-Syntaxes=vpn,vpn :q:,vpn pause",
        # no commas in these texts: a comma separates the entries
        *_in_all_languages("X-Plasma-Runner-Syntax-Descriptions", N_("Zeigt die Befehle für das VPN"),
                           N_("Verbindet mit einem Land oder Profil"), N_("Pausiert das VPN")),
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


def exec_args(line: str) -> list:
    """The arguments of an Exec line: undoes exec_quote()."""
    found = re.findall(r'''"((?:[^"\\]|\\.)*)"|([^\s"]+)''', line.replace("\\\\", "\\"))
    return [(re.sub(r"\\(.)", r"\1", quoted) or plain).replace("%%", "%") for quoted, plain in found]


def _needs_sh() -> bool:
    """KDE and GLib do not find a program with % in its path, and systemd, which starts the
    autostart entries, refuses all of these; as an argument of sh they are fine."""
    return re.search(r"""[%'"$`]""", str(RUN_SCRIPT)) is not None


def desktop_entry(hidden: bool, texts=_in_all_languages) -> str:
    exec_line = ("/bin/sh " if _needs_sh() else "") + exec_quote(str(RUN_SCRIPT)) + (" --hidden" if hidden else "")
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={APP_NAME}",
        *texts("GenericName", N_("VPN-Client")),
        *texts("Comment", N_("Proton VPN mit eigener Oberfläche")),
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


def _file(kind: str) -> Path:
    return {"autostart": autostart_file, "menu": menu_file, "krunner": krunner_file}[kind]()


def _exec_of(path: Path) -> list:
    """The arguments of the Exec line of an autostart or menu entry; [] if there is no entry
    or it was switched off elsewhere."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return []
    line = re.search(r"^Exec\s*=(.*)$", text, re.MULTILINE)
    # GNOME's tools and KDE's have different keys for "off"
    off = re.search(r"^(Hidden\s*=\s*true|X-GNOME-Autostart-enabled\s*=\s*false)\s*$", text,
                    re.MULTILINE | re.IGNORECASE)
    return [] if line is None or off else exec_args(line[1])


def _in_one_language(kind: str) -> bool:
    """Whether the entry is one that version 1.0.0 wrote, in the language the app had then."""
    text = _file(kind).read_text(encoding="utf-8")
    catalogs = map(i18n.load_catalog, i18n.LANGUAGES)
    return any(text == desktop_entry(kind == "autostart", lambda key, name, c=c: [f"{key}={c.get(name, name)}"])
               for c in catalogs)


def _leads_here(arg: str) -> bool:
    """Whether an argument is the run.sh of this copy, or a command for a shell that starts it."""
    if arg.endswith("/run.sh") and Path(arg).resolve() == RUN_SCRIPT.resolve():
        return True
    command = re.sub(r"(?<!\S)(~|\$HOME|\$\{HOME\})(?=/)", lambda _: str(Path.home()), arg)
    # also: cd FOLDER && ./run.sh
    return re.search(r"(?<![\w/])" + re.escape(str(RUN_SCRIPT.parent))
                     + r"""(/|/?["']?\s*(&&|;)\s*(exec\s+)?\./)run\.sh(?![\w.-])""", command) is not None


def _own_link(link: Path) -> bool:
    """A link this app made: to the apvc of some copy of it, or to one that is gone."""
    if not link.is_symlink():
        return False
    target = link.parent / os.readlink(link)
    return target.name == "apvc" and (not target.exists() or (target.resolve().parent / "tunnel" / "cli.py").exists())


def is_enabled(kind: str) -> bool:
    """Whether the entry is there and leads to this copy of the app."""
    if kind == "krunner":
        return krunner_file().exists()       # names no folder, only the D-Bus service
    try:
        if kind == "cli":
            return cli_link().is_symlink() and cli_link().resolve() == CLI_SCRIPT.resolve()
        return any(map(_leads_here, _exec_of(_file(kind))))
    except (OSError, RuntimeError, ValueError):      # a link that leads to itself, a damaged entry
        return False


def set_enabled(kind: str, on: bool):
    if kind == "cli":
        link = cli_link()
        if _own_link(link):
            link.unlink()
        if on:
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink() or link.exists():
                raise FileExistsError(tr("{path} gibt es schon", path=link))
            link.symlink_to(CLI_SCRIPT)
        return
    path = _file(kind)
    if on:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = krunner_entry() if kind == "krunner" else desktop_entry(hidden=kind == "autostart")
        path.write_text(text, encoding="utf-8")
    else:
        path.unlink(missing_ok=True)


def _is_stale(kind: str) -> bool:
    if kind == "krunner":
        return is_enabled(kind) and krunner_file().read_bytes() != krunner_entry().encode()
    if kind == "cli":
        return _own_link(cli_link()) and not cli_link().exists()
    args = _exec_of(_file(kind))
    via_sh = args[:1] == ["/bin/sh"]
    run = next(iter(args[via_sh:]), "")
    # only what desktop_entry() writes, not a command of the user's such as sh -c "sleep 15; /path/run.sh"
    if not (run.startswith("/") and run.endswith("/run.sh")):
        return False
    return not Path(run).exists() or (run == str(RUN_SCRIPT) and (_needs_sh() and not via_sh or _in_one_language(kind)))


def refresh_installed():
    """Rewrites the KRunner entry when this file has changed, the unchanged ones of version 1.0.0,
    which know only one language, and those that start nothing: their project folder has been moved or
    deleted, or its path has characters that 1.0.0 did not allow for. All others stay as they are, also
    those that start the app in a way of the user's own: they may have been edited or belong to another copy."""
    for kind in ("krunner", "autostart", "menu", "cli"):
        try:
            if _is_stale(kind):
                set_enabled(kind, True)
        except (OSError, ValueError) as exc:
            log.warning("Could not refresh the %s entry: %r", kind, exc)
