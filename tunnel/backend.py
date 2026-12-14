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
import random
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, Property, QThread, QTimer, Signal, Slot, Qt
from PySide6.QtQml import QJSValue

from . import desktop, diagnostics, i18n, leaktest, protocols, speedtest
from .countries import country_name, sort_key
from .automation import Automation
from .config import DEFAULTS, SCRIPT_EVENTS, RULE_ACTIONS, AppConfig
from .history import History
from .i18n import tr, N_
from .latency import LatencyStore, measure
from .shortcut import GlobalShortcut, key_text
from .wifi import WifiWatcher

log = logging.getLogger(__name__)

ASSETS = Path(__file__).parent / "assets"

# Qt::KeyboardModifier values (Shift, Control, Alt, Meta). Written out because
# PySide6's flag enums cannot be turned into int with int().
MODIFIER_MASK = 0x02000000 | 0x04000000 | 0x08000000 | 0x10000000

DEFAULT_STATUS = {
    "state": "disconnected",       # disconnected | connecting | connected | disconnecting | error
    "server": "", "countryCode": "", "countryName": "", "city": "",
    "ip": "", "load": -1, "protocol": "", "since": 0,
    "lat": 0.0, "lon": 0.0, "entryCode": "", "entryName": "", "entryLat": 0.0, "entryLon": 0.0, "features": [], "forwardedPort": 0, "error": "",
    "errorSource": "",             # untranslated text of "error", to translate it again
    # automatic reconnection: attempt number and time of the next attempt (epoch ms, 0 = none)
    "reconnectAttempt": 0, "reconnectAt": 0,
    # paused by the user: time of the automatic reconnection (epoch ms, 0 = not paused)
    "pausedUntil": 0,
}

TRAFFIC_SAMPLES = 90       # seconds of throughput kept for the live graph

DEFAULT_ACCOUNT = {
    "phase": "starting",           # starting | login | twofa | loading | ready | error
    "name": "", "plan": "", "tier": 0, "busy": False, "loginError": "",
    "loadError": "",               # why startup failed (phase "error")
    "homeIp": "", "homeCountry": "", "homeCountryCode": "", "homeIsp": "", "homeLat": 51.0, "homeLon": 10.0,
    "demo": False,
}


def _from_js(value):
    """A JavaScript array passed as "QVariant" arrives as QJSValue (PySide6 6.x),
    not as a list: the DNS server list, for one."""
    return value.toVariant() if isinstance(value, QJSValue) else value


