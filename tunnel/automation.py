# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Things the app does by itself: pause and resume, IP rotation, event scripts
and network rules. Lives on the GUI thread; the Backend feeds it status and
network changes.
"""
import logging
import math
import os
import signal
import time
from collections import deque

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Qt

from .countries import PROTECTION, country_name, protection
from .i18n import tr, N_
from .proton_service import SESSION_ENDED

log = logging.getLogger(__name__)
script_log = logging.getLogger("tunnel.scripts")

SCRIPT_TIMEOUT_MS = 120_000
OUTPUT_BYTES = 8192        # kept of what a command prints: the end
ADDRESS_WAIT_MS = 5000     # how long the command for "connected" waits for the new address
ROTATION_CHECK_MS = 15_000

EVENT_NAMES = {"connect": N_("Verbunden"), "disconnect": N_("Getrennt"), "drop": N_("Verbindung abgebrochen"),
               "port": N_("Port geändert")}
# rule actions that bring the VPN up
CONNECTING = ("connect", "profile", "list")
# ... to a target of their own, and what the user is told
TARGET_TEXTS = {
    "profile": (N_("{network}: Regel verbindet mit Profil „{profile}“."),
                N_("{network}: Das Profil der Regel gibt es nicht mehr.")),
    "list": (N_("{network}: Regel verbindet mit Liste „{list}“."),
             N_("{network}: Die Serverliste der Regel gibt es nicht mehr.")),
}
# What has become of the turn a network's rule has each time the network is joined
DUE = "due"              # still to come: also while the VPN is on its way down, or a pause runs
ACTED = "acted"
USER = "user"            # the user has decided here since, and that counts
REFUSED = "refused"      # its connection could not replace the running one: due again when nothing is in its way
KIND_NAMES = {"wifi": N_("WLAN"), "ethernet": N_("Kabelnetz"), "mobile": N_("Mobiles Netz")}


class Failed(Exception):
    """The app cannot do what was asked for; the text tells the user why."""


def _end(proc: QProcess):
    """Ends a command and everything it has started."""
    pid = proc.processId()
    if pid > 0:              # 0: not running, and killpg(0) would end this app
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            proc.kill()


def _origin(rule) -> str:
    """What a connection made by this rule is known by, see Backend._origin."""
    return f"{rule['action']}:{rule.get('target', '')}"


def _same(network, other) -> bool:
    """Whether two keys mean the same network; for one it may not be known yet whether it is open."""
    return tuple(network[:2]) == tuple(other[:2]) and (network[2] == other[2] or None in (network[2], other[2]))


class Automation(QObject):
    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self._b = backend
        # pause
        self._paused_until = 0.0          # epoch s, 0 = not paused
        self._pause_target = None          # {"server", "country", "kind"} to resume to
        self._pause_timer = QTimer(self)
        self._pause_timer.setSingleShot(True)
        self._pause_timer.setTimerType(Qt.PreciseTimer)      # a coarse one may fire before the time is over
        self._pause_timer.timeout.connect(self._pause_over)
        # rotation
        self._rotated_at = 0.0
        self._checked_at = time.time()
        self._last_servers = deque(maxlen=20)     # the rotation does not go back to these
        self._rotation_timer = QTimer(self)
        self._rotation_timer.setInterval(ROTATION_CHECK_MS)
        self._rotation_timer.timeout.connect(self._check_rotation)
        self._rotation_timer.start()
        # scripts
        self._procs = set()
        self._last_up = {}                 # status of the latest connection until its end was told
        self._drop_due = False             # that connection has not been reported as dropped
        self._connect_due = False          # the command for "connected" waits for the address
        self._address_wait = QTimer(self)
        self._address_wait.setSingleShot(True)
        self._address_wait.setInterval(ADDRESS_WAIT_MS)
        self._address_wait.timeout.connect(lambda: self._tell_connected(self._b.status))
        self._told_port = None             # (server, port) the command for "port" has been given
        # network rules
        self._network = None               # the network in use, see _key()
        self._turn = DUE
        self._at_start = False             # the network the app found when it started, not one it joined
        self._paused_in = None             # the network the last run of the app was paused in, until one is known

    def _busy(self) -> bool:
        """Connected, on the way there, or waiting to connect again after a drop."""
        st = self._b.status
        return st["state"] in ("connected", "connecting") or bool(st["state"] == "error" and st.get("reconnectAt"))

    def _check_session(self):
        if not self._b.signed_in:
            raise Failed(tr(SESSION_ENDED))

    # ---------- pause ----------
    @property
    def paused(self) -> bool:
        return self._paused_until > 0

    def pause(self, minutes: int) -> str:
        """Disconnects and reconnects to the same server after minutes. Returns a message
        or raises Failed, like resume() and rotate()."""
        st = self._b.status
        minutes = max(1, min(int(minutes), 24 * 60))
        if not self._busy() and not self.paused:
            raise Failed(tr("Das VPN ist nicht verbunden, es gibt nichts zu pausieren."))
        self._check_session()                    # else it could not come back
        if not self.paused:
            self._pause_target = {"server": st.get("server", ""), "country": st.get("countryCode", ""),
                                  "kind": protection(st.get("features")), "network": list(self._network or ())}
        if not self.paused or self._b.connect_pending:       # pending: the user has just clicked on a server
            self._b.disconnect_for_pause()
        self._start_pause(time.time() + minutes * 60)
        self._b.store_pause({**self._pause_target, "until": self._paused_until})
        text = tr("VPN pausiert für {minutes} min, bis {time}.", minutes=minutes,
                  time=time.strftime('%H:%M', time.localtime(self._paused_until)))
        self._b.notify(text, "warning")
        return text

    def _start_pause(self, until: float):
        self._paused_until = until
        self._pause_timer.start(max(0, math.ceil((until - time.time()) * 1000)))
        self._b.update_status(pausedUntil=int(until * 1000))

    def restore_pause(self):
        """The app was started again: goes on with the pause of the last run. If its
        time is over, the VPN connects now."""
        saved = self._b.config_value("pause")
        if not saved or self.paused:
            return
        if self._b.status["state"] != "disconnected":
            self._b.store_pause({})
            return
        self._pause_target = saved
        self._paused_in = saved.get("network") or self._network      # empty: not known yet when it began
        self._start_pause(min(saved["until"], time.time() + 24 * 3600))

    def resume(self) -> str:
        if not self.paused:
            raise Failed(tr("Das VPN ist nicht pausiert."))
        target = self._pause_target
        self.drop_pause()
        self._check_session()
        if self._turn == DUE:                    # this network was joined during the pause
            self._turn = ACTED
            rule = self.rule_for(self._b.network)
            if rule is not None and rule["action"] in TARGET_TEXTS and self._connect_to_target(rule):
                return tr("Das VPN verbindet wieder.")
        server, kind = target.get("server", ""), target.get("kind", "")
        if server and not self._b.server_usable(server):
            server = self._b.pick_server([target["country"]], secure_core=kind == "secureCore",
                                         feature="tor" if kind == "tor" else "") if kind else ""
            if kind and not server:
                raise Failed(tr("Pause vorbei, aber in {country} ist kein Server mit {kind} frei. Das VPN bleibt aus.",
                                country=country_name(target["country"]), kind=PROTECTION[kind]))
        self._b.notify(tr("Pause vorbei, das VPN verbindet wieder."))
        if server:
            self._b.connectServer(server, origin="pause")
        elif target.get("country"):
            self._b.connectCountry(target["country"], origin="pause")
        else:
            self._b.quickConnect(origin="pause")
        return tr("Das VPN verbindet wieder.")

    def end_pause(self):
        """Ends the pause without connecting again."""
        if self.paused:
            self._b.stay_disconnected()
            self.drop_pause()
            self._b.notify(tr("Pause beendet. Das VPN bleibt getrennt."))

    def drop_pause(self):
        """Forgets the pause, also one the last run of the app left behind."""
        self._pause_timer.stop()
        was = self.paused
        self._paused_until = 0.0
        self._pause_target = self._paused_in = None
        if self._b.config_value("pause"):
            self._b.store_pause({})
        if was:
            self._b.update_status(pausedUntil=0)

    def _pause_over(self):
        """It has lasted as long as was asked for, also if the clock was set back meanwhile."""
        self._paused_until = min(self._paused_until, time.time())
        self.check_pause()

    def check_pause(self):
        """The pause timer runs on the monotonic clock, which stands still while
        the computer sleeps; the end of the pause is wall-clock time. Without a
        network the pause goes on: Proton would only block everything. While an
        order to connect is pending, too: the user has just chosen a server."""
        ready = self._b.account["phase"] == "ready"      # not while signing out, which may come to nothing
        if (self.paused and ready and self._b.online and not self._b.connect_pending
                and time.time() >= self._paused_until):
            try:
                self.resume()
            except Failed as exc:
                self._b.notify(str(exc), "error")

    # ---------- IP rotation ----------
    def _check_rotation(self):
        self.check_pause()
        now = time.time()
        if abs(now - self._checked_at) > 60:       # the computer has slept, or the clock was changed
            # the tunnel may have survived the sleep and the network may not be
            # back yet: leave the connection alone, the interval begins anew
            self._rotated_at = now
        self._checked_at = now
        minutes = int(self._b.config_value("rotateMinutes") or 0)
        st = self._b.status
        if (minutes <= 0 or st["state"] != "connected" or self.paused or not self._b.online
                or self._b.connect_pending):            # the user has just chosen a server
            return
        if now - self._rotated_at < minutes * 60:       # it was also set when the VPN connected
            return
        try:
            self.rotate()
        except Failed as exc:
            log.info("IP rotation: %s", exc)

    def rotate(self) -> str:
        """Another server in the same country, for a new IP address."""
        st = self._b.status
        if st["state"] != "connected" or self._b.ending:
            raise Failed(tr("Das VPN ist nicht verbunden."))
        self._rotated_at = time.time()
        self._check_session()
        if st["server"] in self._last_servers:
            self._last_servers.remove(st["server"])
        self._last_servers.append(st["server"])
        features = st.get("features") or []
        name = self._b.pick_server([st["countryCode"]], exclude=st["server"], secure_core="secureCore" in features,
                                   feature=next((f for f in ("tor", "p2p", "streaming") if f in features), ""),
                                   used=self._last_servers)
        if not name:
            raise Failed(tr("Kein anderer Server in {country} frei, die IP bleibt.",
                            country=st.get('countryName') or st['countryCode']))
        text = tr("Neue IP-Adresse: wechsle zu {server}.", server=name)
        self._b.notify(text)
        self._b.connect_server_quietly(name, origin=self._b.origin or "rotation")
        return text

    # ---------- status changes ----------
    def on_status(self, before: dict, after: dict, resumed=False):
        """resumed: the connection that is up again never ended, see Backend.update_status()."""
        b_state, a_state = before["state"], after["state"]
        # a connection the pause did not start ends the pause: it is the user's, perhaps made with Proton's app
        # (while the VPN is still ending, the report may come from an attempt before the pause)
        if self.paused and not self._b.ending and (
                a_state == "connecting" or a_state == "connected" and b_state not in ("connecting", "connected")):
            self.drop_pause()
            self.user_connected()
        if a_state == "connected":
            if b_state != "connected" or after.get("server") != before.get("server"):
                self._rotated_at = time.time()
                self._address_wait.start()
                if not resumed:
                    self._connect_due, self._told_port = True, None
            self._last_up, self._drop_due = after, True
            self._tell_connected(after)
            return
        self._address_wait.stop()
        # both commands are told about the connection that ended, not about a server that never answered
        if a_state == "error" and self._drop_due:
            self._drop_due = False
            self.run_script("drop", {**self._last_up, "state": a_state})
        elif a_state == "disconnected" and b_state != "disconnected":
            ended, self._last_up, self._drop_due = self._last_up or before, {}, False
            self.run_script("disconnect", {**ended, "state": a_state})
            self.try_refused_rule()

    def _tell_connected(self, status: dict):
        """The commands for "connected" and "port", in this order. The VPN server names its own address;
        the one websites see comes a moment later."""
        if self._connect_due:
            if status.get("ipFromServer") and self._address_wait.isActive():
                return
            self._connect_due = False
            self.run_script("connect", status)
        port = status.get("server"), status.get("forwardedPort") or 0
        if port[1] and port != self._told_port:
            self._told_port = port
            self.run_script("port", status)

    # ---------- scripts ----------
    def run_script(self, event: str, status: dict, test=False) -> bool:
        command = (self._b.config_value("scripts") or {}).get(event, "").strip()
        if not command:
            if test:
                self._b.notify(tr("Für dieses Ereignis ist kein Befehl eingetragen."), "warning")
            return False
        env = QProcessEnvironment.systemEnvironment()
        values = {
            "APVC_EVENT": event, "APVC_STATE": status.get("state", ""),
            "APVC_SERVER": status.get("server", ""), "APVC_COUNTRY": status.get("countryCode", ""),
            "APVC_CITY": status.get("city", ""), "APVC_IP": status.get("ip", ""),
            "APVC_PORT": str(status.get("forwardedPort") or ""), "APVC_PROTOCOL": status.get("protocol", ""),
            "APVC_ENTRY_COUNTRY": status.get("entryCode", ""), "APVC_COMMAND": command,
        }
        for k, v in values.items():
            env.insert(k, str(v))
        proc = QProcess(self)
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(os.path.expanduser("~"))
        proc.setProcessChannelMode(QProcess.MergedChannels)
        # In a session of its own, so that the command can be ended with all it has started. Programs it
        # leaves in the background go on: the end of the pipe for their output must not end them.
        params = QProcess.UnixProcessParameters()
        params.flags = QProcess.UnixProcessFlag.CreateNewSession | QProcess.UnixProcessFlag.IgnoreSigPipe
        proc.setUnixProcessParameters(params)
        self._procs.add(proc)
        killer = QTimer(proc)
        killer.setSingleShot(True)
        killer.timeout.connect(lambda: _end(proc))
        label = tr(EVENT_NAMES[event]) if event in EVENT_NAMES else event
        tail = bytearray()

        def read():
            tail.extend(proc.readAll().data())
            del tail[:-OUTPUT_BYTES]

        def finished(code, exit_status):
            read()
            output = tail.decode("utf-8", "replace").strip()
            self._procs.discard(proc)
            proc.deleteLater()
            crashed = exit_status != QProcess.NormalExit
            if output:
                script_log.info("[%s] %s", event, output[-2000:], extra={"private": True})
            if crashed or code != 0:
                script_log.warning("Script for %s ended with %s", event, "a crash" if crashed else f"code {code}")
                text = (tr("Der Befehl für „{label}“ endete mit einem Fehler (abgebrochen).", label=label) if crashed
                        else tr("Der Befehl für „{label}“ endete mit Fehler {code}.", label=label, code=code))
                if test and event == "port" and not values["APVC_PORT"]:
                    text += " " + tr("Gerade ist kein Port weitergeleitet.")
                if output:
                    text += " " + output.splitlines()[-1][:160]
                self._b.notify(text, "warning")
            else:
                script_log.info("Script for %s finished", event)
                if test:
                    self._b.notify(tr("Der Befehl für „{label}“ lief fehlerfrei.", label=label)
                                   + (" " + tr("Ausgabe: {output}", output=output.splitlines()[-1][:160])
                                      if output else ""))

        def failed(error):
            if error == QProcess.FailedToStart:
                self._procs.discard(proc)
                proc.deleteLater()           # finished() does not come any more
                self._b.notify(tr("Der Befehl für „{label}“ konnte nicht starten.", label=label), "warning")

        proc.readyReadStandardOutput.connect(read)
        proc.finished.connect(finished)
        proc.errorOccurred.connect(failed)
        script_log.info("Running script for %s", event)
        # not as an argument: every user of the computer can read those, and a command may hold a password
        proc.start("/bin/sh", ["-c", 'eval "$APVC_COMMAND"'])
        killer.start(SCRIPT_TIMEOUT_MS)
        return True

    def shutdown(self):
        for proc in list(self._procs):
            _end(proc)
        self._address_wait.stop()
        self._pause_timer.stop()
        self._rotation_timer.stop()

    # ---------- network rules ----------
    @staticmethod
    def names(network) -> set:
        """What a rule can call this network: NetworkManager's name of the connection
        (on Plasma the same, unless renamed or set up twice) or the Wi-Fi's own."""
        return {network["name"].strip(), network.get("ssid", "").strip()} - {""}

    def rule_for(self, network):
        """The rule that applies to network (see WifiWatcher.network), or None:
        one for this very network first, then one for every network of its kind."""
        if not network:
            return None
        rules = [r for r in self._b.config_value("networkRules") or [] if r["kind"] == network["kind"]]
        names = self.names(network)
        may_be_open = network.get("open", network["kind"] == "wifi")      # not known: NetworkManager did not say
        for rule in rules:
            # anybody can offer an open network with the name of a protected one:
            # it must not switch the VPN off or silence the warning
            if rule["name"].strip() in names and not (
                    may_be_open and not rule.get("open") and rule["action"] not in CONNECTING):
                return rule
        return next((r for r in rules if not r["name"].strip()), None)

    @staticmethod
    def _key(network) -> tuple:
        network = network or {}
        return network.get("kind"), network.get("name"), network.get("open")

    def joined(self, network) -> bool:
        """network is in use now. Returns whether it is another one than before: then its rule has a turn."""
        before, self._network = self._network, self._key(network)
        if self._network == before:
            return False
        same = before is not None and _same(before, self._network)
        if not same:
            self._at_start = before is None
        # "same": only now it is known whether it is open. The rule may be another one now, but what
        # the user has done here counts.
        if not same or self._turn != USER:
            self._turn = DUE
        return not same

    def network_changed(self):
        """The rule for the network in use may act again."""
        self._turn, self._at_start = DUE, False

    def user_connected(self):
        """The user has decided here: a rule that still waits is not to undo it."""
        self._turn = USER

    def user_disconnected(self):
        """As above, but a refused rule comes next: the app has told the user to disconnect for it."""
        if self._turn != REFUSED:
            self._turn = USER

    @property
    def users_choice(self) -> bool:
        """The latest decision in this network was the user's."""
        return self._turn == USER

    def rule_refused(self, origin: str):
        """A connection cannot replace the running one while the kill switch is on. If the
        rule for this network has asked for it, the rule waits until nothing is in its way."""
        rule = self.rule_for(self._b.network)
        if rule is not None and _origin(rule) == origin:
            self._turn = REFUSED

    def try_refused_rule(self) -> bool:
        """Nothing is in its way any more: the rule may act again."""
        waited = self._turn == REFUSED
        if waited:
            self._turn = DUE
        return waited

    def apply_rules(self, network, ready: bool, can_connect: bool) -> bool:
        """Acts on the rule for network, once per network. Returns True when a
        rule applies (the WLAN protection then stays quiet)."""
        if ready and network and self._paused_in is not None:
            if _same(self._paused_in, self._network):
                self._turn = USER                # nothing was joined: the pause goes on
            self._paused_in = None
        rule = self.rule_for(network)
        if rule is None:
            return False
        action, state = rule["action"], self._b.status["state"]
        if action in CONNECTING and not can_connect:
            return False                         # the protection may warn
        if not ready:
            return True
        ordered = self._b.connect_pending
        if (self._turn != DUE or self.paused and action in CONNECTING       # resume() looks at the rule
                or state == "disconnecting" or self._b.ending and self._busy()
                or ordered and action == "connect"):                        # nothing may come of the order
            return True
        self._turn = ACTED
        where = self._where(network)
        busy = self._busy() or ordered
        if action == "none":
            if self._b.auto_connecting:          # started in another network, not needed here
                self._b.disconnect_by_rule()
        elif action == "disconnect":
            paused = self.paused
            self.drop_pause()
            if busy or state == "error":         # after an error Proton's block is still up
                self._b.notify(tr("{network}: Regel trennt das VPN.", network=where), "warning")
                self._b.disconnect_by_rule()
            elif paused:
                self._b.notify(tr("{network}: Regel beendet die Pause, das VPN bleibt getrennt.", network=where),
                               "warning")
        elif action in TARGET_TEXTS:
            on = ordered or state in ("connected", "connecting")
            # else nothing was joined, or its target is in use already
            if not (on and (self._at_start or self._b.origin == _origin(rule))):
                self._connect_to_target(rule)
        elif not busy and self._b.autoconnect_if_wanted(force=True, fastest=True):
            self._b.notify(tr("{network}: Regel verbindet das VPN.", network=where))
        return True

    @staticmethod
    def _where(network) -> str:
        return tr("{kind} „{name}“", kind=tr(KIND_NAMES.get(network['kind'], N_("Netz"))), name=network['name'])

    def _connect_to_target(self, rule) -> bool:
        """Connects to the profile or server list of a rule. Returns False if that is not possible."""
        action, where = rule["action"], self._where(self._b.network)
        going, gone = TARGET_TEXTS[action]
        items, connect = {"profile": (self._b.profiles, self._b.connectProfile),
                          "list": (self._b.serverLists, self._b.connectList)}[action]
        item = next((i for i in items if i.get("id") == rule.get("target")), None)
        if item is None:
            self._b.notify(tr(gone, network=where), "warning")
            return False
        if not self._b.may_auto_connect(instead=True):
            return False
        self._b.notify(tr(going, network=where, **{action: item["name"]}))
        return connect(item["id"], origin=_origin(rule)) is not False
