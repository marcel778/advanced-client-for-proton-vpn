# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Diagnostics: the app's log kept in memory for the log view, and a problem
report that can be shared without giving away who you are.

The report masks e-mail addresses, public IP addresses, long tokens, the
account name and the names of networks; scripts are only listed as set or
empty, because they may contain passwords (a qBittorrent login, say).
"""
import collections
import ipaddress
import logging
import os
import platform
import re
import subprocess
import time
from pathlib import Path

from . import __version__
from .i18n import tr

PROJECT_DIR = Path(__file__).resolve().parents[1]
MAX_LINES = 2000

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# a dot next to the address is fine (end of a sentence), a dot plus digit is not
_IPV4 = re.compile(r"(?<!\d)(?<!\d\.)(\d{1,3}(?:\.\d{1,3}){3})(?!\d)(?!\.\d)")
_IPV6 = re.compile(r"(?<![\w:])((?:[0-9a-fA-F]{1,4}:){2,7}[0-9a-fA-F]{0,4}|(?:[0-9a-fA-F]{1,4}:){1,6}:[0-9a-fA-F:]*)(?![\w:])")
_TOKEN = re.compile(r"(?<![\w/.-])[A-Za-z0-9+/_=-]{28,}(?![\w/.-])")
_MAC = re.compile(r"(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b")
_MAC_IFNAME = re.compile(r"\b(en|wl|ww)x[0-9a-f]{12}\b")
_KEYVAL = re.compile(r"(?i)\b(password|passwort|token|secret|key|uid|session)([=: ]{1,3})([^<\s]\S*)")
KEEP_IPS = {"10.2.0.1", "10.2.0.2", "127.0.0.1", "0.0.0.0"}


class RingHandler(logging.Handler):
    """Keeps the last MAX_LINES formatted log lines."""

    def __init__(self):
        super().__init__(level=logging.INFO)
        self.lines = collections.deque(maxlen=MAX_LINES)
        self.listener = None        # called (from any thread) after each new line
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S"))

    def emit(self, record):
        try:
            text = self.format(record)
        except Exception:  # pylint: disable=broad-except
            return
        self.lines.append((record.levelno, text))
        if self.listener is not None:
            self.listener()

    def text(self, min_level=logging.INFO) -> str:
        return "\n".join(t for level, t in list(self.lines) if level >= min_level)


_handler = None


def install(debug: bool = False) -> RingHandler:
    """Console output stays at WARNING (DEBUG with --debug); the log view gets INFO."""
    global _handler
    if _handler is not None:
        return _handler
    root = logging.getLogger()
    for h in root.handlers:
        if h.level == logging.NOTSET:
            h.setLevel(logging.DEBUG if debug else logging.WARNING)
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    _handler = RingHandler()
    root.addHandler(_handler)
    return _handler


def handler() -> RingHandler:
    return _handler or install()


# ---------- masking ----------
def _mask_ip(match) -> str:
    text = match.group(1)
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return text
    if text in KEEP_IPS or ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
        return text
    return "<IPv4>" if ip.version == 4 else "<IPv6>"


def _user_name() -> str:
    try:
        import getpass
        return getpass.getuser()
    except Exception:  # pylint: disable=broad-except
        return ""


def mask(text: str, secrets=()) -> str:
    """Removes what identifies the user from text."""
    # paths in tracebacks and error texts: the project folder, then the home folder
    text = text.replace(str(PROJECT_DIR), "<app>")
    home = str(Path.home())
    if len(home) > 1:
        text = re.sub(re.escape(home) + r"(?![\w.-])", "~", text)
    for secret in sorted({s for s in secrets if s and len(s) >= 3}, key=len, reverse=True):
        text = text.replace(secret, tr("<privat>"))
    user = _user_name()
    if len(user) >= 3:
        text = re.sub(r"(?<![\w.-])" + re.escape(user) + r"(?![\w-])", tr("<privat>"), text)
    removed = tr("<entfernt>")
    text = re.sub(r"(?i)(authorization|cookie)(\W{1,3}).*", lambda m: m.group(1) + m.group(2) + removed, text)
    text = _KEYVAL.sub(lambda m: m.group(1) + m.group(2) + removed, text)
    text = _EMAIL.sub(tr("<E-Mail>"), text)
    text = _IPV4.sub(_mask_ip, text)
    text = _IPV6.sub(_mask_ip, text)
    text = _MAC.sub("<MAC>", text)
    text = _MAC_IFNAME.sub(lambda m: m.group(1) + "x<MAC>", text)
    text = _TOKEN.sub(_mask_token, text)
    return text


def _mask_token(match) -> str:
    """Base64 and hex strings look like keys; package names and paths do not."""
    text = match.group(0)
    mixed = re.search(r"[a-z]", text) and re.search(r"[A-Z]", text) and re.search(r"\d", text)
    hexish = len(text) >= 32 and re.fullmatch(r"[0-9a-fA-F]+", text)
    return "<Token>" if mixed or hexish else text


# ---------- report ----------
def _cmd(*args, timeout=4) -> str:
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                             env={"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
        return res.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _os_name() -> str:
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip('"')
    except OSError:
        pass
    return platform.system()


def system_info() -> list:
    import PySide6
    rows = [
        (tr("System"), _os_name()),
        (tr("Kernel"), platform.release()),
        (tr("Desktop"), os.environ.get("XDG_CURRENT_DESKTOP", "") + " / " + os.environ.get("XDG_SESSION_TYPE", "")),
        ("Python", platform.python_version()),
        ("PySide6", PySide6.__version__),
        ("NetworkManager", _cmd("nmcli", "--version").replace("nmcli tool, version ", "")),
        # git describe in a clone (v1.0.0-3-gabc1234 = 3 commits later), the release number otherwise
        (tr("App-Version"), _cmd("git", "-C", str(PROJECT_DIR), "describe", "--tags", "--always", "--dirty")
         or __version__),
    ]
    packages = _cmd("dpkg-query", "-W", "-f=${Package} ${Version}\\n", "python3-proton*", "proton-vpn-gnome-desktop", "proton-vpn-linux")
    for line in packages.splitlines():
        name, _, version = line.partition(" ")
        if version:
            rows.append((name, version))
    return rows


def build_report(backend) -> str:
    """The text of a problem report, already masked."""
    status = dict(backend.status)
    account = dict(backend.account)
    app = backend.appConfig
    network = backend.wifi
    secrets = [account.get("name", ""), account.get("homeIp", ""), account.get("homeIsp", ""),
               network.get("ssid", ""), (network.get("network") or {}).get("name", "")]
    secrets += list(app.get("trustedNetworks") or [])
    secrets += [r.get("name", "") for r in backend.config_value("networkRules") or []]

    out = [tr("Problembericht Advanced Client for Proton VPN · {time}", time=time.strftime('%Y-%m-%d %H:%M:%S')), ""]
    out.append("== " + tr("System") + " ==")
    out += [f"{k}: {v}" for k, v in system_info()]
    out += ["", "== " + tr("Konto") + " =="]
    out.append(tr("Tarif: {plan} (Stufe {tier})", plan=account.get('plan', ''), tier=account.get('tier', '')))
    out.append(tr("Phase: {phase}", phase=account.get('phase', '')))
    if account.get("loadError"):
        out.append(tr("Startfehler: {error}", error=account['loadError']))

    out += ["", "== " + tr("Verbindung") + " =="]
    for key in ("state", "server", "countryCode", "city", "entryCode", "protocol", "load", "features",
                "forwardedPort", "error", "reconnectAttempt", "pausedUntil"):
        out.append(f"{key}: {status.get(key, '')}")
    out.append(f"ip: {tr('vorhanden') if status.get('ip') else '–'}")

    out += ["", "== " + tr("Proton-Einstellungen") + " =="]
    settings = backend.settings
    for key in ("killSwitch", "protocol", "netShield", "vpnAccelerator", "portForwarding", "moderateNat", "ipv6"):
        out.append(f"{key}: {settings.get(key, '')}")
    dns = settings.get("customDns") or {}
    out.append("customDns: " + tr("{state}, {n} Server", state=tr("an") if dns.get("enabled") else tr("aus"),
                                  n=len(dns.get("servers") or [])))
    out.append("protunProtocols: " + (tr("vorhanden") if settings.get("protunAvailable") else tr("fehlen")))
    split = backend.splitTunneling
    out.append("splitTunneling: " + tr("{state}, Modus {mode}, {apps}, {ranges}",
                                       state=tr("an") if split.get('enabled') else tr("aus"),
                                       mode=split.get('mode', ''),
                                       apps=tr("{n} Apps", n=len(split.get('apps') or [])),
                                       ranges=tr("{n} Adressbereiche", n=len(split.get('ipRanges') or []))))

    out += ["", "== " + tr("App-Einstellungen") + " =="]
    for key in ("autoReconnect", "connectOnStart", "closeToTray", "wifiMode", "wifiScope", "netshieldStats",
                "fastestBy", "rotateMinutes"):
        out.append(f"{key}: {app.get(key, backend.config_value(key))}")
    out.append(f"trustedNetworks: {len(app.get('trustedNetworks') or [])}")
    scripts = backend.config_value("scripts") or {}
    out.append("scripts: " + ", ".join(f"{k} {tr('gesetzt') if v.strip() else tr('leer')}" for k, v in scripts.items()))
    out.append(f"serverLists: {len(backend.config_value('serverLists') or [])}")
    rules = backend.config_value("networkRules") or []
    out.append("networkRules: " + (", ".join(f"{r['kind']}{tr('(Name)') if r.get('name') else tr('(alle)')} -> {r['action']}"
                                             for r in rules) or tr("keine")))

    out += ["", "== " + tr("Netzwerk") + " =="]
    net = network.get("network") or {}
    out.append(tr("Art: {kind}, Gerät: {device}", kind=net.get('kind', tr('keins')), device=net.get('device', '')))
    out.append(tr("WLAN: {wifi}, offen: {open}, vertrauenswürdig: {trusted}",
                  wifi=tr('ja') if network.get('ssid') else tr('nein'),
                  open=network.get('open'), trusted=network.get('trusted')))
    routes = _cmd("ip", "route", "show", "default")
    out.append(tr("Standardrouten:"))
    out += ["  " + line for line in routes.splitlines()] or ["  –"]
    links = _cmd("ip", "-brief", "link")
    out.append(tr("Schnittstellen:"))
    out += ["  " + line for line in links.splitlines()]

    leak = backend.leakTest
    if leak.get("checks"):
        out += ["", "== " + tr("Letzter Leakage-Test") + " =="]
        out += [f"{c['title']}: {c['result']} – {c['detail']}" for c in leak["checks"]]

    out += ["", "== " + tr("Protokoll (letzte Einträge)") + " =="]
    out.append(handler().text(logging.INFO)[-60000:] or tr("(leer)"))
    return mask("\n".join(str(line) for line in out), secrets) + "\n"
