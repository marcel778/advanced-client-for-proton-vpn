# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Watches the network in use (via NetworkManager's nmcli and `ip route`):
which WiFi it is, so the app can warn about, or connect in, open and untrusted
networks, and which connection carries the traffic (WLAN, cable, mobile), so
network rules can pick an action per network. NetworkManager's signals say when
to look again.
"""
import json
import logging
import os
import re
import time

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from .i18n import tr
from .naming import APP_NAME, visible
from .routes import VIRTUAL_CARDS
from .single import notify

log = logging.getLogger(__name__)

NM = "org.freedesktop.NetworkManager"
POLL_MS = 5000            # without NetworkManager's signals, and after a failed query
REFRESH_SECONDS = 60      # with them: ask at the latest after this time
SETTLE_MS = 300           # one change arrives as several signals
START_POLL_MS = 1000      # after the start of the app, until there is a network ...
START_SECONDS = 60        # ... but only for this long
QUERY_SECONDS = 30        # nmcli gives up by itself after 25
MAX_FAILURES = 3          # failed queries in a row that count as "no network"
MAX_REPEATS = 3           # a query is repeated so often if the network changed meanwhile
NET_DIR = "/sys/class/net"
# kernel drivers of phones shared over USB: Android (RNDIS) and iPhone
TETHER_DRIVERS = ("rndis_host", "ipheth")
# NetworkManager connection types that are a tunnel, not the network below it.
# OpenVPN and Stealth run as NM plugin connections, which nmcli lists with the
# physical device (wlp1s0), not with the tunnel device.
TUNNEL_TYPES = ("vpn", "wireguard", "tun", "dummy", "loopback", "ip-tunnel")


def parse_nmcli(output: str, device: str = ""):
    """Returns (ssid, security) of the network in use, or None. device: the Wi-Fi
    adapter with the default route, "" if there is none (then the first one in use).

    Input: `nmcli -t -f IN-USE,DEVICE,SSID,SECURITY dev wifi list`.
    """
    used = next((fields for fields in _records(output, 4)
                 if fields[0].strip() == "*" and device in ("", fields[1])), None)
    if used is None:
        return None
    _, _, ssid, security = used
    words = security.split()
    # OWE-TM: the access point takes clients without encryption too, and nmcli
    # does not tell which kind this computer is
    return ssid, "" if words in ([], ["--"]) or "OWE-TM" in words else " ".join(words)


def needs_password(security: str) -> bool:
    """OWE ("Enhanced Open") encrypts, but lets everybody in, and anybody can offer
    a network with the same name."""
    return security not in ("", "OWE")


def _records(output: str, count: int) -> list:
    """nmcli's terse output as lists of count values.

    Only colons and backslashes are escaped (with a backslash). A network name can
    contain line breaks, so a record ends at the first line feed after its last
    separator, not at every line break.
    """
    records, fields, current = [], [], []
    chars = iter(output)
    for ch in chars:
        if ch == "\\":
            current.append(next(chars, ""))
        elif ch == ":":
            fields.append("".join(current))
            current = []
        elif ch == "\n" and len(fields) >= count - 1:
            records.append(fields + ["".join(current)])
            fields, current = [], []
        else:
            current.append(ch)
    if len(fields) >= count - 1:
        records.append(fields + ["".join(current)])
    return records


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
            driver = _driver(device)
        if driver in TETHER_DRIVERS or re.match(r"usb\d+$", device):
            return "mobile"
        return "ethernet"
    return "other"


def active_connections(con_output: str):
    """Returns the real connections that are up, as {"name", "kind", "device"}, and the devices of the others."""
    active, unready = [], set()
    for name, nm_type, device, state in _records(con_output, 4):
        if not device or VIRTUAL_CARDS.match(device) or nm_type in TUNNEL_TYPES:
            continue
        if state == "activated":
            active.append({"name": name, "kind": network_kind(nm_type, device), "device": device})
        else:
            unready.add(device)      # still waiting for its address, or on its way down
    return active, unready


def parse_primary(con_output: str, route_json: str):
    """Returns (network, online). network: the connection that carries the default
    route, as {"name", "kind", "device"}, or None. online: whether there is a usable
    network at all; a default route set up without NetworkManager counts too.

    con_output: `nmcli -t -f NAME,TYPE,DEVICE,STATE con show --active`
    route_json: `ip -j route show default`
    """
    try:
        routes = json.loads(route_json) if route_json.strip() else []
    except ValueError:
        routes = []
    devices = [r.get("dev", "") for r in sorted(routes, key=lambda r: r.get("metric", 0) or 0)
               if r.get("dev") and not VIRTUAL_CARDS.match(r["dev"])]
    active, unready = active_connections(con_output)
    for device in devices:
        for con in active:
            if con["device"] == device:
                return con, True
    for con in active:     # no default route known: the first real connection
        if con["kind"] != "other":
            return con, True
    return None, any(device not in unready for device in devices)


class WifiWatcher(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ssid = ""
        self.security = ""
        self.network = None          # {"name", "kind", "device"} of the connection in use; Wi-Fi: "ssid", "open" too
        self.online = False          # there is a usable network
        self.known = False           # the first query is in (until then, network None means "not yet known")
        self._fake = False
        self._outputs = None         # what the commands of the running query printed so far; None: no query runs
        self._commands = [
            ("nmcli", ["-t", "-f", "IN-USE,DEVICE,SSID,SECURITY", "dev", "wifi", "list", "--rescan", "no"]),
            ("nmcli", ["-t", "-f", "NAME,TYPE,DEVICE,STATE", "con", "show", "--active"]),
            ("ip", ["-j", "route", "show", "default"]),
        ]
        self._wifi = None            # the connection that ssid and security belong to
        self._started_at = self._asked_at = 0.0
        self._failures = 0           # failed queries in a row
        self._repeats = 0            # queries in a row that a change came into
        self._dirty = True           # something changed since the last good query
        self._proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("LC_ALL", "C")
        self._proc.setProcessEnvironment(env)
        self._proc.finished.connect(self._done)
        self._proc.errorOccurred.connect(self._on_error)
        self._timer = QTimer(self)
        self._timer.setInterval(START_POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(SETTLE_MS)
        self._settle.timeout.connect(self._poll)
        self._bus = None
        self._subscriptions = []
        self._cancel_bus = None

    def start(self):
        self._started_at = time.monotonic()
        self._subscribe()
        self._poll()
        self._timer.start()

    def stop(self):
        self._timer.stop()
        self._settle.stop()
        if self._cancel_bus is not None:
            self._cancel_bus.cancel()
        for subscription in self._subscriptions:
            self._bus.signal_unsubscribe(subscription)
        self._subscriptions = []
        self._abort()

    def _abort(self):
        """Ends a running query without a result."""
        self._outputs = None
        if self._proc.state() != QProcess.NotRunning:
            self._proc.kill()
            self._proc.waitForFinished(500)

    # ---------- NetworkManager's signals ----------
    def _subscribe(self):
        """Without the bus, or until it answers, every tick of the timer asks."""
        try:
            from gi.repository import Gio, GLib
        except ImportError:
            return

        def ready(_source, result):
            try:
                self._bus = Gio.bus_get_finish(result)
            except GLib.Error as exc:
                log.info("No signals from NetworkManager: %s", exc.message)
                return
            self._bus.connect("closed", self._on_bus_closed)
            # the interface is the filter: signal strengths and the like stay out
            for interface in (NM, NM + ".Connection.Active"):
                self._subscriptions.append(self._bus.signal_subscribe(
                    NM, "org.freedesktop.DBus.Properties", "PropertiesChanged", None, interface,
                    Gio.DBusSignalFlags.NONE, self._on_nm_signal))
            self._dirty = True       # what changed before this was not reported
        self._cancel_bus = Gio.Cancellable()
        Gio.bus_get(Gio.BusType.SYSTEM, self._cancel_bus, ready)

    @staticmethod
    def _on_bus_closed(_bus, vanished, _error):
        """GLib ends the app right after this, and that is best: Proton's library shares this connection
        and could neither see nor change anything any more. But nobody should have to guess why."""
        if vanished:
            log.error("The system bus is gone: the app ends")
            notify(APP_NAME, tr("Die App wurde beendet, weil die Verbindung zu den Diensten des Systems "
                                "abgebrochen ist. Starte sie neu."))

    def _on_nm_signal(self, _bus, _sender, _path, _interface, _signal, params):
        changed = params.unpack()[1]
        if any(key in changed for key in ("PrimaryConnection", "ActiveConnections", "State", "Default", "Default6")):
            self._dirty = True
            self._settle.start()

    # ---------- asking ----------
    def set_fake(self, ssid: str, security: str, network=None):
        """Demo mode: pretend to be in this network."""
        self._fake = True
        self._timer.stop()
        self._abort()
        network = network or ({"name": ssid, "kind": "wifi", "device": "wlan0"} if ssid else None)
        self._apply(ssid, security, network)

    def _poll(self):
        if self._fake:
            return
        now = time.monotonic()
        if self._outputs is not None:
            if now - self._asked_at > QUERY_SECONDS:
                self._proc.kill()        # arrives in _done as a failed query
            return
        starting = not self.online and now - self._started_at < START_SECONDS
        if not starting:
            if self._timer.interval() != POLL_MS:
                self._timer.setInterval(POLL_MS)
            if self._subscriptions and not self._dirty and now - self._asked_at < REFRESH_SECONDS:
                return
        self._dirty = False
        self._asked_at = now
        self._outputs = []
        self._next()

    def _next(self):
        self._proc.start(*self._commands[len(self._outputs)])

    def _on_error(self, error):
        if error == QProcess.FailedToStart:      # the only error without finished()
            self._failed()

    def _done(self, code, status):
        output = bytes(self._proc.readAllStandardOutput()).decode("utf-8", "replace")
        if self._outputs is None:
            return
        if status != QProcess.NormalExit or code != 0:
            self._failed()
            return
        self._outputs.append(output)
        if len(self._outputs) < len(self._commands):
            self._next()
            return
        wifi_out, con_out, route_out = self._outputs
        self._outputs = None
        self._failures = 0
        network, online = parse_primary(con_out, route_out)
        on_wifi = network is not None and network["kind"] == "wifi"
        wifi = parse_nmcli(wifi_out, network["device"] if on_wifi else "")
        connection = network if on_wifi else next(
            (c for c in active_connections(con_out)[0] if c["kind"] == "wifi"), None)
        # still up without an access point in use: out of reach for a moment, not left
        known = wifi is None and connection is not None and connection == self._wifi
        unknown = on_wifi and wifi is None and not known
        if (self._dirty or unknown and network != self.network) and self._repeats < MAX_REPEATS:
            # The network changed between the commands: the answers may belong to two
            # networks, and an open one would pass for a protected one of that name.
            self._repeats += 1
            self._dirty = True
            self._settle.start()
            return
        self._repeats = 0
        if self._dirty:
            self._settle.start()
        self._dirty = self._dirty or known or unknown      # asks again at the next tick
        if known:
            ssid, security = self.ssid, self.security
        else:
            ssid, security = wifi or ("", "")
            self._wifi = connection if wifi else None
        if wifi and not ssid:
            # connected, but nmcli shows no name (hidden, or it begins with a NUL byte)
            ssid = network["name"] if on_wifi else "?"
        self._apply(ssid, security, network, online)

    def _failed(self):
        """No answer is not "no network": what was known stays until it happens repeatedly."""
        self._outputs = None
        self._dirty = True
        self._failures += 1
        if self._failures >= MAX_FAILURES:
            self._wifi = None
            self._apply("", "", None)

    def _apply(self, ssid, security, network, online=None):
        if online is None:
            online = network is not None
        ssid = visible(ssid)
        if network:
            network = {**network, "name": visible(network["name"])}
        if network and network["kind"] == "wifi" and ssid:
            network = {**network, "ssid": ssid, "open": not needs_password(security)}
        state = (ssid, security, network, online)
        if self.known and state == (self.ssid, self.security, self.network, self.online):
            return
        self.known = True
        self.ssid, self.security, self.network, self.online = state
        self.changed.emit()
