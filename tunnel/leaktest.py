# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Leak test: checks that IP address, DNS and IPv6 traffic go through the VPN.

Each check returns {"id", "title", "result": ok|warn|fail|skip|info, "detail"}.
The IP check needs the VPN service (it asks Proton's API which address it
sees); DNS and IPv6 are read from systemd-resolved and the routing table.
"""
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess

from .i18n import tr

VPN_IFACES = ("proton0", "tun0", "ipv6leakintrf0")
PROTON_DNS = "10.2.0.1"
# Proton's DNS inside the tunnel, for IPv4 and IPv6 (WireGuard and Stealth set both)
PROTON_DNS_ALL = ("10.2.0.1", "2a07:b944::2:1")
KILL_SWITCH_IFACES = ("pvpnksintrf0", "pvpnksintrf1", "pvpnrouteintrf0", "pvpnrouteintrf1")
NET_DIR = "/sys/class/net"


def _run(*cmd, timeout=5):
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                             env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"})
        return res.returncode, res.stdout, res.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, "", str(exc)


def check(check_id, title, result, detail, url=""):
    """url: a page where the user can check this by hand (shown as a button)."""
    out = {"id": check_id, "title": title, "result": result, "detail": detail}
    if url:
        out["url"] = url
    return out


def dns_check(links: list) -> dict:
    """links: parsed `resolvectl --json=short status`."""
    title = tr("DNS-Anfragen")
    links = [l for l in links if l.get("ifname")]
    vpn = [l for l in links if l["ifname"] in VPN_IFACES]
    vpn_with_servers = [l for l in vpn if l.get("servers")]
    if not vpn_with_servers:
        return check("dns", title, "fail", tr("Der VPN-Tunnel hat keinen DNS-Server. Anfragen laufen über dein normales Netz."))

    def catch_all(link):
        return any(d.get("name") == "." and d.get("routeOnly") for d in link.get("searchDomains", []))

    others = [l for l in links if l["ifname"] not in VPN_IFACES and l.get("servers")]
    if any(catch_all(l) for l in vpn_with_servers):
        rivals = [l["ifname"] for l in others if catch_all(l)]
        if rivals:
            return check("dns", title, "fail",
                         tr("Auch {interfaces} nimmt alle DNS-Anfragen an.", interfaces=", ".join(rivals)))
        return check("dns", title, "ok", tr("Alle Anfragen gehen an den DNS-Server im Tunnel."))
    leaking = [l["ifname"] for l in others if l.get("defaultRoute")]
    if leaking:
        return check("dns", title, "fail", tr("DNS-Anfragen können auch über {interfaces} laufen.", interfaces=", ".join(leaking)))
    return check("dns", title, "ok", tr("Nur der Tunnel hat einen DNS-Server."))


def run_dns_check() -> dict:
    code, out, err = _run("resolvectl", "--json=short", "status")
    if code != 0:
        return check("dns", tr("DNS-Anfragen"), "skip",
                     tr("systemd-resolved antwortet nicht: {error}", error=err.strip() or tr("unbekannt")))
    try:
        return dns_check(json.loads(out))
    except ValueError:
        return check("dns", tr("DNS-Anfragen"), "skip", tr("Unerwartete Ausgabe von resolvectl."))


def dns_server_check(links: list, custom: list = ()) -> dict:
    """Which DNS server the tunnel uses: Proton's own, or one set by the user."""
    title = tr("DNS-Server")
    servers = []
    for link in links:
        if link.get("ifname") in VPN_IFACES:
            servers += [s.get("addressString", "") for s in link.get("servers") or [] if s.get("addressString")]
    if not servers:
        return check("dnsserver", title, "skip", tr("Der Tunnel meldet keinen DNS-Server."))
    proton = {_norm_ip(a) for a in PROTON_DNS_ALL}
    seen = list(dict.fromkeys(_norm_ip(s) for s in servers))
    if all(s in proton for s in seen):
        return check("dnsserver", title, "ok",
                     tr("Protons DNS-Server im Tunnel ({address}). Er speichert keine Anfragen.", address=", ".join(seen)))
    others = sorted(s for s in seen if s not in proton)
    if custom and set(others) <= {_norm_ip(c) for c in custom}:
        return check("dnsserver", title, "info",
                     tr("Dein eigener DNS-Server {servers}. Er sieht alle Seiten, die du aufrufst.", servers=", ".join(others)))
    return check("dnsserver", title, "warn",
                 tr("Unerwarteter DNS-Server {servers} statt Protons {proton}.", servers=", ".join(others), proton=PROTON_DNS))


