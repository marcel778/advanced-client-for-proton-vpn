# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which network the computer is on, and what kind it is."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import ROOT, qt_app, run_for, wait_for
from PySide6.QtCore import QProcess, qInstallMessageHandler
from tunnel import wifi


class PrimaryNetworkTest(unittest.TestCase):
    def test_openvpn_connection_is_skipped(self):
        p, _ = wifi.parse_primary("ProtonVPN DE#12:vpn:wlp3s0:activated\nHome:802-11-wireless:wlp3s0:activated\n",
                                  '[{"dev":"wlp3s0","metric":600}]')
        self.assertEqual(p, {"name": "Home", "kind": "wifi", "device": "wlp3s0"})

    def test_openvpn_named_like_a_server_is_skipped(self):
        p, _ = wifi.parse_primary("DE#12:vpn:wlp1s0:activated\nCafé Wi-Fi:802-11-wireless:wlp1s0:activated\n",
                                  '[{"dev":"wlp1s0","metric":600}]')
        self.assertEqual(p and p["name"], "Café Wi-Fi")

    def test_lowest_metric_wins_over_wifi_and_vpn(self):
        con = ("Wired connection 2:802-3-ethernet:enx001122334455:activated\n"
               "pvpn-killswitch-ipv6:dummy:ipv6leakintrf0:activated\n"
               "Home:802-11-wireless:wlp1s0:activated\nProtonVPN DE#1:wireguard:proton0:activated\n")
        route = ('[{"dst":"default","dev":"enx001122334455","metric":100},'
                 '{"dst":"default","dev":"wlp1s0","metric":600}]')
        for lines in (con, "\n".join(reversed(con.split("\n")))):
            p, _ = wifi.parse_primary(lines, route)
            self.assertEqual((p["kind"], p["device"]), ("ethernet", "enx001122334455"))
        p, _ = wifi.parse_primary(con, route.replace('"metric":600', '"src":""'))
        self.assertEqual(p["device"], "wlp1s0", "no metric is the lowest one")

    def test_only_real_networks_count(self):
        home = "Home:802-11-wireless:wlp1s0:activated"
        route = json.dumps([{"dev": "card7", "metric": 50}, {"dev": "wlp1s0", "metric": 600}])
        for nm_type in ("vpn", "wireguard", "tun", "dummy", "loopback", "ip-tunnel"):
            with self.subTest(nm_type):
                network, _ = wifi.parse_primary(f"Work:{nm_type}:card7:activated\n{home}", route)
                self.assertEqual(network["name"], "Home")
        for other in ("Container:802-3-ethernet:veth12ab", "Bridge:bridge:card7"):
            network, online = wifi.parse_primary(f"{other}:activated\n{home}", "")
            self.assertEqual((network["name"], online), ("Home", True), "no default route is known")
        network, _ = wifi.parse_primary("Bridge:bridge:card7:activated\n" + home, route)
        self.assertEqual(network, {"name": "Bridge", "kind": "other", "device": "card7"})

    def test_unreadable_routes(self):
        for route in ("", "Error: x", '[{"dst":"default","nexthops":[]}]'):
            self.assertEqual(wifi.parse_primary("", route), (None, False))

    def test_a_network_counts_only_once_it_is_usable(self):
        route = '[{"dst":"default","dev":"wlp1s0","metric":600}]'
        coming_up = "Hotel:802-11-wireless:wlp1s0:activating\n"
        self.assertEqual(wifi.parse_primary(coming_up, "[]"), (None, False))
        self.assertEqual(wifi.parse_primary(coming_up, route), (None, False), "the rule must get to see it first")
        network, online = wifi.parse_primary(coming_up.replace("activating", "activated"), route)
        self.assertEqual((network["name"], online), ("Hotel", True))
        self.assertEqual(wifi.parse_primary("", route), (None, True), "set up without NetworkManager")
        self.assertEqual(wifi.parse_primary("", '[{"dst":"default","dev":"pvpnksintrf0"}]'), (None, False),
                         "Proton's block is no network")