class Backend(QObject):
    statusChanged = Signal()
    accountChanged = Signal()
    countriesChanged = Signal()
    settingsChanged = Signal()
    trafficChanged = Signal()
    favoritesChanged = Signal()
    appConfigChanged = Signal()
    message = Signal(str, str)     # kind (info|warning|error), text
    showWindowRequested = Signal()
    statsChanged = Signal()
    wifiChanged = Signal()
    leakTestChanged = Signal()
    netshieldChanged = Signal()
    splitTunnelingChanged = Signal()
    systemChanged = Signal()
    latencyChanged = Signal()
    speedTestChanged = Signal()
    logChanged = Signal()
    languageChanged = Signal()

    _invoke = Signal(object)

    def __init__(self, service, config: AppConfig = None, history: History = None,
                 latency: LatencyStore = None, parent=None):
        super().__init__(parent)
        self._service = service
        self._config = config or AppConfig()
        self._history = history or History()
        self._latency = latency if latency is not None else LatencyStore()
        self._latency_state = {"running": False, "progress": 0.0, "error": ""}
        # measurements go stale after a day; checked each minute (a one-shot
        # timer would stand still while the computer sleeps)
        self._latency_was_fresh = self._latency.fresh
        self._latency_age_timer = QTimer(self)
        self._latency_age_timer.setInterval(60_000)
        self._latency_age_timer.timeout.connect(self._check_latency_age)
        self._latency_age_timer.start()
        self._latency_cancel = threading.Event()
        self._speed = {"running": False, "phase": "", "current": 0.0, "fraction": 0.0, "error": "",
                       "ping": 0.0, "down": 0.0, "up": 0.0}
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
        self._leak = {"running": False, "checks": [], "time": 0, "error": ""}
        self._leak_gen = 0            # results of an older generation are stale
        self._autoconnect_pending = False   # a connection the app started by itself is on its way
        self._autoconnect_timer = QTimer(self)
        self._autoconnect_timer.setSingleShot(True)
        self._autoconnect_timer.setInterval(5000)
        self._autoconnect_timer.timeout.connect(self._clear_autoconnect_pending)
        self._netshield = {"available": False, "error": "", "ads": 0, "trackers": 0, "malware": 0, "savedBytes": 0}
        self._split = {"available": False, "enabled": False, "mode": "exclude", "apps": [], "ipRanges": []}
        self._shortcut = None
        self._shortcut_error = ""
        self._wifi_acted = None       # SSID the WLAN protection already reacted to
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
        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(30000)
        self._stats_timer.timeout.connect(self.statsChanged.emit)

        self._wifi = WifiWatcher(self)
        self._wifi.changed.connect(self._on_wifi_changed)
        self._last_network = None
        self._last_ssid = ""
        self._start_connect_waiting = False   # "connect on start" waits for the first network poll
        self.accountChanged.connect(self._check_wifi)
        self._automation = Automation(self, self)

        service.attach(self)

    def start_system_integration(self, shortcut: bool = True):
        """WiFi watcher and global shortcut; not used by the screenshot tool."""
        self._wifi.start()
        if shortcut and self._config.get("shortcutEnabled"):
            self._apply_shortcut()
        from .dbus_api import DBusApi
        self._dbus = DBusApi(self)
        self._dbus.start()
        desktop.refresh_installed()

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
    def update_status(self, **values):
        if "error" in values and "errorSource" not in values:
            values["errorSource"] = ""     # a text without source is not translated again
        def apply():
            old = self._status
            before = self._status["state"]
            if values.get("state") == "connected" and before != "connected" and not values.get("since"):
                values["since"] = int(time.time() * 1000)
            if values.get("state") in ("disconnected", "error"):
                values.setdefault("since", 0)
            self._status = {**self._status, **values}
            after = self._status["state"]
            if after == "connected" and (before != "connected" or values.get("server")
                                         and values["server"] != self._history_server):
                st = self._status
                self._history.begin(st["server"], st["countryCode"], st["countryName"], st["protocol"])
                self._history_server = st["server"]
                self._stats_timer.start()
                self.statsChanged.emit()
            elif after != "connected" and before == "connected":
                self._history.end()
                self._history_server = ""
                self._stats_timer.stop()
                self.statsChanged.emit()
                self._netshield = {**self._netshield, "available": False, "ads": 0, "trackers": 0,
                                   "malware": 0, "savedBytes": 0}
                self.netshieldChanged.emit()
            if "state" in values:
                self._autoconnect_pending = False
                self._autoconnect_timer.stop()
            if (after == "connected") != (before == "connected") and (self._leak["checks"] or self._leak["running"]):
                # results (also those of a test still running) describe the
                # previous state; don't show them as current
                self._leak_gen += 1
                self._leak = {"running": False, "checks": [], "time": 0, "error": ""}
                self.leakTestChanged.emit()
            if after in ("disconnected", "error") and before not in ("disconnected", "error"):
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
            self._automation.on_status(old, self._status)
            if self._dbus is not None and (after != before or values.get("server") or "pausedUntil" in values):
                self._dbus.status_changed()
        self.post(apply)

    def update_account(self, **values):
        def apply():
            self._account = {**self._account, **values}
            self.accountChanged.emit()
        self.post(apply)

    def fail_start(self, exc_or_text):
        """Startup or loading failed: the waiting page offers to retry or to log out."""
        text = exc_or_text if isinstance(exc_or_text, str) else _describe_error(exc_or_text)
        self.update_account(phase="error", busy=False, loadError=text)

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
            self._settings = {**self._settings, **new}
            self.settingsChanged.emit()
        self.post(apply)

    @property
    def leak_generation(self) -> int:
        """Services read this when a leak test starts and pass it back with the result."""
        return self._leak_gen

    def update_leak_test(self, checks: list, error: str = "", token=None):
        def apply():
            if token is not None and token != self._leak_gen:
                return     # the connection changed while the test ran
            self._leak = {"running": False, "checks": checks, "time": int(time.time() * 1000), "error": error}
            self.leakTestChanged.emit()
        self.post(apply)

    def update_netshield(self, **values):
        def apply():
            self._netshield = {**self._netshield, **values}
            self.netshieldChanged.emit()
        self.post(apply)

    def update_split_tunneling(self, values: dict):
        def apply():
            self._split = {**self._split, **values}
            self.splitTunnelingChanged.emit()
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
                 "wifiMode", "wifiScope", "trustedNetworks", "netshieldStats",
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
            self.accountChanged.emit()
        if self._status.get("protocolId"):
            self._status = {**self._status, "protocol": protocols.label(self._status["protocolId"],
                                                                        self._status.get("protocol", ""))}
        if self._settings.get("protocols"):
            self._settings = {**self._settings, "protocols": protocols.relabel(self._settings["protocols"])}
            self.settingsChanged.emit()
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
        trusted = ssid in (self._config.get("trustedNetworks") or [])
        network = self._wifi.network or {}
        rule = self._automation.rule_for(self._wifi.network)
        return {"ssid": ssid, "security": security, "open": bool(ssid) and not security,
                "trusted": trusted, "risky": self._wifi_is_risky() and rule is None,
                "network": network, "rule": rule or {}}

    def _get_server_lists(self):
        return list(self._config.get("serverLists"))

    def _get_latency(self):
        store = self._latency
        self._latency_was_fresh = store.fresh
        return {**self._latency_state, "time": int(store.time * 1000), "fresh": store.fresh,
                "network": store.network, "countries": store.countries,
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

    def _get_split(self):
        return self._split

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
            "cliScript": str(desktop.CLI_SCRIPT),
            "dbus": bool(self._dbus is not None and self._dbus.owned),
        }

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
    language = Property(str, _get_language, notify=languageChanged)
    profiles = Property("QVariantList", _get_profiles, notify=appConfigChanged)
    stats = Property("QVariantMap", _get_stats, notify=statsChanged)
    wifi = Property("QVariantMap", _get_wifi, notify=wifiChanged)
    leakTest = Property("QVariantMap", _get_leak, notify=leakTestChanged)
    netshield = Property("QVariantMap", _get_netshield, notify=netshieldChanged)
    splitTunneling = Property("QVariantMap", _get_split, notify=splitTunnelingChanged)
    system = Property("QVariantMap", _get_system, notify=systemChanged)
    serverLists = Property("QVariantList", _get_server_lists, notify=appConfigChanged)
    latency = Property("QVariantMap", _get_latency, notify=latencyChanged)
    speedTest = Property("QVariantMap", _get_speed, notify=speedTestChanged)
    trafficHistory = Property("QVariantList", _get_rates, notify=trafficChanged)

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

    # ---------- actions from QML ----------
    @Slot(str, str)
    def login(self, username, password):
        if not username.strip() or not password:
            self.update_account(loginError=tr("Gib Benutzername und Passwort ein."))
            return
        self.update_account(busy=True, loginError="")
        self._service.login(username.strip(), password)

    @Slot(str)
    def submitTwoFactor(self, code):
        code = code.strip().replace(" ", "")
        if not code:
            self.update_account(loginError=tr("Gib den Code aus deiner Authenticator-App ein."))
            return
        self.update_account(busy=True, loginError="")
        self._service.submit_2fa(code)

    @Slot()
    def cancelLogin(self):
        self.update_account(phase="login", busy=False, loginError="")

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
        # A deliberate disconnect: the WLAN protection must not connect again right away.
        self._wifi_acted = self._wifi.ssid
        self._service.disconnect()

    def disconnect_for_pause(self):
        self._user_disconnect()

    def _ranked(self, entries) -> str:
        """With "Fastest by measured ping" and fresh measurements: the best
        server by ping plus load, else "" (Proton's own choice is used)."""
        if self._config.get("fastestBy") != "latency" or not self._latency.fresh:
            return ""
        try:
            best = self._latency.best(self._service.candidates(entries))
        except Exception as exc:  # pylint: disable=broad-except
            log.info("No candidates for %s: %r", entries, exc)
            return ""
        return best["name"] if best else ""

    def pick_server(self, entries, exclude="", secure_core=False, feature="", spread=False) -> str:
        """Best server for entries (country codes and server names; [] = all):
        by ping plus load when measured and wanted, else by Proton's score.
        spread: one of the three best, so repeated picks differ."""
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
        if (self._config.get("fastestBy") == "latency" and self._latency.fresh and measured
                and not secure_core):
            ordered = sorted(measured, key=lambda c: rank(servers[c["name"]], c.get("load", 0)))
        else:
            ordered = sorted(cands, key=lambda c: c.get("score", c.get("load", 0)))
        return (random.choice(ordered[:3]) if spread else ordered[0])["name"]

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

    def connect_server_quietly(self, name):
        if self._account["phase"] == "ready":
            self._service.connect_server(name)

    @Slot()
    def quickConnect(self):
        if self._vpn_ready():
            name = self._ranked([])
            if name:
                self._service.connect_server(name)
            else:
                self._service.connect_fastest()

    @Slot(str)
    def connectCountry(self, code):
        if self._vpn_ready():
            name = self._ranked([code])
            if name:
                self._service.connect_server(name)
            else:
                self._service.connect_country(code)

    @Slot(str)
    def connectServer(self, name):
        if self._vpn_ready():
            self._service.connect_server(name)

    @Slot()
    def disconnect(self):
        if self._automation.paused and self._status["state"] == "disconnected":
            self._automation.end_pause()
            return
        if self._vpn_ready():
            self._user_disconnect()

    @Slot()
    def toggleConnection(self):
        """Global shortcut: connect when unprotected, disconnect otherwise."""
        if not self._vpn_ready():
            return
        if self._automation.paused and self._status["state"] == "disconnected":
            self._automation.resume()        # back to the paused server, not the fastest one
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
            self._service.connect_best(code, feature, secure_core)

    # ---------- profiles ----------
    @Slot(str)
    def connectProfile(self, profile_id):
        profile = next((p for p in self._get_profiles() if p.get("id") == profile_id), None)
        if profile is None or not self._vpn_ready():
            return
        self._service.connect_profile(dict(profile))

    @Slot("QVariantMap")
    def saveProfile(self, profile):
        profile = dict(profile)
        if not profile.get("id"):
            profile["id"] = uuid.uuid4().hex[:8]
        profile["name"] = (profile.get("name") or "").strip() or tr("Neues Profil")
        # a built-in profile comes with its name translated: keep the source name,
        # so it stays translated in other languages
        source = next((p["name"] for p in DEFAULTS["profiles"] if p.get("id") == profile["id"]), None)
        if source is not None and profile["name"] in (tr(source), source):
            profile["name"] = source
        self._config.save_profile(profile)
        self.appConfigChanged.emit()

    @Slot(str)
    def deleteProfile(self, profile_id):
        self._config.delete_profile(profile_id)
        rules = self._config.get("networkRules") or []
        kept = [r for r in rules if not (r.get("action") == "profile" and r.get("target") == profile_id)]
        if len(kept) != len(rules):
            self._config.set("networkRules", kept)
            self.wifiChanged.emit()
        self.appConfigChanged.emit()

    # ---------- split tunneling ----------
    @Slot("QVariantMap")
    def setSplitTunneling(self, values):
        if self._account["phase"] != "ready":
            return
        values = dict(values)
        if "ipRanges" in values:
            values["ipRanges"] = [r.strip() for r in values["ipRanges"] if r.strip()]
        self._split = {**self._split, **values}
        self.splitTunnelingChanged.emit()
        self._service.save_split_tunneling(values)

    @Slot(str, result=str)
    def checkIpRange(self, text):
        """Returns an error text, or "" if text is a valid IPv4/IPv6 address or network."""
        import ipaddress
        try:
            ipaddress.ip_network(text.strip(), strict=False)
            return ""
        except ValueError:
            return tr("Keine gültige Adresse. Beispiel: 192.168.1.0/24")

    @Slot(str, result=str)
    def checkDnsServer(self, text):
        """Returns an error text, or "" if text is a single IPv4/IPv6 address."""
        import ipaddress
        try:
            ipaddress.ip_address(text.strip())
            return ""
        except ValueError:
            return tr("Keine gültige IP-Adresse. Beispiel: 9.9.9.9 oder 2620:fe::fe")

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
        self.leakTestChanged.emit()
        self._service.run_leak_test()

    # ---------- NetShield counter ----------
    @Slot(bool)
    def setNetshieldStats(self, on):
        self._config.set("netshieldStats", bool(on))
        self.appConfigChanged.emit()
        self._service.refresh_stats_now()

    # ---------- history ----------
    @Slot()
    def clearHistory(self):
        running = self._status["state"] == "connected"
        self._history.clear()
        if running:
            st = self._status
            self._history.begin(st["server"], st["countryCode"], st["countryName"], st["protocol"])
        self.statsChanged.emit()
        self.speedTestChanged.emit()     # the speed test results are gone too

    # ---------- WLAN protection ----------
    def _wifi_is_risky(self) -> bool:
        ssid = self._wifi.ssid
        if not ssid or ssid in (self._config.get("trustedNetworks") or []):
            return False
        if not self._wifi.security:
            return True
        return self._config.get("wifiScope") == "untrusted"

    def set_fake_wifi(self, ssid, security):
        self._wifi.set_fake(ssid, security)

    def _on_wifi_changed(self):
        network = self._wifi.network
        key = (network or {}).get("kind"), (network or {}).get("name")
        if key != self._last_network:
            self._last_network = key
            self._automation.network_changed()
            log.info("Network now: %s", key[0] or "none")
        # a deliberate disconnect holds for this WLAN; only another WLAN (or none)
        # lets the WLAN protection act again
        if self._wifi.ssid != self._last_ssid:
            self._last_ssid = self._wifi.ssid
            self._wifi_acted = None
        self.wifiChanged.emit()
        self._check_wifi()
        if self._start_connect_waiting:
            self._start_connect_waiting = False
            self.autoconnect_if_wanted()     # now that the rules can see the network

    def _check_wifi(self):
        # network rules first; a network with a rule is left to the rule
        if self._automation.apply_rules(self._wifi.network, self._account["phase"] == "ready"):
            return
        if self._automation.paused:
            return
        mode = self._config.get("wifiMode")
        ssid = self._wifi.ssid
        if (mode == "off" or not self._wifi_is_risky() or self._account["phase"] != "ready"
                or self._wifi_acted == ssid):
            return
        state = self._status["state"]
        if state in ("connected", "connecting") or (state == "error" and self._status.get("reconnectAt")):
            return
        if state == "disconnecting":
            return     # checked again once the state is "disconnected"
        self._wifi_acted = ssid
        is_open = not self._wifi.security
        if mode == "connect":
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
            self.appConfigChanged.emit()
            self.wifiChanged.emit()

    @Slot(str)
    def untrustNetwork(self, ssid):
        self._config.set("trustedNetworks", [n for n in self._config.get("trustedNetworks") or [] if n != ssid])
        self.appConfigChanged.emit()
        self.wifiChanged.emit()

    # ---------- autostart, menu entry, shortcut ----------
    def _set_desktop_entry(self, kind, on, failed_text):
        """failed_text: N_() text with an {error} field, shown when the change fails."""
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
        if not mods:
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

    def _apply_shortcut(self, combo=None) -> bool:
        """Registers combo (default: the saved one). Returns whether it is active now."""
        if combo is None:
            combo = self._config.get("shortcut")
        if self._shortcut is None:
            self._shortcut = GlobalShortcut(parent=self)
            self._shortcut.activated.connect(self.toggleConnection)
        ok = False
        if not self._shortcut.available:
            self._shortcut_error = tr("KDEs Kurzbefehl-Dienst (kglobalaccel) läuft nicht.")
        elif not self._shortcut.register(combo):
            self._shortcut_error = tr("{key} ist schon belegt.", key=key_text(combo))
        else:
            self._shortcut_error = ""
            ok = True
        self.systemChanged.emit()
        return ok

    # ---------- pause and IP rotation ----------
    @Slot(int, result=str)
    def pause(self, minutes):
        if not self._vpn_ready():
            return tr("Die App ist noch nicht bereit.")
        return self._automation.pause(minutes)

    @Slot(result=str)
    def resume(self):
        if not self._vpn_ready():
            return tr("Die App ist noch nicht bereit.")
        return self._automation.resume()

    @Slot()
    def endPause(self):
        self._automation.end_pause()

    @Slot(result=str)
    def rotateNow(self):
        if not self._vpn_ready():
            return tr("Die App ist noch nicht bereit.")
        return self._automation.rotate()

    # ---------- own server lists ----------
    @Slot(str)
    def connectList(self, list_id):
        lst = next((l for l in self._config.get("serverLists") if l.get("id") == list_id), None)
        if lst is None or not self._vpn_ready():
            return
        name = self.pick_server(lst["entries"])
        if not name:
            self.error(tr("Kein Server aus „{list}“ ist gerade frei.", list=lst['name']))
            return
        self._service.connect_server(name)

    @Slot("QVariantMap")
    def saveServerList(self, data):
        data = dict(data)
        entries = []
        for e in data.get("entries") or []:
            e = str(e).strip()
            e = e.upper()
            if e and e not in entries:
                entries.append(e)
        item = {"id": data.get("id") or uuid.uuid4().hex[:8],
                "name": (data.get("name") or "").strip() or tr("Neue Liste"),
                "icon": data.get("icon") or "view-list-details", "entries": entries}
        lists = list(self._config.get("serverLists"))
        index = next((i for i, l in enumerate(lists) if l["id"] == item["id"]), None)
        if index is None:
            lists.append(item)
        else:
            lists[index] = item
        self._config.set("serverLists", lists)
        self.appConfigChanged.emit()

    @Slot(str)
    def deleteServerList(self, list_id):
        self._config.set("serverLists", [l for l in self._config.get("serverLists") if l["id"] != list_id])
        self._config.set("networkRules", [r for r in self._config.get("networkRules")
                                          if not (r["action"] == "list" and r.get("target") == list_id)])
        self.appConfigChanged.emit()
        self.wifiChanged.emit()

    # ---------- network rules ----------
    @Slot(str, str, str, str)
    def addNetworkRule(self, kind, name, action, target):
        if kind not in ("wifi", "ethernet", "mobile") or action not in RULE_ACTIONS:
            return
        rules = [r for r in self._config.get("networkRules") if not (r["kind"] == kind and r["name"] == name)]
        rule_id = uuid.uuid4().hex[:8]
        rules.append({"id": rule_id, "kind": kind, "name": name, "action": action, "target": target or ""})
        self._config.set("networkRules", rules)
        self.appConfigChanged.emit()
        self.wifiChanged.emit()
        # a new rule that decides for the current network acts now; one for
        # another network leaves the rule already carried out here alone
        current = self._automation.rule_for(self._wifi.network)
        if current is not None and current["id"] == rule_id:
            self._automation.network_changed()
            self._check_wifi()

    @Slot(str)
    def deleteNetworkRule(self, rule_id):
        self._config.set("networkRules", [r for r in self._config.get("networkRules") if r["id"] != rule_id])
        self.appConfigChanged.emit()
        self.wifiChanged.emit()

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
        self._automation.run_script(event, {**self._status, "state": self._status["state"]}, test=True)

    # ---------- latency ranking ----------
    @Slot()
    def measureLatency(self):
        if self._latency_state["running"] or not self._vpn_ready():
            return
        if self._status["state"] != "disconnected":
            self.notify(tr("Trenne zuerst das VPN: im Tunnel liefe jeder Ping über den verbundenen Server."), "warning")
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
                if self._latency_state["running"]:
                    self._latency_state = {**self._latency_state, "progress": fraction}
                    self.latencyChanged.emit()
            self.post(apply)

        def work():
            kwargs = {"ping_fn": ping_fn} if ping_fn else {}
            results = measure(targets, progress=progress, cancelled=cancel.is_set, **kwargs)

            def done():
                if cancel.is_set():
                    self._latency_state = {"running": False, "progress": 0.0, "error": ""}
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

    def _check_latency_age(self):
        fresh = self._latency.fresh
        if fresh != self._latency_was_fresh:
            self._latency_was_fresh = fresh
            self.latencyChanged.emit()

    @Slot()
    def clearLatency(self):
        self._latency_cancel.set()
        self._latency.clear()
        self._latency_state = {"running": False, "progress": 0.0, "error": ""}
        self.latencyChanged.emit()

    # ---------- speed test ----------
    @Slot()
    def runSpeedTest(self):
        if self._speed["running"]:
            return
        self._speed_cancel = cancel = threading.Event()
        self._speed = {"running": True, "phase": "ping", "current": 0.0, "fraction": 0.0, "error": "",
                       "ping": 0.0, "down": 0.0, "up": 0.0}
        self.speedTestChanged.emit()
        st = dict(self._status)
        # with split tunneling "only these apps" the test may run outside the VPN
        maybe_outside = leaktest.app_outside_tunnel(dict(self._split), int(self._settings.get("killSwitch", 0) or 0))
        run = getattr(self._service, "speedtest", None) or speedtest.run

        def progress(phase, mbit, fraction):
            def apply():
                if not self._speed["running"]:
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
                if result:
                    # the address the test server saw decides; a changed split
                    # tunneling setting may not apply to the running connection yet
                    seen = result.pop("ip", "") or ""
                    outside = maybe_outside and not (seen and seen == st.get("ip"))
                    vpn = st["state"] == "connected" and not outside
                    if outside and st["state"] == "connected":
                        self.notify(tr("Split Tunneling „Nur diese“: Der Test lief außerhalb des VPN."),
                                    "warning")
                    self._history.add_speedtest({
                        "time": time.time(), **result, "vpn": vpn,
                        "server": st["server"] if vpn else "", "country": st["countryCode"] if vpn else "",
                        "protocol": st["protocol"] if vpn else ""})
                    log.info("Speed test: %.1f / %.1f Mbit/s, %.0f ms", result["down"], result["up"], result["ping"])
                self._speed = {"running": False, "phase": "", "current": 0.0, "fraction": 0.0, "error": error,
                               **(result or {"ping": 0.0, "down": 0.0, "up": 0.0})}
                self.speedTestChanged.emit()
                self.statsChanged.emit()
            self.post(done)

        threading.Thread(target=work, name="speedtest", daemon=True).start()

    @Slot()
    def cancelSpeedTest(self):
        self._speed_cancel.set()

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

    @Slot(bool, result=str)
    def logText(self, warnings_only):
        return self._log.text(logging.WARNING if warnings_only else logging.INFO)

    @Slot(result=str)
    def reportText(self):
        return diagnostics.build_report(self)

    @Slot(str, result=str)
    def exportReport(self, url):
        """Writes the problem report; returns an error text or ""."""
        from PySide6.QtCore import QUrl
        path = QUrl(url).toLocalFile() if url.startswith("file:") else url
        try:
            Path(path).write_text(diagnostics.build_report(self), encoding="utf-8")
        except OSError as exc:
            return tr("Konnte nicht speichern: {error}", error=exc.strerror or exc)
        self.notify(tr("Problembericht gespeichert: {path}", path=path))
        return ""

    @Slot(str)
    def copyText(self, text):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(text)

    # ---------- KRunner and command line ----------
    @Slot(bool)
    def setKrunner(self, on):
        self._set_desktop_entry("krunner", on, N_("Der KRunner-Eintrag konnte nicht geändert werden: {error}"))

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

    @Slot(str, result="QVariantList")
    def servers(self, code):
        return self._service.servers_for(code)

    @Slot(str, "QVariant")
    def setSetting(self, key, value):
        value = _from_js(value)
        if self._account["phase"] != "ready":
            self.settingsChanged.emit()     # the switch falls back
            return
        self._service.save_setting(key, value)

    @Slot(str, "QVariant")
    def setAppConfig(self, key, value):
        value = _from_js(value)
        self._config.set(key, value)
        self.appConfigChanged.emit()
        if key in ("wifiMode", "wifiScope"):
            self._wifi_acted = None
            self.wifiChanged.emit()
            self._check_wifi()

    @Slot(str)
    def toggleFavorite(self, code):
        self._config.toggle_favorite(code)
        self.favoritesChanged.emit()

    @Slot()
    def requestShowWindow(self):
        self.showWindowRequested.emit()

    def begin_auto_connect(self) -> bool:
        """Start-up, network rules and WLAN protection can all ask to connect
        within the same moment; the "connecting" state of the first request
        arrives only later from the service thread, so the request itself is
        remembered. Returns False if another one is on its way (or the app is
        not ready); otherwise the caller connects now."""
        if self._autoconnect_pending or self._account["phase"] != "ready":
            return False
        self._autoconnect_pending = True
        self._autoconnect_timer.start()
        return True

    def autoconnect_if_wanted(self, force=False, fastest=False) -> bool:
        """force: connect even without "connect on start" (rules, WLAN protection).
        fastest: the fastest server, as the connect button; else the last country.
        Returns True if it started a connection."""
        if not force:
            if not self._config.get("connectOnStart"):
                return False
            if not self._wifi.known:
                self._start_connect_waiting = True
                return False
            # start-up: a network rule for the network in use decides instead,
            # "do nothing" too (a network where the user wants no VPN)
            if self._automation.rule_for(self._wifi.network) is not None:
                return False
        if self._status["state"] not in ("disconnected", "error") or self._automation.paused:
            return False
        if not self.begin_auto_connect():
            return False
        recents = self._config.get("recents")
        name = self._ranked([]) if fastest else ""
        if name:
            self._service.connect_server(name)
        elif recents and not fastest:
            self._service.connect_country(recents[0])
        else:
            self._service.connect_fastest()
        return True

    def _clear_autoconnect_pending(self):
        self._autoconnect_pending = False

    def shutdown(self):
        self._traffic_timer.stop()
        self._stats_timer.stop()
        self._log_timer.stop()
        self._log.listener = None
        self._latency_cancel.set()
        self._speed_cancel.set()
        self._automation.shutdown()
        if self._dbus is not None:
            self._dbus.stop()
        self._wifi.stop()
        try:
            self._history.end()
        finally:
            self._service.shutdown()

    # ---------- traffic ----------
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
    name = type(exc).__name__
    text = str(exc).strip()
    known = {
        "ServerNotFoundError": N_("Kein passender Server verfügbar."),
        "ProtonAPINotReachable": N_("Proton ist gerade nicht erreichbar. Prüfe deine Internetverbindung."),
        "ProtonAPINotAvailable": N_("Proton ist gerade nicht erreichbar. Versuch es gleich noch mal."),
        "ProtonAPIAuthenticationNeeded": N_("Deine Sitzung ist abgelaufen. Melde dich neu an."),
        "VPNConnectionFoundAtLogout": N_("Trenne zuerst die VPN-Verbindung."),
    }
    if name in known:
        return tr(known[name])
    return f"{text or name}"
