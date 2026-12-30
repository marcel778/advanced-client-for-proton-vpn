# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The problem report and the copied log must not show who the user is."""
import io
import logging
import os
import platform
import re
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import ROOT, qt_app, wait_for
from tunnel import dbus_api, desktop, diagnostics, i18n
from tunnel.backend import Backend
from tunnel.config import AppConfig
from tunnel.demo_service import DemoService
from tunnel.history import History
from tunnel.latency import LatencyStore

HOME6 = "2a02:1234:5678:aa00:1c2d:3e4f:5a6b:7c8d"
# as Proton's agent library writes them after every connection (made-up addresses)
AGENT_STATUS = (
    'Agent status received: Status { state: CONNECTED, reason: None, features: Some(AgentFeatures { netshield_level: '
    'Some(1), port_forwarding: Some(true), forwarded_port: Some(51234) }), connection_details: Some(ConnectionDetails '
    '{ device_ip: "93.184.216.xxx", device_country: Some("DE"), server_ipv4: Some("185.107.56.10") }) }')
AGENT_RAW = ('Receiving: Response { status: Some(StatusMessage { connection_details: Some(ConnectionDetails '
             '{ device_ip: Some("93.184.216.34"), device_country: Some("DE") }) }) }')
# line -> what must not be left of it
SPELLINGS = {
    '{"token": "k3j5h2g7f9d1"}': "k3j5h2g7f9d1",
    "{'AccessToken': 'k3j5h2g7f9d1', 'UID': 'u1i8o3p7'}": "k3j5h2g7f9d1",
    "GET /update?access_token=k3j5h2g7f9d1&host=home": "k3j5h2g7f9d1",
    "X-Api-Key: k3j5h2g7f9d1": "k3j5h2g7f9d1",
    "config.password=hunter2": "hunter2",
    "user=jane&pass=hunter2": "hunter2",
    "db_pwd=hunter2": "hunter2",
    "db_password=hunter2": "hunter2",
    "wifi_passphrase=hunter2": "hunter2",
    "api_key=hunter2": "hunter2",
    "hook AbCdEf0123456789_AbCdEf01": "AbCdEf",
    "client_secret=hunter2": "hunter2",
    "session: hunter2": "hunter2",
    "token k3j5h2g7f9d1 refused": "k3j5h2g7f9d1",
    "Set-Cookie: a=hunter2": "hunter2",
    "sent to jane.doe@example.org": "jane.doe",
    '{"Authorization": "Basic amFuZTpodW50"}': "amFuZTpodW50",
    "Authorization: Digest x, response=amFuZQ": "amFuZQ",
    "Passwort: mein geheimer Satz": "Satz",
    "+ curl -u jane:hunter2 http://localhost:8080": "hunter2",
    "fatal: https://jane:hunt!er2@dyndns.example.org/x": "hunt",
    "Bearer k3j5h2g7f9d1": "k3j5h2g7f9d1",
    "POST https://discord.example/api/webhooks/1234/AbCdEf0123456789AbCdEf0123456789": "AbCdEf0123456789",
    "peer 3Q2+796tvu/erb7v3q2+796tVu/erB7v3q2+796tvu8=": "erB7v3q2",
    "KeyError: 'proton-sso-account-njqw4zjoirxwk'": "njqw4zjoirxwk",
    "Permission denied: '/run/user/1000/Proton/proton-sso-njqw4zjoirxwk.lock'": "njqw4zjoirxwk",
    "login?user=jane.doe%40example.org": "jane.doe",
    "user JaneDoe42": "JaneDoe42",
    "WLAN corner cafe\u0301": "corner caf",
    r"'Corner Caf\xe9'": "Corner Caf",
    f"connected to [{HOME6}]:443": HOME6,
    f"address:{HOME6}": HOME6,
    f"{HOME6}: icmp_seq=1": HOME6,
    "peer ::ffff:93.184.216.35 port 443": "93.184.216.35",
    "inet6 fe80::3ea6:f6ff:fe12:3456/64": "3ea6:f6ff:fe12:3456",
    "93-184-216-34.dyn.example-isp.net": "93-184-216-34",
    "ip-93-184-216-34.example-isp.net": "93-184-216-34",
    "dsl5-93-184-216-34.example-isp.net": "93-184-216-34",
    "dsl-ab-12-93-184-216-34.example-isp.net": "93-184-216-34",
    "93-184-216-34-static.example-isp.net": "93-184-216-34",
    "3C-A6-F6-12-34-56": "3C-A6",
    "52-54-12-34-AB-CD": "AB-CD",
    "3C-A6-12-34-56-78": "3C-A6",
    "3C-15-26-34-56-78": "3C-15",
    "client-id 3ca6f6123456": "3ca6f6123456",
    "2: enx3ca6f6123456: <UP>": "3ca6f6123456",
    "your address 93.184.216.xxx has changed": "93.184.216",
    "connection 1b4e28ba-2fa1-11d2-883f-0016d3cca427 has ended": "1b4e28ba",
    "sent eyJhbGciOiJub25lIn0.eyJzdWIiOiJqYW5lIn0.c2ln": "eyJzdWIi",
    "invite k3j5h2g7f9d1m4n6p8q0": "k3j5h2g7",
}
# line -> all that is left of it
MASKED = {
    "to 2a02:1234::1: no route": "to <IPv6>: no route",
    "net 2a02:1234:: up": "net <IPv6> up",
    f"to {HOME6}:443": "to <IPv6>:443",
    f"{HOME6}, twice": "<IPv6>, twice",
    "peer ::ffff:93.184.216.35": "peer <IPv6>:<IPv4>",
    "peer ::ffff:5db8:d823": "peer <IPv4>",
    "address 93.184.216.34. Next": "address <IPv4>. Next",
    "2: enx3ca6f6123456: <UP>": "2: enx<MAC>: <UP>",
    "sent eyJhbGciOiJub25lIn0.eyJzdWIiOiJqYW5lIn0.c2ln": "sent <Token>",
    "invite k3j5h2g7f9d1m4n6p8q0": "invite <Token>",
    "id 1b4e28ba-2fa1-11d2-883f-0016d3cca427 ended": "id <UUID> ended",
    "key 0123456789ABCDEF0123456789ABCDEF": "key <entfernt>",
    "at 0123456789ABCDEF0123456789ABCDEF": "at <Token>",
    "at " + "abcdefghij" * 3 + "abcdefghi=": "at <Token>",
    "at ABCDEF12" + "/abcdefgh" * 4: "at <Token>",
    "at Example Cafe 2": "at <privat>",
    r"at Caf\u00e9 now": "at <privat> now",
    "for zoe here": "for <privat> here",
    "at K3j5h2g7f9d1-m4n6p8q0abcd": "at <Token>",
}
# what a report exists for
READABLE = (
    "at 0123456789ABCDEF0123456789ABCDE", "NetworkManagerConnectionSettings", "ERROR_WHILE_CONNECTING_TO_SERVER_2",
    "at " + "abcdefghij" * 4, "at " + "abcdefghij" * 4 + "a=", "at " + "abcdefghij" * 3 + "abcde=",
    "ABCDE12" + "/abcdefgh" * 4, "ABCDEF1" + "/abcdefgh" * 4, "at " + "/ABCDEF12" * 5,
    "to ::ffff:192.168.1.5, ::1, ::, 169.254.1.2, 127.0.0.53, 0.0.0.0 and 10.2.0.1", "a::b::c 1:2:3 g::",
    "KeyError: 'dns'", "keyring.errors.KeyringLocked: Failed to unlock the collection!",
    "org.freedesktop.DBus.Error.AccessDenied: authorization failed: Not authorized to control networking",
    "KeyError: 'proton-sso-accounts'",
    "proton.session.exceptions.ProtonAPIMissingScopeError: scope missing",
    "10:00:00 INFO    proton.vpn.core.session_holder: Session data loaded",
    "18:46:03 INFO    tunnel.backend: State connecting -> connected CH#2",
    "default via 192.168.178.1 dev wlp3s0 proto dhcp src 192.168.178.23 metric 600",
    "backup-2026-12-23-18-30-15.tar", "dns fd00::1 and fe80::1", "python3-proton-vpn-network-manager 0.13.7-1",
    "  File \"/usr/lib/python3/dist-packages/proton/vpn/session/api.py\", line 3",
)


