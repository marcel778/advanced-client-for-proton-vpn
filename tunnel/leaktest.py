# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Leak test: checks that IP address, DNS and IPv6 traffic go through the VPN.

Each check returns {"id", "title", "result": ok|warn|fail|skip|info, "detail"}.
The IP check needs the VPN service (it asks Proton's API which address it
sees); the others read systemd-resolved, the routing table and a STUN server.
"ok" always means measured: what could not be checked is "skip" or "warn".
"""
import functools
import ipaddress
import json
import logging
import os
import re
import socket
import struct
import subprocess
import threading
import time

from . import protocols
from .guard import BLOCK_TABLE, TUNNEL_TABLE
from .i18n import N_, tr
from .nm import BLOCK_CARDS, IPV6_BLOCK_CARDS, KILL_SWITCH_CARDS, TUNNEL_CARD
from .routes import cards_of, diverted, past_tunnel, ways_in, ways_out

log = logging.getLogger(__name__)

PROTON_DNS = "10.2.0.1"
# Proton's DNS inside the tunnel, for IPv4 and IPv6 (WireGuard and Stealth set both)
PROTON_DNS_ALL = ("10.2.0.1", "2a07:b944::2:1")
NET_DIR = "/sys/class/net"
TUNNEL_NAMES = re.compile(r"(proton|tun)\d+$")      # cards of Proton's tunnels

TITLES = {"ip": N_("Öffentliche IP-Adresse"), "dns": N_("DNS-Anfragen"), "dnsserver": N_("DNS-Server"),
          "ipv6": "IPv6", "routes": N_("Umleitungen"), "killswitch": N_("Kill Switch"),
          "webrtc": N_("WebRTC im Browser")}


class NoAnswer(Exception):
    """A system command gave no usable answer; the text says which one."""


def _run(*cmd, timeout=5):
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout,
                             env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"})
        return res.returncode, res.stdout, res.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, "", str(exc)


def _ip_json(*args) -> list:
    """The parsed answer of `ip -j`."""
    code, out, err = _run("ip", "-j", *args)
    if code != 0:
        raise NoAnswer(tr("ip antwortet nicht: {error}", error=err.strip() or tr("unbekannt")))
    try:
        data = json.loads(out) if out.strip() else []
    except ValueError:
        data = None
    if not isinstance(data, list) or not all(isinstance(entry, dict) for entry in data):
        raise NoAnswer(tr("Unerwartete Ausgabe von ip."))
    return data


def check(check_id, result, detail, url=""):
    """url: a page where the user can check this by hand (shown as a button)."""
    out = {"id": check_id, "title": tr(TITLES[check_id]), "result": result, "detail": detail}
    if url:
        out["url"] = url
    return out


def _row(check_id):
    """For a function that returns one check: if it fails, only its row is lost."""
    def wrap(fn):
        @functools.wraps(fn)
        def run(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except NoAnswer as exc:
                return check(check_id, "skip", str(exc))
            except Exception:  # pylint: disable=broad-except
                log.exception("Leak test: the check %r failed", check_id)
                return check(check_id, "skip", tr("Die Prüfung ist fehlgeschlagen."))
        return run
    return wrap


def verdict(checks: list) -> str:
    """All rows in one word: leak, warn (something to look at), partial (not
    everything was measured), ok, or "" without a test."""
    if not checks:
        return ""
    results = {c["id"]: c["result"] for c in checks}
    if "fail" in results.values():
        return "leak"
    if results.get("killswitch") == "warn":
        del results["killswitch"]     # "off" is a choice the main window shows by itself; diversions have their own row
    if "warn" in results.values():
        return "warn"
    if "skip" in results.values() or not {"ip", "dns", "ipv6", "webrtc"} <= results.keys():
        return "partial"
    return "ok"


# ---------- network cards ----------
def tunnel_card(uuid: str) -> str:
    """The network card of Proton's tunnel, "" if the connection has none.

    uuid: the NetworkManager connection. The name is not fixed: OpenVPN takes
    the next free tun number, and another VPN may hold tun0. NetworkManager
    itself names only the card below the tunnel (wlan0) for OpenVPN, so the
    card is found by the address the connection was given. Every WireGuard
    tunnel has the same one, and a local network can hand it out too."""
    code, out, _err = _run("nmcli", "-g", "IP4.ADDRESS", "connection", "show", uuid) if uuid else (-1, "", "")
    if code in (0, 10):      # 10: there is no such connection (any more)
        given = {address.split("/")[0] for address in re.split(r"[|\s]+", out)}
        try:
            cards = [(link["ifindex"], link["ifname"]) for link in _ip_json("addr")
                     if TUNNEL_NAMES.match(link.get("ifname", ""))
                     and any(a.get("local") in given for a in link.get("addr_info") or [])]
            # the newest one: the card of the last connection may still be on its way out
            return max(cards, default=(0, ""))[1]
        except NoAnswer as exc:
            log.info("The tunnel's card is chosen by its name: %s", exc)
    # NetworkManager or ip gave no answer: a card with a name Proton uses
    return max((card for card in socket.if_nameindex() if TUNNEL_NAMES.match(card[1])), default=(0, ""))[1]


def kill_switch_cards() -> list:
    """Proton's kill switch cards that exist right now."""
    return [name for name in KILL_SWITCH_CARDS if os.path.exists(os.path.join(NET_DIR, name))]


