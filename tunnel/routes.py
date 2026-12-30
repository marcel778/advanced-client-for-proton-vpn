# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Finds routes that lead parts of the internet past the tunnel.

A route for a range beats every default route, also those of the tunnel and of
Proton's kill switch. The network a computer is in can hand out such routes
(DHCP option 121, a huge netmask, IPv6 router advertisements).
"""
import ipaddress
import json
import re
import socket
import struct
import subprocess

from .i18n import N_

DIVERTED_ADVICE = N_("Ein Teil deines Verkehrs läuft am VPN vorbei, weil dein Netz eigene Wege vorgibt. "
                     "Nutze ein anderes Netz, etwa den Hotspot deines Handys.")

# the tunnel, Proton's block, other VPNs, containers and virtual machines: not the way to the router
VIRTUAL_CARDS = re.compile(r"^(proton|pvpn|ipv6leak|tun|tap|wg|lo$|docker|virbr|veth|br-|tailscale)")
# private, shared, link-local, multicast and reserved ranges: nothing on the internet is there
NOT_INTERNET = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
    "192.168.0.0/16", "224.0.0.0/3")]
# the second and third lead to IPv4 servers, in networks that have IPv6 only (NAT64)
INTERNET_V6 = [ipaddress.ip_network(n) for n in ("2000::/3", "64:ff9b::/96", "64:ff9b:1::/48")]
# A range of at least this prefix length that holds an address of this computer is its own network
OWN_NETWORK_PREFIX = {4: 20, 6: 48}
# addresses far apart in the internet; nothing is sent there, only the way is looked up
SAMPLES = (("1.1.1.1", "193.0.14.129"), ("2606:4700:4700::1111", "2001:7fd::1"))
MAX_RANGES = 64
RTF_REJECT, NO_NETWORK = 0x200, 0x80100200     # flags of the kernel: unreachable; also this computer's own addresses


def cards_of(route: dict) -> list:
    """The network cards of one route; a route over several ways has more than one."""
    return [hop["dev"] for hop in route.get("nexthops") or [route] if hop.get("dev")]


def diverted(routes: list, servers=()) -> list:
    """Ranges of the internet with a way past the tunnel, as (range, network card) pairs.
    Whether traffic really takes it, past_tunnel() finds out.

    routes: parsed `ip -j route show table main`, of one or both address families.
    servers: addresses of the VPN server; Proton itself leads those past the tunnel.
    """
    servers = {ipaddress.ip_address(a) for a in servers}
    found = []
    for route in routes:
        if route.get("type", "unicast") != "unicast":
            continue       # unreachable, blackhole: leads nowhere
        cards = [card for card in cards_of(route) if not VIRTUAL_CARDS.match(card)]
        try:
            net = ipaddress.ip_network(route.get("dst", ""), strict=False)
        except ValueError:
            continue       # "default"
        if not net.prefixlen or (net.num_addresses == 1 and net.network_address in servers):
            continue
        if net.version == 4 and any(net.subnet_of(n) for n in NOT_INTERNET):
            continue
        if net.version == 6 and not any(net.overlaps(n) for n in INTERNET_V6):
            continue
        found += [(str(net), card) for card in cards]
    return found


def _sample(net) -> str:
    """An address in one of diverted()'s ranges that belongs to the internet."""
    if net.version == 6:
        net = max(net, next(n for n in INTERNET_V6 if n.overlaps(net)), key=lambda n: n.prefixlen)
    half, quarter = net[net.num_addresses // 2], net[net.num_addresses // 4]
    return str(quarter if any(half in n for n in NOT_INTERNET) else half)


def _ip(*args, orders="") -> list:
    """What the program ip answers, a list for each of the orders."""
    result = subprocess.run(("ip", "-j", *args), input=orders, capture_output=True, timeout=5,
                            encoding="utf-8", errors="replace",        # as in _read()
                            env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"})
    return [entry for line in result.stdout.splitlines() for entry in json.loads(line)]


def _ask_kernel(addresses: list) -> dict:
    """The way that packets of an ordinary program take now, for each address that has one."""
    ways = _ip("-force", "-batch", "-", orders="".join(f"route get {a}\n" for a in addresses))
    return {way["dst"]: way for way in ways}


def ways_out() -> list:
    """The network cards that take a program's packets to the internet now, a set for IPv4 and one for IPv6.
    Empty: there is no way. Ranges with a way of their own are the matter of past_tunnel()."""
    ways = _ask_kernel([address for family in SAMPLES for address in family])
    return [set.intersection(*(set(cards_of(ways.get(address, {}))) for address in family)) for family in SAMPLES]


def ways_in(table: list) -> set:
    """The network cards to which the routes of one table (`ip -j route`, one address family) lead the internet."""
    def cards_for(address):
        address = ipaddress.ip_address(address)
        return {card for route in table if route.get("type", "unicast") == "unicast"
                and (route["dst"] == "default" or address in ipaddress.ip_network(route["dst"], strict=False))
                for card in cards_of(route)}
    return set().union(*(set.intersection(*map(cards_for, family)) for family in SAMPLES))


def cards_of_table(number: int) -> set:
    """The network cards to which a routing table leads IPv4."""
    return ways_in(_ip("-4", "route", "show", "table", str(number)))


def past_tunnel(ranges: list) -> list:
    """Those of diverted() that programs reach past the tunnel. With routing tables of their own
    (guard.py) the tunnel and the kill switch come first, whatever the network hands out."""
    # the widest first: this computer's own networks do not crowd them out
    ranges = sorted(ranges, key=lambda pair: ipaddress.ip_network(pair[0]).prefixlen)[:MAX_RANGES]
    samples = [_sample(ipaddress.ip_network(net)) for net, _card in ranges]
    ways = _ask_kernel(list(dict.fromkeys(samples))) if ranges else {}
    found = []
    for (text, card), address in zip(ranges, samples):
        net, way = ipaddress.ip_network(text), ways.get(address)
        if way is None or card not in cards_of(way):
            continue
        own = way.get("prefsrc")       # this computer's address on that card
        if not (net.prefixlen >= OWN_NETWORK_PREFIX[net.version] and own and ipaddress.ip_address(own) in net):
            found.append((text, card))
    return found


def main_routes() -> list:
    """The routes of the main table in the form of diverted(), without starting a program. (The kernel
    lists the IPv6 routes of all tables; those of the tunnel and the block lead to cards of their own.)"""
    routes = []
    for line in _read("/proc/net/route")[1:]:
        card, target, _gateway, flags, _refs, _use, _metric, mask, *_ = line.split()
        if not int(flags, 16) & RTF_REJECT:
            net, mask = (socket.inet_ntoa(struct.pack("=I", int(word, 16))) for word in (target, mask))
            routes.append({"dst": f"{net}/{mask}", "dev": card})
    for line in _read("/proc/net/ipv6_route"):
        target, prefix, *_, flags, card = line.split()
        if not int(flags, 16) & NO_NETWORK:
            routes.append({"dst": f"{ipaddress.IPv6Address(int(target, 16))}/{int(prefix, 16)}", "dev": card})
    return routes


def _read(path) -> list:
    """The lines of a file of the kernel. The name of a network card in it may hold any character,
    and even bytes that are no text."""
    try:
        with open(path, encoding="utf-8", errors="replace") as file:
            return file.read().splitlines()
    except OSError:
        return []          # no IPv6