class WifiNameTest(unittest.TestCase):
    def test_names_with_line_breaks_colons_and_backslashes(self):
        for name in ("Free WiFi\u2028", "Free\rWiFi", "Free\nWiFi", "x\u2028Home", "a:b", "Cafe\\", "\x85", " Office "):
            escaped = name.replace("\\", "\\\\").replace(":", "\\:")
            with self.subTest(name=name):
                self.assertEqual(wifi.parse_nmcli(f" :wlp1s0:Other:WPA2\n*:wlp1s0:{escaped}:\n"), (name, ""))
                network, _ = wifi.parse_primary(f"lo:loopback:lo:activated\n{escaped}:802-11-wireless:wlp1s0:activated\n", "")
                self.assertEqual(network["name"], name)

    def test_networks_without_a_password(self):
        cases = {"": ("", False), "--": ("", False), "OWE-TM": ("", False), "WPA2 OWE-TM": ("", False), "OWE": ("OWE", False),
                 "WPA2 WPA3": ("WPA2 WPA3", True), "WEP": ("WEP", True)}
        for column, (security, password) in cases.items():
            with self.subTest(column=column):
                self.assertEqual(wifi.parse_nmcli(f"*:wlp1s0:Net:{column}\n"), ("Net", security))
                self.assertEqual(wifi.parse_nmcli(f"*:wlp1s0:Net:{column}"), ("Net", security))
                self.assertEqual(wifi.needs_password(security), password)

    def test_two_adapters_the_one_with_the_traffic_counts(self):
        out = "*:wlp1s0:Home:WPA2\n*:wlx00:Free WiFi:\n"
        self.assertEqual(wifi.parse_nmcli(out, "wlx00"), ("Free WiFi", ""))
        self.assertEqual(wifi.parse_nmcli(out, "wlp1s0"), ("Home", "WPA2"))
        self.assertEqual(wifi.parse_nmcli(out), ("Home", "WPA2"), "traffic over the cable: the first one")
        self.assertIsNone(wifi.parse_nmcli("*:wlp1s0:Home:WPA2\n :wlx00:Free WiFi:\n", "wlx00"))


