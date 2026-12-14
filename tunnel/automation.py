# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Things the app does by itself: pause and resume, IP rotation, event scripts
and network rules. Lives on the GUI thread; the Backend feeds it status and
network changes.
"""
import logging
import os
import time

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer

from .config import SCRIPT_EVENTS
from .i18n import tr, N_

log = logging.getLogger(__name__)
script_log = logging.getLogger("tunnel.scripts")

SCRIPT_TIMEOUT_MS = 120_000
ROTATION_CHECK_MS = 15_000

EVENT_NAMES = {"connect": N_("Verbunden"), "disconnect": N_("Getrennt"), "drop": N_("Verbindung abgebrochen"),
               "port": N_("Port geändert")}
KIND_NAMES = {"wifi": N_("WLAN"), "ethernet": N_("Kabelnetz"), "mobile": N_("mobiles Netz")}


class Automation(QObject):
    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self._b = backend
        # pause
        self._paused_until = 0.0          # epoch s, 0 = not paused
        self._pause_target = None          # {"server", "country"} to resume to
        self._resuming = False
        self._pause_timer = QTimer(self)
        self._pause_timer.setSingleShot(True)
        self._pause_timer.timeout.connect(self.resume)
        # rotation
        self._rotated_at = 0.0
        self._rotation_timer = QTimer(self)
        self._rotation_timer.setInterval(ROTATION_CHECK_MS)
        self._rotation_timer.timeout.connect(self._check_rotation)
        self._rotation_timer.start()
        # scripts
        self._procs = set()
        # network rules
        self._rule_acted = None            # (kind, name) the rules already reacted to

    # ---------- pause ----------
    @property
    def paused(self) -> bool:
        return self._paused_until > 0

    def pause(self, minutes: int) -> str:
        """Disconnects and reconnects to the same server after minutes. Returns a message."""
        st = self._b.status
        minutes = max(1, min(int(minutes), 24 * 60))
        if st["state"] not in ("connected", "connecting") and not self.paused:
            return tr("Das VPN ist nicht verbunden, es gibt nichts zu pausieren.")
        if not self.paused:
            self._pause_target = {"server": st.get("server", ""), "country": st.get("countryCode", "")}
            self._b.disconnect_for_pause()
        self._paused_until = time.time() + minutes * 60
        self._pause_timer.start(minutes * 60 * 1000)
        self._b.update_status(pausedUntil=int(self._paused_until * 1000))
        text = tr("VPN pausiert für {minutes} min, bis {time}.", minutes=minutes,
                  time=time.strftime('%H:%M', time.localtime(self._paused_until)))
        self._b.notify(text, "warning")
        return text

    def resume(self) -> str:
        if not self.paused:
            return tr("Das VPN ist nicht pausiert.")
        target = self._pause_target or {}
        self._clear_pause()
        self._resuming = True
        QTimer.singleShot(5000, self._end_resuming)
        self._b.notify(tr("Pause vorbei, das VPN verbindet wieder."))
        server = target.get("server", "")
        if server and self._b.server_usable(server):
            self._b.connectServer(server)
        elif target.get("country"):
            self._b.connectCountry(target["country"])
        else:
            self._b.quickConnect()
        return tr("Das VPN verbindet wieder.")

    def end_pause(self):
        """Ends the pause without connecting again."""
        if self.paused:
            self._clear_pause()
            self._b.notify(tr("Pause beendet. Das VPN bleibt getrennt."))

    def _end_resuming(self):
        self._resuming = False

    def _clear_pause(self):
        self._pause_timer.stop()
        was = self.paused
        self._paused_until = 0.0
        self._pause_target = None
        if was:
            self._b.update_status(pausedUntil=0)

    def _check_pause_clock(self):
        """The pause timer runs on the monotonic clock, which stands still while
        the computer sleeps; the end of the pause is wall-clock time."""
        if self.paused and time.time() >= self._paused_until:
            self.resume()

    # ---------- IP rotation ----------
    def _check_rotation(self):
        self._check_pause_clock()
        minutes = int(self._b.config_value("rotateMinutes") or 0)
        st = self._b.status
        if minutes <= 0 or st["state"] != "connected" or self.paused or not st.get("since"):
            return
        started = max(st["since"] / 1000, self._rotated_at)
        if time.time() - started < minutes * 60:
            return
        self.rotate(automatic=True)

    def rotate(self, automatic=False) -> str:
        """Another server in the same country, for a new IP address."""
        st = self._b.status
        if st["state"] != "connected":
            return tr("Das VPN ist nicht verbunden.")
        self._rotated_at = time.time()
        name = self._b.pick_server([st["countryCode"]], exclude=st["server"],
                                   secure_core="secureCore" in (st.get("features") or []),
                                   feature=next((f for f in ("p2p", "streaming", "tor") if f in (st.get("features") or [])), ""),
                                   spread=True)
        if not name:
            text = tr("Kein anderer Server in {country} frei, die IP bleibt.",
                      country=st.get('countryName') or st['countryCode'])
            if not automatic:
                self._b.notify(text, "warning")
            return text
        text = tr("Neue IP-Adresse: wechsle zu {server}.", server=name)
        self._b.notify(text)
        self._b.connect_server_quietly(name)
        return text

    # ---------- status changes ----------
    def on_status(self, before: dict, after: dict):
        b_state, a_state = before["state"], after["state"]
        # a connection the pause did not start ends the pause
        if a_state in ("connecting", "connected") and b_state not in ("connecting", "connected") and self.paused:
            self._clear_pause()
        if a_state == "connected" and (b_state != "connected" or after.get("server") != before.get("server")):
            self._rotated_at = time.time()
            self.run_script("connect", after)
        elif a_state == "disconnected" and b_state != "disconnected":
            self.run_script("disconnect", after)
        elif a_state == "error" and b_state == "connected":
            self.run_script("drop", before)
        port, old_port = after.get("forwardedPort") or 0, before.get("forwardedPort") or 0
        if a_state == "connected" and port and port != old_port:
            self.run_script("port", after)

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
            "APVC_ENTRY_COUNTRY": status.get("entryCode", ""),
        }
        for k, v in values.items():
            env.insert(k, str(v))
        proc = QProcess(self)
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(os.path.expanduser("~"))
        proc.setProcessChannelMode(QProcess.MergedChannels)
        self._procs.add(proc)
        killer = QTimer(proc)
        killer.setSingleShot(True)
        killer.timeout.connect(proc.kill)
        label = tr(EVENT_NAMES[event]) if event in EVENT_NAMES else event

        def finished(code, exit_status):
            output = bytes(proc.readAll()).decode("utf-8", "replace").strip()
            self._procs.discard(proc)
            proc.deleteLater()
            crashed = exit_status != QProcess.NormalExit
            if output:
                script_log.info("[%s] %s", event, output[-2000:])
            if crashed or code != 0:
                script_log.warning("Script for %s ended with %s", event, "a crash" if crashed else f"code {code}")
                text = (tr("Skript „{label}“ ist mit Fehler (abgebrochen) beendet.", label=label) if crashed
                        else tr("Skript „{label}“ ist mit Fehler {code} beendet.", label=label, code=code))
                self._b.notify(text + (" " + output.splitlines()[-1][:160] if output else ""), "warning")
            else:
                script_log.info("Script for %s finished", event)
                if test:
                    self._b.notify(tr("Skript „{label}“ lief fehlerfrei.", label=label)
                                   + (" " + tr("Ausgabe: {output}", output=output.splitlines()[-1][:160])
                                      if output else ""))

        def failed(error):
            if error == QProcess.FailedToStart:
                self._procs.discard(proc)
                self._b.notify(tr("Skript „{label}“ konnte nicht starten.", label=label), "warning")

        proc.finished.connect(finished)
        proc.errorOccurred.connect(failed)
        script_log.info("Running script for %s", event)
        proc.start("/bin/sh", ["-c", command])
        killer.start(SCRIPT_TIMEOUT_MS)
        return True

    def shutdown(self):
        for proc in list(self._procs):
            proc.kill()
        self._pause_timer.stop()
        self._rotation_timer.stop()

    # ---------- network rules ----------
    def rule_for(self, network):
        """The rule that applies to network ({"name", "kind"}), or None:
        one for this very network first, then one for every network of its kind."""
        if not network:
            return None
        rules = self._b.config_value("networkRules") or []
        for rule in rules:
            if rule["kind"] == network["kind"] and rule["name"] and rule["name"] == network["name"]:
                return rule
        for rule in rules:
            if rule["kind"] == network["kind"] and not rule["name"]:
                return rule
        return None

    def apply_rules(self, network, ready: bool) -> bool:
        """Acts on the rule for network, once per network. Returns True when a
        rule applies (the WLAN protection then stays quiet)."""
        rule = self.rule_for(network)
        if rule is None:
            return False
        key = (network["kind"], network["name"])
        if self._rule_acted == key or not ready:
            return True
        self._rule_acted = key
        action = rule["action"]
        state = self._b.status["state"]
        busy = state in ("connected", "connecting") or (state == "error" and self._b.status.get("reconnectAt"))
        where = tr("{kind} „{name}“", kind=tr(KIND_NAMES.get(network['kind'], N_("Netz"))), name=network['name'])
        if action == "none":
            return True
        if action == "disconnect":
            if busy:
                self._b.notify(tr("{network}: Regel trennt das VPN.", network=where))
                self._b.disconnect()
            return True
        if busy or self.paused or state == "disconnecting":
            return True
        if action == "profile":
            profile = next((p for p in self._b.profiles if p.get("id") == rule.get("target")), None)
            if profile is None:
                self._b.notify(tr("{network}: Das Profil der Regel gibt es nicht mehr.", network=where), "warning")
            elif self._b.begin_auto_connect():
                self._b.notify(tr("{network}: Regel verbindet mit Profil „{profile}“.", network=where,
                                   profile=profile['name']))
                self._b.connectProfile(profile["id"])
            return True
        if action == "list":
            lst = next((l for l in self._b.serverLists if l.get("id") == rule.get("target")), None)
            if lst is None:
                self._b.notify(tr("{network}: Die Serverliste der Regel gibt es nicht mehr.", network=where),
                               "warning")
            elif self._b.begin_auto_connect():
                self._b.notify(tr("{network}: Regel verbindet mit Liste „{list}“.", network=where, list=lst['name']))
                self._b.connectList(lst["id"])
            return True
        if self._b.autoconnect_if_wanted(force=True, fastest=True):
            self._b.notify(tr("{network}: Regel verbindet das VPN.", network=where))
        return True

    def network_changed(self):
        self._rule_acted = None