def _public_v6(links: list, tunnel: str) -> list:
    """(card, address) of every public IPv6 address outside the tunnel.
    links: `ip -j -6 addr show scope global`."""
    return [(link["ifname"], a["local"]) for link in links if link.get("ifname") not in (tunnel, *BLOCK_CARDS)
            for a in link.get("addr_info") or [] if a.get("local") and ipaddress.ip_address(a["local"]).is_global]


# ---------- DNS ----------
def _dns_links() -> list:
    """What systemd-resolved uses: one entry per network card and, without
    "ifname", one for the whole system."""
    _code, out, _err = _run("resolvectl", "--json=short", "status")
    try:
        links = json.loads(out)
        if isinstance(links, list):
            return links
    except ValueError:
        pass               # systemd before 259 prints text here
    code, out, err = _run("busctl", "--system", "--json=short", "get-property", "org.freedesktop.resolve1",
                          "/org/freedesktop/resolve1", "org.freedesktop.resolve1.Manager",
                          "DNS", "Domains", "ResolvConfMode")
    if code != 0:
        raise NoAnswer(tr("systemd-resolved antwortet nicht: {error}", error=err.strip() or tr("unbekannt")))
    servers, domains, mode = (json.loads(line)["data"] for line in out.splitlines())
    links = {0: {"resolvConfMode": mode}}
    for index, _family, address in servers:
        links.setdefault(index, {}).setdefault("servers", []).append(
            {"addressString": str(ipaddress.ip_address(bytes(address)))})
    for index, name, route_only in domains:
        links.setdefault(index, {}).setdefault("searchDomains", []).append(
            {"name": name or ".", "routeOnly": route_only})
    _code, out, _err = _run("resolvectl", "default-route")
    default_route = dict(re.findall(r"^Link (\d+) \(.*\): (yes|no)", out, re.M))
    for index, link in links.items():
        if index:
            try:
                link["ifname"] = socket.if_indextoname(index)
            except OSError:
                link["ifname"] = f"#{index}"      # gone meanwhile
            link["defaultRoute"] = default_route.get(str(index)) == "yes"
    return list(links.values())


def _servers(links: list) -> list:
    return list(dict.fromkeys(_norm_ip(s["addressString"]) for link in links for s in link.get("servers") or []))


def _takes_all(link: dict) -> bool:
    """True for a card (or the system entry) that claims the queries for every name."""
    return any(d.get("name") == "." and d.get("routeOnly") for d in link.get("searchDomains") or [])


def dns_check(links: list, tunnel: str) -> dict:
    """links: _dns_links()."""
    inside, blocked, others = [], [], []
    for link in links:
        if link.get("ifname") != tunnel and link.get("ifname") in (*BLOCK_CARDS, TUNNEL_CARD):
            blocked.append(link)       # a tunnel that is no longer in use lets nothing out either
        elif link.get("ifname") and link.get("servers"):
            (inside if link["ifname"] == tunnel else others).append(link)
    is_blocked = any(_takes_all(link) for link in blocked)
    if not inside and not is_blocked:
        return check("dns", "fail", tr("Der VPN-Tunnel hat keinen DNS-Server. Anfragen laufen über dein normales Netz."))

    # Servers in an /etc/resolv.conf of its own: programs ask them directly.
    # NetworkManager may have written the file, then the tunnel's servers are in it.
    known = _servers(inside + blocked)
    fixed = [s for s in _servers([link for link in links if not link.get("ifname")
                                  and (link.get("resolvConfMode") == "foreign" or _takes_all(link))]) if s not in known]
    direct = [s for s in fixed if not ipaddress.ip_address(s).is_loopback]
    if direct:
        return check("dns", "fail", tr("Im System ist ein anderer DNS-Server fest eingetragen: Programme fragen {servers}, "
                                       "nicht den DNS-Server im Tunnel.", servers=", ".join(direct)))
    if fixed:
        return check("dns", "warn", tr("Ein Dienst auf deinem Rechner ({servers}) beantwortet DNS-Anfragen. Ob er sie "
                                       "durch den Tunnel schickt, kann die App nicht prüfen.", servers=", ".join(fixed)))
    if is_blocked or any(_takes_all(link) for link in inside):
        rivals = [link["ifname"] for link in others if _takes_all(link)]
        if rivals:
            return check("dns", "fail", tr("Auch {interfaces} nimmt alle DNS-Anfragen an.", interfaces=", ".join(rivals)))
        if not inside:
            return check("dns", "ok", tr("DNS-Anfragen sind gesperrt, keine verlässt den Rechner."))
        return check("dns", "ok", tr("Alle Anfragen gehen an den DNS-Server im Tunnel."))
    leaking = [link["ifname"] for link in others if link.get("defaultRoute")]
    if leaking:
        return check("dns", "fail", tr("DNS-Anfragen können auch über {interfaces} laufen.", interfaces=", ".join(leaking)))
    return check("dns", "ok", tr("Nur der Tunnel hat einen DNS-Server."))