class NetworkKindTest(unittest.TestCase):
    def test_kinds(self):
        cases = [
            (("802-3-ethernet", "enp0s20f0u1", "r8152"), "ethernet"),   # dock or USB adapter
            (("802-3-ethernet", "enp0s20f0u1", "rndis_host"), "mobile"),  # Android tethering
            (("802-3-ethernet", "enx1234", "ipheth"), "mobile"),        # iPhone tethering
            (("802-3-ethernet", "usb0", ""), "mobile"),
            (("gsm", "cdc-wdm0", None), "mobile"),
            (("cdma", "ttyUSB0", None), "mobile"),
            (("bluetooth", "00:00", None), "mobile"),
            (("802-11-wireless", "wlan0", None), "wifi"),
            (("wifi", "wlan0", None), "wifi"),
            (("ethernet", "usb0", ""), "mobile"),
            (("bridge", "br0", None), "other"),
        ]
        for (nm_type, device, driver), kind in cases:
            with self.subTest(device=device, driver=driver):
                self.assertEqual(wifi.network_kind(nm_type, device, driver=driver), kind)


    def test_the_driver_tells_a_phone_from_an_adapter(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(wifi, "NET_DIR", folder):
            for device, driver in (("enx1", "rndis_host"), ("enx2", "r8152")):
                Path(folder, device, "device").mkdir(parents=True)
                Path(folder, device, "device", "driver").symlink_to(f"../bus/usb/drivers/{driver}")
            self.assertEqual([wifi.network_kind("802-3-ethernet", device) for device in ("enx1", "enx2", "gone")],
                             ["mobile", "ethernet", "ethernet"])


class FakeBus:
    """Stands in for the system bus: keeps the subscriptions, hands on a change."""

    def __init__(self):
        self.handlers, self.interfaces, self.connect = {}, [], mock.Mock()

    def signal_subscribe(self, _sender, _iface, _signal, _path, interface, _flags, handler):
        self.interfaces.append(interface)
        self.handlers[len(self.handlers) + 1] = handler
        return len(self.handlers)

    def signal_unsubscribe(self, number):
        del self.handlers[number]

    def report(self, key):
        params = mock.Mock(unpack=lambda: (wifi.NM, {key: 0}, []))
        next(iter(self.handlers.values()))(self, "", "", "", "", params)


class WatcherTest(unittest.TestCase):
    """The watcher with stand-ins for nmcli and ip that print what the test wrote."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for name, reply in (("nmcli", 'case "$*" in *wifi*) cat wifi;; *) cat con;; esac'), ("ip", "cat route")):
            script = self.dir / name
            script.write_text(f"#!/bin/sh\ncd '{self.dir}' && echo {name} >> calls\n. ./before\n{reply}\n", encoding="utf-8")
            script.chmod(0o755)
        self.behave("")
        self.join("Home", "WPA2")
        failed = []                        # what a slot raises ends up there and nowhere else
        self.patch(mock.patch.object(sys, "excepthook", lambda *error: failed.append(error)))
        self.addCleanup(lambda: self.assertEqual(failed, []))
        self.patch(mock.patch.dict(os.environ, {"PATH": f"{self.dir}:{os.environ['PATH']}"}))
        for name, value in (("POLL_MS", 60), ("START_POLL_MS", 60), ("SETTLE_MS", 20)):
            self.patch(mock.patch.object(wifi, name, value))

    def patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def behave(self, shell):
        """What the commands do before they answer."""
        (self.dir / "before").write_text(shell + "\n", encoding="utf-8")

    def join(self, name, security, state="activated"):
        connected = state == "activated"
        (self.dir / "wifi").write_text(f"{'*' if connected else ' '}:wlp1s0:{name}:{security}\n", encoding="utf-8")
        (self.dir / "con").write_text(f"{name or 'Hidden'}:802-11-wireless:wlp1s0:{state}\n", encoding="utf-8")
        (self.dir / "route").write_text(json.dumps([{"dst": "default", "dev": "wlp1s0"}] if connected else []))

    def calls(self):
        path = self.dir / "calls"
        return len(path.read_text().split()) if path.exists() else 0

    def watch(self, bus=None):
        def subscribe(watcher):
            if bus is not None:
                watcher._bus = bus
                watcher._subscriptions = [bus.signal_subscribe("", "", "", "", "", 0, watcher._on_nm_signal)]
        self.patch(mock.patch.object(wifi.WifiWatcher, "_subscribe", subscribe))      # never the real bus
        watcher = wifi.WifiWatcher()
        self.addCleanup(watcher.stop)
        self.seen = []
        watcher.changed.connect(lambda: self.seen.append(watcher.ssid))
        watcher.start()
        return watcher

    def test_reads_the_network(self):
        w = self.watch()
        self.assertTrue(wait_for(lambda: w.online))
        self.assertEqual((w.ssid, w.security), ("Home", "WPA2"))
        self.assertEqual(w.network, {"name": "Home", "kind": "wifi", "device": "wlp1s0", "ssid": "Home", "open": False})

    def test_what_is_asked(self):
        self.behave('echo "$LC_ALL ${0##*/} $*" >> orders')
        w = self.watch(FakeBus())
        self.assertTrue(wait_for(lambda: w.online))
        self.assertEqual((self.dir / "orders").read_text().splitlines(), [
            "C nmcli -t -f IN-USE,DEVICE,SSID,SECURITY dev wifi list --rescan no",
            "C nmcli -t -f NAME,TYPE,DEVICE,STATE con show --active", "C ip -j route show default"])

    def test_connected_without_a_readable_name(self):
        self.join("", "")
        w = self.watch()
        self.assertTrue(wait_for(lambda: w.online))
        self.assertEqual((w.ssid, w.network["open"]), ("Hidden", True), "not the same as no Wi-Fi")
        (self.dir / "con").write_text("Cable:802-3-ethernet:enp3s0:activated\n")
        (self.dir / "route").write_text('[{"dst": "default", "dev": "enp3s0"}]')
        self.assertTrue(wait_for(lambda: w.network["name"] == "Cable"))
        self.assertEqual(w.ssid, "?", "the Wi-Fi beside the cable")
        (self.dir / "wifi").write_text("")
        self.assertTrue(wait_for(lambda: not w.ssid))

    def test_the_wifi_beside_the_one_in_use(self):
        (self.dir / "wifi").write_text("*:wlx00:Free WiFi:\n*:wlp1s0:Home:WPA2\n")
        w = self.watch()
        self.assertTrue(wait_for(lambda: w.online))
        self.assertEqual((w.ssid, w.network["open"]), ("Home", False))

    def test_a_computer_without_wifi_is_asked_once(self):
        (self.dir / "wifi").write_text("")
        (self.dir / "con").write_text("Cable:802-3-ethernet:wlp1s0:activated\n")
        w = self.watch(FakeBus())
        self.assertTrue(wait_for(lambda: w.online))
        self.assertEqual((w.network["name"], self.calls()), ("Cable", 3))

    def test_a_wifi_that_nmcli_does_not_list(self):
        (self.dir / "wifi").write_text("")
        w = self.watch(FakeBus())
        self.assertTrue(wait_for(lambda: w.online))
        self.assertEqual((w.ssid, w.network), ("", {"name": "Home", "kind": "wifi", "device": "wlp1s0"}))
        self.assertGreaterEqual(self.calls(), 3 * (1 + wifi.MAX_REPEATS), "it may just be changing")

    def test_without_nmcli(self):
        (self.dir / "nmcli").unlink()
        self.patch(mock.patch.dict(os.environ, {"PATH": str(self.dir)}))
        w = self.watch()
        self.assertTrue(wait_for(lambda: w.known))
        self.assertEqual((w.online, w.network), (False, None))

    def test_the_first_network_is_noticed_quickly(self):
        self.patch(mock.patch.object(wifi, "POLL_MS", 60_000))
        self.join("Home", "WPA2", "activating")
        w = self.watch()
        self.assertTrue(wait_for(lambda: w.known))
        self.assertFalse(w.online)
        self.join("Home", "WPA2")
        self.assertTrue(wait_for(lambda: w.online))
        self.assertTrue(wait_for(lambda: w._timer.interval() == wifi.POLL_MS))
        self.join("Home", "WPA2", "activating")
        self.patch(mock.patch.object(wifi, "START_SECONDS", 0))
        w = self.watch()
        self.assertTrue(wait_for(lambda: w._timer.interval() == wifi.POLL_MS), "without a network for a while")

    def test_the_bus_is_asked_for_changes(self):
        try:
            from gi.repository import Gio, GLib
        except ImportError:
            self.skipTest("python3-gi is missing")
        bus = FakeBus()
        for answer, interfaces in ((bus, [wifi.NM, wifi.NM + ".Connection.Active"]), (GLib.Error("made up"), [])):
            w = wifi.WifiWatcher()
            w._dirty = False
            with mock.patch.object(Gio, "bus_get") as ask, mock.patch.object(Gio, "bus_get_finish", side_effect=[answer]):
                w._subscribe()
                (kind, cancel, ready), = (call.args for call in ask.call_args_list)
                ready(None, None)
            self.assertEqual((kind, bus.interfaces, w._dirty), (Gio.BusType.SYSTEM, interfaces, bool(interfaces)))
            w.stop()
            self.assertTrue(cancel.is_cancelled())
            self.assertEqual(bus.handlers, {})
            bus.interfaces.clear()

    def test_a_name_cannot_push_the_warning_out_of_sight(self):
        self.join("Cafe" + "\n" * 3 + "\u202e\u2028\u2029\x1b\u200b\U0001f468\u200d\U0001f469", "")
        w = self.watch()
        self.assertTrue(wait_for(lambda: w.online))
        name = "Cafe" + "\ufffd" * 8 + "\U0001f468\u200d\U0001f469"
        self.assertEqual((w.ssid, w.network["name"], w.network["ssid"]), (name,) * 3)

    def test_a_failed_query_is_no_change_of_network(self):
        w = self.watch()
        self.assertTrue(wait_for(lambda: w.online))
        self.patch(mock.patch.object(wifi, "MAX_FAILURES", 10**6))
        self.behave("exit 8")
        before = self.calls()
        self.assertTrue(wait_for(lambda: self.calls() > before + 2))
        self.behave("")
        run_for(200)
        self.assertEqual(self.seen, ["Home"])
        wifi.MAX_FAILURES = 3
        self.behave("exit 8")
        self.assertTrue(wait_for(lambda: not w.online), "three in a row: no network")
        w._timer.stop()
        self.behave("")
        w._poll()
        self.assertTrue(wait_for(lambda: w.online))
        for _ in range(2):
            w._failed()
        self.assertTrue(w.online, "the count starts again")
        w._failed()
        self.assertEqual(self.seen, ["Home", "", "Home", ""])

    def test_a_short_loss_of_radio_contact_is_no_change_of_network(self):
        """NetworkManager keeps the connection up for some seconds, but its list has no access point in use."""
        for cable in (False, True):
            for name, security in (("Home", "WPA2"), ("Cafe", "")):
                with self.subTest(name, cable=cable):
                    self.seen = []
                    self.join(name, security)
                    if cable:                          # carries the traffic; the protection still looks at the Wi-Fi
                        con = self.dir / "con"
                        con.write_text(con.read_text() + "Desk:802-3-ethernet:enp1s0:activated\n", encoding="utf-8")
                        (self.dir / "route").write_text(json.dumps([{"dst": "default", "dev": "enp1s0"}]))
                    bus = FakeBus()
                    w = self.watch(bus)
                    self.assertTrue(wait_for(lambda: w.online))
                    network = w.network
                    (self.dir / "wifi").write_text(" :wlp1s0:Other:\n", encoding="utf-8")
                    before = self.calls()
                    bus.report("State")
                    self.assertTrue(wait_for(lambda: self.calls() > before + 3 * wifi.MAX_REPEATS + 6), "asks again, without another signal")
                    self.assertEqual((w.ssid, w.security, w.network, self.seen), (name, security, network, [name]))
                    self.join("Other", "")             # moved on
                    self.assertTrue(wait_for(lambda: w.ssid == "Other"))
                    w.stop()

    def test_a_wifi_without_an_access_point_is_asked_for_once_per_tick(self):
        """It may stay like that for as long as the computer is there."""
        (self.dir / "wifi").write_text(" :wlp1s0:Other:\n", encoding="utf-8")
        w = self.watch(FakeBus())
        self.assertTrue(wait_for(lambda: w.online))
        w._timer.stop()
        for _ in range(3):
            before = self.calls()
            w._poll()
            wait_for(lambda: self.calls() - before >= 3)
            run_for(200)
            self.assertEqual(self.calls() - before, 3, "one query")

    def test_a_change_during_a_query_is_not_half_read(self):
        """The Wi-Fi and the connection come from two commands."""
        w = self.watch()
        self.assertTrue(wait_for(lambda: w.online))
        seen = []
        w.changed.connect(lambda: seen.append((w.network["name"], w.network.get("open"))))
        self.behave("[ $(grep -c . late 2>/dev/null || echo 0) -ge 2 ] || case \"$*\" in *wifi*) echo x >> late;"
                    " echo ' :wlp1s0:Cafe:'; exit;; esac")
        self.join("Cafe", "")
        self.assertTrue(wait_for(lambda: w.ssid == "Cafe"))
        self.assertEqual(seen, [("Cafe", True)])
        w.stop()

        bus = FakeBus()
        w = self.watch(bus)
        self.assertTrue(wait_for(lambda: w.online))
        seen.clear()
        w.changed.connect(lambda: seen.append((w.ssid, w.network["name"])))
        self.behave("case \"$*\" in *con*) sleep 0.2;; esac")
        before = self.calls()
        bus.report("State")
        self.assertTrue(wait_for(lambda: self.calls() >= before + 2))      # has read the Wi-Fi, reads the connection
        self.join("Office", "WPA2")
        bus.report("State")
        self.assertTrue(wait_for(lambda: w.ssid == "Office"))
        self.assertEqual(seen, [("Office", "Office")])

    def test_each_query_may_be_repeated_a_few_times(self):
        w = self.watch(FakeBus())
        w.stop()
        for name in ("Cafe", "Office"):
            for repeat in range(wifi.MAX_REPEATS + 1):
                w._settle.stop()
                again = repeat < wifi.MAX_REPEATS
                w._outputs, w._dirty = ["" if again else f"*:wlp1s0:{name}:\n", f"{name}:wifi:wlp1s0:activated\n"], not again
                w._done(0, QProcess.NormalExit)
                self.assertEqual((w.ssid == name, w._settle.isActive(), w._dirty), (not again, True, True))
        w._settle.stop()

    def test_a_hanging_query_is_ended(self):
        w = self.watch()
        self.assertTrue(wait_for(lambda: w.online))
        self.patch(mock.patch.object(wifi, "QUERY_SECONDS", 0.2))
        self.behave("[ -e once ] || { touch once; exec sleep 60; }")
        self.assertTrue(wait_for((self.dir / "once").exists))
        self.join("Cafe", "")
        self.assertTrue(wait_for(lambda: w.ssid == "Cafe"))
        self.assertEqual(self.seen, ["Home", "Cafe"], "the ended query is no change of network")

    def test_every_change_of_the_network_is_asked_about(self):
        bus = FakeBus()
        w = self.watch(bus)
        self.assertTrue(wait_for(lambda: w.online))
        w._timer.stop()
        for key in ("PrimaryConnection", "ActiveConnections", "State", "Default", "Default6"):
            with self.subTest(key):
                self.assertTrue(wait_for(lambda: w._outputs is None and not w._settle.isActive()))
                before = self.calls()
                bus.report(key)
                self.assertTrue(wait_for(lambda: self.calls() == before + 3))
        self.assertTrue(wait_for(lambda: w._outputs is None))
        before = self.calls()
        bus.report("State")
        w.stop()                                   # before the signals have settled
        run_for(4 * wifi.SETTLE_MS)
        self.assertEqual(self.calls(), before)

    def test_a_query_that_failed_is_repeated(self):
        bus = FakeBus()
        w = self.watch(bus)
        self.assertTrue(wait_for(lambda: w.online))
        self.behave("[ -e once ] || { touch once; exit 8; }")
        self.join("Cafe", "")
        bus.report("State")
        self.assertTrue(wait_for(lambda: w.ssid == "Cafe"))

    def test_signals_replace_the_polling(self):
        bus = FakeBus()
        w = self.watch(bus)
        self.assertTrue(wait_for(lambda: w.online))
        run_for(150)
        before = self.calls()
        run_for(400)
        self.assertEqual(self.calls(), before, "nothing reported, nothing asked")
        bus.report("Strength")
        run_for(100)
        self.assertEqual(self.calls(), before)
        self.join("Cafe", "")
        bus.report("PrimaryConnection")
        self.assertTrue(wait_for(lambda: w.ssid == "Cafe"))
        self.patch(mock.patch.object(wifi, "REFRESH_SECONDS", 0.1))
        self.join("Office", "WPA2")
        self.assertTrue(wait_for(lambda: w.ssid == "Office"), "asks now and then all the same")
        w.stop()
        self.assertEqual(bus.handlers, {})

    @unittest.skipUnless(shutil.which("dbus-daemon"), "needs dbus-daemon")
    def test_the_end_of_the_system_bus_is_explained(self):
        """GLib ends the process then, so this needs one of its own, with a bus of its own."""
        child = """if True:
            import logging
            logging.disable()
            from tests.helpers import qt_app, run_for, wait_for
            from tunnel import wifi
            qt_app()
            wifi.notify = lambda title, text: print(text, flush=True)
            watcher = wifi.WifiWatcher()
            watcher._subscribe()
            print(wait_for(lambda: watcher._subscriptions), flush=True)
            run_for(20_000)
        """
        address = f"unix:path={self.dir}/bus"

        def run(command, **env):
            process = subprocess.Popen(command, cwd=ROOT, env={**os.environ, **env}, stdout=subprocess.PIPE, text=True)
            for clean_up in (process.stdout.close, process.wait, process.kill):      # the last one goes first
                self.addCleanup(clean_up)
            return process
        bus = run(["dbus-daemon", "--session", "--nofork", "--print-address=1", "--address=" + address])
        bus.stdout.readline()                      # it is ready
        app = run([sys.executable, "-c", child], DBUS_SYSTEM_BUS_ADDRESS=address)
        self.assertEqual(app.stdout.readline(), "True\n")
        bus.kill()
        self.assertIn("Die App wurde beendet", app.stdout.read())
        self.assertEqual(app.wait(), -signal.SIGTERM)

    def test_quitting_during_a_query_is_quiet(self):
        messages = []
        previous = qInstallMessageHandler(lambda _type, _context, text: messages.append(text))
        self.addCleanup(qInstallMessageHandler, previous)
        self.behave("exec sleep 60")
        w = self.watch()
        self.assertTrue(wait_for(lambda: self.calls() == 1))
        w.stop()
        self.assertEqual((w._proc.state(), w._failures), (w._proc.ProcessState.NotRunning, 0))
        run_for(50)
        self.assertEqual((messages, self.seen), ([], []))
