# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
The object QML talks to.

It keeps the UI state (connection status, account, countries, settings) and
forwards user actions to a service: either ProtonService (real VPN) or
DemoService (fake data, for trying the interface without touching the network).
Services may call the update_* methods from any thread.
"""
import collections
import json
import logging
import os
import random
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, Property, QThread, QTimer, Signal, Slot, Qt
from PySide6.QtQml import QJSValue

from . import __version__, desktop, diagnostics, i18n, leaktest, protocols, speedtest, wallet
from .countries import country_name, sort_key
from .automation import CONNECTING, Automation, Failed
from .config import DEFAULTS, SCRIPT_EVENTS, RULE_ACTIONS, SHORTCUT_MODIFIERS, AppConfig, takes_letters
from .history import History, booted_at
from .i18n import tr, N_
from .latency import LatencyStore, measure
from .netshield_log import NetshieldLog
from .proton_service import SESSION_ENDED
from .routes import DIVERTED_ADVICE
from .shortcut import GlobalShortcut, key_text
from .wifi import WifiWatcher, needs_password

log = logging.getLogger(__name__)

ASSETS = Path(__file__).parent / "assets"

# Qt::KeyboardModifier values (Shift, Control, Alt, Meta). Written out because
# PySide6's flag enums cannot be turned into int with int().
SHIFT = 0x02000000
MODIFIER_MASK = SHIFT | SHORTCUT_MODIFIERS

DEFAULT_STATUS = {
    "state": "disconnected",       # disconnected | connecting | connected | disconnecting | error
    "server": "", "countryCode": "", "countryName": "", "city": "",
    "ip": "",             # the one websites see, "" on Tor servers: there it changes all the time
    "ipFromServer": False,        # still the one the VPN server names, a neighbour of it
    "load": -1, "protocol": "", "since": 0,
    "lat": 0.0, "lon": 0.0, "entryCode": "", "entryName": "", "entryLat": 0.0, "entryLon": 0.0, "features": [], "forwardedPort": 0, "error": "",
    "errorSource": "",             # untranslated text of "error", to translate it again
    "blocked": False,              # state "error": the internet is blocked now, which Proton also does with the kill switch off
    "noNames": False,              # state "error": it is open, but Proton's IPv6 protection keeps names from being resolved
    # automatic reconnection: attempt number and time of the next attempt (epoch ms, 0 = none)
    "reconnectAttempt": 0, "reconnectAt": 0,
    # paused by the user: time of the automatic reconnection (epoch ms, 0 = not paused)
    "pausedUntil": 0,
    "diverted": [],                # while connected: ranges of the internet that go past the tunnel
    "staleDns": False,             # NetworkManager holds on to the name server of an ended tunnel: no name is found
}

NO_SPEED = {"running": False, "phase": "", "current": 0.0, "fraction": 0.0, "error": "",
            "ping": 0.0, "down": 0.0, "up": 0.0}

TRAFFIC_SAMPLES = 90       # seconds of throughput kept for the live graph
SECOND_LOOK_MS = 120_000   # time to sign in on a hotspot's login page

DEFAULT_ACCOUNT = {
    "phase": "starting",           # starting | login | twofa | loading | ready | leaving | error
    "name": "", "plan": "", "tier": 0, "busy": False, "loginError": "",
    "securityKey": False,          # phase "twofa": the account has one, which this app cannot use
    "loadError": "",               # why startup failed (phase "error")
    "keyringClosed": False,        # ... because the system keyring is locked or missing
    "blocked": False,              # ... because the app's own kill switch keeps Proton unreachable
    "plainSignIn": False,          # sign-ins from times without a keyring still lie in plain text files
    "homeIp": "", "homeCountry": "", "homeCountryCode": "", "homeIsp": "", "homeLat": 51.0, "homeLon": 10.0,
    "demo": False,
}


def _from_js(value):
    """A JavaScript array passed as "QVariant" arrives as QJSValue (PySide6 6.x),
    not as a list: the DNS server list, for one."""
    return value.toVariant() if isinstance(value, QJSValue) else value


def _free_name(name: str, own_id: str, items) -> str:
    """name, or "name (2)" and so on if another entry has it: apvc and KRunner find entries by name."""
    taken = {i["name"].casefold() for i in items if i["id"] != own_id}
    free, n = name, 2
    while free.casefold() in taken:
        free, n = f"{name} ({n})", n + 1
    return free


class Backend(QObject):
    statusChanged = Signal()
    accountChanged = Signal()
    countriesChanged = Signal()
    settingsChanged = Signal()
    trafficChanged = Signal()
    favoritesChanged = Signal()
    appConfigChanged = Signal()
    message = Signal(str, str)     # kind (info|restored|warning|error|wifi), text
    showWindowRequested = Signal()
    quitQuestion = Signal()        # the kill switch blocks the internet: ask before quitting
    quitRequested = Signal()
    statsChanged = Signal()
    wifiChanged = Signal()
    leakTestChanged = Signal()
    netshieldChanged = Signal()
    netshieldLogChanged = Signal()
    blockedNamesChanged = Signal()
    splitTunnelingChanged = Signal()
    coverageChanged = Signal()     # emitted with every change of the status, too
    systemChanged = Signal()
    latencyChanged = Signal()
    speedTestChanged = Signal()
    logChanged = Signal()
    languageChanged = Signal()
    windowShownChanged = Signal()

    _invoke = Signal(object)

    def __init__(self, service, config: AppConfig = None, history: History = None,
                 latency: LatencyStore = None, netshield_log: NetshieldLog = None, parent=None):
        super().__init__(parent)
        self._service = service
        self._config = config or AppConfig()
        self._history = history or History()
        self._netshield_log = netshield_log or NetshieldLog(self._history.folder)
        self._names_state = "off"     # see BlockedNames
        self._kept_files = [p for p in (self._config.rescue(), *self._history.damaged, *self._netshield_log.damaged)
                            if p is not None]
        self._latency = latency if latency is not None else LatencyStore()
        self._latency_state = {"running": False, "progress": 0.0, "error": ""}
        # measurements go stale after a day; checked each minute (a one-shot
        # timer would stand still while the computer sleeps)
        self._ping_was = None      # (fresh, measured in this network), as last told to the window
        self._latency_age_timer = QTimer(self)
        self._latency_age_timer.setInterval(60_000)
        self._latency_age_timer.timeout.connect(self._check_ping_usable)
        self._latency_age_timer.start()
        self._latency_cancel = threading.Event()
        self._speed = dict(NO_SPEED)
        self._speed_cancel = threading.Event()
        self._rates = collections.deque(maxlen=TRAFFIC_SAMPLES)
        self._log = diagnostics.handler()
        self._log_dirty = False
        self._log_timer = QTimer(self)
        self._log_timer.setInterval(1000)
        self._log_timer.timeout.connect(self._flush_log)
        self._log_timer.start()
        self._log.listener = self._mark_log
        self._dbus = None
        self._leak = {"running": False, "checks": [], "time": 0, "error": "", "verdict": ""}
        self._leak_gen = 0            # results of an older generation are stale
        self._unseen_timer = QTimer(self)   # see connect_pending
        self._unseen_timer.setSingleShot(True)
        self._unseen_timer.setInterval(5000)
        self._netshield = {"available": False, "error": "", "ads": 0, "trackers": 0, "malware": 0, "savedBytes": 0}
        self._split = {"available": False, "enabled": False, "mode": "exclude", "apps": [],
                       "appsByMode": {"exclude": [], "include": []}}
        self._split_gen = 0           # answers to an older change are stale
        self._split_told = True       # the hint about apps that are open already
        for signal in (self.statusChanged, self.settingsChanged, self.splitTunnelingChanged):
            signal.connect(self.coverageChanged)
        self._shortcut = None
        self._shortcut_error = ""
        self._wifi_acted = None       # SSID the WLAN protection already reacted to
        self._wifi_warned = None      # SSID it warned about, perhaps before it could connect
        self._start_told = False      # this start's failure was reported
        # what asked for the current connection: "" the user, "auto" start-up, WLAN protection or a
        # rule, "profile:ID"/"list:ID" a rule with this target, "rotation", "pause"
        self._origin = ""
        self._attempt = ""            # how it went so far: "" on its way, "failed", "up"
        self._up_here = False         # there was a VPN connection since the network in use was joined
        self._before = ("", "", False)     # these two and _ending, before the last order to connect
        self._ending = False          # the last order was to disconnect, and the VPN is not off yet
        self._unseen = False          # it was to connect, and the state does not show anything of it yet
        self._window_shown = True
        self._second_look = QTimer(self)
        self._second_look.setSingleShot(True)
        self._second_look.setInterval(SECOND_LOOK_MS)
        self._second_look.timeout.connect(self._look_again)
        self._status = dict(DEFAULT_STATUS)
        self._account = dict(DEFAULT_ACCOUNT)
        self._countries = []
        self._settings = {}
        self._traffic = {"rx": 0.0, "tx": 0.0, "rxTotal": 0, "txTotal": 0}
        self._last_bytes = None
        self._world = None
        self._history_server = ""
        self._invoke.connect(self._run_invoked, Qt.QueuedConnection)

        self._traffic_timer = QTimer(self)
        self._traffic_timer.setInterval(1000)
        self._traffic_timer.timeout.connect(self._sample_traffic)

        # refresh the statistics page now and then while a session runs
        self._booted_at = booted_at()      # by the clock that status["since"] was read from
        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(30000)
        self._stats_timer.timeout.connect(self._refresh_stats)

        self._wifi = WifiWatcher(self)
        self._wifi.changed.connect(self._on_wifi_changed)
        self._last_wifi = ("", True)
        self._start_connect_waiting = False   # "connect on start" waits for a usable network
        self._lost_waiting = False            # ... and so does a connection lost before the start
        self.accountChanged.connect(self._check_wifi)
        self._automation = Automation(self, self)

        service.attach(self)

    def start_system_integration(self, shortcut: bool = True):
        """WiFi watcher and global shortcut; not used by the screenshot tool."""
        self._wifi.start()
        if shortcut and self._config.get("shortcutEnabled"):
            self._apply_shortcut(keep=True)
        from .dbus_api import DBusApi
        self._dbus = DBusApi(self)
        self._dbus.start()
        if not self._account["demo"]:
            desktop.refresh_installed()
        if self._kept_files:
            self.notify(tr("Gespeicherte Daten der App waren beschädigt. Was nicht lesbar war, beginnt neu. "
                           "Die alte Datei liegt hier: {path}", path=", ".join(map(str, self._kept_files))), "warning")
            self._kept_files = []

    # ---------- thread helpers ----------
    def _on_gui_thread(self) -> bool:
        return QThread.currentThread() == self.thread()

    def post(self, fn):
        """Runs fn on the GUI thread."""
        if self._on_gui_thread():
            fn()
        else:
            self._invoke.emit(fn)

    @Slot(object)
    def _run_invoked(self, fn):
        fn()

    # ---------- updates from services (thread-safe) ----------
    def update_status(self, *, resumed=False, ahead=False, **values):
        """resumed: the connection was up before: the app was started again, or a change of server came to nothing.
        ahead: Proton has not begun with it yet, what comes next may still be about the connection before."""
        if "error" in values and "errorSource" not in values:
            values["errorSource"] = ""     # a text without source is not translated again
        def apply():
            old = self._status
            before = self._status["state"]
            ordered = self._unseen or self._ending
            start = 0.0        # of a session that goes on
            if values.get("state") == "connected" and before != "connected" and not values.get("since"):
                start = self._history.resume(values.get("server", "")) if resumed else 0.0
                values["since"] = int((start or time.time()) * 1000)
                self._booted_at = booted_at()
            if values.get("state") in ("disconnected", "error"):
                values.setdefault("since", 0)
            self._status = {**self._status, **values}
            after = self._status["state"]
            if after == "connected" and (before != "connected" or values.get("server")
                                         and values["server"] != self._history_server):
                st = self._status
                if not start:
                    self._history.begin(st["server"], st["countryCode"], st["countryName"], st["protocol"])
                self._history_server = st["server"]
                self._stats_timer.start()
                self.statsChanged.emit()
            elif after != "connected" and before == "connected":
                self._history.end()
                self._netshield_log.save()
                self._history_server = ""
                self._stats_timer.stop()
                self.statsChanged.emit()
                self._netshield = {**self._netshield, "available": False, "ads": 0, "trackers": 0,
                                   "malware": 0, "savedBytes": 0}
                self.netshieldChanged.emit()
            if values.get("state") == "connecting" and not ahead:      # else it may be about the time before
                self._unseen = self._start_connect_waiting = self._lost_waiting = False
            if values.get("state") == "connected":      # also if a change of server was refused
                # not the end of _ending: the report may be older than the order to disconnect
                self._attempt, self._up_here = "up", True
            elif after == "error" and before != "error" and self._attempt != "up":
                self._attempt = "failed"
            elif values.get("state") == "disconnected":
                self._ending = False
            if after != before or self._status["diverted"] != old["diverted"]:
                self._drop_leak_results()
            if after == "connected" and self._status["diverted"] and not old["diverted"]:
                self.notify(tr("Nicht vollständig geschützt") + ". " + tr(DIVERTED_ADVICE), "warning")
            if after != before or self._status["server"] != old["server"]:
                self._end_measurements()
            if (after in ("disconnected", "error") and before not in ("disconnected", "error")
                    or before == "disconnecting" and after != before
                    or ordered and not (self._unseen or self._ending)):      # what came of the order is known now
                QTimer.singleShot(0, self._check_wifi)
            if self._status["state"] == "connected":
                if not self._traffic_timer.isActive():
                    self._last_bytes = None
                    self._traffic_timer.start()
                if before != "connected" and self._status["countryCode"]:
                    self._config.add_recent(self._status["countryCode"])
                    self.appConfigChanged.emit()
            else:
                self._traffic_timer.stop()
                self._traffic = {"rx": 0.0, "tx": 0.0, "rxTotal": 0, "txTotal": 0}
                self._rates.clear()
                self.trafficChanged.emit()
            if after != before:
                log.info("State %s -> %s %s", before, after, self._status.get("server", ""))
            self.statusChanged.emit()
            self._automation.on_status(old, self._status, resumed=bool(start))
            self._tell_split_tunneling(before)
            if self._dbus is not None and (after != before or values.get("server") or {"pausedUntil", "diverted", "ip"} & values.keys()):
                self._dbus.status_changed()
        self.post(apply)

    def connection_failed(self, reason: str, advise=True):
        """There is no VPN, and the app does not try again by itself. advise: reason does not say what to do."""
        def apply():
            if self._origin and self._attempt != "up":
                text = tr("Das VPN konnte nicht von selbst verbinden. {error}", error=reason)
            else:
                text = tr("Keine VPN-Verbindung: {reason}", reason=reason)
            if advise:
                text += " " + tr("Verbinde neu oder trenne.")
            self.notify(text, "error")
        self.post(apply)

    def connect_refused(self, disconnect_first=False):
        """Nothing came of the last wish to connect; what was there before goes on.
        disconnect_first: it would have worked without a connection."""
        def apply():
            if disconnect_first:
                self._automation.rule_refused(self._origin)
            self._origin, self._attempt, ending = self._before
            self._ending = ending and self._status["state"] != "disconnected"
            self._unseen = False
            self.statusChanged.emit()                   # the question before quitting depends on it
            QTimer.singleShot(0, self._check_wifi)      # these have waited for this
            QTimer.singleShot(0, self._finish_start)
        self.post(apply)

    def _tell_split_tunneling(self, before=""):
        """Once for every connection made from "disconnected": Proton's service follows the
        programs from there on, also through a change of server and a drop. And when the kill
        switch goes off: only then does split tunneling begin to work."""
        if before == "disconnected" and self._account["phase"] == "ready":      # not one found at the start
            self._split_told = False
        if self.split_in_use and not self._split_told:
            self._split_told = True
            self.notify(tr("Split Tunneling ist aktiv. Starte die gewählten Apps neu, falls sie schon offen waren."))

    def _drop_leak_results(self):
        """Something changed that the leak test depends on: results (also those of a
        test still running) describe the time before; don't show them as current."""
        if self._leak["checks"] or self._leak["running"] or self._leak["error"]:
            self._leak_gen += 1
            self._leak = {"running": False, "checks": [], "time": 0, "error": "", "verdict": ""}
            self.leakTestChanged.emit()

    def update_account(self, **values):
        def apply():
            before = self._account["phase"]
            self._account = {**self._account, **values}
            after = self._account["phase"]
            if after == "ready" and before != "ready":
                self._start_told = False
                self._automation.restore_pause()
            elif after in ("login", "error") and before in ("starting", "loading"):
                self._tell_failed_start(after)
            if after == "login":
                # after the next sign-in all begins anew, as after a start of the app
                self._automation.drop_pause()
                self._automation.network_changed()
                self._wifi_acted, self._unseen = None, False
            self.accountChanged.emit()
        self.post(apply)

    def session_ended(self):
        """Proton has ended the sign-in: until the next one the VPN cannot connect, so a pause is over."""
        def apply():
            self._automation.drop_pause()
            self.error(tr(SESSION_ENDED))
        self.post(apply)

    def _tell_failed_start(self, phase):
        """The user relies on the app to connect by itself, and it cannot: said once
        per start, not at every new try. A closed keyring is always said: only the user
        can open it, and a VPN left on by the last run has nobody to look after it."""
        relied_on = (self._config.get("connectOnStart") or self._config.get("wifiMode") == "connect"
                     or self._config.get("pause")
                     or any(r["action"] in CONNECTING for r in self._config.get("networkRules")))
        if self._account["keyringClosed"] and phase == "error":
            if not self._start_told:
                self._start_told = True
                self.notify(tr("Die App konnte nicht starten.") + " " + self._account["loadError"], "error")
        elif relied_on and not self._start_told and not self._service.tunnel_exists():
            self._start_told = True
            self.notify(tr("Du bist nicht angemeldet, das VPN ist aus.") if phase == "login"
                        else tr("Die App konnte nicht starten, das VPN ist aus."), "warning")

    def fail_start(self, exc_or_text, blocked=False):
        """Startup or loading failed: the waiting page offers to retry or to log out.
        blocked: the kill switch keeps Proton unreachable."""
        is_text = isinstance(exc_or_text, str)
        self.update_account(phase="error", busy=False, blocked=blocked,
                            loadError=exc_or_text if is_text else _describe_error(exc_or_text),
                            keyringClosed=not is_text and wallet.is_closed(exc_or_text))

    def update_countries(self, countries: list):
        def apply():
            if countries == self._countries:
                return     # unchanged loads: don't make the lists rebuild and jump to the top
            self._countries = countries
            self.countriesChanged.emit()
        self.post(apply)

    def update_settings(self, settings: dict):
        def apply():
            new = dict(settings)
            if new.get("protocols"):
                # services may have built the list before the language was set
                new["protocols"] = protocols.relabel(new["protocols"])
            if "killSwitch" in new:
                new.setdefault("killSwitchInForce", new["killSwitch"])
            old, self._settings = self._settings, {**self._settings, **new}
            self.settingsChanged.emit()
            if self._settings.get("killSwitch") != old.get("killSwitch"):
                self._drop_leak_results()
                if not self._settings.get("killSwitch") and self._automation.try_refused_rule():
                    self._check_wifi()
            if self._settings.get("killSwitchInForce") != old.get("killSwitchInForce"):
                self._drop_leak_results()
                if old.get("killSwitchInForce") and not self._settings["killSwitchInForce"]:
                    self._split_told = False
                    self._tell_split_tunneling()
                if self._dbus is not None and self._status["state"] == "connected":
                    self._dbus.status_changed()      # its "coverage" may be another one now
        self.post(apply)

    @property
    def leak_generation(self) -> int:
        """Services read this when a leak test starts and pass it back with the result."""
        return self._leak_gen

    def update_leak_test(self, checks: list, error: str = "", token=None):
        def apply():
            if token is not None and token != self._leak_gen:
                return     # the connection or a setting changed while the test ran
            diagnostics.note_interfaces()      # the results may name them, a report may come later
            self._leak = {"running": False, "checks": checks, "time": int(time.time() * 1000), "error": error,
                          "verdict": leaktest.verdict(checks)}
            self.leakTestChanged.emit()
        self.post(apply)

    def update_netshield(self, source="", **values):
        """source: the VPN server the numbers are from."""
        def apply():
            self._netshield = {**self._netshield, **values}
            self.netshieldChanged.emit()
            if source and self._netshield_log.count(source, values):
                self.netshieldLogChanged.emit()
        self.post(apply)

    def add_blocked_names(self, names: dict):
        """names: {name: (how often, when last, kind)}"""
        def apply():
            if self._config.get("netshieldNames"):      # else it was switched off meanwhile
                self._netshield_log.add_names(names)
                self.blockedNamesChanged.emit()
        self.post(apply)

    def update_blocked_names(self, state: str):
        def apply():
            if state != self._names_state:
                self._names_state = state
                self.blockedNamesChanged.emit()
        self.post(apply)

    @property
    def split_generation(self) -> int:
        """Services read this when a change starts and pass it back with the values that were saved."""
        return self._split_gen

    def update_split_tunneling(self, values: dict, token=None):
        def apply():
            if token is not None and token != self._split_gen:
                return     # changed again meanwhile: the page shows that already
            old, self._split = self._split, {**self._split, **values}
            self.splitTunnelingChanged.emit()
            if self._split != old:
                self._drop_leak_results()
        self.post(apply)

    def notify(self, text: str, kind: str = "info"):
        self.post(lambda: self.message.emit(kind, text))

    def error(self, exc_or_text):
        text = exc_or_text if isinstance(exc_or_text, str) else _describe_error(exc_or_text)
        self.notify(text, "error")

    # ---------- properties for QML ----------
    def _get_status(self):
        return self._status

    def _get_account(self):
        return self._account

    def _get_countries(self):
        return self._countries

    def _get_settings(self):
        return self._settings

    def _get_traffic(self):
        return self._traffic

    def _get_favorites(self):
        return list(self._config.get("favorites"))

    def _get_app_config(self):
        return {k: self._config.get(k) for k in
                ("language", "recents", "connectOnStart", "closeToTray", "reduceMotion", "autoReconnect",
                 "wifiMode", "wifiScope", "trustedNetworks", "netshieldStats", "netshieldNames",
                 "fastestBy", "rotateMinutes", "scripts", "serverLists", "networkRules")}

    def _get_languages(self):
        return [{"code": c, "name": n} for c, n in i18n.LANGUAGES.items()]

    def _get_language(self):
        return i18n.language()

    def apply_language(self):
        """Loads the configured language; the app calls this once before the UI exists."""
        return i18n.set_language(self._config.get("language"))

    @Slot(str)
    def setLanguage(self, code):
        code = i18n.normalize(code)
        if code == i18n.language():
            return
        self._config.set("language", code)
        i18n.set_language(code)
        # texts the backend made itself: country names, the status line
        for c in self._countries:
            c["name"] = country_name(c["code"])
        self._countries = sorted(self._countries, key=lambda c: sort_key(c["name"]))
        if self._status.get("countryCode"):
            self._status = {**self._status, "countryName": country_name(self._status["countryCode"])}
        if self._status.get("entryCode"):
            self._status = {**self._status, "entryName": country_name(self._status["entryCode"])}
        if self._status.get("errorSource"):
            self._status = {**self._status, "error": tr(self._status["errorSource"])}
        if self._account.get("homeCountryCode"):
            self._account = {**self._account, "homeCountry": country_name(self._account["homeCountryCode"])}
        if self._status.get("protocolId"):
            self._status = {**self._status, "protocol": protocols.label(self._status["protocolId"],
                                                                        self._status.get("protocol", ""))}
        if self._settings.get("protocols"):
            self._settings = {**self._settings, "protocols": protocols.relabel(self._settings["protocols"])}
            self.settingsChanged.emit()
        # finished texts: gone until the next test or try says it in the new language
        self._drop_leak_results()
        self._speed = {**self._speed, "error": ""}
        self._latency_state = {**self._latency_state, "error": ""}
        self._netshield = {**self._netshield, "error": ""}
        self._account = {**self._account, "loginError": ""}
        self._shortcut_error = ""
        for changed in (self.accountChanged, self.speedTestChanged, self.latencyChanged, self.netshieldChanged,
                        self.netshieldLogChanged, self.systemChanged):
            changed.emit()
        self.languageChanged.emit()      # the app retranslates QML and the tray
        self.countriesChanged.emit()
        self.statusChanged.emit()
        self.appConfigChanged.emit()

    def _get_profiles(self):
        # the built-in profiles keep their German source name in the config and are
        # shown in the UI language until the user renames them
        defaults = {p["name"] for p in DEFAULTS["profiles"]}
        return [{**p, "name": tr(p["name"])} if p.get("name") in defaults else p
                for p in self._config.get("profiles")]

    def _get_stats(self):
        return self._history.summary()

    def _get_wifi(self):
        ssid, security = self._wifi.ssid, self._wifi.security
        trusted = self._wifi_is_trusted()
        network = self._wifi.network or {}
        rule = self._automation.rule_for(self._wifi.network)
        return {"ssid": ssid, "security": security, "open": bool(ssid) and not security,
                "trusted": trusted, "risky": self._wifi_is_risky() and rule is None,
                "network": network, "rule": rule or {}}

    def _get_server_lists(self):
        return list(self._config.get("serverLists"))

    def _get_latency(self):
        store = self._latency
        self._ping_was = fresh, here = store.fresh, self._in_network(store.network)
        return {**self._latency_state, "time": int(store.time * 1000), "fresh": fresh and here,
                "elsewhere": not here, "network": store.network,
                "countries": store.countries,
                "servers": {k: v for k, v in store.servers.items() if v is not None},
                "measured": len(store.servers), "answered": sum(v is not None for v in store.servers.values())}

    def _get_speed(self):
        return {**self._speed, "results": self._history.speedtests(8)}

    def _get_rates(self):
        return [[rx, tx] for rx, tx in self._rates]

    def _get_leak(self):
        return self._leak

    def _get_netshield(self):
        return self._netshield

    def _get_netshield_log(self):
        return self._netshield_log.summary()

    def _get_blocked_names(self):
        return {"state": self._names_state, "count": self._netshield_log.names_count}

    def _get_split(self):
        return self._split

    @property
    def split_in_use(self) -> str:
        """The mode in which split tunneling has an effect right now, "" if it has none."""
        active = self._status["state"] == "connected" and leaktest.split_active(
            self._split, self._settings.get("killSwitchInForce", 0), self._status.get("protocolId", ""))
        return self._split["mode"] if active else ""

    def _get_coverage(self):
        """How much of the traffic the VPN protects now: "" (no VPN), "diverted" (the network leads a part past
        it), "chosen" (split tunneling "only these apps") or "full". Everything that shows a state goes by this."""
        if self._status["state"] != "connected":
            return ""
        if self._status["diverted"]:
            return "diverted"
        return "chosen" if self.split_in_use == "include" else "full"

    def _get_system(self):
        combo = self._config.get("shortcut")
        return {
            "autostart": desktop.is_enabled("autostart"),
            "menuEntry": desktop.is_enabled("menu"),
            "runScript": str(desktop.RUN_SCRIPT),
            "shortcutEnabled": bool(self._config.get("shortcutEnabled")),
            "shortcutText": key_text(combo),
            "shortcutError": self._shortcut_error,
            "krunner": desktop.is_enabled("krunner"),
            "cli": desktop.is_enabled("cli"),
            "cliPath": str(desktop.cli_link()),
            "cliInPath": str(desktop.cli_link().parent) in os.environ.get("PATH", "").split(os.pathsep),
            "dbus": bool(self._dbus is not None and self._dbus.owned),
        }

    def _get_window_shown(self):
        return self._window_shown

    def set_window_shown(self, shown: bool):
        if shown != self._window_shown:
            self._window_shown = shown
            self.windowShownChanged.emit()

    def config_value(self, key):
        """For services (any thread): a value of the app's own settings."""
        return self._config.get(key)

    status = Property("QVariantMap", _get_status, notify=statusChanged)
    account = Property("QVariantMap", _get_account, notify=accountChanged)
    countries = Property("QVariantList", _get_countries, notify=countriesChanged)
    settings = Property("QVariantMap", _get_settings, notify=settingsChanged)
    traffic = Property("QVariantMap", _get_traffic, notify=trafficChanged)
    favorites = Property("QVariantList", _get_favorites, notify=favoritesChanged)
    appConfig = Property("QVariantMap", _get_app_config, notify=appConfigChanged)
    languages = Property("QVariantList", _get_languages, constant=True)
    version = Property(str, lambda self: __version__, constant=True)
    language = Property(str, _get_language, notify=languageChanged)
    profiles = Property("QVariantList", _get_profiles, notify=appConfigChanged)
    stats = Property("QVariantMap", _get_stats, notify=statsChanged)
    wifi = Property("QVariantMap", _get_wifi, notify=wifiChanged)
    leakTest = Property("QVariantMap", _get_leak, notify=leakTestChanged)
    netshield = Property("QVariantMap", _get_netshield, notify=netshieldChanged)
    netshieldLog = Property("QVariantMap", _get_netshield_log, notify=netshieldLogChanged)
    blockedNames = Property("QVariantMap", _get_blocked_names, notify=blockedNamesChanged)
    splitTunneling = Property("QVariantMap", _get_split, notify=splitTunnelingChanged)
    coverage = Property(str, _get_coverage, notify=coverageChanged)
    system = Property("QVariantMap", _get_system, notify=systemChanged)
    serverLists = Property("QVariantList", _get_server_lists, notify=appConfigChanged)
    latency = Property("QVariantMap", _get_latency, notify=latencyChanged)
    speedTest = Property("QVariantMap", _get_speed, notify=speedTestChanged)
    trafficHistory = Property("QVariantList", _get_rates, notify=trafficChanged)
    # False while the window is hidden, minimised or on another desktop: endless animations rest then
    windowShown = Property(bool, _get_window_shown, notify=windowShownChanged)

    # ---------- map data ----------
    def _load_world(self):
        if self._world is None:
            with open(ASSETS / "world.json", encoding="utf-8") as f:
                self._world = json.load(f)
            # Qt Quick Shapes cannot draw a path with more than ~32k elements,
            # so the world is split into chunks of at most 20k elements.
            chunks, current, count = [], [], 0
            for path in self._world["countries"].values():
                n = path.count("L") + path.count("M")
                if current and count + n > 20000:
                    chunks.append("".join(current))
                    current, count = [], 0
                current.append(path)
                count += n
            if current:
                chunks.append("".join(current))
            self._world["chunks"] = chunks
        return self._world

    @Slot(result="QVariantMap")
    def mapInfo(self):
        w = self._load_world()
        return {"width": w["width"], "height": w["height"], "topLat": w["topLat"]}

    @Slot(result="QVariantList")
    def worldPaths(self):
        return self._load_world()["chunks"]

    @Slot(str, result=str)
    def countryPath(self, code):
        from .countries import iso_code
        return self._load_world()["countries"].get(iso_code(code), "") if code else ""

    @Slot(str, result=str)
    def countryName(self, code):
        """Also for a country that is not in the server list (any more)."""
        return country_name(code)

    @Slot(str, result=str)
    def protocolName(self, protocol_id):
        """Also for a protocol that is not available (any more)."""
        return protocols.label(protocol_id)

    # ---------- actions from QML ----------
    @Slot(str, str)
    def login(self, username, password):
        # a sign-in replaces Proton's running session: only from the sign-in page
        if self._account["phase"] != "login":
            return
        if not username.strip() or not password:
            self.update_account(loginError=tr("Gib Benutzername und Passwort ein."))
            return
        self.update_account(busy=True, loginError="")
        self._service.login(username.strip(), password)

    @Slot(str)
    def submitTwoFactor(self, code):
        if self._account["phase"] != "twofa":
            return
        code = code.strip().replace(" ", "")
        if not code:
            self.update_account(loginError=tr("Gib den Code aus deiner Authenticator-App ein."))
            return
        self.update_account(busy=True, loginError="")
        self._service.submit_2fa(code)

    @Slot()
    def cancelLogin(self):
        """Clears the error, or goes back from the page for the code."""
        half_way = self._account["phase"] == "twofa"
        self.update_account(phase="login", busy=half_way, loginError="")
        if half_way:
            self._service.cancel_login()     # the form is free again when Proton has ended that sign-in

    @Slot()
    def deletePlainSignIn(self):
        try:
            for path in wallet.plain_files():
                path.unlink(missing_ok=True)
        except OSError as exc:
            self.error(tr("Die alte Anmeldung ließ sich nicht löschen: {error}", error=exc.strerror or exc))
        else:
            self.notify(tr("Die unverschlüsselte Anmeldung ist gelöscht."))
        self.update_account(plainSignIn=False)

    @Slot()
    def keepPlainSignIn(self):
        self._config.set("keepPlainSignIn", True)
        self.update_account(plainSignIn=False)

    @Slot()
    def logout(self):
        self._service.logout()

    @Slot()
    def retryStart(self):
        """Waiting page, after startup failed: try again."""
        if self._account["phase"] == "error" and hasattr(self._service, "retry_start"):
            self.update_account(phase="starting", busy=True, loadError="")
            self._service.retry_start()

    def _vpn_ready(self) -> bool:
        """Connecting and disconnecting need a loaded session; tray and global
        shortcut are there before that."""
        phase = self._account["phase"]
        if phase == "ready":
            return True
        if phase in ("login", "twofa"):
            self.notify(tr("Melde dich zuerst an."), "warning")
            self.showWindowRequested.emit()
        elif phase == "error":
            self.notify(tr("Die App konnte nicht starten. Öffne das Fenster und versuch es erneut."), "warning")
        else:
            self.notify(tr("Die App ist noch nicht bereit."))
        return False

    def _user_disconnect(self):
        # Behind a login page this is how to reach it: the attempt of the app has failed or gets no answer.
        no_answer = self._status["state"] in ("connecting", "error") or self.connect_pending
        by_app = self._origin and self._attempt == "failed" or not self._up_here and not self._automation.users_choice
        if no_answer and by_app and self._vpn_wanted_here():
            self._second_look.start()
            self.notify(tr("Die App prüft dieses Netz in etwa zwei Minuten noch einmal."))
        self.disconnect_for_pause()

    def stay_disconnected(self):
        """The user wants no VPN here: rules and WLAN protection must not connect again."""
        self._wifi_acted = self._wifi.ssid
        self._automation.user_disconnected()
        self._start_connect_waiting = self._lost_waiting = False

    def disconnect_by_rule(self):
        """Not the user's decision: without the rule the WLAN protection may act here."""
        self._origin, self._ending, self._unseen = "", True, False
        self._service.disconnect()

    def _vpn_wanted_here(self) -> bool:
        """Whether a rule or the WLAN protection reacts to the current network without VPN."""
        rule = self._automation.rule_for(self._wifi.network)
        if rule is not None:
            return rule["action"] in CONNECTING
        return self._config.get("wifiMode") != "off" and self._wifi_is_risky()

    def _look_again(self):
        if self._status["state"] == "disconnected" and not self._automation.paused:
            self._automation.network_changed()
            self._forget_wifi()
            self._check_wifi()

    def store_pause(self, pause: dict):
        self._config.set("pause", pause)

    def disconnect_for_pause(self):
        """The user's decision, but the app connects again after the pause and needs no second look."""
        self.stay_disconnected()
        self.disconnect_by_rule()

    def _connect(self, connect, *args, origin=""):
        """Every wish to connect goes through here. connect: the service's method;
        origin: see __init__. Without a user watching, a failure is tried again."""
        self._second_look.stop()
        self._before = (self._origin, self._attempt, self._ending)
        self._origin, self._attempt, self._ending, self._unseen = origin, "", False, True
        self._unseen_timer.start()
        if not origin:
            self._automation.user_connected()
        connect(*args)
        if origin:
            self._service.keep_trying()

    @property
    def origin(self) -> str:
        return self._origin

    @property
    def ending(self) -> bool:
        """The VPN is to go off, or on its way there; the state on the screen may not know of it yet."""
        return self._ending

    @property
    def connect_pending(self) -> bool:
        """The last order was to connect, and the state does not show it yet: it comes from the
        service's thread. Only for a while, as not every order that fails reports a state."""
        return self._unseen and self._unseen_timer.isActive()

    @property
    def auto_connecting(self) -> bool:
        """The app started connecting for a network and has not got through yet."""
        return (self._origin not in ("", "pause", "rotation") and self._attempt != "up"
                and (self._status["state"] in ("connecting", "error") or self.connect_pending))

    @property
    def network(self):
        """The network in use, see WifiWatcher.network."""
        return self._wifi.network

    @property
    def signed_in(self) -> bool:
        """Not whenever the app is ready: Proton may have ended the sign-in."""
        return self._service.signed_in()

    @property
    def online(self) -> bool:
        return self._wifi.online

    def _ranked(self, entries) -> str:
        """With "Fastest by measured ping" and fresh measurements: the best
        server by ping plus load, else "" (Proton's own choice is used)."""
        if self._config.get("fastestBy") != "latency" or not self._ping_usable():
            return ""
        try:
            best = self._latency.best(self._service.candidates(entries))
        except Exception as exc:  # pylint: disable=broad-except
            log.info("No candidates for %s: %r", entries, exc)
            return ""
        return best["name"] if best else ""

    def pick_server(self, entries, exclude="", secure_core=False, feature="", used=None) -> str:
        """Best server for entries (country codes and server names; [] = all):
        by ping plus load when measured and wanted, else by Proton's score.
        used: the servers of the last picks, the latest at the end. Then it is one of
        the ten best others by score (only three per country are ever measured)."""
        try:
            cands = [c for c in self._service.candidates(entries, feature, secure_core) if c["name"] != exclude]
        except Exception as exc:  # pylint: disable=broad-except
            log.info("No candidates for %s: %r", entries, exc)
            return ""
        if not cands:
            return ""
        from .latency import rank
        servers = self._latency.servers
        measured = [c for c in cands if servers.get(c["name"]) is not None]
        if (self._config.get("fastestBy") == "latency" and self._ping_usable() and measured
                and not secure_core and used is None):
            ordered = sorted(measured, key=lambda c: rank(servers[c["name"]], c.get("load", 0)))
        else:
            ordered = sorted(cands, key=lambda c: c.get("score", c.get("load", 0)))
        if used is None:
            return ordered[0]["name"]
        fresh = [c for c in ordered if c["name"] not in used]
        if fresh:
            return random.choice(fresh[:10])["name"]
        return min(ordered, key=lambda c: used.index(c["name"]))["name"]      # the one longest ago

    def server_usable(self, name) -> bool:
        try:
            return bool(self._service.server_usable(name))
        except Exception:  # pylint: disable=broad-except
            return False

    @Slot(str, result=bool)
    def serverExists(self, name):
        return self.server_usable(name.strip().upper())

    @Slot(str)
    def showMessage(self, text):
        self.notify(text)

    def connect_server_quietly(self, name, *, origin=""):
        if self._account["phase"] == "ready":
            self._connect(self._service.connect_server, name, origin=origin)

    @Slot()
    def quickConnect(self, *, origin=""):
        if self._vpn_ready():
            name = self._ranked([])
            if name:
                self._connect(self._service.connect_server, name, origin=origin)
            else:
                self._connect(self._service.connect_fastest, origin=origin)

    @Slot(str)
    def connectCountry(self, code, *, origin=""):
        if self._vpn_ready():
            name = self._ranked([code])
            if name:
                self._connect(self._service.connect_server, name, origin=origin)
            else:
                self._connect(self._service.connect_country, code, origin=origin)

    @Slot(str)
    def connectServer(self, name, *, origin=""):
        if self._vpn_ready():
            self._connect(self._service.connect_server, name, origin=origin)

    @Slot()
    def disconnect(self):
        if self._automation.paused:
            self._automation.end_pause()
            if self._status["state"] == "disconnected" and not self.connect_pending:
                return              # else the VPN is not off yet, or a connection was ordered
        if self._vpn_ready():
            self._user_disconnect()

    @Slot()
    def toggleConnection(self):
        """Global shortcut: connect when unprotected, disconnect otherwise."""
        if not self._vpn_ready():
            return
        if self._automation.paused and self._status["state"] == "disconnected":
            self.resume()        # back to the paused server, not the fastest one
        elif self._status["state"] in ("connected", "connecting"):
            self._user_disconnect()
        elif self._status["state"] == "error" and self._status.get("reconnectAt"):
            self._user_disconnect()
        elif self._status["state"] != "disconnecting":
            self.quickConnect()

    @Slot(str, str, bool)
    def connectBest(self, code, feature, secure_core):
        """Fastest server with a feature (p2p, streaming, tor or ""), optionally Secure Core."""
        if self._vpn_ready():
            self._connect(self._service.connect_best, code, feature, secure_core)

    # ---------- profiles ----------
    @Slot(str)
    def connectProfile(self, profile_id, *, origin=""):
        profile = next((p for p in self._get_profiles() if p.get("id") == profile_id), None)
        if profile is None or not self._vpn_ready():
            return
        self._connect(self._service.connect_profile, dict(profile), origin=origin)

    @Slot("QVariantMap")
    def saveProfile(self, profile):
        profile = dict(profile)
        if not profile.get("id"):
            profile["id"] = uuid.uuid4().hex[:8]
        profile["name"] = _free_name((profile.get("name") or "").strip() or tr("Neues Profil"),
                                     profile["id"], self.profiles)
        # a built-in profile comes with its name translated: keep the source name,
        # so it stays translated in other languages
        source = next((p["name"] for p in DEFAULTS["profiles"] if p.get("id") == profile["id"]), None)
        if source is not None and profile["name"] in (tr(source), source):
            profile["name"] = source
        self._config.save_profile(profile)
        self.appConfigChanged.emit()

    @Slot(str)
    def deleteProfile(self, profile_id):
        name = next((p["name"] for p in self._get_profiles() if p["id"] == profile_id), "")
        self._config.delete_profile(profile_id)
        self._release_rules("profile", profile_id, name)

    # ---------- split tunneling ----------
    @Slot("QVariantMap")
    def setSplitTunneling(self, values):
        if self._account["phase"] != "ready":
            return
        values = dict(values)
        if "mode" in values:
            # each mode has its own apps, and the next click builds on what is shown
            shown = {**values, "apps": self._split["appsByMode"][values["mode"]]}
        elif "apps" in values:
            values["mode"] = self._split["mode"]      # also if saving the change of mode failed
            shown = {**values, "appsByMode": {**self._split["appsByMode"], values["mode"]: values["apps"]}}
        else:
            shown = values
        self._split_gen += 1
        self.update_split_tunneling(shown)
        self._service.save_split_tunneling(values)

    @Slot(str, result=str)
    def checkDnsServer(self, text):
        """Returns an error text, or "" if text is an address a DNS server in the VPN can have."""
        import ipaddress
        try:
            ip = ipaddress.ip_address(text.strip())
        except ValueError:
            return tr("Keine gültige IP-Adresse. Beispiel: 9.9.9.9")
        # with a suffix like %eth0 Proton cannot even set up the tunnel
        if (getattr(ip, "scope_id", None) or ip.is_unspecified or ip.is_multicast or ip.is_link_local
                or str(ip) == "255.255.255.255"):
            return tr("Diese Adresse funktioniert nicht als DNS-Server im VPN. Beispiel: 9.9.9.9")
        return ""

    @Slot(str, result=str)
    def dnsServerHint(self, server):
        """What is wrong with a DNS server of the list, "" if nothing is."""
        if self.checkDnsServer(server):
            return tr("Funktioniert nicht im VPN")
        return tr("Liegt in deinem Heimnetz und ist durch das VPN nicht erreichbar") if leaktest.at_home(server) else ""

    @Slot(result="QVariantList")
    def installedApps(self):
        # the demo brings a fixed list, so screenshots never show this machine's apps
        demo_apps = getattr(self._service, "installed_apps", None)
        if demo_apps is not None:
            return demo_apps()
        from .apps import installed_apps
        return installed_apps()

    # ---------- leak test ----------
    @Slot()
    def runLeakTest(self):
        if self._leak["running"] or self._account["phase"] != "ready":
            return
        self._leak_gen += 1
        self._leak = {**self._leak, "running": True, "error": ""}
        diagnostics.note_interfaces()          # one may go while the test runs
        self.leakTestChanged.emit()
        self._service.run_leak_test()

    # ---------- NetShield counter ----------
    @Slot(bool)
    def setNetshieldStats(self, on):
        self._config.set("netshieldStats", bool(on))
        self.appConfigChanged.emit()
        self._service.refresh_stats_now()

    @Slot(bool)
    def setNetshieldNames(self, on):
        """Also when it is on already: the user wants to be asked for the password again."""
        self._config.set("netshieldNames", bool(on))
        self.appConfigChanged.emit()
        self._service.watch_blocked_names(bool(on))

    @Slot(bool, int, result="QVariantList")
    def listBlockedNames(self, by_count, limit):
        """Only the rows that are shown: the whole list would keep the processor busy at every change."""
        return self._netshield_log.names(by_count, limit)

    @Slot()
    def clearNetshieldNumbers(self):
        self._clear_netshield(self._netshield_log.clear_numbers)
        self.netshieldLogChanged.emit()

    @Slot()
    def clearBlockedNames(self):
        self._clear_netshield(self._netshield_log.clear_names)
        self.blockedNamesChanged.emit()

    def _clear_netshield(self, clear):
        try:
            clear()
        except OSError as exc:
            log.warning("Could not delete the NetShield figures: %s", exc)
            self.error(tr("Das Löschen hat nicht geklappt. Ist die Festplatte voll oder schreibgeschützt?"))

    # ---------- history ----------
    @Slot()
    def clearHistory(self):
        st = self._status
        running = st["state"] == "connected"
        try:
            self._history.clear()
            cleared = True
            if running:
                self._history.begin(st["server"], st["countryCode"], st["countryName"], st["protocol"])
        except OSError as exc:
            log.warning("Could not delete the history: %s", exc)
            cleared = False
        # the running connection starts the new history, so its country stays too
        cleared = self._config.set("recents", [st["countryCode"]] if running and st["countryCode"] else []) and cleared
        if not cleared:
            self.error(tr("Der Verlauf konnte nicht ganz gelöscht werden. "
                          "Ist die Festplatte voll oder schreibgeschützt?"))
        self.appConfigChanged.emit()
        self.statsChanged.emit()
        self.speedTestChanged.emit()     # the speed test results are gone too

    # ---------- WLAN protection ----------
    def _wifi_is_trusted(self) -> bool:
        """Trust in a protected network does not cover an open one with the same name."""
        ssid = self._wifi.ssid
        return (ssid in self._config.get("trustedNetworks")
                and (needs_password(self._wifi.security) or ssid in self._config.get("trustedOpen")))

    def _wifi_is_risky(self) -> bool:
        if not self._wifi.ssid or self._wifi_is_trusted():
            return False
        if not needs_password(self._wifi.security):
            return True
        return self._config.get("wifiScope") == "untrusted"

    def set_fake_wifi(self, ssid, security):
        self._wifi.set_fake(ssid, security)

    def _on_wifi_changed(self):
        network = self._wifi.network
        if self._automation.joined(network):
            self._second_look.stop()
            self._up_here = False
            self._drop_leak_results()
            log.info("Network now: %s", network["kind"] if network else "none")
        # a deliberate disconnect holds for this WLAN; only another WLAN (or none)
        # lets the WLAN protection act again
        wifi = self._wifi.ssid, needs_password(self._wifi.security)
        if wifi != self._last_wifi:
            self._second_look.stop()
            self._last_wifi = wifi
            self._forget_wifi()
        self._check_ping_usable()
        self.wifiChanged.emit()
        self._check_wifi()
        self._finish_start()
        self._automation.check_pause()       # its end may have waited for a network

    def _finish_start(self):
        """What has waited for a network since the start, unless an order to connect replaces it."""
        if not self._wifi.online or self.connect_pending:
            return
        if self._start_connect_waiting:
            self._start_connect_waiting = False
            self.autoconnect_if_wanted()     # now that the rules can see the network
        if self._lost_waiting:
            self.lost_before_start()

    def _forget_wifi(self):
        """The WLAN protection may act in this WLAN (again)."""
        self._wifi_acted = self._wifi_warned = None

    def _check_wifi(self):
        phase = self._account["phase"]
        if phase in ("starting", "loading", "leaving"):
            return
        # network rules first; a network with a rule is left to the rule
        ready = phase == "ready"
        can_connect = ready and self.signed_in
        if self._automation.apply_rules(self._wifi.network, ready, can_connect):
            return
        if self._automation.paused:
            return
        mode = self._config.get("wifiMode")
        ssid = self._wifi.ssid
        if mode == "off" or not self._wifi_is_risky() or self._wifi_acted == ssid:
            return
        # signed out or not started it can only warn; it connects once the app is ready
        connect = mode == "connect" and can_connect
        if not connect and (self._wifi_warned == ssid or not ready and self._service.tunnel_exists()):
            return
        state = self._status["state"]
        if (state in ("connected", "connecting", "disconnecting")      # checked again once it is "disconnected"
                or state == "error" and self._status.get("reconnectAt") or self.connect_pending):
            return
        self._wifi_warned = ssid
        if ready:
            self._wifi_acted = ssid
        is_open = not self._wifi.security
        if connect:
            text = (tr("Du bist in einem offenen WLAN „{ssid}“. Das VPN wird verbunden.", ssid=ssid) if is_open
                    else tr("Du bist in einem unbekannten WLAN „{ssid}“. Das VPN wird verbunden.", ssid=ssid))
            self.notify(text, "wifi")
            self.autoconnect_if_wanted(force=True)
        else:
            text = (tr("Du bist in einem offenen WLAN „{ssid}“ ohne VPN-Schutz.", ssid=ssid) if is_open
                    else tr("Du bist in einem unbekannten WLAN „{ssid}“ ohne VPN-Schutz.", ssid=ssid))
            self.notify(text, "wifi")

    @Slot()
    def trustCurrentNetwork(self):
        ssid = self._wifi.ssid
        if ssid:
            trusted = list(self._config.get("trustedNetworks") or [])
            if ssid not in trusted:
                self._config.set("trustedNetworks", trusted + [ssid])
            trusted_open = self._config.get("trustedOpen")
            if not needs_password(self._wifi.security) and ssid not in trusted_open:
                self._config.set("trustedOpen", trusted_open + [ssid])
            self.appConfigChanged.emit()
            self.wifiChanged.emit()

    @Slot(str)
    def untrustNetwork(self, ssid):
        for key in ("trustedNetworks", "trustedOpen"):
            self._config.set(key, [n for n in self._config.get(key) if n != ssid])
        self.appConfigChanged.emit()
        self.wifiChanged.emit()
        if ssid == self._wifi.ssid:
            self._forget_wifi()
            self._check_wifi()

    # ---------- autostart, menu entry, shortcut ----------
    def _demo_refuses(self) -> bool:
        """The demo leaves autostart, menu, apvc, KRunner and the shortcut of the real app alone."""
        if self._account["demo"]:
            self.notify(tr("Im Demo-Modus nicht verfügbar."))
            self.systemChanged.emit()      # the switch falls back
        return self._account["demo"]

    def _set_desktop_entry(self, kind, on, failed_text):
        """failed_text: N_() text with an {error} field, shown when the change fails."""
        if self._demo_refuses():
            return
        try:
            desktop.set_enabled(kind, on)
        except OSError as exc:
            self.error(tr(failed_text, error=exc.strerror or exc))
        # always, so the switch falls back to the real state after a failure
        self.systemChanged.emit()

    @Slot(bool)
    def setAutostart(self, on):
        self._set_desktop_entry("autostart", on, N_("Der Autostart konnte nicht geändert werden: {error}"))

    @Slot(bool)
    def setMenuEntry(self, on):
        self._set_desktop_entry("menu", on, N_("Der Menüeintrag konnte nicht geändert werden: {error}"))

    @Slot(bool)
    def setShortcutEnabled(self, on):
        if self._demo_refuses():
            return
        self._config.set("shortcutEnabled", bool(on))
        if on:
            self._apply_shortcut()
        elif self._shortcut is not None:
            self._shortcut.unregister()
            self._shortcut_error = ""
        self.systemChanged.emit()

    @Slot(int, int)
    def setShortcutKey(self, key, modifiers):
        """key and modifiers as QML's KeyEvent gives them."""
        if key in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_Super_L,
                   Qt.Key_Super_R, 0, Qt.Key_unknown):
            return
        mods = int(modifiers) & MODIFIER_MASK
        if not mods & SHORTCUT_MODIFIERS:
            self._shortcut_error = tr("Nimm mindestens eine Taste wie Meta, Strg oder Alt dazu.")
            self.systemChanged.emit()
            return
        combo = mods | int(key)
        old = self._config.get("shortcut")
        if self._config.get("shortcutEnabled"):
            # Save only what is really registered: a combination that is taken
            # leaves the old one active, so the old one stays saved and shown.
            if not self._apply_shortcut(combo):
                if combo != old and self._shortcut is not None and self._shortcut.available:
                    self._shortcut_error = tr("{key} ist schon belegt. {old} bleibt aktiv.",
                                              key=key_text(combo), old=key_text(old))
                    self.systemChanged.emit()
                return
        else:
            self._shortcut_error = ""
        self._config.set("shortcut", combo)
        self.systemChanged.emit()

    def _apply_shortcut(self, combo=None, keep=False) -> bool:
        """Registers combo (default: the saved one). Returns whether it is active now.
        keep: takes over what KDE has stored, see GlobalShortcut.register()."""
        if combo is None:
            combo = self._config.get("shortcut")
        if self._shortcut is None:
            self._shortcut = GlobalShortcut(parent=self)
            self._shortcut.activated.connect(self.toggleConnection)
        active = self._shortcut.register(combo, keep)
        if active and takes_letters(active):    # KDE may still have it from an older version
            active = self._shortcut.register(combo)
        if not self._shortcut.available:
            self._shortcut_error = tr("KDEs Dienst für Tastenkürzel (kglobalaccel) läuft nicht.")
        elif active is None:
            self._shortcut_error = tr("{key} ist schon belegt.", key=key_text(combo))
        else:
            self._shortcut_error = ""
            if not active:                      # the key was removed in System Settings
                self._config.set("shortcutEnabled", False)
                self._shortcut.unregister()
            elif keep and active != combo:      # ... or changed there
                self._config.set("shortcut", active)
        self.systemChanged.emit()
        return bool(active)

    # ---------- pause and IP rotation ----------
    # The slots are for the window and the tray and show a refusal as a message;
    # the D-Bus interface uses .automation and passes the refusal on to the caller.
    @property
    def automation(self) -> Automation:
        return self._automation

    def _automate(self, action, *args):
        if self._vpn_ready():
            try:
                action(*args)
            except Failed as exc:
                self.notify(str(exc), "warning")

    @Slot(int)
    def pause(self, minutes):
        self._automate(self._automation.pause, minutes)

    @Slot()
    def resume(self):
        self._automate(self._automation.resume)

    @Slot()
    def endPause(self):
        if self._automation.paused:
            self.disconnect()       # it also helps a VPN that has not gone off yet

    @Slot()
    def rotateNow(self):
        self._automate(self._automation.rotate)

    # ---------- own server lists ----------
    @Slot(str, result=bool)
    def connectList(self, list_id, *, origin=""):
        """Returns False if no server of the list is free (or the list is gone)."""
        lst = next((l for l in self._config.get("serverLists") if l.get("id") == list_id), None)
        if lst is None or not self._vpn_ready():
            return False
        name = self.pick_server(lst["entries"])
        if not name:
            self.error(tr("Kein Server aus „{list}“ ist gerade frei.", list=lst['name']))
            return False
        self._connect(self._service.connect_server, name, origin=origin)
        return True

    @Slot("QVariantMap")
    def saveServerList(self, data):
        data = dict(data)
        entries = []
        for e in data.get("entries") or []:
            e = str(e).strip()
            e = e.upper()
            if e and e not in entries:
                entries.append(e)
        lists = list(self._config.get("serverLists"))
        list_id = data.get("id") or uuid.uuid4().hex[:8]
        item = {"id": list_id,
                "name": _free_name((data.get("name") or "").strip() or tr("Neue Liste"), list_id, lists),
                "icon": data.get("icon") or "view-list-details", "entries": entries}
        index = next((i for i, l in enumerate(lists) if l["id"] == item["id"]), None)
        if index is None:
            lists.append(item)
        else:
            lists[index] = item
        self._config.set("serverLists", lists)
        self.appConfigChanged.emit()

    @Slot(str)
    def deleteServerList(self, list_id):
        name = next((l["name"] for l in self._config.get("serverLists") if l["id"] == list_id), "")
        self._config.set("serverLists", [l for l in self._config.get("serverLists") if l["id"] != list_id])
        self._release_rules("list", list_id, name)

    # ---------- network rules ----------
    def _release_rules(self, action, target, name):
        """A profile or server list was deleted: its rules stay and connect to the
        fastest server, so that these networks do not lose the VPN unnoticed."""
        def released(rule):
            if rule["action"] == action and rule.get("target") == target:
                return {**rule, "action": "connect", "target": ""}
            return rule
        before = self._config.get("networkRules")
        rules = [released(r) for r in before]
        self._set_rules(rules)
        if rules != before:
            self.notify(tr("„{name}“ ist gelöscht. Die Netzwerkregeln damit verbinden jetzt mit dem "
                           "schnellsten Server.", name=name), "warning")

    def _set_rules(self, rules):
        """Stores the rules. If another one (or none any more) now decides for the
        current network, it acts at once; else what was done here stays."""
        before = self._automation.rule_for(self._wifi.network)
        self._config.set("networkRules", rules)
        self.appConfigChanged.emit()
        self.wifiChanged.emit()
        if self._automation.rule_for(self._wifi.network) != before:
            self._automation.network_changed()
            self._check_wifi()

    @Slot(str, str, str, str)
    def addNetworkRule(self, kind, name, action, target):
        if kind not in ("wifi", "ethernet", "mobile") or action not in RULE_ACTIONS:
            return
        name = name.strip()
        rules = [r for r in self._config.get("networkRules") if not (r["kind"] == kind and r["name"] == name)]
        rule = {"id": uuid.uuid4().hex[:8], "kind": kind, "name": name, "action": action, "target": target or ""}
        network = self._wifi.network or {}
        if network.get("open") and name in self._automation.names(network):
            rule["open"] = True
        self._set_rules(rules + [rule])

    @Slot(str)
    def deleteNetworkRule(self, rule_id):
        self._set_rules([r for r in self._config.get("networkRules") if r["id"] != rule_id])

    # ---------- event scripts ----------
    @Slot(str, str)
    def setScript(self, event, command):
        if event not in SCRIPT_EVENTS:
            return
        scripts = dict(self._config.get("scripts"))
        scripts[event] = command
        self._config.set("scripts", scripts)
        self.appConfigChanged.emit()

    @Slot(str)
    def testScript(self, event):
        self._automation.run_script(event, self._status, test=True)

    # ---------- latency ranking ----------
    @Slot()
    def measureLatency(self):
        if self._latency_state["running"] or not self._vpn_ready():
            return
        if self._status["state"] != "disconnected":
            self.notify(tr("Trenne zuerst das VPN: Im Tunnel liefe jeder Ping über den verbundenen Server."), "warning")
            return
        try:
            targets = self._service.latency_targets()
        except Exception as exc:  # pylint: disable=broad-except
            self.error(exc)
            return
        if not targets:
            self.notify(tr("Keine Server zum Messen gefunden."), "warning")
            return
        self._latency_cancel = cancel = threading.Event()
        self._latency_state = {"running": True, "progress": 0.0, "error": ""}
        self.latencyChanged.emit()
        network = (self._wifi.network or {}).get("name", "")
        ping_fn = getattr(self._service, "fake_ping", None)

        def progress(fraction):
            def apply():
                # in steps: the lists with the results follow each of them
                if not cancel.is_set() and fraction - self._latency_state["progress"] >= 0.05:
                    self._latency_state = {**self._latency_state, "progress": fraction}
                    self.latencyChanged.emit()
            self.post(apply)

        def work():
            kwargs = {"ping_fn": ping_fn} if ping_fn else {}
            results = measure(targets, progress=progress, cancelled=cancel.is_set, **kwargs)

            def done():
                if cancel.is_set():
                    return
                if not self._in_network(network):
                    self._latency_state = {"running": False, "progress": 0.0,
                                           "error": tr("Abgebrochen: Das Netzwerk hat sich geändert.")}
                elif not any(v is not None for v in results.values()):
                    self._latency_state = {"running": False, "progress": 0.0,
                                           "error": tr("Kein Server hat geantwortet. Ist das Internet gesperrt, etwa "
                                                       "durch den dauerhaften Kill Switch?")}
                else:
                    self._latency.update(results, targets, network)
                    self._latency_state = {"running": False, "progress": 1.0, "error": ""}
                    log.info("Latency measured: %d of %d servers answered",
                             sum(v is not None for v in results.values()), len(results))
                self.latencyChanged.emit()
            self.post(done)

        threading.Thread(target=work, name="latency", daemon=True).start()

    def _in_network(self, name) -> bool:
        """Whether this is the network called name; yes while one of them is not known."""
        current = (self._wifi.network or {}).get("name", "")
        return not name or not current or name == current

    def _ping_usable(self) -> bool:
        return self._latency.fresh and self._in_network(self._latency.network)

    def _check_ping_usable(self):
        if (self._latency.fresh, self._in_network(self._latency.network)) != self._ping_was:
            self.latencyChanged.emit()           # _get_latency() notes the new state

    @Slot()
    def clearLatency(self):
        self._latency.clear()
        self._end_ping_test()

    def _end_ping_test(self, reason=""):
        """At once: whatever its threads still deliver is dropped. Same for the speed test."""
        self._latency_cancel.set()
        self._latency_state = {"running": False, "progress": 0.0, "error": reason}
        self.latencyChanged.emit()

    def _end_measurements(self):
        """The VPN connection has changed: part of the numbers would belong to another one."""
        reason = tr("Abgebrochen: Die VPN-Verbindung hat sich geändert.")
        if self._latency_state["running"]:
            self._end_ping_test(reason)
        if self._speed["running"]:
            self._end_speed_test(reason)

    # ---------- speed test ----------
    @Slot()
    def runSpeedTest(self):
        if self._speed["running"]:
            return
        self._speed_cancel = cancel = threading.Event()
        self._speed = {**NO_SPEED, "running": True, "phase": "ping"}
        self.speedTestChanged.emit()
        st = dict(self._status)
        maybe_outside = self.split_in_use == "include"      # then the test may run outside the VPN
        run = getattr(self._service, "speedtest", None) or speedtest.run

        def progress(phase, mbit, fraction):
            def apply():
                if cancel.is_set():
                    return
                values = {"phase": phase, "current": round(mbit, 1), "fraction": fraction}
                if phase == "upload" and self._speed["phase"] == "download":
                    values["down"] = self._speed["current"]
                self._speed = {**self._speed, **values}
                self.speedTestChanged.emit()
            self.post(apply)

        def work():
            try:
                result, error = run(progress=progress, cancel=cancel), ""
            except speedtest.Cancelled:
                result, error = None, ""
            except Exception as exc:  # pylint: disable=broad-except
                log.warning("Speed test failed: %r", exc)
                result, error = None, tr("Der Test ist fehlgeschlagen: {error}", error=str(exc) or type(exc).__name__)

            def done():
                if cancel.is_set():
                    return
                cancel.set()         # a thread that still hangs has no more to say
                if result:
                    # the address the test server saw decides: the app may be let through all the same
                    seen = result.pop("ip", "") or ""
                    outside = maybe_outside and not leaktest.near(seen, st["ip"])
                    vpn = st["state"] == "connected" and not outside
                    if outside and st["state"] == "connected":
                        self.notify(tr("Split Tunneling „Nur diese“: Der Test lief außerhalb des VPN."),
                                    "warning")
                    self._history.add_speedtest({
                        "time": time.time(), **result, "vpn": vpn,
                        "server": st["server"] if vpn else "", "country": st["countryCode"] if vpn else "",
                        "protocol": st["protocol"] if vpn else ""})
                    log.info("Speed test: %.1f / %.1f Mbit/s, %.0f ms", result["down"], result["up"], result["ping"])
                self._speed = {**NO_SPEED, "error": error, **(result or {})}
                self.speedTestChanged.emit()
                self.statsChanged.emit()
            self.post(done)

        threading.Thread(target=work, name="speedtest", daemon=True).start()

    @Slot()
    def cancelSpeedTest(self):
        if self._speed["running"]:
            self._end_speed_test()

    def _end_speed_test(self, reason=""):
        self._speed_cancel.set()
        self._speed = {**NO_SPEED, "error": reason}
        self.speedTestChanged.emit()

    # ---------- details ----------
    @Slot(result="QVariantMap")
    def connectionDetails(self):
        """Entry address, port and the like of the current connection."""
        if self._status["state"] != "connected":
            return {}
        try:
            return self._service.connection_details() or {}
        except Exception as exc:  # pylint: disable=broad-except
            log.info("No connection details: %r", exc)
            return {}

    # ---------- diagnostics ----------
    def _mark_log(self):
        self._log_dirty = True      # any thread; the timer tells QML at most once a second

    def _flush_log(self):
        if self._log_dirty:
            self._log_dirty = False
            self.logChanged.emit()

    @Slot(bool, int, result=str)
    def logText(self, warnings_only, last):
        """The last entries of the log as they are, for the log view."""
        return self._log.text(logging.WARNING if warnings_only else logging.INFO, last=last)

    @Slot(bool)
    def copyLog(self, warnings_only):
        """The whole log, without what the problem report leaves out too."""
        self.copyText(diagnostics.log_for_sharing(self, logging.WARNING if warnings_only else logging.INFO))
        self.notify(tr("Protokoll kopiert."))

    @Slot(result=str)
    def reportText(self):
        return diagnostics.build_report(self)

    @Slot()
    def copyReport(self):
        self.copyText(self.reportText())
        self.notify(tr("Problembericht kopiert."))

    @Slot(str)
    def exportReport(self, url):
        from PySide6.QtCore import QUrl
        path = QUrl(url).toLocalFile() if url.startswith("file:") else url
        try:
            Path(path).write_text(diagnostics.build_report(self), encoding="utf-8")
        except OSError as exc:
            self.error(tr("Konnte nicht speichern: {error}", error=exc.strerror or exc))
            return
        self.notify(tr("Problembericht gespeichert: {path}", path=path))

    @Slot(str)
    def copyText(self, text):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(text)

    # ---------- KRunner and command line ----------
    @Slot(bool)
    def setKrunner(self, on):
        self._set_desktop_entry("krunner", on, N_("Der KRunner-Eintrag konnte nicht geändert werden: {error}"))
        if self._dbus is not None:
            self._dbus.krunner_changed()

    @Slot(bool)
    def setCli(self, on):
        self._set_desktop_entry("cli", on, N_("Der Befehl apvc konnte nicht geändert werden: {error}"))

    @Slot()
    def retryNow(self):
        """Skips the wait before the next automatic reconnection attempt."""
        if self._vpn_ready():
            self._service.retry_now()

    @Slot()
    def simulateDrop(self):
        """Demo mode only: pretends the VPN connection dropped."""
        if hasattr(self._service, "simulate_drop"):
            self._service.simulate_drop()

    @Slot(str, result=str)
    def servers(self, code):
        """The servers of a country as JSON: handed over one by one, thousands of them stop the window."""
        return json.dumps(self._service.servers_for(code))

    @Slot(str, "QVariant")
    def setSetting(self, key, value):
        value = _from_js(value)
        if self._account["phase"] != "ready" and not (key == "killSwitch" and not int(value or 0)):
            self.settingsChanged.emit()     # the switch falls back
            return
        if key == "killSwitch" and int(value or 0) and not self._settings.get("killSwitch") \
                and self._status["state"] != "disconnected":
            # Proton prepares the block, with the way around it for WireGuard's own packets, only while connecting
            self.settingsChanged.emit()
            self.notify(tr("Trenne zuerst, dann lässt sich der Kill Switch einschalten."), "warning")
            return
        self._service.save_setting(key, value)

    @Slot()
    def refreshSettings(self):
        """The window comes up: Proton's own app may have changed the settings it shares with this one."""
        if self._account["phase"] == "ready":
            self._service.refresh_settings()

    @Slot(str, "QVariant")
    def setAppConfig(self, key, value):
        value = _from_js(value)
        self._config.set(key, value)
        self.appConfigChanged.emit()
        if key in ("wifiMode", "wifiScope"):
            self._forget_wifi()
            self.wifiChanged.emit()
            self._check_wifi()

    @Slot(str)
    def toggleFavorite(self, code):
        self._config.toggle_favorite(code)
        self.favoritesChanged.emit()

    @Slot()
    def requestShowWindow(self):
        self.showWindowRequested.emit()

    def may_auto_connect(self, instead=False) -> bool:
        """Start-up, network rules and WLAN protection can all ask to connect
        within the same moment: only the first one may.
        instead: replaces the other one, which was meant for another network."""
        return self._account["phase"] == "ready" and (instead or not self.connect_pending)

    def autoconnect_if_wanted(self, force=False, fastest=False) -> bool:
        """force: connect even without "connect on start" (rules, WLAN protection).
        fastest: the fastest server, as the connect button; else the last country
        that has a server for this account right now.
        Returns True if it started a connection."""
        if not force:
            if not self._config.get("connectOnStart"):
                return False
            if not self._wifi.online:
                self._start_connect_waiting = True
                return False
            # start-up: a network rule for the network in use decides instead,
            # "do nothing" too (a network where the user wants no VPN)
            if self._automation.rule_for(self._wifi.network) is not None:
                return False
        if self._status["state"] not in ("disconnected", "error") or self._automation.paused:
            return False
        if not self.may_auto_connect():
            return False
        country = "" if fastest else next((c for c in self._config.get("recents") if self.pick_server([c])), "")
        name = self._ranked([country] if country else [])
        if name:
            self._connect(self._service.connect_server, name, origin="auto")
        elif country:
            self._connect(self._service.connect_country, country, origin="auto")
        else:
            self._connect(self._service.connect_fastest, origin="auto")
        return True

    def lost_before_start(self):
        """The last connection ended while the app was not running, and Proton's block is
        still up. One of them deals with it, in this order: the network's rule, the WLAN
        protection (both have had their turn by now), "connect on start", the reconnection."""
        self._lost_waiting = not self._wifi.online
        if self._lost_waiting or self._status["state"] != "error" or self.connect_pending:
            return
        rule = self._automation.rule_for(self._wifi.network)
        if rule is not None:
            if rule["action"] == "none":
                self.disconnect_by_rule()    # no VPN wanted here: only the block goes
        elif self._config.get("connectOnStart"):
            self.autoconnect_if_wanted()
        elif self._config.get("autoReconnect"):
            self._connect(self._service.restore_lost, origin="auto")
        else:
            self.notify(tr("Die letzte VPN-Verbindung ist abgebrochen. Verbinde neu oder trenne, damit das "
                           "Internet wieder geht."), "warning")

    # ---------- quitting ----------
    @Slot(result=bool)
    def quitLeavesBlock(self):
        """Whether the kill switch would go on blocking the internet without the app."""
        kill_switch, state = int(self._settings.get("killSwitchInForce") or 0), self._status["state"]
        on_the_way = state == "connecting" or not self._ending and (state == "disconnecting" or self.connect_pending)
        return bool(kill_switch and (on_the_way or state == "error")
                    or kill_switch == 2 and state in ("disconnecting", "disconnected"))

    @Slot()
    def requestQuit(self):
        """Quits, but asks first when the internet would stay blocked."""
        if self.quitLeavesBlock():
            self.showWindowRequested.emit()
            self.quitQuestion.emit()
        else:
            self.quitRequested.emit()

    @Slot(bool)
    def quit(self, disconnect):
        """The answer to quitQuestion."""
        if disconnect:
            self._service.disconnect()       # the service finishes it before it stops
        self.quitRequested.emit()

    def shutdown(self):
        self._traffic_timer.stop()
        self._stats_timer.stop()
        self._log_timer.stop()
        self._log.listener = None
        self._latency_cancel.set()
        self._speed_cancel.set()
        self._automation.shutdown()
        if self._shortcut is not None:
            self._shortcut.deactivate()
        if self._dbus is not None:
            self._dbus.stop()
        self._wifi.stop()
        self._netshield_log.save()
        try:
            self._history.close()
        finally:
            self._service.shutdown()

    # ---------- traffic ----------
    def _refresh_stats(self):
        moved = booted_at() - self._booted_at
        if abs(moved) > 2:       # the clock was corrected: the connection is as old as before
            self._booted_at += moved
            self.update_status(since=int(self._status["since"] + moved * 1000))
        self.statsChanged.emit()

    def _sample_traffic(self):
        rx, tx = self._service.read_traffic()
        now = time.monotonic()
        if rx is None:
            return
        if self._last_bytes:
            t0, rx0, tx0 = self._last_bytes
            dt = max(now - t0, 0.001)
            self._traffic = {"rx": max(rx - rx0, 0) / dt, "tx": max(tx - tx0, 0) / dt,
                             "rxTotal": rx, "txTotal": tx}
            self._rates.append((self._traffic["rx"], self._traffic["tx"]))
            self._history.traffic(rx, tx)
            self.trafficChanged.emit()
        self._last_bytes = (now, rx, tx)


def _describe_error(exc: BaseException) -> str:
    if wallet.is_closed(exc):
        return tr(wallet.CLOSED)
    name = type(exc).__name__
    text = str(exc).strip()
    known = {
        "ServerNotFoundError": N_("Kein passender Server verfügbar."),
        "ProtonAPINotReachable": N_("Proton ist gerade nicht erreichbar. Prüfe deine Internetverbindung."),
        "ProtonAPINotAvailable": N_("Proton ist gerade nicht erreichbar. Versuch es gleich noch einmal."),
        "ProtonAPIAuthenticationNeeded": SESSION_ENDED,
        "VPNConnectionFoundAtLogout": N_("Trenne zuerst die VPN-Verbindung."),
    }
    if name in known:
        return tr(known[name])
    return f"{text or name}"