@_row("dns")
def run_dns_check(tunnel: str) -> dict:
    return dns_check(_dns_links(), tunnel)


def dns_server_check(links: list, tunnel: str, custom: list = (), assigned: bool = False) -> dict:
    """Which DNS server the tunnel uses: Proton's own, or one set by the user.
    custom: the user's servers this connection was set up with; assigned: with
    this protocol the VPN server hands out the address (OpenVPN)."""
    seen = _servers([link for link in links if link.get("ifname") == tunnel])
    if not seen:
        return check("dnsserver", "skip", tr("Der Tunnel meldet keinen DNS-Server."))
    own = {_norm_ip(c) for c in custom}.difference(PROTON_DNS_ALL)
    others = [s for s in seen if s not in PROTON_DNS_ALL and s not in own]
    if others and not (assigned and all(ipaddress.ip_address(s).is_private for s in others)):
        return check("dnsserver", "warn",
                     tr("Unerwarteter DNS-Server {servers} statt Protons {proton}.", servers=", ".join(others), proton=PROTON_DNS))
    if own:
        return _own_server_check(links, seen, own)
    if others:
        return check("dnsserver", "ok", tr("DNS-Server {address} im Tunnel, vom VPN-Server vorgegeben.", address=", ".join(others)))
    return check("dnsserver", "ok",
                 tr("Protons DNS-Server im Tunnel ({address}). Er speichert keine Anfragen.", address=", ".join(seen)))


def _own_server_check(links: list, seen: list, own: set) -> dict:
    """seen: the servers of the tunnel. systemd-resolved asks the first one, and
    the next one only if that gives no answer."""
    if seen[0] not in own:
        return check("dnsserver", "warn", tr("Dein eigener DNS-Server wird nicht gefragt. Es antwortet {server}.",
                                             server=_name_of_server(seen[0])))
    home = [s for s in seen if s in own and at_home(s)]
    if not home:
        text = tr("Dein eigener DNS-Server {servers}. Er sieht alle Seiten, die du aufrufst.",
                  servers=", ".join(s for s in seen if s in own))
        if not own.issuperset(seen):
            text += " " + tr("Antwortet er nicht, springt Protons DNS-Server ein.")
        return check("dnsserver", "info", text)
    if any(link.get("resolvConfMode") == "uplink" or link.get("resolvConfMode") == "foreign"
           and home[0] in _servers([link]) for link in links):
        return check("dnsserver", "warn", tr("Dein DNS-Server {servers} liegt in deinem Heimnetz. Programme fragen ihn "
                                             "direkt, am Tunnel vorbei.", servers=", ".join(home)))
    text = tr("Dein DNS-Server {servers} liegt in deinem Heimnetz und ist durch den Tunnel nicht erreichbar.",
              servers=", ".join(home))
    instead = next((s for s in seen if s not in home), "")
    return check("dnsserver", "warn", text + " " + (
        tr("Stattdessen antwortet {server}.", server=_name_of_server(instead)) if instead
        else tr("Solange das VPN läuft, öffnet sich deshalb keine Seite.")))


def _name_of_server(address: str) -> str:
    return tr("Protons DNS-Server") if address in PROTON_DNS_ALL else address


def at_home(server: str) -> bool:
    """True for a DNS server in the local network, such as a router. The tunnel
    does not lead there; a service on this computer is reached without it."""
    ip = ipaddress.ip_address(server)
    return not ip.is_global and not ip.is_loopback and _norm_ip(server) not in PROTON_DNS_ALL


