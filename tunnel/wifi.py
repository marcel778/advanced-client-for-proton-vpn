# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Watches the network in use (via NetworkManager's nmcli and `ip route`):
which WiFi it is, so the app can warn about, or connect in, open and untrusted
networks, and which connection carries the traffic (WLAN, cable, mobile), so
network rules can pick an action per network.
"""
import json
import os
import re

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

# interfaces of VPNs, Proton's kill switch and other virtual devices: never "the network"
VIRTUAL_DEVICES = re.compile(r"^(proton|pvpn|ipv6leak|tun|tap|wg|lo$|docker|virbr|veth|br-)")

POLL_MS = 5000
NET_DIR = "/sys/class/net"
# kernel drivers of phones shared over USB: Android (RNDIS) and iPhone
TETHER_DRIVERS = ("rndis_host", "ipheth")
# NetworkManager connection types that are a tunnel, not the network below it.
# OpenVPN and Stealth run as NM plugin connections, which nmcli lists with the
# physical device (wlp1s0), not with the tunnel device.
TUNNEL_TYPES = ("vpn", "wireguard", "tun", "dummy", "loopback", "ip-tunnel")


def parse_nmcli(output: str):
    """Returns (ssid, security) of the network in use, or None.

    Input: `nmcli -t -f IN-USE,SSID,SECURITY dev wifi list`, where colons
    and backslashes inside values are escaped with a backslash.
    """
    for line in output.splitlines():
        fields = _split_terse(line)
        if len(fields) >= 3 and fields[0].strip() == "*":
            security = fields[2].strip()
            return fields[1], "" if security in ("", "--") else security
    return None


def _split_terse(line: str) -> list:
    """Splits one line of nmcli's terse output at unescaped colons.

    Read character by character: a lookbehind for "not after a backslash"
    would take the separator after an SSID ending in a backslash (`Cafe\\\\:`)
    for an escaped colon.
    """
    fields, current, i = [], [], 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            current.append(line[i + 1])
            i += 2
            continue
        if ch == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    fields.append("".join(current))
    return fields


def _driver(device: str) -> str:
    """Kernel driver of a network device ("" if unknown)."""
    try:
        return os.path.basename(os.readlink(os.path.join(NET_DIR, device, "device", "driver")))
    except (OSError, ValueError):
        return ""


def network_kind(nm_type: str, device: str, driver=None) -> str:
    """wifi | ethernet | mobile | other. USB tethering looks like Ethernet to
    NetworkManager; it is told apart by the phone's driver (or the name usb0
    it gets when nothing renames it), not by a USB port in the name: docks and
    USB network adapters have those too."""
    if nm_type in ("802-11-wireless", "wifi"):
        return "wifi"
    if nm_type in ("gsm", "cdma", "bluetooth"):
        return "mobile"
    if nm_type in ("802-3-ethernet", "ethernet"):
        if driver is None:
            driver = _driver(device or "")
        if driver in TETHER_DRIVERS or re.match(r"usb\d+$", device or ""):
            return "mobile"
        return "ethernet"
    return "other"


def parse_primary(con_output: str, route_json: str):
    """The connection that carries the default route, as
    {"name", "kind", "device"}, or None.

    con_output: `nmcli -t -f NAME,TYPE,DEVICE con show --active`
    route_json: `ip -j route show default`
    """
    try:
        routes = json.loads(route_json) if route_json.strip() else []
    except ValueError:
        routes = []
    devices = [r.get("dev", "") for r in sorted(routes, key=lambda r: r.get("metric", 0) or 0)
               if isinstance(r, dict) and r.get("dev") and not VIRTUAL_DEVICES.match(r.get("dev", ""))]
    active = []
    for line in con_output.splitlines():
        fields = _split_terse(line)
        if (len(fields) >= 3 and fields[2] and not VIRTUAL_DEVICES.match(fields[2])
                and fields[1] not in TUNNEL_TYPES):
            active.append({"name": fields[0], "type": fields[1], "device": fields[2]})
    for dev in devices:
        for con in active:
            if con["device"] == dev:
                return {"name": con["name"], "kind": network_kind(con["type"], dev), "device": dev}
    for con in active:     # no default route known: the first real connection
        kind = network_kind(con["type"], con["device"])
        if kind != "other":
            return {"name": con["name"], "kind": kind, "device": con["device"]}
    return None


class WifiWatcher(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ssid = ""
        self.security = ""
        self.network = None          # {"name", "kind", "device"} of the connection in use
        self.known = False           # the first poll is in (until then, network None means "not yet known")
        self._fake = False
        self._proc = None
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)

    def start(self):
        self._poll()
        self._timer.start()

    def stop(self):
        self._timer.stop()

    def set_fake(self, ssid: str, security: str, network=None):
        """Demo mode: pretend to be in this network."""
        self._fake = True
        self._timer.stop()
        network = network or ({"name": ssid, "kind": "wifi", "device": "wlan0"} if ssid else None)
        self._apply(ssid, security, network)

    def _poll(self):
        if self._fake or self._proc is not None:
            return
        # three commands one after the other; the result is applied once all are in
        self._outputs = []
        self._commands = [
            ("nmcli", ["-t", "-f", "IN-USE,SSID,SECURITY", "dev", "wifi", "list", "--rescan", "no"]),
            ("nmcli", ["-t", "-f", "NAME,TYPE,DEVICE", "con", "show", "--active"]),
            ("ip", ["-j", "route", "show", "default"]),
        ]
        self._next()

    def _next(self):
        program, args = self._commands[len(self._outputs)]
        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("LC_ALL", "C")
        proc.setProcessEnvironment(env)
        proc.finished.connect(lambda *_: self._done(proc))
        proc.errorOccurred.connect(lambda err: err == QProcess.FailedToStart and self._done(proc))
        self._proc = proc
        proc.start(program, args)

    def _done(self, proc):
        if proc is not self._proc:
            return
        self._proc = None
        self._outputs.append(bytes(proc.readAllStandardOutput()).decode("utf-8", "replace"))
        proc.deleteLater()
        if self._fake:
            return
        if len(self._outputs) < len(self._commands):
            self._next()
            return
        wifi_out, con_out, route_out = self._outputs
        found = parse_nmcli(wifi_out)
        self._apply(*(found or ("", "")), parse_primary(con_out, route_out))

    def _apply(self, ssid, security, network):
        first = not self.known
        self.known = True
        if first or (ssid, security, network) != (self.ssid, self.security, self.network):
            self.ssid, self.security, self.network = ssid, security, network
            self.changed.emit()