def setUpModule():
    # whoever runs the tests may have the name of something that stays readable
    user = mock.patch.dict(os.environ, LOGNAME="tester7")
    user.start()
    unittest.addModuleCleanup(user.stop)


class MaskTest(unittest.TestCase):
    def test_public_ipv4_at_end_of_sentence(self):
        m = diagnostics.mask("WebRTC zeigt Webseiten deine echte Adresse 93.184.216.34.")
        self.assertNotIn("93.184.216.34", m)
        self.assertIn("<IPv4>.", m)

    def test_version_numbers_untouched(self):
        self.assertIn("1.2.3.4.5", diagnostics.mask("Version 1.2.3.4.5 bleibt"))

    def test_private_kept_public_masked(self):
        m = diagnostics.mask("an 10.2.0.1, dann 8.8.8.8, Ende")
        self.assertIn("10.2.0.1", m)
        self.assertNotIn("8.8.8.8", m)

    def test_paths(self):
        home = str(Path.home())
        m = diagnostics.mask(f'File "{ROOT}/tunnel/backend.py", line 3\nFile "{home}/.config/x"')
        self.assertIn("<app>/tunnel/backend.py", m)
        self.assertIn("~/.config/x", m)
        self.assertNotIn(home, m)

    def test_user_name(self):
        self.assertEqual(diagnostics.mask("owner tester7 started"), "owner <privat> started")

    def test_secrets(self):
        m = diagnostics.mask("Konto alice-example am Anschluss", secrets=["alice-example"])
        self.assertNotIn("alice-example", m)

    def test_agent_status(self):
        m = diagnostics.mask(AGENT_STATUS + "\n" + AGENT_RAW)
        for part in ("93.184.216", '"DE"', "51234", "185.107.56.10"):
            self.assertNotIn(part, m)
        self.assertIn("state: CONNECTED", m)

    def test_spellings(self):
        for line, secret in SPELLINGS.items():
            with self.subTest(line):
                self.assertNotIn(secret, diagnostics.mask(line, secrets=["janedoe42", "Corner Caf\u00e9"]))

    def test_what_is_left(self):
        for line, left in MASKED.items():
            with self.subTest(line):
                self.assertEqual(diagnostics.mask(line, secrets=["Example Cafe", "Example Cafe 2", "Caf\u00e9", "Zoe", "at", ""]), left)

    def test_names_of_the_user_and_the_home_folder(self):
        for user, home, line, left in (
                ("eva", "/home/eva", "/home/eva/x, /home/eva-x and Eva", "~/x, /home/eva-x and <privat>"),
                ("jo", "/home/jo", "jo has /home/jo", "jo has ~"), ("root", "/", "/etc/x on /", "/etc/x on /")):
            with self.subTest(user), mock.patch.object(diagnostics, "_user_name", return_value=user), \
                    mock.patch.object(Path, "home", return_value=Path(home)):
                self.assertEqual(diagnostics.mask(line), left)
        with mock.patch("getpass.getuser", side_effect=OSError):
            self.assertEqual(diagnostics.mask("still masked: 93.184.216.34"), "still masked: <IPv4>")

    def test_errors_stay_readable(self):
        for line in READABLE:
            self.assertEqual(diagnostics.mask(line, secrets=["janedoe42"]), line)