@_row("dnsserver")
def run_dns_server_check(tunnel: str, custom=(), assigned: bool = False) -> dict:
    return dns_server_check(_dns_links(), tunnel, custom, assigned)


def _norm_ip(text: str) -> str:
    """The short form of an address, so 2a07:b944:0:0:0:0:2:1 equals 2a07:b944::2:1."""
    try:
        return ipaddress.ip_address(text.strip()).compressed
    except ValueError:
        return text.strip()


def _same_ip(a: str, b: str) -> bool:
    return _norm_ip(a) == _norm_ip(b)


def near(a: str, b: str) -> bool:
    """True for addresses that belong to one VPN server: it sends traffic out
    from a neighbour of the address it reports for itself."""
    try:
        x, y = ipaddress.ip_address(a), ipaddress.ip_address(b)
    except ValueError:
        return False
    return x.version == y.version and (abs(int(x) - int(y)) < 256 if x.version == 4 else int(x) >> 64 == int(y) >> 64)


# ---------- routes and kill switch ----------
def routes_check(ranges: list) -> dict:
    """ranges: routes.past_tunnel()."""
    if not ranges:
        return check("routes", "ok", tr("Kein Adressbereich wird am Tunnel vorbeigeleitet."))
    nets = list(dict.fromkeys(net for net, _card in ranges))
    shown = ", ".join(nets[:4]) + (", …" if len(nets) > 4 else "")
    return check("routes", "warn",
                 tr("Diese Adressbereiche laufen über {interfaces} am Tunnel vorbei: {ranges}. Das gibt dein Netz vor "
                    "oder eine Route, die jemand auf deinem Rechner angelegt hat.",
                    interfaces=", ".join(sorted({card for _net, card in ranges})), ranges=shown))


def _main_routes() -> tuple:
    """The main routing table for IPv4 and for IPv6."""
    return tuple(_ip_json(family, "route", "show", "table", "main") for family in ("-4", "-6"))


def _ask_kernel(question, *args) -> list:
    """The answer of one of the functions in routes.py that ask the kernel."""
    try:
        return question(*args)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise NoAnswer(tr("ip antwortet nicht: {error}", error=exc)) from exc


def _past_tunnel(tables, servers) -> list:
    return _ask_kernel(past_tunnel, diverted([route for table in tables for route in table], servers))


def _other_ways(tunnel: str) -> set:
    """Cards that take a program's packets to the internet now and belong neither to the tunnel nor to a block."""
    return {card for way in _ask_kernel(ways_out) for card in way}.difference(BLOCK_CARDS, (tunnel, TUNNEL_CARD))


@_row("routes")
def run_routes_check(servers=(), tunnel: str = "") -> dict:
    """servers: addresses of the VPN server."""
    others = _other_ways(tunnel)
    if others:
        return check("routes", "fail", tr("Verkehr läuft über {interfaces} am Tunnel vorbei, etwa weil ein zweites VPN "
                                          "Vorrang hat.", interfaces=", ".join(sorted(others))))
    return routes_check(_past_tunnel(_main_routes(), servers))


def _tables_before_block(rules: list) -> list:
    """The routing tables that a program's packets go through before they meet Proton's block.
    rules: `ip -j rule` of one address family, in the order in which the kernel follows them."""
    ahead = []
    for rule in rules:
        # An ordinary packet comes from anywhere and has no mark. Rules for some packets only do not count,
        # nor do those that leave out the default route.
        takes_all = (rule.keys() <= {"priority", "src", "table", "protocol", "not", "fwmark", "fwmask"}
                     and rule.get("src") == "all" and ("not" in rule) == bool(int(str(rule.get("fwmark", 0)), 0)))
        if takes_all:
            ahead.append(rule.get("table"))
    end = str(BLOCK_TABLE) if str(BLOCK_TABLE) in ahead else "main"      # Proton itself puts it in the main one
    return ahead[:ahead.index(end)] if end in ahead else ahead


def _ahead_by_rule(tunnel: str) -> set:
    """Cards of other programs, such as a second VPN, whose routing tables come before Proton's block:
    as soon as the tunnel is gone, they get the traffic."""
    cards = set()
    for family in ("-4", "-6"):
        tables = set(_tables_before_block(_ip_json(family, "rule"))) - {"local", str(TUNNEL_TABLE)}
        routes = _ip_json(family, "route", "show", "table", "all") if tables else []
        for table in tables:
            cards |= ways_in([route for route in routes if route.get("table", "main") == table])
    return cards.difference(BLOCK_CARDS, (tunnel, TUNNEL_CARD))