def _norm_ip(text: str) -> str:
    """The short form of an address, so 2a07:b944:0:0:0:0:2:1 equals 2a07:b944::2:1."""
    try:
        return ipaddress.ip_address(text.strip()).compressed
    except ValueError:
        return text.strip()


def run_dns_server_check(custom=()) -> dict:
    code, out, _err = _run("resolvectl", "--json=short", "status")
    if code != 0:
        return check("dnsserver", tr("DNS-Server"), "skip", tr("systemd-resolved antwortet nicht."))
    try:
        return dns_server_check(json.loads(out), custom)
    except ValueError:
        return check("dnsserver", tr("DNS-Server"), "skip", tr("Unerwartete Ausgabe von resolvectl."))


def kill_switch_check(setting: int, connected: bool, present: list) -> dict:
    """setting: 0 off, 1 standard, 2 permanent. present: kill switch interfaces that exist."""
    title = tr("Kill Switch")
    if not setting:
        return check("killswitch", title, "warn",
                     tr("Aus. Bricht die Verbindung ab, läuft dein Verkehr ungeschützt weiter."))
    mode = tr("Dauerhaft") if setting == 2 else tr("Standard")
    if present:
        return check("killswitch", title, "ok",
                     tr("{mode}, aktiv. Ohne Tunnel kommt kein Verkehr ins Netz.", mode=mode))
    if connected or setting == 2:
        return check("killswitch", title, "fail",
                     tr("{mode} ist eingestellt, die Sperre ist aber nicht aktiv.", mode=mode))
    return check("killswitch", title, "info",
                 tr("Standard: greift, sobald eine Verbindung besteht und unerwartet abbricht."))


def run_kill_switch_check(setting: int, connected: bool) -> dict:
    present = [name for name in KILL_SWITCH_IFACES if os.path.exists(os.path.join(NET_DIR, name))]
    return kill_switch_check(setting, connected, present)


# ---------- WebRTC ----------
# A browser learns the address a website would see through WebRTC by asking a
# STUN server. The app sends the same request, so its answer is what WebRTC
# would reveal (unless the browser itself bypasses the VPN, see split tunneling).
STUN_SERVERS = (("stun.cloudflare.com", 3478), ("stun.l.google.com", 19302))
WEBRTC_TEST_URL = "https://browserleaks.com/webrtc"
# name part in a program path or Flatpak command -> name shown to the user
BROWSERS = {"firefox": "Firefox", "librewolf": "LibreWolf", "waterfox": "Waterfox", "floorp": "Floorp",
            "zen": "Zen", "chrome": "Chrome", "chromium": "Chromium", "brave": "Brave", "vivaldi": "Vivaldi",
            "opera": "Opera", "msedge": "Edge", "edge": "Edge", "epiphany": "GNOME Web", "falkon": "Falkon",
            "konqueror": "Konqueror", "thorium": "Thorium"}
_MAGIC = 0x2112A442


def _parse_stun(data: bytes, tid: bytes) -> str:
    """The mapped address from a STUN binding response, "" if there is none."""
    if len(data) < 20:
        return ""
    msg_type, length, cookie = struct.unpack("!HHI", data[:8])
    if msg_type != 0x0101 or cookie != _MAGIC or data[8:20] != tid:
        return ""
    pos, end, plain = 20, min(len(data), 20 + length), ""
    while pos + 4 <= end:
        a_type, a_len = struct.unpack("!HH", data[pos:pos + 4])
        value = data[pos + 4:pos + 4 + a_len]
        pos += 4 + a_len + (-a_len % 4)
        if a_type not in (0x0020, 0x0001) or len(value) < 8:
            continue
        family = value[1]
        raw = value[4:8] if family == 1 else value[4:20]
        if a_type == 0x0020:     # XOR-MAPPED-ADDRESS
            key = struct.pack("!I", _MAGIC) + (tid if family == 2 else b"")
            raw = bytes(b ^ k for b, k in zip(raw, key))
        try:
            addr = str(ipaddress.ip_address(raw))
        except ValueError:
            continue
        if a_type == 0x0020:
            return addr
        plain = addr
    return plain


def stun_address(family: int, servers=STUN_SERVERS, timeout: float = 1.5) -> str:
    """The public address of this machine for one address family, "" if no STUN server answers."""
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


