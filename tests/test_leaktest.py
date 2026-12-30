# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Leak test: what each check says about made-up networks, and which results the app keeps.
Nothing is measured and no system command runs."""
import asyncio
import contextlib
import ipaddress
import json
import shutil
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import proton_settings, qt_app, run_for, wait_for
from tunnel import guard, leaktest, protocols, routes
from tunnel.backend import Backend
from tunnel.config import AppConfig
from tunnel.history import History
from tunnel.latency import LatencyStore
from tunnel.proton_service import ProtonService

try:
    from proton.vpn.core.settings import Settings
except ImportError:                        # Proton's libraries are not installed
    Settings = None

HOME, HOME_V6 = "203.0.113.7", "2a02:1234:5678:1::5"
VPN, OTHER = "198.51.100.20", "192.0.2.66"
ROUTER = "192.168.1.1"
ASK_KERNEL = routes._ask_kernel            # the tests have a stand-in for it
CATCH_ALL = [{"name": ".", "routeOnly": True}]
STUB = {"resolvConfMode": "stub"}


def link(name, *servers, everything=True):
    """One network card as `resolvectl --json=short status` lists it."""
    return {"ifname": name, "servers": [{"addressString": s} for s in servers], "defaultRoute": everything,
            "searchDomains": CATCH_ALL if everything else None}


def card(name, *addresses, index=1):
    """One network card as `ip -j addr` lists it."""
    return {"ifname": name, "ifindex": index, "addr_info": [{"local": a} for a in addresses]}


def route(dst, dev="wlan0", **more):
    return {"dst": dst, "dev": dev, **more}


TUNNEL = link("proton0", leaktest.PROTON_DNS)
# with the block in place systemd-resolved sends every query to Proton's dummy card
BLOCK = link("pvpnksintrf0", "0.0.0.0")
IPV6_BLOCK = link("ipv6leakintrf0", "::1")
WLAN = link("wlan0", ROUTER, everything=False)


class VerdictTest(unittest.TestCase):
    @staticmethod
    def verdict(**results):
        rows = {"ip": "ok", "dns": "ok", "ipv6": "ok", "killswitch": "ok", "webrtc": "ok", **results}
        return leaktest.verdict([{"id": k, "result": v} for k, v in rows.items() if v])

    def test_no_leak_only_if_everything_was_measured(self):
        self.assertEqual(self.verdict(), "ok")
        self.assertEqual(self.verdict(webrtc="info", killswitch="warn"), "ok", "kill switch off is a choice")
        self.assertEqual(self.verdict(ip="skip"), "partial")
        for missing in ("ip", "dns", "ipv6", "webrtc"):
            self.assertEqual(self.verdict(**{missing: None}), "partial", missing)
        self.assertEqual(self.verdict(killswitch="skip"), "partial")
        self.assertEqual(self.verdict(dnsserver="skip"), "partial")
        self.assertEqual(self.verdict(ip="skip", routes="warn"), "warn")
        self.assertEqual(self.verdict(ip="warn", killswitch="fail"), "leak")
        self.assertEqual(leaktest.verdict([]), "")


class SystemTest(unittest.TestCase):
    """The programs that are asked, and answers that are of no use."""

    def test_how_programs_run(self):
        self.assertEqual(leaktest._run("sh", "-c", r'echo "$LC_ALL ${PATH%%:*} $HOME"; printf "\377" >&2; exit 3'),
                         (3, "C /usr/sbin \n", "\ufffd"))
        self.assertEqual(leaktest._run("no-such-program")[0], -1)
        self.assertEqual(leaktest._run("sleep", "5", timeout=0.05)[0], -1)

    def test_no_usable_answer_from_ip(self):
        for answer, words in (((1, "", " made up\n"), "made up"), ((-1, "", ""), "unbekannt"), ((0, "text", ""), "Unerwartete"),
                              ((0, "{}", ""), "Unerwartete"), ((0, "[7]", ""), "Unerwartete")):
            with self.subTest(answer), mock.patch.object(leaktest, "_run", return_value=answer):
                row = leaktest.run_routes_check()
                self.assertEqual((row["id"], row["title"], row["result"]), ("routes", "Umleitungen", "skip"))
                self.assertIn(words, row["detail"])
        with mock.patch.object(leaktest, "_run", return_value=(0, "\n", "")):
            self.assertEqual(leaktest.run_routes_check()["result"], "ok", "no routes")
        with mock.patch.object(leaktest, "_run", return_value=(0, "[]", "")), \
                mock.patch.object(leaktest, "past_tunnel", side_effect=OSError("made up")):
            self.assertIn("made up", leaktest.run_routes_check()["detail"])

    def test_the_cards_of_the_block(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(leaktest, "NET_DIR", folder):
            self.assertEqual(leaktest.kill_switch_cards(), [])
            for name in ("wlan0", "pvpnksintrf0"):
                Path(folder, name).mkdir()
            self.assertEqual(leaktest.kill_switch_cards(), ["pvpnksintrf0"])

    def test_the_way_of_ipv6(self):
        cards = [{}, card("wlan0", HOME_V6), {"ifname": "lo"}]
        way = (0, "2606:4700:4700::1111 from :: via fe80::1 dev wlan0", "")
        for answer, result, words in ((way, "fail", "über wlan0 "), ((-1, "", "made up"), "skip", "made up"),
                                      ((2, "", "RTNETLINK answers: Network is unreachable"), "ok", "gesperrt"),
                                      ((0, "", "unreachable 2606:4700:4700::1111 dev lo"), "ok", "gesperrt")):
            answers = {("-j", "-6", "addr", "show", "scope", "global"): (0, json.dumps(cards), ""),
                       ("-6", "route", "get", "2606:4700:4700::1111"): answer}
            with self.subTest(answer), mock.patch.object(leaktest, "_run", lambda program, *args: answers[args]):
                row = leaktest.run_ipv6_check("proton0")
                self.assertEqual(row["result"], result)
                self.assertIn(words, row["detail"])


class DnsTest(unittest.TestCase):
    def result(self, *links, tunnel="proton0"):
        return leaktest.dns_check(list(links), tunnel)["result"]

    def test_tunnel(self):
        self.assertEqual(self.result(STUB, TUNNEL, WLAN), "ok")
        self.assertEqual(self.result(STUB, WLAN, tunnel=""), "fail")
        self.assertEqual(self.result(STUB, TUNNEL, link("wlan0", ROUTER)), "fail", "the home network asks for all names too")

    def test_who_answers(self):
        """A card that takes every name comes before the ones that are only asked for names nobody claims."""
        part, home = link("proton0", leaktest.PROTON_DNS, everything=False), {**WLAN, "defaultRoute": True}
        names = [{"name": "lan", "routeOnly": True}, {"name": ".", "routeOnly": False}]
        for links, result, words in (
                ([STUB, part, WLAN], "ok", "Nur der Tunnel hat"), ([STUB, part, home], "fail", "über wlan0 laufen"),
                ([STUB, TUNNEL, home], "ok", "im Tunnel"), ([STUB, BLOCK, home], "ok", "gesperrt"),
                ([STUB, BLOCK, TUNNEL], "ok", "im Tunnel"),
                ([STUB, TUNNEL, link("wlan0", ROUTER)], "fail", "Auch wlan0 nimmt"),
                ([STUB, TUNNEL, {**WLAN, "searchDomains": names}], "ok", "im Tunnel"),
                ([STUB, link("proton0"), WLAN], "fail", "keinen DNS-Server"),
                ([{"resolvConfMode": "foreign"}, TUNNEL], "ok", "im Tunnel"),
                ([{"resolvConfMode": "foreign", "servers": TUNNEL["servers"] + WLAN["servers"]}, TUNNEL], "fail",
                 f"fragen {ROUTER},")):
            row = leaktest.dns_check(links, "proton0")
            self.assertEqual(row["result"], result, links)
            self.assertIn(words, row["detail"])

    def test_blocked_is_no_leak_and_no_tunnel(self):
        for block in (BLOCK, IPV6_BLOCK, TUNNEL):       # the last one: its server went silent, the next try is on the way
            row = leaktest.dns_check([STUB, block, WLAN], "")
            self.assertEqual(row["result"], "ok")
            self.assertNotEqual(row["detail"], leaktest.dns_check([STUB, TUNNEL, WLAN], "proton0")["detail"])
        self.assertEqual(self.result(STUB, BLOCK, link("tun5", "10.50.0.1"), tunnel=""), "fail", "another VPN takes all names")

    def test_servers_in_resolv_conf(self):
        def foreign(server):
            return {"resolvConfMode": "foreign", "servers": [{"addressString": server}]}
        row = leaktest.dns_check([foreign(ROUTER), TUNNEL, WLAN], "proton0")
        self.assertEqual(row["result"], "fail")
        self.assertIn(ROUTER, row["detail"])
        self.assertEqual(self.result(foreign(ROUTER), BLOCK, WLAN, tunnel=""), "fail", "the router is reached despite the block")
        self.assertEqual(self.result(foreign(leaktest.PROTON_DNS), TUNNEL, WLAN), "ok", "written by NetworkManager")
        self.assertEqual(self.result(foreign("127.0.0.1"), TUNNEL, WLAN), "warn", "a local service: unclear")
        self.assertEqual(self.result({**foreign(ROUTER), "resolvConfMode": "stub"}, TUNNEL), "ok", "nobody asks it")
        self.assertEqual(self.result({**foreign(ROUTER), "resolvConfMode": "stub", "searchDomains": CATCH_ALL}, TUNNEL), "fail")

    def test_server_of_the_tunnel(self):
        def result(server, custom=(), assigned=True, words=""):
            links = [link("tun0", "10.50.0.1"), link("tun1", *filter(None, [server]))]
            row = leaktest.dns_server_check(links, "tun1", custom, assigned)
            self.assertIn(words, row["detail"])
            return row["result"]
        self.assertEqual(result("", words="meldet keinen"), "skip")
        self.assertEqual(result(leaktest.PROTON_DNS, words="Protons DNS-Server im Tunnel"), "ok")
        self.assertEqual(result("10.96.0.1", words="vom VPN-Server vorgegeben"), "ok")
        self.assertEqual(result(leaktest.PROTON_DNS), "ok")
        self.assertEqual(result("10.96.0.1"), "ok", "OpenVPN: handed out by the VPN server")
        self.assertEqual(result("192.168.1.5", assigned=False), "warn", "WireGuard: the server hands out none")
        self.assertEqual(result("9.9.9.9", ["9.9.9.9"]), "info")
        self.assertEqual(result("9.9.9.9"), "warn")
        self.assertEqual(result("10.96.0.1", ["9.9.9.9"]), "warn")

    def test_own_server_that_is_not_asked(self):
        proton, proton6 = leaktest.PROTON_DNS_ALL

        def row(servers, custom, assigned=False, resolv_conf=STUB):
            tunnel = {"ifname": "tun1", "servers": [{"addressString": s} for s in servers]}
            row = leaktest.dns_server_check([resolv_conf, tunnel], "tun1", custom, assigned)
            return row["result"], row["detail"]
        result, text = row(["9.9.9.9", proton6], ["9.9.9.9"])
        self.assertEqual(result, "info")
        self.assertIn("springt Protons DNS-Server ein", text)
        self.assertNotIn(proton6, text)
        self.assertNotIn("springt", row(["9.9.9.9"], ["9.9.9.9"])[1])
        self.assertEqual(row(["9.9.9.9", "10.96.0.1"], ["9.9.9.9"], assigned=True)[0], "info", "the other one is the VPN's")
        for servers, assigned in (([proton, "2620:fe::fe"], False), ([proton], False), (["10.96.0.1"], True)):
            result, text = row(servers, ["2620:fe::fe"], assigned)
            self.assertEqual(result, "warn", servers)
            self.assertIn("wird nicht gefragt", text)

        for home in ("192.168.1.5", "100.64.0.5", "fd00::5"):
            result, text = row([home], [home])
            self.assertEqual(result, "warn", home)
            self.assertIn("keine Seite", text)
        for other, name in ((proton6, "Protons DNS-Server"), ("9.9.9.9", "9.9.9.9")):
            result, text = row(["192.168.1.5", other], ["192.168.1.5", "9.9.9.9"])
            self.assertEqual(result, "warn")
            self.assertIn(f"Stattdessen antwortet {name}.", text)
        for direct in ({"resolvConfMode": "uplink"},
                       {"resolvConfMode": "foreign", "servers": [{"addressString": "192.168.1.5"}]}):
            self.assertIn("am Tunnel vorbei", row(["192.168.1.5"], ["192.168.1.5"], resolv_conf=direct)[1])
        elsewhere = {"resolvConfMode": "foreign", "servers": [{"addressString": "9.9.9.9"}]}
        self.assertIn("nicht erreichbar", row(["192.168.1.5"], ["192.168.1.5"], resolv_conf=elsewhere)[1])
        self.assertEqual(row(["127.0.0.1"], ["127.0.0.1"])[0], "info", "a service on this computer")
        self.assertEqual(row([proton], [proton])[0], "ok")

    def test_systemd_before_259(self):
        """There `resolvectl --json=short status` prints text."""
        text = "Global\n         Protocols: -LLMNR\n"
        home, tunnel, resolv_conf = [2, 2, [192, 168, 1, 1]], [5, 2, [10, 2, 0, 1]], [0, 2, [192, 168, 1, 1]]
        lan, everything = [2, "lan", True], [5, "", True]

        def links(servers, domains, mode="stub", status=text, default_route=2):
            answers = {("resolvectl", "--json=short"): status,
                       ("busctl", "--system"): "\n".join(json.dumps({"data": data}) for data in (servers, domains, mode)),
                       ("resolvectl", "default-route"): f"Global: no\nLink 3 (eth0): no\nLink {default_route} (x): yes\n"}
            with mock.patch.object(leaktest, "_run", lambda *cmd: (0, answers[cmd[:2]], "")), \
                    mock.patch.object(socket, "if_indextoname", lambda index: cards[index] if index in cards else gone()):
                self.assertEqual(leaktest.run_dns_server_check("proton0")["result"], "ok")
                return leaktest.run_dns_check("proton0")
        cards, gone = {2: "wlan0", 5: "proton0"}, mock.Mock(side_effect=OSError)
        for status in (text, "", "null"):
            self.assertEqual(links([home, tunnel], [lan, everything], status=status),
                             leaktest.dns_check([STUB, TUNNEL, WLAN], "proton0"))
        self.assertIn(f"fragen {ROUTER}", links([resolv_conf, tunnel], [everything], "foreign")["detail"])
        self.assertIn("über wlan0 laufen", links([home, tunnel], [])["detail"])
        self.assertIn("Nur der Tunnel", links([home, tunnel], [], default_route=5)["detail"])
        del cards[2]                                   # the network card has just gone
        self.assertIn("über #2 laufen", links([home, tunnel], [])["detail"])

    def test_the_answer_of_systemd(self):
        answers = {"resolvectl": (0, json.dumps([STUB, TUNNEL, WLAN]), ""), "busctl": (1, "", "made up")}
        with mock.patch.object(leaktest, "_run", lambda program, *args: answers[program]):
            self.assertEqual(leaktest.run_dns_check("proton0")["result"], "ok")
            answers["resolvectl"] = (-1, "", "")
            row = leaktest.run_dns_check("proton0")
        self.assertEqual(row["result"], "skip")
        self.assertIn("made up", row["detail"])

    def test_unexpected_answer_costs_one_row(self):
        for out in ("null", '{"links": []}', '[{"ifname": "proton0", "servers": [7]}]'):
            with mock.patch.object(leaktest, "_run", lambda *cmd, out=out: (0, out, "")), \
                    self.subTest(out), self.assertLogs(leaktest.log, "ERROR"):
                self.assertEqual(leaktest.run_dns_check("proton0")["result"], "skip")


class Ipv6Test(unittest.TestCase):
    def result(self, dev, *addresses, tunnel="proton0", code=0):
        return leaktest.ipv6_check([card("wlan0", *addresses)] if addresses else [],
                                   f"2606:4700:4700::1111 dev {dev} proto static", code, tunnel)["result"]

    def test_way_decides(self):
        self.assertEqual(self.result("wlan0", HOME_V6), "fail")
        self.assertEqual(self.result("proton0", HOME_V6), "ok")
        self.assertEqual(self.result("tun1", HOME_V6, tunnel="tun1"), "ok")
        self.assertEqual(self.result("tun1", HOME_V6, tunnel="tun11"), "fail")
        self.assertEqual(self.result("proton0", HOME_V6, tunnel=""), "ok", "a tunnel no longer in use swallows it")
        for block in leaktest.BLOCK_CARDS:
            self.assertEqual(self.result(block, HOME_V6), "ok", block)

    def test_internal_address_may_be_translated(self):
        self.assertEqual(self.result("wlan0", "fd12:3456::7"), "warn")
        self.assertEqual(self.result("", "fd12:3456::7", code=2), "ok", "no way out")
        self.assertEqual(self.result("wlan0"), "ok", "no IPv6 at all")
        for own in (card("proton0", "fd00::2"), card("ipv6leakintrf0", "fdeb::1"), card("wlan0")):
            self.assertEqual(leaktest.ipv6_check([own], "dev wlan0", 0, "proton0")["result"], "ok", own)

    def test_what_is_said_without_a_way(self):
        for cards, words in (([card("wlan0", HOME_V6)], "gesperrt"), ([card("wlan0", "fd00::5")], "kein öffentliches")):
            self.assertIn(words, leaktest.ipv6_check(cards, "", 2, "")["detail"])


class RoutesTest(unittest.TestCase):
    OWN = ("192.168.1.20", HOME_V6)

    def setUp(self):
        self.kernel = []               # routes that come before all in the tables of the test
        patch = mock.patch.object(routes, "_ask_kernel", self.ask)
        patch.start()
        self.addCleanup(patch.stop)

    def ask(self, addresses):
        """The kernel: the smallest range decides."""
        answers = {}
        for address in map(ipaddress.ip_address, addresses):
            for net, entry in sorted(((ipaddress.ip_network(r["dst"]), r) for r in self.kernel or self.table
                                      if r["dst"] != "default"), key=lambda pair: -pair[0].prefixlen):
                if address in net:
                    own = next((a for a in self.OWN if (":" in a) == (address.version == 6)), "")
                    answers[str(address)] = {"dst": str(address), "dev": leaktest.cards_of(entry)[0], "prefsrc": own}
                    break
        return answers

    def ranges(self, *table, servers=(VPN,)):
        self.table = table
        return [net for net, _card in routes.past_tunnel(routes.diverted(list(table), servers))]

    def test_ordinary_networks(self):
        self.assertEqual(self.ranges(
            route("default", gateway=ROUTER), route("192.168.1.0/24"), route("169.254.0.0/16"),
            route("10.20.0.0/16", gateway=ROUTER), route("172.17.0.0/16", "docker0"),
            route("0.0.0.0/1", "proton0"), route("128.0.0.0/1", "pvpnrouteintrf0"), route("8.0.0.0/7", "tun0"),
            route(VPN, gateway=ROUTER), route("198.51.100.0/24", type="unreachable", dev="lo"),
            route("2a02:1234:5678:1::/64"), route("2a02:1234:5678::/56", gateway="fe80::1"),
            route("fd00::/64", gateway="fe80::1"), route("fe80::/64"), route("0.0.0.0/0"),
            route("::/0"), {"dst": "8.0.0.0/7", "nexthops": [{"via": ROUTER}]}), [])
        for net in ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
                    "192.168.0.0/16", "224.0.0.0/3"):
            self.assertEqual(self.ranges(route(net, gateway=ROUTER)), [], "nothing on the internet is there")
        self.assertEqual(self.ranges(route("1.0.0.0/8", type="unreachable")), [])
        self.assertEqual(self.ranges(route("2a02:1234:5678::/48")), [], "this computer's own network")

    def test_diverted(self):
        for dst in ("0.0.0.0/1", "198.51.100.0/24", "2000::/3", "2a00:1450:4001::/64", "64:ff9b::/96", "64:ff9b:1::/96"):
            self.assertEqual(self.ranges(route(dst, gateway=ROUTER)), [dst])
        self.assertEqual(self.ranges(route("128.0.0.0/1")), ["128.0.0.0/1"], "a huge netmask needs no gateway")
        self.assertEqual(self.ranges(route("2a02:1234:5678::/47")), ["2a02:1234:5678::/47"], "too large for one's own")
        self.assertEqual(self.ranges(route("198.51.100.0/24"), servers=("198.51.100.0",)), ["198.51.100.0/24"])
        self.assertEqual(self.ranges(route(VPN, gateway=ROUTER), servers=()), [VPN + "/32"])
        self.assertEqual(routes.diverted([{"dst": "8.8.8.0/24", "nexthops": [{"dev": "wlan0"}, {"dev": "eth0"}]}]),
                         [("8.8.8.0/24", "wlan0"), ("8.8.8.0/24", "eth0")])
        self.assertEqual(leaktest.routes_check([("8.8.8.0/24", "wlan0"), ("8.8.8.0/24", "eth0")])["detail"].count("8.8.8.0"), 1)
        for number, end in ((4, "8.8.3.0/24."), (5, "8.8.3.0/24, ….")):
            self.assertIn(end, leaktest.routes_check([(f"8.8.{n}.0/24", "wlan0") for n in range(number)])["detail"])

    def test_routes_that_do_not_count(self):
        """The tunnel has a routing table of its own, which comes first."""
        self.kernel = [route("0.0.0.0/0", "proton0"), route("::/0", "pvpnksintrf0")]
        for dst in ("0.0.0.0/1", "8.8.8.8", "2000::/3"):
            self.assertEqual(self.ranges(route(dst, gateway=ROUTER)), [])

    def test_many_own_networks_do_not_hide_a_diversion(self):
        self.OWN = ("192.0.2.20",)
        own = [route(str(ipaddress.ip_network(f"192.0.2.20/{length}", strict=False))) for length in range(20, 33)] * 6
        self.assertEqual(self.ranges(*own, route("8.0.0.0/7", gateway=ROUTER)), ["8.0.0.0/7"])

    def test_the_sample_is_an_address_of_the_internet(self):
        wider = {net.supernet(new_prefix=length) for net in routes.NOT_INTERNET + routes.INTERNET_V6
                 for length in range(1, net.prefixlen + (net.version == 6))}
        for net in wider | set(map(ipaddress.ip_network, ("8.8.8.8/32", "8.8.8.0/31", "2a00:1450::/32"))):
            if not any(net.subnet_of(n) for n in routes.NOT_INTERNET if n.version == net.version):
                address = ipaddress.ip_address(routes._sample(net))
                self.assertIn(address, net)
                self.assertFalse(any(address in n for n in routes.NOT_INTERNET), net)
                self.assertTrue(address.version == 4 or any(address in n for n in routes.INTERNET_V6), net)

    def test_without_an_answer_or_an_address_of_this_computer(self):
        with mock.patch.object(routes, "_ask_kernel", return_value={}):
            self.assertEqual(self.ranges(route("8.8.8.0/24")), [], "no way there")
            routes._ask_kernel.reset_mock()
            self.assertEqual(self.ranges(route("default")), [])
            routes._ask_kernel.assert_not_called()             # no program is started for that
        self.OWN = ()
        self.assertEqual(self.ranges(route("8.8.8.0/24")), ["8.8.8.0/24"])

    @unittest.skipUnless(shutil.which("ip", path="/usr/sbin:/usr/bin:/sbin:/bin"), "needs the program ip")
    def test_the_kernel_answers_for_each_address(self):
        ways = ASK_KERNEL(["240.0.0.1", "127.0.0.1"])       # the first one may have no way
        self.assertEqual(routes.cards_of(ways["127.0.0.1"]), ["lo"])
        self.assertEqual(ASK_KERNEL([]), {})

    def test_a_card_whose_name_is_no_text(self):
        """Its name reads the same as in the kernel's files, so past_tunnel() finds it."""
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder, "ip")
            program.write_bytes(b"#!/bin/sh\nprintf '[{\"dst\":\"8.0.0.0/7\",\"dev\":\"b\\374ro\"}]\\n'\n")
            program.chmod(0o755)
            run = routes.subprocess.run
            with mock.patch.object(routes.subprocess, "run", lambda cmd, **kw: run((str(program), *cmd[1:]), **kw)):
                self.assertEqual(routes._ip("route"), [{"dst": "8.0.0.0/7", "dev": "b\ufffdro"}])

    def test_the_cards_of_a_table(self):
        for answer, cards in (("[]", set()), ("", set()),         # the last one: there is no such table
                              ('[{"dst":"default","gateway":"10.0.0.1","dev":"tun1","flags":[]}]', {"tun1"}),
                              ('[{"dst":"0.0.0.0/1","dev":"tun1"},{"dst":"128.0.0.0/1","dev":"tun1"}]', {"tun1"}),
                              ('[{"dst":"192.0.2.0/24","dev":"tun1"}]', set())):
            with mock.patch.object(routes.subprocess, "run", return_value=mock.Mock(stdout=answer)) as run:
                self.assertEqual(routes.cards_of_table(51811), cards)
            self.assertEqual(run.call_args.args[0], ("ip", "-j", "-4", "route", "show", "table", "51811"))

    def test_the_kernels_files(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, "route")
            self.assertEqual(routes._read(file), [], "no IPv6 in the kernel")
            file.write_text("one\ntwo\n")
            self.assertEqual(routes._read(file), ["one", "two"])
            # the names of network cards may hold any character, and even bytes that are no text
            file.write_bytes("büro 1\n".encode() + b"b\xfcro 2\nlast\n")
            self.assertEqual(routes._read(file), ["büro 1", "b\ufffdro 2", "last"])

    def test_the_kernels_lists(self):
        lists = {"/proc/net/route": [
                     "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT",
                     "wlan0\t{:08X}\t{:08X}\t0003\t0\t0\t600\t{:08X}\t0\t0\t0".format(*(
                         int.from_bytes(ipaddress.ip_address(a).packed, sys.byteorder)
                         for a in ("8.0.0.0", ROUTER, "254.0.0.0"))),
                     "*\t{:08X}\t00000000\t0201\t0\t0\t0\tFFFFFFFF\t0\t0\t0".format(9)],
                 "/proc/net/ipv6_route": [
                     f"2{'0' * 31} 04 {'0' * 32} 00 {'0' * 32} 00000400 00000001 00000000 00000003    wlan0",
                     f"20010db8{'0' * 23}5 80 {'0' * 32} 00 {'0' * 32} 00000000 00000002 00000000 80200001    wlan0"]}
        with mock.patch.object(routes, "_read", lists.get):
            self.assertEqual(routes.diverted(routes.main_routes()), [("8.0.0.0/7", "wlan0"), ("2000::/4", "wlan0")])

    def run_checks(self, table, setting=1, expected=True, tunnel="proton0", rules=(), others=()):
        """others: routes of other tables than the main one."""
        self.table = table

        def run(*cmd):
            if "rule" in cmd:
                return 0, json.dumps([{"priority": 0, "src": "all", "table": "local"}, *rules,
                                      {"priority": 32766, "src": "all", "table": "main"}]), ""
            if "route" in cmd:
                routes = [*table, *others] if "all" in cmd else table
                return 0, json.dumps([r for r in routes if (":" in r["dst"]) == ("-6" in cmd)]), ""
            return -1, "", ""
        with mock.patch.object(leaktest, "_run", run), \
                mock.patch.object(leaktest, "kill_switch_cards", lambda: ["pvpnksintrf0"]):
            return (leaktest.run_routes_check([VPN], tunnel),
                    leaktest.run_kill_switch_check(setting, expected, tunnel, [VPN]))

    def test_rows(self):
        block = route("default", "pvpnksintrf0", metric=98)
        usual = [block, route("default", metric=600)]
        self.assertEqual([r["result"] for r in self.run_checks(usual)], ["ok", "ok"])

        routes_row, kill_switch = self.run_checks(usual + [route("8.8.8.0/24", gateway=ROUTER)])
        self.assertEqual((routes_row["result"], kill_switch["result"]), ("warn", "warn"))
        self.assertIn("8.8.8.0/24", routes_row["detail"])
        self.assertIn("wlan0", routes_row["detail"])
        self.assertEqual([r["result"] for r in self.run_checks(usual + [route("2a00::/12")])], ["warn", "warn"])
        self.assertEqual([r["result"] for r in self.run_checks(usual + [route("2000::/3")])], ["fail", "fail"], "all of IPv6")

        rule = {"priority": 32020, "src": "all", "table": str(guard.BLOCK_TABLE)}
        kill_switch = self.run_checks([route("default", metric=1), route("8.8.8.0/24", gateway=ROUTER)], rules=[rule])[1]
        self.assertEqual(kill_switch["result"], "ok", "the block's own table comes before the main one")

        kill_switch = self.run_checks([block, route("default", metric=50), route("default", "tun1", metric=50)], tunnel="tun1")[1]
        self.assertEqual(kill_switch["result"], "fail")
        self.assertIn("wlan0", kill_switch["detail"])
        self.assertNotIn("tun1", kill_switch["detail"], "the tunnel itself must come first")

        self.kernel = [route("0.0.0.0/0", "tun1")]
        self.assertEqual([r["result"] for r in self.run_checks(usual, tunnel="tun1")], ["ok", "ok"])
        self.kernel = []

        ranges = [route(net, "pvpnrouteintrf0", metric=98) for net in ("0.0.0.0/1", "128.0.0.0/2")]
        ranges.append(route("default", metric=50))
        self.assertEqual(self.run_checks(ranges)[1]["result"], "ok", "smaller ranges beat a default route")
        for more, result in (([route("0.0.0.0/1", "pvpnrouteintrf0", metric=98), route("default", metric=50)], "fail"),
                             ([block, route("default", metric=98)], "fail"), ([block, route("default", metric=99)], "ok"),
                             ([block, route("default", "lo", metric=1, type="unreachable")], "ok")):
            self.assertEqual(self.run_checks(more)[1]["result"], result, more)
        only_the_card = [route("100.85.0.0/24", "pvpnksintrf0", metric=98), route("default", metric=600)]
        self.assertEqual(self.run_checks(only_the_card)[1]["result"], "fail", "the card is there, but blocks nothing")
        several_ways = {"dst": "default", "nexthops": [{"dev": "wlan0"}, {"dev": "eth0"}]}
        self.assertIn("eth0, wlan0", self.run_checks([block, several_ways])[1]["detail"])

    def test_a_second_vpn_before_the_block(self):
        """Tailscale with an exit node, for one: its rule comes first, whatever the main table holds."""
        block = {"priority": 32020, "src": "all", "table": str(guard.BLOCK_TABLE)}
        rule = {"priority": 5270, "src": "all", "table": "52"}
        peer, exit_node = ({**route(dst, "tailscale0"), "table": "52"} for dst in ("100.100.1.1", "default"))
        in_main = [route("default", "pvpnksintrf0", metric=98), route("default", metric=600)]
        for main, rules in ((in_main[1:], [rule, block]), (in_main, [rule])):
            everything = [route("0.0.0.0/0", "proton0")]
            self.kernel = everything
            self.assertEqual([r["result"] for r in self.run_checks(main, rules=rules, others=[peer])], ["ok", "ok"])
            for some_only in ({"fwmark": "0x80000", "fwmask": "0xff0000"}, {"dst": "9.9.9.9"}, {"suppress_prefixlen": 0}):
                rows = self.run_checks(main, rules=[{**rule, **some_only}, *rules[1:]], others=[exit_node])
                self.assertEqual(rows[1]["result"], "ok", some_only)

            row = self.run_checks(main, rules=rules, others=[exit_node])[1]        # it takes over when the tunnel ends
            self.assertEqual(row["result"], "fail")
            self.assertIn("tailscale0", row["detail"])
            self.kernel = [route("0.0.0.0/0", "tailscale0")]
            for tunnel in ("proton0", ""):
                for row in self.run_checks(main, tunnel=tunnel, rules=rules, others=[exit_node]):
                    self.assertEqual(row["result"], "fail")
                    self.assertIn("tailscale0", row["detail"])

        wg_quick = {"priority": 32000, "not": None, "src": "all", "fwmark": "0xca6c", "table": "51820"}
        self.kernel = everything
        halves = [{**route(net, "wg0"), "table": "51820"} for net in ("0.0.0.0/1", "128.0.0.0/1")]
        self.assertIn("wg0", self.run_checks([], rules=[wg_quick, block], others=halves)[1]["detail"])

    def test_missing_block(self):
        self.table = []
        self.assertEqual(leaktest.kill_switch_check(1, True, [])["result"], "fail")
        self.assertEqual(leaktest.kill_switch_check(1, False, [])["result"], "info")
        self.assertEqual(leaktest.kill_switch_check(1, False, [], ["wlan0"], ["8.0.0.0/7"])["result"], "info")
        self.assertEqual(leaktest.kill_switch_check(2, False, [])["result"], "fail", "a permanent one is always there")
        for setting, present, words in ((1, ["x"], "An, die Sperre steht"), (2, ["x"], "Dauerhaft, die Sperre steht"), (0, ["x"], "Aus."),
                                        (1, [], "nicht aktiv")):
            with mock.patch.object(leaktest, "kill_switch_cards", return_value=present), \
                    mock.patch.object(leaktest, "_run", return_value=(0, "[]", "") if setting and present else (1, "", "")):
                self.assertIn(words, leaktest.run_kill_switch_check(setting, True)["detail"])