def ahead_of_block(routes: list, tunnel: str) -> list:
    """Network cards whose default route beats Proton's block.
    routes: the main routing table of one address family."""
    def metric(route):
        return route.get("metric") or 0
    routes = [r for r in routes if r.get("type", "unicast") == "unicast"]
    block = [r for r in routes if r.get("dev") in KILL_SWITCH_CARDS]
    defaults = [r for r in routes if r.get("dst") == "default"]
    limits = [metric(r) for r in defaults if r in block]
    if not limits:
        # while OpenVPN connects, the block consists of many smaller ranges instead: they always win
        share = sum(2.0 ** -ipaddress.ip_network(r["dst"]).prefixlen for r in block)
        if share > 0.5:
            return []
    return sorted({card for r in defaults if r not in block and (not limits or metric(r) <= min(limits))
                   for card in cards_of(r) if card not in (tunnel, TUNNEL_CARD)})


def kill_switch_check(setting: int, expected: bool, present: list, ahead: list = (), ranges: list = ()) -> dict:
    """setting: 0 off, 1 on, 2 permanent. expected: the block must be there now.
    present: kill_switch_cards(); ahead: ahead_of_block(); ranges: past_tunnel()."""
    if not setting:
        return check("killswitch", "warn",
                     tr("Aus. Bricht die Verbindung ab, läuft dein Verkehr ungeschützt weiter."))
    mode = tr("Dauerhaft") if setting == 2 else tr("An")
    if present and ahead:
        return check("killswitch", "fail",
                     tr("{mode}, aber {interfaces} hat Vorrang vor der Sperre: Ohne Tunnel läuft der Verkehr dort weiter.",
                        mode=mode, interfaces=", ".join(ahead)))
    if present and ranges:
        return check("killswitch", "warn",
                     tr("{mode}, die Sperre steht. Umgeleitete Adressbereiche gehen aber an ihr vorbei.", mode=mode))
    if present:
        return check("killswitch", "ok", tr("{mode}, die Sperre steht. Ohne Tunnel kommt kein Verkehr ins Netz.", mode=mode))
    if expected or setting == 2:
        return check("killswitch", "fail", tr("„{mode}“ ist eingestellt, die Sperre ist aber nicht aktiv.", mode=mode))
    return check("killswitch", "info",
                 tr("An: greift, sobald eine Verbindung besteht und unerwartet abbricht."))


@_row("killswitch")
def run_kill_switch_check(setting: int, expected: bool, tunnel: str = "", servers=()) -> dict:
    present = kill_switch_cards()
    if not setting or not present:
        return kill_switch_check(setting, expected, present)
    ahead, ranges = _other_ways(tunnel) | _ahead_by_rule(tunnel), []
    # a block with a table of its own comes before the main one and all in there
    if not any(rule.get("table") == str(BLOCK_TABLE) for rule in _ip_json("rule")):
        tables = _main_routes()
        ahead.update(card for table in tables for card in ahead_of_block(table, tunnel))
        ranges = _past_tunnel(tables, servers)
    return kill_switch_check(setting, expected, present, sorted(ahead), ranges)


# ---------- WebRTC ----------
# A browser learns the address a website would see through WebRTC by asking a
# STUN server. The app sends the same request, so its answer is what WebRTC
# would reveal (unless the browser itself bypasses the VPN, see split tunneling).
STUN_SERVERS = (("stun.cloudflare.com", 3478), ("stun.l.google.com", 19302))
STUN_SECONDS = 4.0      # for the whole measurement
WEBRTC_TEST_URL = "https://browserleaks.com/webrtc"
# name of a program -> name shown to the user
BROWSERS = {"firefox": "Firefox", "librewolf": "LibreWolf", "waterfox": "Waterfox", "floorp": "Floorp",
            "zen": "Zen", "chrome": "Chrome", "chromium": "Chromium", "brave": "Brave", "vivaldi": "Vivaldi",
            "opera": "Opera", "msedge": "Edge", "edge": "Edge", "epiphany": "GNOME Web", "falkon": "Falkon",
            "konqueror": "Konqueror", "thorium": "Thorium", "mullvad-browser": "Mullvad Browser",
            "mullvadbrowser": "Mullvad Browser", "qutebrowser": "qutebrowser", "seamonkey": "SeaMonkey"}
# google-chrome-stable and org.mozilla.firefox, but not chrome-remote-desktop
_BROWSER_NAME = re.compile(r"(?:^|[._-])(%s)(?:[._-](?:stable|beta|dev|developer|edition|unstable|nightly|snapshot|browser|esr|bin|community))*$"
                           % "|".join(BROWSERS))
_MAGIC = 0x2112A442