def _local_global_v6() -> list:
    """Global IPv6 addresses of the network cards outside the tunnel."""
    code, out, _err = _run("ip", "-j", "-6", "addr", "show", "scope", "global")
    if code != 0:
        return []
    try:
        links = json.loads(out) if out.strip() else []
    except ValueError:
        return []
    return [a.get("local", "") for link in links if link.get("ifname") not in VPN_IFACES
            for a in link.get("addr_info", []) if a.get("local")]


def run_webrtc_probe() -> dict:
    """What WebRTC would reveal: {"v4", "v6", "localV6"}."""
    return {"v4": stun_address(socket.AF_INET), "v6": stun_address(socket.AF_INET6),
            "localV6": _local_global_v6()}


def app_outside_tunnel(split: dict, kill_switch: int) -> bool:
    """True if split tunneling keeps this app itself out of the VPN: in the mode
    "only these apps" Proton routes every other program past the tunnel (it makes
    an exception only for its own app). The app's own measurements (address,
    WebRTC, speed) then show the way outside the VPN, not the browser's."""
    return bool(split and split.get("enabled") and split.get("available") and not kill_switch
                and split.get("mode") == "include")


def bypassing_browsers(split: dict, kill_switch: int) -> list:
    """Browsers that split tunneling sends past the VPN (names), [] if none."""
    if not split or not split.get("enabled") or not split.get("available") or kill_switch:
        return []   # Proton does not apply split tunneling while the kill switch is on
    def browser(path):
        # /usr/bin/firefox, /snap/firefox/, flatpak run ... com.google.Chrome, google-chrome-stable
        parts = re.split(r"[/. _\-]+", str(path).lower())
        return next((BROWSERS[p] for p in parts if p in BROWSERS), "")
    listed = list(dict.fromkeys(b for b in (browser(p) for p in split.get("apps") or []) if b))
    if split.get("mode") == "include":
        return [] if listed else [tr("alle Browser")]
    return listed


def webrtc_check(connected: bool, probe: dict, home_ip: str = "", exit_ip: str = "",
                 bypassing: list = (), outside: bool = False) -> dict:
    """probe: run_webrtc_probe(); bypassing: bypassing_browsers();
    outside: app_outside_tunnel(), the probe did not go through the VPN."""
    title = tr("WebRTC im Browser")
    url = WEBRTC_TEST_URL
    probe = probe or {}
    v4, v6 = probe.get("v4", ""), probe.get("v6", "")
    seen = ", ".join(a for a in (v4, v6) if a)
    if not connected:
        if seen:
            return check("webrtc", title, "info",
                         tr("Ohne VPN zeigt WebRTC Webseiten deine echte Adresse {address}.", address=seen), url)
        return check("webrtc", title, "info", tr("Ohne VPN zeigt WebRTC Webseiten deine echte Adresse."), url)
    if bypassing:
        return check("webrtc", title, "fail",
                     tr("Split Tunneling schickt {browsers} am VPN vorbei. WebRTC und jede Webseite sehen dort "
                        "deine echte Adresse.", browsers=", ".join(bypassing)), url)
    if outside:
        return check("webrtc", title, "skip",
                     tr("Split Tunneling „Nur diese“: Die App selbst läuft außerhalb des VPN und kann "
                        "WebRTC nicht messen. Prüfe es im Browser."), url)
    leaks = []
    if v4 and home_ip and _same_ip(v4, home_ip):
        leaks.append(v4)
    if v6 and any(_same_ip(v6, local) for local in probe.get("localV6") or []):
        leaks.append(v6)
    if leaks:
        return check("webrtc", title, "fail",
                     tr("WebRTC zeigt Webseiten deine echte Adresse {address}.", address=", ".join(leaks)), url)
    if not seen:
        return check("webrtc", title, "skip",
                     tr("Kein STUN-Server hat geantwortet, die App konnte nicht messen. Prüfe es im Browser."), url)
    if v4 and exit_ip and ":" not in exit_ip and not _same_ip(v4, exit_ip):
        return check("webrtc", title, "warn",
                     tr("WebRTC zeigt {address}, der VPN-Server meldet aber {exit_ip}. Prüfe es im Browser.",
                        address=v4, exit_ip=exit_ip), url)
    return check("webrtc", title, "ok",
                 tr("WebRTC zeigt Webseiten nur {address}, nicht deine echte Adresse. "
                    "Gemessen wie im Browser, über einen STUN-Server.", address=seen), url)