class TunnelCardTest(unittest.TestCase):
    CARDS = [{"ifname": "lo", "ifindex": 1}, card("tun0", index=7), card("tun1", "10.96.0.3", index=9),
             card("wlan0", "192.168.1.20", index=2)]

    def test_no_card(self):
        with mock.patch.object(socket, "if_nameindex", return_value=[(2, "wlan0")]):
            self.assertEqual(leaktest.tunnel_card(""), "")

    def find(self, uuid, nmcli, ip=0, cards=CARDS):
        def run(*cmd):
            return nmcli if cmd[0] == "nmcli" else (ip, json.dumps(cards), "")
        with mock.patch.object(leaktest, "_run", run), \
                mock.patch.object(socket, "if_nameindex", lambda: [(2, "wlan0"), (9, "tun1"), (7, "tun0"), (11, "tunnel5")]):
            return leaktest.tunnel_card(uuid)

    def test_card_with_the_address_of_the_connection(self):
        self.assertEqual(self.find("u", (0, "10.96.0.3/16\n", "")), "tun1")
        self.assertEqual(self.find("u", (0, "10.1.1.1/24 | 10.96.0.3/16\n", "")), "tun1")
        self.assertEqual(self.find("u", (0, "\n", "")), "", "the connection is down")
        self.assertEqual(self.find("u", (10, "", "no such connection")), "")

    def test_a_network_that_hands_out_the_address_of_the_tunnel(self):
        tunnel, usb = card("proton0", "10.2.0.2", index=5), card("enx001122334455", "10.2.0.2", index=9)
        self.assertEqual(self.find("u", (0, "10.2.0.2/32\n", ""), cards=[{}, tunnel, usb]), "proton0")
        self.assertEqual(self.find("u", (0, "10.2.0.2/32\n", ""), cards=[usb]), "")

    def test_newest_card_by_name_without_an_answer(self):
        self.assertEqual(self.find("u", (-1, "", "timeout")), "tun1")
        self.assertEqual(self.find("u", (8, "", "NetworkManager is not running")), "tun1")
        self.assertEqual(self.find("", (0, "192.168.1.20/24", "")), "tun1", "NetworkManager has nothing to look for")
        self.assertEqual(self.find("u", (0, "10.96.0.3/16", ""), ip=-1), "tun1", "no answer from ip")