def _parse_stun(data: bytes, tid: bytes) -> str:
    """The mapped address from a STUN binding response, "" if there is none."""
    if len(data) < 20:
        return ""
    msg_type, length, cookie = struct.unpack("!HHI", data[:8])
    if msg_type != 0x0101 or cookie != _MAGIC or data[8:20] != tid:
        return ""
    pos, end, plain, key = 20, min(len(data), 20 + length), "", struct.pack("!I", _MAGIC) + tid
    while pos + 4 <= end:
        a_type, a_len = struct.unpack("!HH", data[pos:pos + 4])
        value = data[pos + 4:pos + 4 + a_len]
        pos += 4 + a_len + (-a_len % 4)
        if (value[1:2], len(value)) not in ((b"\1", 8), (b"\2", 20)):      # IPv4, IPv6
            continue
        if a_type == 0x0020:     # XOR-MAPPED-ADDRESS
            return str(ipaddress.ip_address(bytes(b ^ k for b, k in zip(value[4:], key))))
        if a_type == 0x0001:     # MAPPED-ADDRESS
            plain = str(ipaddress.ip_address(value[4:]))
    return plain


def stun_address(family: int, servers=STUN_SERVERS, timeout: float = 1.5, limit: float = STUN_SECONDS) -> str:
    """The public address of this machine for one address family, "" if no STUN
    server answers. limit: no new request after so many seconds."""
    end = time.monotonic() + limit
    for host, port in servers:
        try:
            infos = socket.getaddrinfo(host, port, family, socket.SOCK_DGRAM)
        except OSError:
            continue
        for *_x, addr in infos[:2]:
            tid = os.urandom(12)
            request = struct.pack("!HHI", 0x0001, 0, _MAGIC) + tid
            try:
                with socket.socket(family, socket.SOCK_DGRAM) as sock:
                    sock.settimeout(timeout)
                    for _attempt in range(2):
                        if time.monotonic() > end:
                            return ""
                        sock.sendto(request, addr)
                        try:
                            data, _src = sock.recvfrom(2048)
                        except socket.timeout:
                            continue
                        mapped = _parse_stun(data, tid)
                        if mapped:
                            return mapped
            except OSError:
                continue
    return ""


def run_webrtc_probe(tunnel: str = "", limit: float = STUN_SECONDS) -> dict:
    """What WebRTC would reveal: {"v4", "v6", "localV6"} (localV6: public
    addresses of the network cards outside the tunnel).

    Daemon threads: in a dead tunnel a name lookup alone hangs for 20 seconds,
    which must hold up neither the result nor the end of the app."""
    found = {}

    def ask(key, family):
        found[key] = stun_address(family, limit=limit)
    threads = [threading.Thread(target=ask, args=args, daemon=True)
               for args in (("v4", socket.AF_INET), ("v6", socket.AF_INET6))]
    for thread in threads:
        thread.start()
    end = time.monotonic() + limit
    try:
        local = [a for _card, a in _public_v6(_ip_json("-6", "addr", "show", "scope", "global"), tunnel)]
    except Exception as exc:  # pylint: disable=broad-except
        log.warning("The computer's own IPv6 addresses are unknown: %r", exc)
        local = []
    for thread in threads:
        thread.join(max(0.0, end - time.monotonic()))
    return {"v4": found.get("v4", ""), "v6": found.get("v6", ""), "localV6": local}


def split_active(split: dict, kill_switch: int, protocol: str) -> bool:
    """True while split tunneling has an effect. protocol: that of the running
    connection. Without an app on the list Proton's service does nothing."""
    return bool(split and split.get("enabled") and split.get("available") and not kill_switch
                and protocols.supports_split_tunneling(protocol) and any(split.get("apps") or []))


def app_outside_tunnel(split: dict, kill_switch: int, protocol: str) -> bool:
    """True if split tunneling may keep this app itself out of the VPN: in the mode
    "only these apps" Proton routes every other program past the tunnel, also this
    one if it was running before the VPN (see run.sh). The app's own measurements
    (address, WebRTC, speed) then show the way outside the VPN, not the browser's."""
    return split_active(split, kill_switch, protocol) and split.get("mode") == "include"


def listed_browsers(split: dict) -> list:
    """Names of the browsers on the split tunneling list."""
    def browser(path):
        # /usr/bin/firefox, /snap/firefox/, /usr/bin/flatpak run ... com.google.Chrome
        path = path.lower()
        is_flatpak = re.match(r"(\S*/)?flatpak\s", path)
        programs = [word for word in path.split()[1:] if word[0] != "-"] if is_flatpak else [path]
        matches = (_BROWSER_NAME.search(program.rstrip("/").rsplit("/", 1)[-1]) for program in programs)
        return next((BROWSERS[match.group(1)] for match in matches if match), "")
    return list(dict.fromkeys(b for b in map(browser, split.get("apps") or []) if b))