class LogTest(unittest.TestCase):
    def test_what_the_log_keeps(self):
        root = logging.Logger("made up")
        console, chosen = logging.StreamHandler(io.StringIO()), logging.StreamHandler(io.StringIO())
        chosen.setLevel(logging.ERROR)
        for debug, level, shown in ((False, logging.INFO, logging.WARNING), (True, logging.DEBUG, logging.DEBUG)):
            console.setLevel(logging.NOTSET)
            root.handlers = [console, chosen]
            with mock.patch.object(diagnostics, "_handler", None), mock.patch.object(logging, "getLogger", return_value=root):
                log = diagnostics.install(debug)
                self.assertIs(diagnostics.install(debug), log)
                self.assertIs(diagnostics.handler(), log)
            self.assertEqual(root.handlers, [console, chosen, log])
            self.assertEqual((root.level, console.level, chosen.level), (level, shown, logging.ERROR))
        root.info("nobody listens yet")
        log.lines.clear()
        log.listener = mock.Mock()
        root.debug("no")
        root.info("one")
        with mock.patch.object(log, "format", side_effect=ValueError):
            root.warning("cannot be written")
        root.warning("two")
        self.assertEqual(log.listener.call_count, 2)
        self.assertRegex(log.text(), r"^\d\d:\d\d:\d\d INFO    made up: one\n[\d:]{8} WARNING made up: two$")
        self.assertEqual(log.text(logging.WARNING), log.text(last=1))
        for _ in range(2 * diagnostics.MAX_LINES):
            root.info("more")
        self.assertEqual(len(log.lines), diagnostics.MAX_LINES)


