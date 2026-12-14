# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which network the computer is on, and what kind it is."""
import unittest

from tests import helpers  # noqa: F401  (project path)
from tunnel import wifi


class PrimaryNetworkTest(unittest.TestCase):
    def test_openvpn_connection_is_skipped(self):
        p = wifi.parse_primary("ProtonVPN DE#12:vpn:wlp3s0\nHome:802-11-wireless:wlp3s0\n",
                               '[{"dev":"wlp3s0","metric":600}]')
        self.assertEqual(p, {"name": "Home", "kind": "wifi", "device": "wlp3s0"})

    def test_openvpn_named_like_a_server_is_skipped(self):
        p = wifi.parse_primary("DE#12:vpn:wlp1s0\nCafé Wi-Fi:802-11-wireless:wlp1s0\n",
                               '[{"dev":"wlp1s0","metric":600}]')
        self.assertEqual(p and p["name"], "Café Wi-Fi")

    def test_lowest_metric_wins_over_wifi_and_vpn(self):
        con = ("Wired connection 2:802-3-ethernet:enx001122334455\n"
               "pvpn-killswitch-ipv6:dummy:ipv6leakintrf0\n"
               "Home:802-11-wireless:wlp1s0\nProtonVPN DE#1:wireguard:proton0\n")
        route = ('[{"dst":"default","dev":"enx001122334455","metric":100},'
                 '{"dst":"default","dev":"wlp1s0","metric":600}]')
        p = wifi.parse_primary(con, route)
        self.assertEqual((p["kind"], p["device"]), ("ethernet", "enx001122334455"))


class NetworkKindTest(unittest.TestCase):
    def test_kinds(self):
        cases = [
            (("802-3-ethernet", "enp0s20f0u1", "r8152"), "ethernet"),   # dock or USB adapter
            (("802-3-ethernet", "enp0s20f0u1", "rndis_host"), "mobile"),  # Android tethering
            (("802-3-ethernet", "enx1234", "ipheth"), "mobile"),        # iPhone tethering
            (("802-3-ethernet", "usb0", ""), "mobile"),
            (("gsm", "cdc-wdm0", None), "mobile"),
            (("802-11-wireless", "wlan0", None), "wifi"),
        ]
        for (nm_type, device, driver), kind in cases:
            with self.subTest(device=device, driver=driver):
                self.assertEqual(wifi.network_kind(nm_type, device, driver=driver), kind)