@_row("webrtc")
def webrtc_check(connected: bool, probe: dict, home_ip: str = "", exit_ip: str = "", split: dict = None,
                 tor: bool = False, blocked: bool = False) -> dict:
    """probe: run_webrtc_probe(); split: the split tunneling settings while they
    have an effect (split_active()), "foreign" if they are not the user's; tor: a Tor server; blocked: the kill switch
    blocks everything now."""
    def row(result, *details):
        return check("webrtc", result, " ".join(filter(None, details)), WEBRTC_TEST_URL)
    v4, v6, local_v6 = probe.get("v4", ""), probe.get("v6", ""), probe.get("localV6") or []
    seen = ", ".join(a for a in (v4, v6) if a)
    not_measured = tr("Kein STUN-Server hat geantwortet, die App konnte nicht messen. Prüfe es im Browser.")
    if not connected:
        if seen:
            return row("info", tr("Ohne VPN zeigt WebRTC Webseiten deine echte Adresse {address}.", address=seen))
        if blocked:
            return row("skip", not_measured)
        return row("info", tr("Ohne VPN zeigt WebRTC Webseiten deine echte Adresse."))

    browsers = listed_browsers(split) if split else []
    only_listed = bool(split) and split.get("mode") == "include"      # the probe ran outside the VPN, too
    if only_listed and browsers:
        return row("warn", tr("Split Tunneling: Das VPN gilt nur für {browsers}. In jedem anderen Browser sehen WebRTC und "
                              "Webseiten deine echte Adresse.", browsers=", ".join(browsers)),
                   tr("War der Browser beim Verbinden schon offen, starte ihn neu."))
    if only_listed or browsers:
        return row("fail", tr("Split Tunneling schickt {browsers} am VPN vorbei. WebRTC und jede Webseite sehen dort "
                              "deine echte Adresse.", browsers=", ".join(browsers) or tr("alle Browser")))
    leaks = [a for a in (v4, v6) if a and any(_same_ip(a, own) for own in (home_ip, *local_v6))]
    if leaks:
        return row("fail", tr("WebRTC zeigt Webseiten deine echte Adresse {address}.", address=", ".join(leaks)))
    if split and split.get("foreign"):
        return row("warn", tr("Protons Split-Tunneling-Dienst hatte andere Regeln als du. Apps, die du nicht "
                              "ausgenommen hast, können am VPN vorbeilaufen, bis du sie neu startest."))
    excluded = tr("Die ausgenommenen Apps zeigen WebRTC und Webseiten deine echte Adresse.") if split else ""
    # the browser reads it from the card, so neither the measurement nor the kind of server matters
    card = tr("Seiten, denen du Kamera oder Mikrofon erlaubst, können trotz VPN die öffentliche IPv6-Adresse "
              "deiner Netzwerkkarte sehen.") if local_v6 else ""
    if not seen:
        if tor:
            return row("info", tr("Tor-Server: Das Tor-Netz überträgt kein WebRTC.") if card else
                       tr("Tor-Server: Das Tor-Netz überträgt kein WebRTC, Webseiten erfahren darüber keine Adresse."),
                       card, excluded)
        return row("skip", not_measured, card, excluded)

    # one family is enough to compare: the server and this computer have an address in each
    server_known = any(_same_family(a, exit_ip) for a in (v4, v6))
    if server_known and not any(near(a, exit_ip) for a in (v4, v6)):
        return row("warn", tr("WebRTC zeigt {address}, der VPN-Server meldet aber {exit_ip}. Prüfe es im Browser.",
                              address=seen, exit_ip=exit_ip), card, excluded)
    if not server_known and not any(_same_family(a, home_ip) for a in (v4, v6)):
        return row("warn", tr("WebRTC zeigt Webseiten {address}. Die App kennt deine eigene Adresse und die des "
                              "VPN-Servers noch nicht, ein Vergleich ist nicht möglich.", address=seen), card, excluded)
    if card:
        return row("info", tr("WebRTC zeigt Webseiten {address}.", address=seen), card, excluded)
    measured = (tr("WebRTC zeigt Webseiten nur {address}, nicht deine echte Adresse. "
                   "Gemessen wie im Browser, über einen STUN-Server.", address=seen) if server_known else
                tr("WebRTC zeigt Webseiten nur {address}, nicht deine zuletzt bekannte eigene Adresse. "
                   "Gemessen wie im Browser, über einen STUN-Server.", address=seen))
    return row("info" if split else "ok", excluded, measured)


