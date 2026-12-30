# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Diagnostics: the app's log kept in memory for the log view, and a problem
report that can be shared without giving away who you are.

The report and the copied log mask e-mail addresses, public IP addresses, what
looks like a password or key, the account name and the names of networks.
Scripts are only listed as set or empty and their output is left out, because
both may contain passwords (a qBittorrent login, say).
"""
import collections
import importlib.metadata
import ipaddress
import json
import logging
import os
import platform
import re
import subprocess
import time
import unicodedata
from pathlib import Path

from . import __version__
from .i18n import tr
from .routes import VIRTUAL_CARDS
from .wifi import NET_DIR

PROJECT_DIR = Path(__file__).resolve().parents[1]
MAX_LINES = 2000
MAX_LINE_CHARS = 10000     # an error can quote what a server or another program sent
REPORT_CHARS = 60000       # how much of the log a problem report takes

# ---- addresses
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+(?:@|%40)[\w-]+(?:\.[\w-]+)+")
# a dot next to the address is fine (end of a sentence), a dot plus digit is not
_IPV4 = re.compile(r"(?<!\d)(?<!\d\.)(\d{1,3}(?:\.\d{1,3}){3})(?!\d)(?!\.\d)")
# ip-192-0-2-1-dyn.example.net, but not the rest of 2026-01-31-18-30-15
_IPV4_DASHES = re.compile(r"(?<!\d)(?<!\b20\d\d-\d\d-)(\d{1,3}(?:-\d{1,3}){3})(?!-?\d)")
_IPV4_SHORT = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){2}\.x{1,3}\b")      # Proton shortens the home address
# also matches a time of day: _mask_ip() decides
_IPV6 = re.compile(r"(?<![0-9A-Za-z])([0-9A-Fa-f]{0,4}:[0-9A-Fa-f:]*:[0-9A-Fa-f:.]*)")
_MAC = re.compile(r"(?i)(?<![0-9a-f])(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}(?![0-9a-f])")
_MAC_PLAIN = re.compile(r"(?i)(?<![0-9a-z])(?=\d*[a-f])(?=[a-f]*\d)[0-9a-f]{12}(?![0-9a-z])")
_MAC_IFNAME = re.compile(r"\b(en|wl|ww)x[0-9a-f]{12}\b")
_UUID = re.compile(r"(?i)\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")

# ---- values that a word in front of them gives away; group 1 stays
_KEYVAL = re.compile(r"""(?ix) (
      (?: (?: (?<![\w.-]) | (?<=\.)(?=[\w-]*(?:["']|[ \t]*=|:\S)) )          # not a logger (x.session_holder: …)
          (?=[\w-]*(?:passw|pwd|passphrase|token|secret|session|api[_-]?key))
          (?!\w*(?:error|exception|locked)\b)       # KeyError, KeyringLocked: their text is what a report is for
          [\w-]+
        | \bkey\b | \bpass\b | \b[us]id\b
      ) ["']? [ \t]* [=:] [ \t]* )
    (?: "[^"\n]*" | '[^'\n]*' | (?!<)[^\s&,;]+ )""")
_LABELLED = (
    # Proton's agent library logs every status of the connection
    re.compile(r"(ConnectionDetails \{)[^{}\n]*"),             # home address, home country
    re.compile(r"(forwarded_port: Some\()\d+"),
    # the names of Proton's keyring entries and lock files hold the account name in base32
    re.compile(r"(proton-sso-(?:account-)?)(?!accounts?\b)[a-z2-7]+"),
    re.compile(r"(?i)((?:authorization|cookie)(?:[\"']?\s*[:=]|\s+basic\b)).*"),     # not "authorization failed"
    re.compile(r"(?i)(\bbearer\s+)[\w.~+/=-]{8,}"),
    re.compile(r"(://)[^\s/]+(?=@)"),                          # login in a web address
    re.compile(r"((?:^|\s)(?:-u|--user)[ =])\S+"),             # curl
    re.compile(r"(?i)(\b(?:password|passwort|passphrase)[ \t]*[=:][ \t]*)[^\n]+"),
    _KEYVAL,
    re.compile(r"(?i)(\b(?:password|passwort|token|secret|key|uid|session)[ \t]+)(?=\S*\d)[^\s<]{6,}"),
)

# ---- what looks like a key by itself
_JWT = re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]*")
_BASE64 = re.compile(r"(?<![\w+/=-])[A-Za-z0-9+/]{40,}={0,2}(?![\w+/=-])")
_TOKEN = re.compile(r"(?<![\w+=-])[A-Za-z0-9_+=-]{24,}(?![\w+=-])")
_TOKEN_LOWER = re.compile(r"(?<![\w-])(?=(?:[a-z]*\d){4})(?=(?:\d*[a-z]){4})[a-z0-9]{20,}(?![\w-])")

# interface names given by the system or by Proton; others were chosen by
# somebody, often after a company (wg-example-corp)
_SYSTEM_IFNAME = re.compile(r"lo|proton\d+|pvpn\w+|ipv6leakintrf\d+|veth\w+|(?:en|wl|ww)(?:P\d+)?[a-z]\d\w*"
                            r"|(?:en|wl|ww)x[0-9a-f]{12}|(?:eth|wlan|wwan|usb|tun|tap|wg|docker|virbr|br|bond)\d+")
# the other names, also of interfaces that are gone: a leak test or the log may have named them
_chosen_ifnames = collections.deque(maxlen=500)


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
        if len(text) > MAX_LINE_CHARS:
            # between two words: half an address or key would not be recognised in a report
            text = text[:MAX_LINE_CHARS].rsplit(None, 1)[0] + " …"
        # private: what the user's own commands printed
        self.lines.append((record.levelno, text, getattr(record, "private", False)))
        if self.listener is not None:
            self.listener()

    def text(self, min_level=logging.INFO, last=0, shared=False) -> str:
        """last: only so many entries (0: all). shared: without the text of private ones."""
        entries = [e for e in list(self.lines) if e[0] >= min_level][-last:]
        return "\n".join(text.partition(": ")[0] + ": " + tr("<entfernt>") if private and shared else text
                         for _, text, private in entries)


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
    address = text.replace("-", ".").rstrip(".")
    if address.endswith(":") and not address.endswith("::"):
        address = address[:-1]                              # "2001:db8::1: no route"
    if address.count(":") > 7:
        address = ":".join(address.split(":")[:8])          # a port behind it
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return text
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    built_from_mac = ip.version == 6 and ip.packed[11:13] == b"\xff\xfe"
    if ip.is_private and not built_from_mac:                # also loopback and link-local ones
        return text
    return f"<IPv{ip.version}>" + text[len(address):]


def _user_name() -> str:
    try:
        import getpass
        return getpass.getuser()
    except Exception:  # pylint: disable=broad-except
        return ""


def _mask_names(text: str, names) -> str:
    """Replaces names in upper and lower case, also where they are escaped (Caf\\xe9)."""
    forms = set()
    for name in names:
        if name and len(name) >= 3:
            name = unicodedata.normalize("NFC", name)
            forms |= {name, name.encode("ascii", "backslashreplace").decode(), json.dumps(name)[1:-1]}
    if not forms:
        return text
    pattern = "|".join(re.escape(form) for form in sorted(forms, key=len, reverse=True))
    return re.sub(pattern, lambda _: tr("<privat>"), text, flags=re.IGNORECASE)


def mask(text: str, secrets=()) -> str:
    """Removes what identifies the user from text."""
    text = unicodedata.normalize("NFC", text)
    # paths in tracebacks and error texts: the project folder, then the home folder
    text = text.replace(str(PROJECT_DIR), "<app>")
    home = str(Path.home())
    if len(home) > 1:
        text = re.sub(re.escape(home) + r"(?![\w.-])", "~", text)
    removed = tr("<entfernt>")
    for pattern in _LABELLED:
        text = pattern.sub(lambda m: m.group(1) + removed, text)
    text = _EMAIL.sub(tr("<E-Mail>"), text)      # before the names, which can be a part of it
    text = _mask_names(text, secrets)
    user = _user_name()
    if len(user) >= 3:
        text = re.sub(r"(?i)(?<![\w.-])" + re.escape(user) + r"(?![\w-])", tr("<privat>"), text)
    text = _IPV4_SHORT.sub("<IPv4>", text)
    for pattern in (_IPV4, _IPV6):               # an IPv6 address can end like a MAC address
        text = pattern.sub(_mask_ip, text)
    text = _UUID.sub("<UUID>", text)             # its last part can look like a MAC address
    text = _MAC_IFNAME.sub(lambda m: m.group(1) + "x<MAC>", text)
    for pattern in (_MAC, _MAC_PLAIN):
        text = pattern.sub("<MAC>", text)
    text = _IPV4_DASHES.sub(_mask_ip, text)      # and a MAC address like this
    for pattern in (_JWT, _TOKEN_LOWER):
        text = pattern.sub("<Token>", text)
    for pattern in (_BASE64, _TOKEN):
        text = pattern.sub(_mask_token, text)
    return text


def _mask_token(match) -> str:
    """Base64 and hex strings look like keys; package names and paths do not."""
    text = match.group(0)
    upper, digits = len(re.findall(r"[A-Z]", text)), len(re.findall(r"\d", text))
    mixed = re.search(r"[a-z]", text) and upper and digits
    if "/" in text:
        mixed = mixed and upper >= 6 and digits >= 2
    hexish = len(text) >= 32 and re.fullmatch(r"[0-9a-fA-F]+", text)
    padded = len(text) >= 40 and len(text) % 4 == 0 and text.endswith("=")
    return "<Token>" if mixed or hexish or padded else text


def note_interfaces():
    """Remembers the names somebody has chosen for the interfaces that exist now."""
    try:
        names = os.listdir(NET_DIR)
    except OSError:
        return
    for name in names:
        if name not in _chosen_ifnames and not _SYSTEM_IFNAME.fullmatch(re.sub(r"\.\d+$", "", name)):  # eth0.100: VLAN of eth0
            _chosen_ifnames.append(name)


def _mask_for(backend, text: str) -> str:
    """mask() with the names this app knows; an interface with a name of its own
    is only shown by its kind."""
    note_interfaces()
    if _chosen_ifnames:       # in one go: hundreds of names one after the other would take seconds
        def shorten(match):
            kind = VIRTUAL_CARDS.match(match.group())
            return (kind.group() if kind else "") + "…"
        text = re.sub(r"(?<![\w.-])(?:" + "|".join(map(re.escape, _chosen_ifnames)) + r")(?![\w-]|\.\w)", shorten, text)
    account, network = backend.account, backend.wifi
    names = [account.get("name"), account.get("homeIp"), account.get("homeIsp"),
             network.get("ssid"), (network.get("network") or {}).get("name")]
    names += backend.appConfig.get("trustedNetworks") or []
    names += [rule.get("name") for rule in backend.config_value("networkRules") or []]
    return mask(text, names)


def log_for_sharing(backend, min_level=logging.INFO) -> str:
    """The log, masked like the report."""
    return _mask_for(backend, handler().text(min_level, shared=True))


# ---------- report ----------
def _cmd(*args, timeout=4) -> str:
    try:
        res = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout,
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
        (tr("App-Version"), _app_version()),
    ]
    packages = _cmd("dpkg-query", "-W", "-f=${Package} ${Version}\\n", "python3-proton*", "proton-vpn-gnome-desktop", "proton-vpn-linux")
    for line in packages.splitlines():
        name, _, version = line.partition(" ")
        if version:
            rows.append((name, version))
    if not packages:       # not Debian or a relative of it
        rows += sorted({(d.metadata["Name"], d.version) for d in importlib.metadata.distributions()
                        if (d.metadata["Name"] or "").startswith("proton")})
    return rows


def _app_version() -> str:
    """The release, in a clone with the commit (v1.0.0-3-gabc1234 = 3 commits
    later). A folder without its own .git may lie in somebody's private repository."""
    commit = (_cmd("git", "-C", str(PROJECT_DIR), "describe", "--tags", "--always", "--dirty")
              if (PROJECT_DIR / ".git").exists() else "")
    return f"{__version__} ({commit})" if commit else __version__


def _leak_detail(check: dict, home_country: str) -> str:
    """The address check names the provider and the country of the address it saw."""
    detail = check["detail"]
    if check["id"] == "ip":
        detail = re.sub(r" \(.*\)", "", detail)       # the provider's name may have brackets too
        if home_country:
            detail = re.sub(rf"\b{re.escape(home_country)}\b", tr("<privat>"), detail)
    return detail


def build_report(backend) -> str:
    """The text of a problem report, already masked."""
    status = dict(backend.status)
    account = dict(backend.account)
    app = backend.appConfig
    network = backend.wifi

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
                "error", "reconnectAttempt", "pausedUntil"):
        out.append(f"{key}: {status.get(key, '')}")
    for key in ("ip", "forwardedPort"):       # each leads to the user while the connection lasts
        out.append(f"{key}: {tr('vorhanden') if status.get(key) else '–'}")
    out.append(f"diverted: {len(status['diverted'])}")

    out += ["", "== " + tr("Proton-Einstellungen") + " =="]
    settings = backend.settings
    for key in ("killSwitch", "protocol", "netShield", "vpnAccelerator", "portForwarding", "moderateNat", "ipv6"):
        out.append(f"{key}: {settings.get(key, '')}")
    dns = settings.get("customDns") or {}
    out.append("customDns: " + tr("{state}, {n} Server", state=tr("an") if dns.get("enabled") else tr("aus"),
                                  n=len(dns.get("servers") or [])))
    out.append("protunProtocols: " + (tr("vorhanden") if settings.get("protunAvailable") else tr("fehlen")))
    split = backend.splitTunneling
    out.append("splitTunneling: " + tr("{state}, Modus {mode}, {apps}",
                                       state=tr("an") if split.get('enabled') else tr("aus"),
                                       mode=split.get('mode', ''),
                                       apps=tr("{n} Apps", n=len(split.get('apps') or []))))

    out += ["", "== " + tr("App-Einstellungen") + " =="]
    for key in ("autoReconnect", "connectOnStart", "closeToTray", "wifiMode", "wifiScope", "netshieldStats", "netshieldNames",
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
    routes = _cmd("ip", "route", "show", "default", "table", "all")
    out.append(tr("Standardrouten:"))
    out += ["  " + line for line in routes.splitlines()] or ["  –"]
    links = _cmd("ip", "-brief", "link")
    out.append(tr("Schnittstellen:"))
    out += ["  " + line for line in links.splitlines()]

    leak = backend.leakTest
    if leak.get("checks"):
        out += ["", "== " + tr("Letzter Leakage-Test") + " =="]
        out += [f"{c['title']}: {c['result']} – {_leak_detail(c, account.get('homeCountryCode'))}"
                for c in leak["checks"]]

    out += ["", "== " + tr("Protokoll (letzte Einträge)") + " =="]
    log_text = handler().text(shared=True)
    if len(log_text) > REPORT_CHARS:
        # from the start of a line: half an address or key would not be recognised
        log_text = log_text[-REPORT_CHARS:].partition("\n")[2]
    out.append(log_text or tr("(leer)"))
    return _mask_for(backend, "\n".join(str(line) for line in out)) + "\n"