def ipv6_check(addr_json: list, route_out: str, route_code: int) -> dict:
    """addr_json: `ip -j -6 addr show scope global`; route_*: `ip -6 route get <public v6>`."""
    title = "IPv6"
    global_v6 = []
    for link in addr_json:
        if link.get("ifname") in VPN_IFACES:
            continue
        for a in link.get("addr_info", []):
            try:
                ip = ipaddress.ip_address(a.get("local", ""))
            except ValueError:
                continue
            if ip.is_global:
                global_v6.append(link["ifname"])
    if not global_v6:
        return check("ipv6", title, "ok", tr("Dein Netz hat kein öffentliches IPv6. Nichts kann am Tunnel vorbei."))
    if "dev ipv6leakintrf0" in route_out:
        return check("ipv6", title, "ok", tr("Protons IPv6-Schutz fängt alles außerhalb des Tunnels ab."))
    if route_code != 0 or "unreachable" in route_out or "prohibit" in route_out or "blackhole" in route_out:
        return check("ipv6", title, "ok", tr("IPv6 außerhalb des Tunnels ist gesperrt."))
    if any(f"dev {name}" in route_out for name in VPN_IFACES):
        return check("ipv6", title, "ok", tr("IPv6 läuft durch den Tunnel."))
    dev = route_out.split(" dev ")[1].split()[0] if " dev " in route_out else "?"
    return check("ipv6", title, "fail", tr("IPv6 geht über {interface} am Tunnel vorbei.", interface=dev))


def run_ipv6_check() -> dict:
    # A command that fails tells nothing: report "skip", never "ok".
    code, out, err = _run("ip", "-j", "-6", "addr", "show", "scope", "global")
    if code != 0:
        return check("ipv6", "IPv6", "skip", tr("ip antwortet nicht: {error}", error=err.strip() or tr("unbekannt")))
    try:
        addrs = json.loads(out) if out.strip() else []
    except ValueError:
        return check("ipv6", "IPv6", "skip", tr("Unerwartete Ausgabe von ip."))
    if not isinstance(addrs, list):
        return check("ipv6", "IPv6", "skip", tr("Unerwartete Ausgabe von ip."))
    rcode, rout, rerr = _run("ip", "-6", "route", "get", "2606:4700:4700::1111")
    if rcode < 0:   # timeout or ip could not be started (a missing route gives a positive code)
        return check("ipv6", "IPv6", "skip", tr("ip antwortet nicht: {error}", error=rerr.strip() or tr("unbekannt")))
    return ipv6_check(addrs, rout + rerr, rcode)


def _same_ip(a: str, b: str) -> bool:
    try:
        return ipaddress.ip_address(a.strip()) == ipaddress.ip_address(b.strip())
    except ValueError:
        return a.strip() == b.strip()


def ip_check(public_ip: str, home_ip: str, server_country: str, seen_country: str, isp: str,
             exit_ip: str = "", connected: bool = True) -> dict:
    """
    public_ip: the address Proton's API sees.  home_ip: the last known own address
    (may be stale after a network change).  exit_ip: the address the connected
    VPN server reported for itself, "" if unknown.
    """
    title = tr("Öffentliche IP-Adresse")
    if not public_ip:
        return check("ip", title, "skip", tr("Proton hat keine Adresse gemeldet."))
    if not connected:
        return check("ip", title, "fail",
                     tr("Kein VPN verbunden. Webseiten sehen deine echte Adresse {address}.", address=public_ip))
    if home_ip and _same_ip(public_ip, home_ip):
        return check("ip", title, "fail", tr("Webseiten sehen deine echte Adresse {address}.", address=public_ip))
    seen = f"{public_ip} ({isp})" if isp else public_ip
    if exit_ip:
        if _same_ip(public_ip, exit_ip):
            return check("ip", title, "ok", tr("Webseiten sehen {address}, die Adresse des VPN-Servers.", address=seen))
        return check("ip", title, "warn",
                     tr("Webseiten sehen {address}. Der VPN-Server meldet aber {exit_ip}: "
                        "prüfe, ob der Verkehr durch den Tunnel läuft.", address=seen, exit_ip=exit_ip))
    if server_country and seen_country and seen_country.upper() != server_country.upper():
        return check("ip", title, "warn",
                     tr("Webseiten sehen {address}, verortet in {seen_country} statt {server_country}.",
                        address=seen, seen_country=seen_country, server_country=server_country))
    if not home_ip:
        return check("ip", title, "warn",
                     tr("Webseiten sehen {address}. Deine eigene Adresse ist nicht bekannt, "
                        "ein Vergleich ist nicht möglich.", address=seen))
    return check("ip", title, "ok",
                 tr("Webseiten sehen {address}, nicht deine zuletzt bekannte eigene Adresse.", address=seen))