def _same_family(a: str, b: str) -> bool:
    return bool(a and b) and (":" in a) == (":" in b)


# ---------- IPv6 ----------
def ipv6_check(links: list, route_out: str, route_code: int, tunnel: str) -> dict:
    """links: `ip -j -6 addr show scope global`; route_*: `ip -6 route get <public v6>`."""
    match = re.search(r"\bdev (\S+)", route_out)
    card = match.group(1) if match else ""
    if card and card == tunnel:
        return check("ipv6", "ok", tr("IPv6 läuft durch den Tunnel."))
    if card in IPV6_BLOCK_CARDS:
        return check("ipv6", "ok", tr("Protons IPv6-Schutz fängt alles außerhalb des Tunnels ab."))
    outside = [link for link in links if link.get("ifname") not in (tunnel, *BLOCK_CARDS) and link.get("addr_info")]
    public = _public_v6(outside, tunnel)
    if (card in (*KILL_SWITCH_CARDS, TUNNEL_CARD) or route_code != 0
            or re.search("unreachable|prohibit|blackhole", route_out)):
        if public:
            return check("ipv6", "ok", tr("IPv6 außerhalb des Tunnels ist gesperrt."))
    elif public:
        return check("ipv6", "fail", tr("IPv6 geht über {interface} am Tunnel vorbei.", interface=card or "?"))
    elif outside:
        return check("ipv6", "warn", tr("IPv6 geht über {interface} am Tunnel vorbei. Deine Adresse ist nur intern, aber "
                                        "dein Netz kann sie unterwegs in eine öffentliche übersetzen.", interface=card or "?"))
    return check("ipv6", "ok", tr("Dein Netz hat kein öffentliches IPv6. Nichts kann am Tunnel vorbei."))


@_row("ipv6")
def run_ipv6_check(tunnel: str) -> dict:
    links = _ip_json("-6", "addr", "show", "scope", "global")
    code, out, err = _run("ip", "-6", "route", "get", "2606:4700:4700::1111")
    if code < 0:   # timeout or ip could not be started (a missing route gives a positive code)
        raise NoAnswer(tr("ip antwortet nicht: {error}", error=err.strip() or tr("unbekannt")))
    return ipv6_check(links, out + err, code, tunnel)


# ---------- public address ----------
@_row("ip")
def ip_check(public_ip: str, home_ip: str, server_country: str, seen_country: str, isp: str,
             exit_ip: str = "", connected: bool = True, tor: bool = False, blocked: bool = False) -> dict:
    """
    public_ip: the address Proton's API sees, "" if it did not answer.
    home_ip: the last known own address (may be stale after a network change).
    exit_ip: the address the connected VPN server reported for itself, "" if
    unknown.  tor: a Tor server.  blocked: the kill switch blocks everything now.
    """
    if not connected and not public_ip and not blocked:
        return check("ip", "fail", tr("Kein VPN verbunden. Webseiten sehen deine echte Adresse."))
    if not public_ip:
        return check("ip", "skip", tr("Proton war nicht erreichbar."))
    if not connected:
        return check("ip", "fail",
                     tr("Kein VPN verbunden. Webseiten sehen deine echte Adresse {address}.", address=public_ip))
    if home_ip and _same_ip(public_ip, home_ip):
        return check("ip", "fail", tr("Webseiten sehen deine echte Adresse {address}.", address=public_ip))
    seen = f"{public_ip} ({isp})" if isp else public_ip
    if near(public_ip, exit_ip):
        return check("ip", "ok", tr("Webseiten sehen {address}, eine Adresse des VPN-Servers.", address=seen))
    if tor and home_ip:
        return check("ip", "info",
                     tr("Tor-Server: Webseiten sehen {address}, die Adresse eines Tor-Ausgangs.", address=seen))
    if exit_ip:
        return check("ip", "warn",
                     tr("Webseiten sehen {address}. Der VPN-Server meldet aber {exit_ip}: "
                        "Prüfe, ob der Verkehr durch den Tunnel läuft.", address=seen, exit_ip=exit_ip))
    if server_country and seen_country and seen_country.upper() != server_country.upper():
        return check("ip", "warn",
                     tr("Webseiten sehen {address}, verortet in {seen_country} statt {server_country}.",
                        address=seen, seen_country=seen_country, server_country=server_country))
    if not home_ip:
        return check("ip", "warn",
                     tr("Webseiten sehen {address}. Deine eigene Adresse ist nicht bekannt, "
                        "ein Vergleich ist nicht möglich.", address=seen))
    return check("ip", "ok",
                 tr("Webseiten sehen {address}, nicht deine zuletzt bekannte eigene Adresse.", address=seen))