class AddressTest(unittest.TestCase):
    @staticmethod
    def ip(public_ip, **more):
        return leaktest.ip_check(public_ip, more.pop("home_ip", HOME), "CH", "CH", "", **more)["result"]

    @staticmethod
    def webrtc(v4="", v6="", local=(), **more):
        return leaktest.webrtc_check(more.pop("connected", True), {"v4": v4, "v6": v6, "localV6": list(local)}, **more)

    def test_without_vpn(self):
        self.assertEqual(self.ip("", connected=False), "fail", "no VPN, no block: always open")
        self.assertEqual(self.ip("", connected=False, blocked=True), "skip")
        self.assertEqual(self.webrtc(connected=False, blocked=True)["result"], "skip")
        self.assertEqual(self.webrtc(connected=False)["result"], "info")

    def test_what_websites_see(self):
        for args, result, words in (
                (("", HOME, "", "", "", "", False), "fail", "sehen deine echte Adresse."),
                ((HOME, HOME, "", "", "", "", False), "fail", f"echte Adresse {HOME}"),
                ((OTHER, HOME, "", "", "", "", False), "fail", f"echte Adresse {OTHER}"),
                (("", HOME, "CH", "CH", ""), "skip", "nicht erreichbar"),
                ((VPN, HOME, "CH", "CH", "Example", VPN), "ok", f"{VPN} (Example), eine Adresse des VPN"),
                ((VPN, HOME, "CH", "CH", "", VPN), "ok", f"{VPN}, eine Adresse des VPN"),
                ((OTHER, HOME, "CH", "US", ""), "warn", "in US statt CH"), ((OTHER, HOME, "ch", "CH", ""), "ok", "zuletzt bekannte"),
                ((OTHER, HOME, "", "US", ""), "ok", "zuletzt bekannte"), ((OTHER, HOME, "CH", "", ""), "ok", "zuletzt bekannte"),
                ((OTHER, "", "CH", "CH", ""), "warn", "nicht bekannt"),
                ((OTHER, "", "CH", "CH", "", VPN, True, True), "warn", "meldet aber")):
            row = leaktest.ip_check(*args)
            self.assertEqual((row["id"], row["result"]), ("ip", result), args)
            self.assertIn(words, row["detail"])

    def test_tor(self):
        self.assertEqual(self.ip(OTHER, exit_ip=VPN, tor=True), "info")
        self.assertEqual(self.ip(OTHER, exit_ip=VPN), "warn")
        self.assertEqual(self.ip(HOME, exit_ip=VPN, tor=True), "fail")
        self.assertEqual(self.webrtc(home_ip=HOME, exit_ip=VPN, tor=True)["result"], "info")
        self.assertEqual(self.webrtc(home_ip=HOME, exit_ip=VPN)["result"], "skip")
        self.assertEqual(self.webrtc(HOME, home_ip=HOME, exit_ip=VPN, tor=True)["result"], "fail")

    def test_neighbours_of_the_vpn_server(self):
        self.assertTrue(leaktest.near("198.51.100.250", "198.51.101.4"), "blocks need not end at .255")
        self.assertFalse(leaktest.near("198.51.100.1", "198.51.101.1"))
        self.assertTrue(leaktest.near("2001:db8::1", "2001:db8::ffff:0:9"))
        self.assertFalse(leaktest.near("2001:db8::1", "2001:db8:0:1::1"))
        self.assertFalse(leaktest.near("2001:db8::1", VPN))
        self.assertFalse(leaktest.near("::1", VPN))
        self.assertFalse(leaktest.near("", VPN))
        neighbour = VPN + "9"
        self.assertEqual(self.ip(neighbour, exit_ip=VPN), "ok")
        self.assertEqual(self.webrtc(neighbour, home_ip=HOME, exit_ip=VPN)["result"], "ok")
        self.assertEqual(self.ip(neighbour, exit_ip=VPN, home_ip=neighbour), "fail", "the own address comes first")

    def test_webrtc_says(self):
        near_v6, far_v6, vlc = "2001:db8::2", "2001:db8:0:1::1", {"mode": "exclude", "apps": ["/usr/bin/vlc"]}
        for result, words, more in (
                ("info", f"echte Adresse {HOME}", {"v4": HOME, "connected": False}),
                ("ok", f"nur {VPN}, nicht deine echte", {"v4": VPN, "home_ip": HOME, "exit_ip": VPN}),
                ("info", "Die ausgenommenen Apps", {"v4": VPN, "home_ip": HOME, "exit_ip": VPN, "split": vlc}),
                ("ok", near_v6, {"v6": near_v6, "home_ip": HOME, "exit_ip": "2001:db8::1"}),
                ("warn", "meldet aber", {"v6": far_v6, "home_ip": HOME, "exit_ip": "2001:db8::1"}),
                ("ok", "zuletzt bekannte", {"v6": near_v6, "home_ip": HOME_V6}),
                ("warn", "ein Vergleich ist nicht möglich", {"v6": near_v6, "home_ip": HOME, "exit_ip": VPN}),
                ("warn", "ein Vergleich ist nicht möglich", {"v4": VPN, "home_ip": HOME_V6})):
            row = self.webrtc(**more)
            self.assertEqual((row["result"], row["url"]), (result, leaktest.WEBRTC_TEST_URL), more)
            self.assertIn(words, row["detail"])
            self.assertEqual("Die ausgenommenen Apps" in row["detail"], "split" in more, more)
        self.assertNotIn("url", leaktest.check("ip", "ok", ""))

    def test_webrtc_needs_something_to_compare(self):
        self.assertEqual(self.webrtc(VPN, home_ip=HOME, exit_ip=VPN)["result"], "ok")
        self.assertEqual(self.webrtc(VPN)["result"], "warn")
        self.assertEqual(self.webrtc(v6="2001:db8::1", home_ip=HOME, exit_ip=VPN)["result"], "warn")
        old_address_only = self.webrtc(VPN, home_ip=HOME)
        self.assertEqual(old_address_only["result"], "ok")
        self.assertNotEqual(old_address_only["detail"], self.webrtc(VPN, home_ip=HOME, exit_ip=VPN)["detail"])

    def test_webrtc_with_public_ipv6_on_the_card(self):
        self.assertEqual(self.webrtc(VPN, local=[HOME_V6], home_ip=HOME, exit_ip=VPN)["result"], "info")
        self.assertEqual(self.webrtc(VPN, HOME_V6, [HOME_V6], home_ip=HOME, exit_ip=VPN)["result"], "fail")
        for v4, tor, result in (("", True, "info"), ("", False, "skip"), (OTHER, False, "warn")):
            row = self.webrtc(v4, local=[HOME_V6], home_ip=HOME, exit_ip=VPN, tor=tor)
            self.assertEqual(row["result"], result)
            self.assertIn("öffentliche IPv6-Adresse", row["detail"], "the browser reads it from the card")
            self.assertNotIn("keine Adresse", row["detail"])
        cards = [card("wlan0", HOME_V6, "fd00::5"), card("tun1", "2a07:b944::2:2"), card("ipv6leakintrf0", "2a07:b944::9"),
                 {"ifname": "eth0", "addr_info": [{}]}, {}]
        with mock.patch.object(leaktest, "_run", lambda *cmd: (0, json.dumps(cards), "")), \
                mock.patch.object(leaktest, "stun_address", lambda family, limit: ""):
            self.assertEqual(leaktest.run_webrtc_probe("tun1")["localV6"], [HOME_V6])
            cards[0]["addr_info"] = [7]
            with self.assertLogs(leaktest.log, "WARNING"):
                self.assertEqual(leaktest.run_webrtc_probe("tun1")["localV6"], [], "an odd answer does not end the test")

    def test_the_probe_waits_for_both_answers(self):
        def ask(family, limit):
            time.sleep(0.05)
            return {socket.AF_INET: VPN, socket.AF_INET6: "2001:db8::1"}[family]
        with mock.patch.object(leaktest, "stun_address", ask), mock.patch.object(leaktest, "_run", lambda *cmd: (0, "[]", "")):
            self.assertEqual(leaktest.run_webrtc_probe(), {"v4": VPN, "v6": "2001:db8::1", "localV6": []})

    def test_dead_tunnel_does_not_hold_up_the_test(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def hang(family, limit):
            threads.append(threading.current_thread())
            release.wait(20)
            return VPN
        threads = []
        with mock.patch.object(leaktest, "stun_address", hang), \
                mock.patch.object(leaktest, "_run", lambda *cmd: (0, "[]", "")):
            start = time.monotonic()
            self.assertEqual(leaktest.run_webrtc_probe(limit=0.2)["v4"], "")
            self.assertLess(time.monotonic() - start, 2)
        self.assertEqual([t.daemon for t in threads], [True, True], "the app must not wait for them when it quits")


class StunTest(unittest.TestCase):
    """What a STUN server says about the address; the two long answers are the examples of RFC 5769."""
    TID = bytes.fromhex("b7e7a701bc34d686fa87dfae")
    V4 = bytes.fromhex("0101003c2112a442b7e7a701bc34d686fa87dfae8022000b7465737420766563746f7220002000080001a147e112a643"
                       "000800142b91f599fd9e90c38c7489f92af9ba53f06be7d780280004c07d4c96")
    V6 = bytes.fromhex("010100482112a442b7e7a701bc34d686fa87dfae8022000b7465737420766563746f722000200014"
                       "0002a1470113a9faa5d3f179bc25f4b5bed2b9d900080014a382954e4be67bf11784c97c8292c275bfe3ed4180280004c8fb0b4c")
    PLAIN, SHORT = bytes.fromhex("0001000800010050c6336414"), bytes.fromhex("0001000400010050")
    HALF_V6 = bytes.fromhex("000100080002005020010db8")         # says IPv6, but holds four bytes
    OTHER = bytes.fromhex("00080014") + b"\0\2" + bytes(18)      # no address, but as long as one

    def answer(self, *attributes, tid=TID, length=None):
        body = b"".join(attributes)
        return b"\x01\x01" + (len(body) if length is None else length).to_bytes(2, "big") + bytes.fromhex("2112a442") + tid + body

    def test_what_an_answer_says(self):
        xor = self.V4[36:48]
        for data, address in (
                (self.V4, "192.0.2.1"), (self.V6, "2001:db8:1234:5678:11:2233:4455:6677"),
                (self.answer(self.PLAIN), VPN), (self.answer(self.PLAIN, xor), "192.0.2.1"),
                (self.answer(self.PLAIN, self.SHORT, self.HALF_V6, self.OTHER, bytes.fromhex("00010000")), VPN),
                (self.answer(xor, self.PLAIN), "192.0.2.1"),
                (self.answer(self.PLAIN, length=0), ""), (self.answer(self.PLAIN, length=500), VPN), (self.answer(), ""),
                (self.V4[:15], ""), (self.V4[:30], ""), (b"\x01\x11" + self.V4[2:], ""), (b"\x00\x01" + self.V4[2:], ""),
                (self.V4[:4] + bytes(4) + self.V4[8:], ""), (self.answer(self.PLAIN, tid=bytes(12)), "")):
            with self.subTest(data.hex()):
                self.assertEqual(leaktest._parse_stun(data, self.TID), address)

    def ask(self, *replies, **more):
        """The address that a server at 127.0.0.1 with these replies reports, and what it was asked."""
        asked = []
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
            server.bind(("127.0.0.1", 0))
            server.settimeout(5)

            def serve():
                for reply in replies:
                    data, sender = server.recvfrom(2048)
                    asked.append(data)
                    if reply:
                        server.sendto(reply(data[8:20]), sender)
            thread = threading.Thread(target=serve, daemon=True)
            thread.start()

            def lookup(host, *_args):
                if host == "unknown":
                    raise socket.gaierror
                return [(0, 0, 0, "", ("127.0.0.1", 0 if host == "refuses" else server.getsockname()[1]))]
            with mock.patch.object(socket, "getaddrinfo", lookup):
                address = leaktest.stun_address(socket.AF_INET, (("unknown", 1), ("refuses", 1), ("server", 1)), 0.3, **more)
            thread.join()
            server.setblocking(False)
            with contextlib.suppress(BlockingIOError):
                asked.append(server.recv(2048))    # more than was expected
        return address, asked

    def test_the_way_to_a_server(self):
        def good(request):
            return self.answer(self.PLAIN, tid=request)
        address, asked = self.ask(None, good)
        self.assertEqual(address, VPN, "asked again after no answer")
        self.assertEqual([data[:8].hex() for data in asked], ["000100002112a442"] * 2)
        self.assertEqual([len(data) for data in asked], [20, 20])
        self.assertEqual(self.ask(lambda request: b"other", good)[0], VPN)
        self.assertEqual(self.ask(lambda request: b"other", lambda request: b"other")[0], "")
        self.assertEqual(self.ask(limit=-1), ("", []), "the time is over")


class SplitTunnelingTest(unittest.TestCase):
    @staticmethod
    def split(mode, *apps):
        return {"enabled": True, "available": True, "mode": mode, "apps": list(apps)}

    def webrtc(self, split, v4=VPN):
        active = leaktest.split_active(split, 0, "wireguard")
        return leaktest.webrtc_check(True, {"v4": v4}, home_ip=HOME, exit_ip=VPN, split=split if active else None)

    def test_browser_row(self):
        for split, want in ((self.split("exclude", "/usr/bin/firefox"), "fail"),
                            (self.split("exclude", "/usr/bin/vlc"), "info"),
                            (self.split("exclude"), "ok"),
                            (self.split("include", "/usr/bin/firefox"), "warn"),
                            (self.split("include", "/usr/bin/vlc"), "fail"),
                            (self.split("include"), "ok")):
            self.assertEqual(self.webrtc(split)["result"], want, split)
        self.assertIn("schon offen", self.webrtc(self.split("include", "/usr/bin/firefox"))["detail"])
        self.assertEqual(self.webrtc(self.split("exclude", "/usr/bin/vlc"), v4=HOME)["result"], "fail", "a measured leak counts")
        self.assertEqual(self.webrtc(self.split("exclude", "/usr/bin/vlc"), v4=OTHER)["result"], "warn", "not the VPN server's address")
        self.assertEqual(self.webrtc(self.split("exclude", "/usr/bin/vlc"), v4="")["result"], "skip", "nothing was measured")

    def test_when_it_has_an_effect(self):
        split = self.split("include", "/usr/bin/firefox")
        self.assertTrue(leaktest.app_outside_tunnel(split, 0, "wireguard"))
        self.assertFalse(leaktest.app_outside_tunnel(split, 1, "wireguard"), "kill switch keeps it inside")
        for off in ({}, None, {**split, "enabled": False}, {**split, "available": False}, {**split, "apps": None}):
            self.assertFalse(leaktest.split_active(off, 0, "wireguard"), off)
        self.assertFalse(leaktest.app_outside_tunnel(split, 0, "openvpn-udp"))
        self.assertFalse(leaktest.app_outside_tunnel({**split, "mode": "exclude"}, 0, "wireguard"))
        library = types.ModuleType("proton.vpn.connection")
        with mock.patch.dict("sys.modules", {"proton": types.ModuleType("proton"), "proton.vpn": types.ModuleType("proton.vpn"),
                                             "proton.vpn.connection": library}):
            self.assertFalse(protocols.supports_split_tunneling("protun-tls"))
            library.FWMARK_VALUE = 1
            self.assertTrue(protocols.supports_split_tunneling("protun-tls"))
            self.assertFalse(protocols.supports_split_tunneling("openvpn-udp"))

    def test_browser_names(self):
        flatpak = "/usr/bin/flatpak run --branch=stable --command="
        for path, want in (
                ("/usr/bin/firefox", ["Firefox"]), ("/snap/firefox/", ["Firefox"]),
                ("/usr/lib/firefox-esr/firefox-esr", ["Firefox"]), ("/usr/bin/google-chrome-stable", ["Chrome"]),
                ("/usr/bin/chromium-browser", ["Chromium"]), ("/usr/bin/microsoft-edge-stable", ["Edge"]),
                (flatpak + "firefox org.mozilla.firefox", ["Firefox"]),
                (flatpak + "/app/bin/chrome com.google.Chrome", ["Chrome"]),
                (flatpak + "librewolf io.gitlab.librewolf-community", ["LibreWolf"]),
                (flatpak + "brave com.brave.Browser --new-window %U", ["Brave"]),
                ("/usr/bin/flatpak run --filesystem=/data/firefox org.gimp.GIMP", []),
                ("/opt/My Programs/firefox", ["Firefox"]), ("/opt/Opera Files/vlc", []),
                ("/usr/bin/firefox-developer-edition", ["Firefox"]),
                ("/opt/google/chrome-remote-desktop/chrome-remote-desktop", []), ("/home/opera/bin/tool", []),
                ("/usr/bin/mullvad-browser", ["Mullvad Browser"]), ("/usr/bin/mullvad", []),
                ("/usr/games/chromium-bsu", []), ("/usr/bin/vlc", [])):
            self.assertEqual(leaktest.listed_browsers({"apps": [path]}), want, path)
        self.assertEqual(leaktest.listed_browsers({}), [])


class FakeService:
    """Takes a leak test and lets the test case answer it."""
    def attach(self, backend):
        self.backend = backend

    def signed_in(self):
        return True

    def run_leak_test(self):
        self.token = self.backend.leak_generation

    def answer(self):
        self.backend.update_leak_test([leaktest.check(i, "ok", "") for i in ("ip", "dns", "ipv6", "webrtc")], token=self.token)

    def save_split_tunneling(self, values):
        pass


def make_backend(service):
    qt_app()
    backend = Backend(service, config=AppConfig(path=None), history=History(path=None), latency=LatencyStore(path=None))
    backend.update_account(phase="ready")
    backend.update_settings({"killSwitch": 1, "protocol": "wireguard"})
    backend.update_status(state="connected", server="CH#1", countryCode="CH")
    return backend


class KeptResultsTest(unittest.TestCase):
    def test_results_go_with_every_change_they_depend_on(self):
        service = FakeService()
        backend = make_backend(service)

        def wifi(name):
            backend._wifi._apply("", "", {"name": name, "kind": "ethernet", "device": "eth0"})
        wifi("Home")
        changes = {
            "kill switch": lambda: backend.update_settings({"killSwitch": 0}),
            "split tunneling": lambda: backend.setSplitTunneling({"enabled": True, "apps": ["/usr/bin/vlc"]}),
            "network": lambda: wifi("Office"),
            "drop": lambda: backend.update_status(state="error"),
            "disconnected after a drop": lambda: backend.update_status(state="disconnected")}
        for name, change in changes.items():
            with self.subTest(name):
                backend.runLeakTest()
                service.answer()
                self.assertEqual(backend.leakTest["verdict"], "ok")
                backend.update_settings({"killSwitch": backend.settings["killSwitch"], "ipv6": True})
                self.assertEqual(backend.leakTest["verdict"], "ok", "saved again without a change")
                backend.runLeakTest()
                change()
                self.assertEqual((backend.leakTest["verdict"], backend.leakTest["checks"]), ("", []))
                service.answer()
                self.assertEqual(backend.leakTest["checks"], [], "the test that was running is stale")


@unittest.skipIf(Settings is None, "Proton VPN's Python libraries are not installed")
class ServiceTest(unittest.TestCase):
    """The real service with a fake connector; the checks themselves are replaced."""

    def setUp(self):
        self.service = ProtonService()
        self.backend = make_backend(self.service)
        connection = types.SimpleNamespace(_unique_id="uuid", server_ip=VPN, server=None, protocol="openvpn-udp")
        state = type("Connected", (), {})()
        state.context = types.SimpleNamespace(kill_switch_setting=1, split_tunneling=None, split_tunneling_setting=None)
        self.service._connector = types.SimpleNamespace(
            current_connection=connection, current_state=state, is_connected=True, _lock=asyncio.Lock())
        self.location = {"IP": VPN, "Country": "CH", "ISP": ""}
        self.called, self.threads = {}, []

        async def location():
            return self.location
        self.service._ask_location = location
        for name, check_id in (("run_dns_check", "dns"), ("run_dns_server_check", "dnsserver"), ("run_ipv6_check", "ipv6"),
                               ("run_routes_check", "routes"), ("run_kill_switch_check", "killswitch")):
            self.replace(name, lambda *args, i=check_id: self.answer(i, args))
        self.replace("run_webrtc_probe", lambda *args: {"v4": VPN})
        self.replace("tunnel_card", lambda uuid: "tun1" if uuid == "uuid" else "")
        self.replace("kill_switch_cards", lambda: [])
        self.service._runner.start()
        self.addCleanup(self.stop)

    def answer(self, check_id, args):
        self.called[check_id] = args
        self.threads.append(threading.current_thread())
        return leaktest.check(check_id, "ok", "")

    def replace(self, name, value):
        patch = mock.patch.object(leaktest, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    def stop(self):
        self.service._runner.stop()
        self.service._runner.loop.close()

    def run_test(self):
        self.backend.runLeakTest()
        self.assertTrue(wait_for(lambda: not self.backend.leakTest["running"]))
        return {c["id"]: c for c in self.backend.leakTest["checks"]}

    def test_connected(self):
        self.service._exit_ip = VPN
        rows = self.run_test()
        self.assertEqual(list(rows), ["ip", "dns", "dnsserver", "ipv6", "routes", "killswitch", "webrtc"])
        self.assertEqual(self.backend.leakTest["verdict"], "ok")
        self.assertEqual(self.called["dns"], ("tun1",))
        self.assertEqual(self.called["dnsserver"], ("tun1", [], False))
        self.assertEqual(self.called["killswitch"], (1, True, "tun1", [VPN]))
        self.assertEqual(self.called["routes"], ([VPN], "tun1"))
        self.assertEqual([t.name for t in self.threads if t.name.startswith("asyncio")], [],
                         "Python waits for the threads of the loop's executor when the app quits")

    def test_what_the_checks_are_told(self):
        self.service._exit_ip = VPN
        self.service._connector.current_connection.protocol = "wireguard"
        self.backend.update_status(protocolId="wireguard", features=["tor"])
        self.backend.update_settings({"customDnsList": ["192.0.2.53"]})
        self.location = {"IP": OTHER, "Country": "FR", "ISP": "Exemple"}
        with mock.patch.object(leaktest, "ip_check", side_effect=leaktest.ip_check) as ip, \
                mock.patch.object(leaktest, "webrtc_check", side_effect=leaktest.webrtc_check) as webrtc:
            self.run_test()
            common = {"home_ip": self.backend.account.get("homeIp", ""), "exit_ip": VPN, "connected": True, "tor": True, "blocked": False}
            self.assertEqual(self.called["dnsserver"], ("tun1", ["192.0.2.53"], False), "not OpenVPN")
            self.assertEqual(self.called["routes"], ([VPN], "tun1"))
            self.assertEqual(ip.call_args, mock.call(OTHER, server_country="CH", seen_country="FR", isp="Exemple", **common))
            self.assertEqual(webrtc.call_args, mock.call(probe={"v4": VPN}, split=None, **common))
            self.service._connector.current_connection = None
            self.backend.update_status(state="disconnected", features=[])
            self.replace("kill_switch_cards", lambda: ["pvpnksintrf0"])
            self.called.clear()
            self.assertEqual(list(self.run_test()), ["ip", "dns", "ipv6", "killswitch", "webrtc"])
            self.assertEqual(self.called["killswitch"], (1, False, "", []))
            self.assertEqual([webrtc.call_args.kwargs[key] for key in ("connected", "tor", "blocked")], [False, False, True])

    def test_an_app_outside_the_tunnel_is_no_leak(self):
        self.service._exit_ip = VPN
        self.service._connector.current_state.context.kill_switch_setting = 0
        self.backend.update_settings({"killSwitch": 0})
        self.backend.update_status(protocolId="wireguard")
        split = {"available": True, "enabled": True, "mode": "include", "apps": ["/usr/bin/vlc"]}
        self.backend.update_split_tunneling(split)
        for address, result in ((OTHER, "skip"), (VPN, "ok")):
            self.location = {"IP": address, "Country": "CH", "ISP": ""}
            self.assertEqual(self.run_test()["ip"]["result"], result, "the address decides")

    def test_a_kill_switch_that_the_other_app_has_changed(self):
        for setting, in_force, asked in ((0, 1, 1), (1, 0, 1), (0, 0, 0)):     # (1, 0): the row says that no block is up
            with self.subTest(setting=setting, in_force=in_force):
                self.service._connector.current_state.context.kill_switch_setting = in_force
                self.backend.update_settings({"killSwitch": setting, "killSwitchInForce": in_force})
                self.run_test()
                self.assertEqual(self.called["killswitch"][0], asked)

    def test_the_rules_in_force_count(self):
        """Proton's split tunneling service may have others than the setting."""
        class Service:
            mode, app_paths, set_config = types.SimpleNamespace(value="exclude"), ["/usr/bin/vlc"], None

            async def get_config(self):
                return self

            async def clear_config(self):
                self.app_paths = []
        context = self.service._connector.current_state.context
        context.split_tunneling, context.kill_switch_setting = Service(), 0
        context.split_tunneling_setting = types.SimpleNamespace(enabled=False)
        self.service._exit_ip = VPN
        self.backend.update_settings({"killSwitch": 0})
        self.backend.update_status(protocolId="wireguard")
        self.service._connector.current_connection.protocol = "wireguard"
        self.assertEqual(self.run_test()["webrtc"]["result"], "warn")
        self.assertEqual(self.run_test()["webrtc"]["result"], "ok", "corrected")

    def test_after_a_drop(self):
        self.backend.update_status(state="error")
        self.location = {}
        self.replace("tunnel_card", lambda uuid: "")
        self.assertEqual(self.run_test()["ip"]["result"], "fail", "open, although Proton did not answer")
        self.assertEqual(self.called["killswitch"][:2], (1, True), "the block must be there now")
        self.backend.update_status(blocked=True)
        self.assertEqual(self.run_test()["ip"]["result"], "skip", "swallowed by a silent tunnel")

    def test_checks_run_at_the_same_time(self):
        both = threading.Barrier(2, timeout=5)

        async def location():
            await asyncio.get_running_loop().run_in_executor(None, both.wait)
            return self.location
        self.service._ask_location = location
        self.replace("run_webrtc_probe", lambda *args: both.wait() * 0 or {"v4": VPN})
        self.assertIn("webrtc", self.run_test())
        self.assertEqual(self.backend.leakTest["error"], "")

    def test_own_address_is_learned_only_without_vpn(self):
        self.backend.update_account(homeIp=HOME)

        async def location():
            self.backend.update_status(state="disconnected")
            await asyncio.sleep(0.05)
            return self.location
        self.service._ask_location = location
        self.run_test()
        run_for(200)
        self.assertEqual(self.backend.account["homeIp"], HOME, "the answer is the VPN server's address")
        self.location = {"IP": OTHER, "Country": "FR", "ISP": "Exemple"}
        self.run_test()
        account = self.backend.account
        self.assertEqual((account["homeIp"], account["homeCountryCode"], account["homeIsp"]), (OTHER, "FR", "Exemple"))

    def status(self, kind, connection):
        """What Proton's connector reports; kind: Connecting, Connected ..."""
        event = types.SimpleNamespace(context=None)
        state = type(kind, (), {})()
        state.context = types.SimpleNamespace(event=event, connection=connection, split_tunneling=None,
                                              split_tunneling_setting=None)
        return state

    def test_traffic_is_counted_on_the_card_of_each_connection(self):
        def connected(uuid):
            connection = types.SimpleNamespace(_unique_id=uuid, server_name="CH#1", server_ip=VPN, protocol="openvpn-udp")
            self.service._connector.current_connection = connection
            for kind in ("Connecting", "Connected"):
                connection.settings = proton_settings()
                self.service._runner.loop.call_soon_threadsafe(self.service.status_update, self.status(kind, connection))
            return wait_for(lambda: self.service.read_traffic()[0] is not None)

        cards = {"first": "tun0", "second": "tun1"}
        self.replace("tunnel_card", cards.get)
        with tempfile.TemporaryDirectory() as folder:
            self.replace("NET_DIR", folder)
            for number, name in enumerate(cards.values(), 1):
                (Path(folder) / name / "statistics").mkdir(parents=True)
                for counter in ("rx_bytes", "tx_bytes"):
                    (Path(folder) / name / "statistics" / counter).write_text(f"{number}\n")
            self.assertTrue(connected("first"))
            self.assertEqual(self.service.read_traffic(), (1, 1))
            self.assertTrue(connected("second"))
            self.assertTrue(wait_for(lambda: self.service.read_traffic() == (2, 2)), "the card changed with the server")