class SystemTest(unittest.TestCase):
    def test_how_programs_run(self):
        self.assertEqual(diagnostics._cmd("sh", "-c", 'echo "$LC_ALL ${PATH%%:*} $HOME"; echo bad >&2'), "C /usr/bin")
        self.assertEqual(diagnostics._cmd("printf", r"b\374ro"), "b\ufffdro", "a card whose name is no text")
        self.assertEqual(diagnostics._cmd("no-such-program"), "")
        self.assertEqual(diagnostics._cmd("sleep", "5", timeout=0.05), "")

    def test_name_of_the_system(self):
        with mock.patch.object(Path, "read_text", return_value='NAME="Made"\nPRETTY_NAME="Made Up = 1"\n'):
            self.assertEqual(diagnostics._os_name(), "Made Up = 1")
        with mock.patch.object(Path, "read_text", side_effect=OSError):
            self.assertEqual(diagnostics._os_name(), platform.system())

    def test_versions(self):
        answers = {"nmcli": "nmcli tool, version 1.2.3", "dpkg-query": "python3-proton-core 0.7.0\npython3-proton-gone \n"}
        i18n.set_language("de")
        with mock.patch.object(diagnostics, "_cmd", lambda program, *args: answers.get(program, "")), \
                mock.patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland"}):
            rows = diagnostics.system_info()
        self.assertEqual([name for name, _ in rows], ["System", "Kernel", "Desktop", "Python", "PySide6", "NetworkManager",
                                                      "App-Version", "python3-proton-core"])
        self.assertLessEqual({("Desktop", "KDE / wayland"), ("NetworkManager", "1.2.3"), ("Python", platform.python_version()),
                              ("Kernel", platform.release()), ("python3-proton-core", "0.7.0")}, set(rows))
        self.assertTrue(all(text for _, text in rows), rows)


class ReportTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        i18n.set_language("de")
        service = DemoService()
        self.addCleanup(service.shutdown)
        self.backend = Backend(service, config=AppConfig(path=None), history=History(path=None),
                               latency=LatencyStore(path=None))
        self.addCleanup(self.backend._wifi.stop)
        self.log = diagnostics.handler()
        self.log.lines.clear()
        self.addCleanup(self.log.lines.clear)
        self.outputs = {}                  # first word of a command -> what it prints here
        patcher = mock.patch.object(diagnostics, "_cmd", lambda *args, **_: self.outputs.get(args[0], ""))
        patcher.start()
        self.addCleanup(patcher.stop)

    def report(self):
        return diagnostics.build_report(self.backend)

    def test_the_names_of_both_networks_are_masked(self):
        self.backend.set_fake_wifi("Airport", "")
        self.backend._wifi.network = {"kind": "ethernet", "name": "Office Cable", "device": "eth0"}
        logging.getLogger("tunnel").info("from Airport to Office Cable")
        self.assertIn("from <privat> to <privat>", diagnostics.log_for_sharing(self.backend))

    def test_output_of_the_users_commands_is_left_out(self):
        self.backend.setScript("connect", "echo topic: jane-home; echo second line")
        self.backend.testScript("connect")
        self.assertTrue(wait_for(lambda: "finished" in self.log.text()))
        self.assertIn("jane-home", self.backend.logText(False, 0), "the log view shows it")
        for shared in (self.report(), diagnostics.log_for_sharing(self.backend)):
            self.assertNotIn("jane-home", shared)
            self.assertNotIn("second line", shared)
            self.assertIn("Running script for connect", shared)

    def test_ways_of_the_traffic(self):
        """The tunnel and the kill switch have routing tables of their own."""
        self.backend.update_status(state="connected", diverted=["8.0.0.0/7"])
        with mock.patch.object(diagnostics, "_cmd", lambda *args, **_: " ".join(args)):
            report = self.report()
        self.assertIn("ip route show default table all", report)
        self.assertIn("diverted: 1", report)

    def test_copied_log_is_masked(self):
        self.backend.update_account(homeIp="93.184.216.34", name="janedoe42")
        logging.getLogger("proton").warning("%s for janedoe42", AGENT_RAW)
        self.backend.copyLog(False)
        from PySide6.QtGui import QGuiApplication
        copied = QGuiApplication.clipboard().text()
        self.assertIn("Receiving", copied)
        self.assertNotIn("93.184.216.34", copied)
        self.assertNotIn("janedoe42", copied)
        self.assertIn("93.184.216.34", self.backend.logText(True, 0))

    def test_log_is_cut_at_a_line(self):
        line = "address 93.184.216.34 changed "
        info = diagnostics.system_info()                 # takes its time
        for name, value in (("REPORT_CHARS", 600), ("system_info", lambda: info)):
            patch = mock.patch.object(diagnostics, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        for shift in range(len(line)):
            self.log.lines.clear()
            for text in (line, "x " * ((diagnostics.REPORT_CHARS - 20 - shift) // 2), "last"):
                self.log.lines.append((logging.INFO, text, False))
            log = self.report().split("Protokoll (letzte Einträge) ==\n")[1]
            self.assertTrue(log.startswith(("address <IPv4> changed", "x x")), log[:40])
            self.assertLessEqual(len(log), diagnostics.REPORT_CHARS)

    def test_a_long_line_is_shortened_between_words(self):
        limit = diagnostics.MAX_LINE_CHARS
        filler = "word " * ((limit - 80) // 5)
        for text in (filler + "93.184.216.34 " * 9, "Server " + "X" * 3 * limit + " not found"):
            logging.getLogger("tunnel.x").warning(text)
            line = diagnostics.handler().lines[-1][1]
            self.assertLessEqual(len(line), limit + 2)
            self.assertRegex(line, r"(word|93\.184\.216\.34|Server) …$")

    def test_forwarded_port_is_not_named(self):
        self.backend.update_status(state="connected", server="CH#2", ip="185.107.56.10", forwardedPort=38389)
        report = self.report()
        self.assertNotIn("38389", report)
        self.assertIn("forwardedPort: vorhanden", report)
        self.assertIn("server: CH#2", report)

    def test_chosen_interface_names_are_shortened(self):
        names = ("lo", "enp3s0", "wlan0", "proton0", "tun0", "veth12ab", "eth0.100", "wg-acme-corp", "acme")
        with tempfile.TemporaryDirectory() as d:
            for name in names:
                (Path(d) / name).touch()
            self.outputs["ip"] = "\n".join(f"{name}@if2 UP <BROADCAST>" for name in names)
            with mock.patch.object(diagnostics, "NET_DIR", d):
                report = self.report()
        self.assertNotIn("acme", report)
        self.assertIn("wg…@if2 UP", report)
        for name in names[:7]:
            self.assertIn(f"  {name}@if2 UP", report)

    def test_a_chosen_name_stays_out_when_the_interface_is_gone(self):
        for card, moment in (("wg-acme-corp", "at the end"), ("wg-example-ltd", "at the start")):
            with self.subTest(moment), tempfile.TemporaryDirectory() as d, mock.patch.object(diagnostics, "NET_DIR", d):
                (Path(d) / card).touch()
                if moment == "at the start":
                    self.backend.update_account(phase="ready")
                    with mock.patch.object(self.backend._service, "run_leak_test"):
                        self.backend.runLeakTest()
                    (Path(d) / card).unlink()
                self.backend.update_leak_test([{"id": "ipv6", "title": "IPv6", "result": "fail",
                                                "detail": f"IPv6 geht über {card} am Tunnel vorbei."}])
                (Path(d) / card).unlink(missing_ok=True)
                logging.getLogger("tunnel").info("Cannot find device %s", card)
                report = self.report()
                self.assertIn("IPv6 geht über wg… am Tunnel vorbei.", report)
                self.assertNotIn(card, report)

    def test_leak_test_names_neither_provider_nor_home_country(self):
        self.backend.update_account(homeCountryCode="DE")
        self.backend.update_leak_test([{"id": "ip", "title": "IP", "result": "warn", "detail":
                                        "Webseiten sehen 93.184.216.34 (Example Telecom (DE) Ltd), verortet in DE statt CH."},
                                       {"id": "dns", "title": "DNS", "result": "ok", "detail": "Nur der Tunnel (tun0)."}])
        self.assertIn("\n\n== Letzter Leakage-Test ==\nIP: warn – Webseiten sehen <IPv4>, verortet in <privat> statt CH.\n"
                      "DNS: ok – Nur der Tunnel (tun0).\n", self.report())
        self.backend.update_account(homeCountryCode="")
        self.assertIn("sehen <IPv4>, verortet in DE statt CH.", self.report())

    def test_version_is_not_that_of_a_surrounding_repository(self):
        self.outputs["git"] = "other-project-2026.4"
        with tempfile.TemporaryDirectory() as d, mock.patch.object(diagnostics, "PROJECT_DIR", Path(d)):
            self.assertEqual(diagnostics._app_version(), diagnostics.__version__)
            (Path(d) / ".git").touch()     # a file in a worktree
            self.assertEqual(diagnostics._app_version(), f"{diagnostics.__version__} (other-project-2026.4)")

    def test_versions_without_dpkg(self):
        found = [types.SimpleNamespace(metadata={"Name": name}, version="0.7.0") for name in ("proton-core", "other", None)]
        with mock.patch.object(diagnostics.importlib.metadata, "distributions", lambda: found):
            self.assertEqual(diagnostics.system_info()[7:], [("proton-core", "0.7.0")])
            self.outputs["dpkg-query"] = "python3-proton-core 0.7.0"
            self.assertEqual(diagnostics.system_info()[7:], [("python3-proton-core", "0.7.0")])

    def test_long_log_view_shows_the_last_lines(self):
        for i in range(30):
            logging.getLogger("tunnel").info("line %d", i)
        self.assertEqual([t.split()[-1] for t in self.backend.logText(False, 2).splitlines()], ["28", "29"])
        self.assertEqual(len(self.backend.logText(False, 0).splitlines()), 30)


    def test_everything_a_report_holds(self):
        b = self.backend
        b.set_fake_wifi("Corner Cafe", "")
        b.trustCurrentNetwork()
        b.set_fake_wifi("Airport", "")
        for key, value in {"networkRules": [{"id": "1", "kind": "wifi", "name": "At Work", "action": "none"},
                                            {"id": "2", "kind": "mobile", "name": "", "action": "connect"}],
                           "scripts": {"connect": "true", "drop": " "}, "serverLists": [{}], "rotateMinutes": 30}.items():
            b._config.set(key, value)
        b.update_account(plan="VPN Plus", tier=2, phase="error", name="janedoe42", homeIp="100.64.1.2", homeIsp="Example Telecom",
                         loadError="no answer for At Work, Corner Cafe and Airport")
        b.update_status(state="error", server="CH#2", countryCode="CH", city="Zurich", entryCode="SE", protocol="WireGuard", load=40,
                        features=["p2p"], error="100.64.1.2 of Example Telecom", reconnectAttempt=3, pausedUntil=0)
        b.update_settings({"killSwitch": 2, "protocol": "wireguard", "netShield": 1, "vpnAccelerator": True, "portForwarding": False,
                           "moderateNat": False, "ipv6": True, "customDns": {"enabled": True, "servers": ["192.168.1.5"]},
                           "protunAvailable": True})
        b.update_split_tunneling({"enabled": True, "mode": "include", "apps": ["/usr/bin/vlc", "/usr/bin/mpv"]})
        self.log.lines.clear()
        self.outputs["ip"] = "one\ntwo"
        with mock.patch.object(diagnostics, "system_info", return_value=[("Kernel", "1.2")]), \
                mock.patch.object(diagnostics, "NET_DIR", "/no/such/folder"), \
                mock.patch.object(diagnostics.time, "strftime", return_value="now"):
            report = self.report()
        self.assertEqual(report, REPORT)
        b.update_split_tunneling({"enabled": False, "apps": []})
        b._config.set("networkRules", [])
        b.update_account(phase="ready", loadError="")
        b.update_settings({"protunAvailable": False})
        self.outputs.clear()
        report = self.report()
        for text in ("splitTunneling: aus, Modus include, 0 Apps", "networkRules: keine", "protunProtocols: fehlen",
                     "Standardrouten:\n  –\n", "Phase: ready\n\n", "Protokoll (letzte Einträge) ==\n(leer)\n"):
            self.assertIn(text, report)


REPORT = """\
Problembericht Advanced Client for Proton VPN · now

== System ==
Kernel: 1.2

== Konto ==
Tarif: VPN Plus (Stufe 2)
Phase: error
Startfehler: no answer for <privat>, <privat> and <privat>

== Verbindung ==
state: error
server: CH#2
countryCode: CH
city: Zurich
entryCode: SE
protocol: WireGuard
load: 40
features: ['p2p']
error: <privat> of <privat>
reconnectAttempt: 3
pausedUntil: 0
ip: –
forwardedPort: –
diverted: 0

== Proton-Einstellungen ==
killSwitch: 2
protocol: wireguard
netShield: 1
vpnAccelerator: True
portForwarding: False
moderateNat: False
ipv6: True
customDns: an, 1 Server
protunProtocols: vorhanden
splitTunneling: an, Modus include, 2 Apps

== App-Einstellungen ==
autoReconnect: True
connectOnStart: False
closeToTray: True
wifiMode: notify
wifiScope: open
netshieldStats: False
netshieldNames: False
fastestBy: proton
rotateMinutes: 30
trustedNetworks: 1
scripts: connect gesetzt, disconnect leer, drop leer, port leer
serverLists: 1
networkRules: wifi(Name) -> none, mobile(alle) -> connect

== Netzwerk ==
Art: wifi, Gerät: wlan0
WLAN: ja, offen: True, vertrauenswürdig: False
Standardrouten:
  one
  two
Schnittstellen:
  one
  two

== Protokoll (letzte Einträge) ==
(leer)
"""


class QuietCallsTest(unittest.TestCase):
    """Widgets and KRunner must not push everything else out of the log."""

    def test_queries_are_not_logged(self):
        try:
            import gi  # noqa: F401
        except ImportError:
            self.skipTest("python3-gi is missing")
        api = dbus_api.DBusApi(mock.Mock(status={"state": "disconnected"}, account={"phase": "login"}))
        invocation = mock.Mock()
        with (mock.patch.object(dbus_api, "status_json", lambda _: "{}"),
              self.assertLogs("tunnel.dbus_api", logging.DEBUG) as logs):
            for iface, method, args in (("io.github.apvc.Client", "Status", ()), ("org.kde.krunner1", "Match", ("fire",)),
                                        ("org.kde.krunner1", "Teardown", ()), ("io.github.apvc.Client", "Disconnect", ())):
                api._on_call(None, "", "", iface, method, mock.Mock(unpack=lambda args=args: args), invocation)
        self.assertEqual([r.levelno for r in logs.records], [logging.DEBUG] * 3 + [logging.INFO])

    def test_krunner_only_asks_for_the_apps_words(self):
        pattern = re.search(r"^X-Plasma-Runner-Match-Regex=(.*)$", desktop.krunner_entry(), re.M)[1]
        for word in dbus_api.KEYWORDS:
            self.assertRegex(word.upper() + " de", pattern)
        self.assertNotRegex("firefox", pattern)
