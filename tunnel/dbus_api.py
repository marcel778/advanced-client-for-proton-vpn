# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
D-Bus interface on the session bus, for the `apvc` command, scripts, Plasma
widgets and KRunner.

    Service   io.github.apvc.Client   (APVC_DBUS_NAME overrides it)
    /Client   io.github.apvc.Client   Status, Connect, Disconnect, Toggle, Pause,
                                      Resume, Rotate, Profiles, Lists, Countries,
                                      ShowWindow, Activate;
                                      signals StatusChanged and ErrorMessage (what the
                                      window shows as an error, e.g. a failed connection)
    /krunner  org.kde.krunner1        type "vpn …" in KRunner

Exported with Gio: Qt's event loop on Linux runs on GLib's main context, so
the calls arrive on the GUI thread like any other event.
"""
import json
import logging
import os
import time
import warnings

from . import countries as _countries
from . import i18n
from .automation import Failed
from .desktop import DBUS_NAME, KRUNNER_PATH, is_enabled
from .i18n import tr
from .naming import APP_ID
from .states import shown_state, state_label

log = logging.getLogger(__name__)

PATH = "/Client"
IFACE = "io.github.apvc.Client"
ERROR = "io.github.apvc.Error"

XML = f"""<node>
  <interface name="{IFACE}">
    <method name="Status"><arg type="s" direction="out"/></method>
    <method name="Connect"><arg name="target" type="s" direction="in"/><arg type="s" direction="out"/></method>
    <method name="Disconnect"><arg type="s" direction="out"/></method>
    <method name="Toggle"><arg type="s" direction="out"/></method>
    <method name="Pause"><arg name="minutes" type="u" direction="in"/><arg type="s" direction="out"/></method>
    <method name="Resume"><arg type="s" direction="out"/></method>
    <method name="Rotate"><arg type="s" direction="out"/></method>
    <method name="Profiles"><arg type="s" direction="out"/></method>
    <method name="Lists"><arg type="s" direction="out"/></method>
    <method name="Countries"><arg type="s" direction="out"/></method>
    <method name="ShowWindow"/>
    <method name="Activate"><arg type="s" name="activation_token" direction="in"/></method>
    <signal name="StatusChanged"><arg type="s"/></signal>
    <signal name="ErrorMessage"><arg type="s"/></signal>
  </interface>
  <interface name="org.kde.krunner1">
    <method name="Actions"><arg type="a(sss)" direction="out"/></method>
    <method name="Match"><arg name="query" type="s" direction="in"/><arg type="a(sssida{{sv}})" direction="out"/></method>
    <method name="Run"><arg name="matchId" type="s" direction="in"/><arg name="actionId" type="s" direction="in"/></method>
    <method name="Teardown"/>
  </interface>
</node>"""

KEYWORDS = ("vpn", "apvc", "proton")
MAX_TOKEN = 1000     # real activation tokens have up to about 100 characters
# only read: widgets call them every few seconds, KRunner with every letter
QUIET_CALLS = {"Status", "Profiles", "Lists", "Countries", "Actions", "Match", "Teardown"}


def status_json(backend) -> str:
    st = dict(backend.status)
    traffic = backend.traffic
    out = {
        "state": shown_state(st), "phase": backend.account.get("phase"), "ready": backend.account.get("phase") == "ready",
        "server": st.get("server", ""), "country": st.get("countryCode", ""),
        "countryName": st.get("countryName", ""), "city": st.get("city", ""),
        "entryCountry": st.get("entryCode", ""), "ip": st.get("ip", ""), "ipFromServer": st["ipFromServer"],
        "protocol": st.get("protocol", ""),
        # not states of their own: programs wait for "connected"
        "coverage": backend.coverage,
        "diverted": st["diverted"] if st["state"] == "connected" else [],
        "load": st.get("load", -1), "forwardedPort": st.get("forwardedPort", 0),
        "since": st.get("since", 0) // 1000 if st.get("since") else 0,
        "pausedUntil": st.get("pausedUntil", 0) // 1000 if st.get("pausedUntil") else 0,
        "error": st.get("error", ""),
        "rxRate": round(traffic.get("rx", 0)), "txRate": round(traffic.get("tx", 0)),
    }
    return json.dumps(out, ensure_ascii=False)


def _norm(text: str) -> str:
    return text.strip().lower()


def _fold(text: str) -> str:
    """Lower case without accents, so "osterreich" finds Österreich."""
    return _countries.sort_key(text.strip())


def country_names(code: str, shown: str = "") -> set:
    """Folded names of a country in the app's language, in German and in English,
    long (iso-codes) and short (overrides) forms; `shown` is the name the app shows."""
    iso = _countries.iso_code(code)
    english = _countries._english_names().get(iso, "")     # pylint: disable=protected-access
    names = {shown}
    for lang in {"de", "en", i18n.language()}:
        names.add(_countries._OVERRIDES.get(lang, {}).get(iso, ""))   # pylint: disable=protected-access
        if english:
            names.add(english if lang == "en" else _countries._translation(lang).gettext(english))  # pylint: disable=protected-access
    return {_fold(n) for n in names if n}


class DBusApi:
    def __init__(self, backend):
        self._b = backend
        self._conn = None
        self._owner_id = 0
        self._reg_ids = []
        self.owned = False
        backend.message.connect(self._on_message)

    # ---------- lifecycle ----------
    def start(self):
        try:
            from gi.repository import Gio
        except ImportError:
            log.warning("python3-gi is missing: no D-Bus interface")
            return
        self._info = Gio.DBusNodeInfo.new_for_xml(XML)
        self.name = os.environ.get("APVC_DBUS_NAME", DBUS_NAME)
        self._owner_id = Gio.bus_own_name(Gio.BusType.SESSION, self.name, Gio.BusNameOwnerFlags.NONE,
                                          self._on_bus, self._on_name, self._on_lost)

    def stop(self):
        try:
            from gi.repository import Gio
        except ImportError:
            return
        for reg in self._reg_ids:
            try:
                self._conn.unregister_object(reg)
            except Exception:  # pylint: disable=broad-except
                pass
        self._reg_ids = []
        if self._owner_id:
            Gio.bus_unown_name(self._owner_id)
            self._owner_id = 0

    def _on_bus(self, conn, _name):
        self._conn = conn
        for path, iface in ((PATH, self._info.interfaces[0]), (KRUNNER_PATH, self._info.interfaces[1])):
            register = getattr(conn, "register_object_with_closures2", None)
            if register is not None:
                reg = register(path, iface, self._on_call, None, None)
            else:
                import gi
                # PyGObject 3.49 to 3.51 release the invocation themselves
                on_call = self._on_call if (3, 49) <= gi.version_info < (3, 52) else self._call_and_release
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", DeprecationWarning)
                    reg = conn.register_object(path, iface, on_call, None, None)
            self._reg_ids.append(reg)

    def _on_name(self, _conn, name):
        self.owned = True
        log.info("D-Bus name %s acquired", name)
        self._b.systemChanged.emit()

    def _on_lost(self, _conn, name):
        self.owned = False
        log.warning("D-Bus name %s not available (another instance running?)", name)
        self._b.systemChanged.emit()

    def status_changed(self):
        self._emit(PATH, IFACE, "StatusChanged", "(s)", status_json(self._b))

    def _on_message(self, kind, text):
        if kind == "error":
            self._emit(PATH, IFACE, "ErrorMessage", "(s)", text)

    def krunner_changed(self):
        """KRunner looks for entries only when it starts or its settings change: say they did."""
        self._emit("/krunnerrc", "org.kde.kconfig.notify", "ConfigChanged", "(a{saay})",
                   {"Plugins": [APP_ID.encode()]})

    def _emit(self, path, iface, signal, signature, value):
        if self._conn is None or not self.owned:
            return
        from gi.repository import GLib
        try:
            self._conn.emit_signal(None, path, iface, signal, GLib.Variant(signature, (value,)))
        except Exception as exc:  # pylint: disable=broad-except
            log.info("%s not sent: %r", signal, exc)

    # ---------- calls ----------
    def _call_and_release(self, *args):
        """For GLib before 2.84, which hands over a reference to the invocation that
        PyGObject never gives back."""
        self._on_call(*args)
        args[-1]._unref()       # pylint: disable=protected-access

    def _on_call(self, _conn, sender, _path, iface, method, params, invocation):
        from gi.repository import GLib
        args = params.unpack() if params is not None else ()
        log.log(logging.DEBUG if method in QUIET_CALLS else logging.INFO, "D-Bus call %s.%s", iface.rsplit(".", 1)[-1], method)
        try:
            if iface == "org.kde.krunner1":
                if method == "Actions":
                    invocation.return_value(GLib.Variant("(a(sss))", ([],)))
                elif method == "Match":
                    invocation.return_value(GLib.Variant("(a(sssida{sv}))", (self._match(args[0]),)))
                elif method == "Run":
                    try:
                        self._run(args[0])
                    except Failed as exc:       # KRunner has no way to show an answer
                        self._b.notify(str(exc), "warning")
                    invocation.return_value(None)
                else:
                    invocation.return_value(None)
                return
            handler = getattr(self, "_m_" + method, None)
            if handler is None:
                raise Failed(tr("Unbekannte Methode {method}", method=method))
            result = handler(*args)
            if result is None:
                invocation.return_value(None)
            else:
                invocation.return_value(GLib.Variant("(s)", (result,)))
        except Failed as exc:
            invocation.return_dbus_error(ERROR + ".Failed", str(exc))
        except Exception as exc:  # pylint: disable=broad-except
            log.exception("D-Bus call %s failed", method)
            invocation.return_dbus_error(ERROR + ".Internal", str(exc) or type(exc).__name__)

    def _require_ready(self):
        phase = self._b.account.get("phase")
        if phase in ("login", "twofa"):
            raise Failed(tr("Nicht angemeldet. Melde dich im Fenster an."))
        if phase == "error":
            raise Failed(tr("Die App konnte nicht starten. Öffne das Fenster und versuch es erneut."))
        if phase != "ready":
            raise Failed(tr("Die App ist noch nicht bereit."))

    def _m_Status(self):
        return status_json(self._b)

    def _m_Connect(self, target):
        self._require_ready()
        kind, value, label = self.resolve(target)
        if kind == "fastest":
            self._b.quickConnect()
        elif kind == "country":
            self._b.connectCountry(value)
        elif kind == "server":
            self._b.connectServer(value)
        elif kind == "profile":
            self._b.connectProfile(value)
        elif kind == "list" and not self._b.connectList(value):
            raise Failed(tr("Kein Server aus „{list}“ ist gerade frei.", list=label))
        if kind == "fastest":
            return tr("Verbinde mit dem schnellsten Server …")
        if kind in ("profile", "list"):
            return tr("Verbinde mit „{name}“ …", name=label)
        return tr("Verbinde mit {target} …", target=label)

    def _m_Disconnect(self):
        self._require_ready()
        if (self._b.status["state"] == "disconnected" and not self._b.connect_pending
                and not self._b.status.get("pausedUntil")):
            return tr("Das VPN ist schon getrennt.")
        if self._b.status.get("pausedUntil"):
            self._b.endPause()
            return tr("Pause beendet, das VPN bleibt getrennt.")
        self._b.disconnect()
        return tr("Trenne das VPN …")

    def _m_Toggle(self):
        self._require_ready()
        if self._b.status.get("pausedUntil"):
            return self._b.automation.resume()
        connects = shown_state(self._b.status) in ("disconnected", "error")
        self._b.toggleConnection()
        return tr("Verbinde mit dem schnellsten Server …") if connects else tr("Trenne das VPN …")

    def _m_Pause(self, minutes):
        self._require_ready()
        return self._b.automation.pause(int(minutes) or 15)

    def _m_Resume(self):
        self._require_ready()
        return self._b.automation.resume()

    def _m_Rotate(self):
        self._require_ready()
        return self._b.automation.rotate()

    def _m_Profiles(self):
        return json.dumps([{"id": p["id"], "name": p["name"]} for p in self._b.profiles], ensure_ascii=False)

    def _m_Lists(self):
        return json.dumps([{"id": l["id"], "name": l["name"], "entries": l["entries"]} for l in self._b.serverLists],
                          ensure_ascii=False)

    def _m_Countries(self):
        return json.dumps([{"code": c["code"], "name": c["name"], "load": c["load"], "locked": c["locked"],
                            "maintenance": c["maintenance"]}
                           for c in self._b.countries], ensure_ascii=False)

    def _m_ShowWindow(self):
        self._b.requestShowWindow()

    def _m_Activate(self, token):
        """ShowWindow for a second start of the app: its activation token lets the
        window come to the front on Wayland, where focus stealing is prevented."""
        if token and len(token) <= MAX_TOKEN:
            os.environ["XDG_ACTIVATION_TOKEN"] = token   # Qt's requestActivate uses and clears it
        self._b.requestShowWindow()
        return None

    # ---------- targets ----------
    def resolve(self, target: str):
        """(kind, value, label) for a target given as text, or raises Failed. label is the
        name to show (empty for the fastest server). The full name of a profile or list comes
        after codes and full names of countries, but before everything else."""
        text = target.strip()
        if not text:
            return "fastest", "", ""
        low = _norm(text)
        countries = self._b.countries
        code = {"gb": "UK", "uk": "UK"}.get(low, low.upper())
        folded = _fold(text)
        names = {c["code"]: country_names(c["code"], c["name"]) for c in countries}
        for c in countries:
            if c["code"] == code or (code == "UK" and c["code"] == "GB"):
                return "country", c["code"], c["name"]
        for c in countries:
            if folded in names[c["code"]]:
                return "country", c["code"], c["name"]
        for kind in ("profile", "list"):
            hit = self._find(kind, low, exact=True)
            if hit is not None:
                return hit
        if low in ("fastest", "schnellster", "schnell", "best", "auto"):
            return "fastest", "", ""
        for prefix, kind in (("profile:", "profile"), ("profil:", "profile"), ("list:", "list"), ("liste:", "list")):
            if low.startswith(prefix):
                hit = self._find(kind, low[len(prefix):].strip())
                if hit is None:
                    name = text[len(prefix):].strip()
                    raise Failed(tr("Kein Profil „{name}“.", name=name) if kind == "profile"
                                 else tr("Keine Liste „{name}“.", name=name))
                return hit
        if "#" in text:
            name = text.upper()
            if not self._b.server_usable(name):
                raise Failed(tr("Server {name} gibt es nicht oder er ist gerade nicht verfügbar.", name=name))
            return "server", name, name
        starts = [c for c in countries if any(n.startswith(folded) for n in names[c["code"]])]
        if len(starts) == 1:
            return "country", starts[0]["code"], starts[0]["name"]
        for kind in ("profile", "list"):
            hit = self._find(kind, low)
            if hit is not None:
                return hit
        if len(starts) > 1:
            raise Failed(tr("Mehrdeutig: {names}", names=", ".join(c["name"] for c in starts[:6])))
        raise Failed(tr("Unbekanntes Ziel „{target}“. Erlaubt: Ländercode (de), Land (Schweiz), Server (CH#4), "
                        "profil:NAME, liste:NAME.", target=text))

    def _find(self, kind, low, exact=False):
        items = self._b.profiles if kind == "profile" else self._b.serverLists
        hits = [i for i in items if i["id"] == low] or [i for i in items if _norm(i["name"]) == low]
        if len(hits) > 1:
            raise Failed(tr("Mehrdeutig: {names}", names=", ".join(f"{i['name']} ({i['id']})" for i in hits[:6])))
        if not hits and low and not exact:
            hits = [i for i in items if _norm(i["name"]).startswith(low)]
        if len(hits) == 1:
            return kind, hits[0]["id"], hits[0]["name"]
        return None

    # ---------- KRunner ----------
    def _match(self, query: str):
        from gi.repository import GLib
        q = _norm(query)
        word, _, rest = q.partition(" ")
        # a running KRunner keeps asking after the entry has been removed
        if word not in KEYWORDS or self._b.account.get("phase") != "ready" or not is_enabled("krunner"):
            return []
        rest = rest.strip()
        st = self._b.status
        state = shown_state(st)
        sub = state_label(state, self._b.coverage)
        if st.get("server"):
            sub += f" · {st['server']}"
        if state == "paused":
            sub = tr("Pausiert bis {time}", time=time.strftime("%H:%M", time.localtime(st["pausedUntil"] / 1000)))
        results = []

        def add(match_id, text, icon, relevance, subtext=sub):
            results.append((match_id, text, icon, 100, relevance,
                            {"subtext": GLib.Variant("s", subtext), "category": GLib.Variant("s", "VPN")}))

        if not rest:
            if state == "paused":
                add("resume", tr("VPN fortsetzen"), "media-playback-start", 1.0)
            elif state in ("connected", "connecting", "reconnecting"):
                add("disconnect", tr("VPN trennen"), "network-disconnect", 1.0)
                add("pause:15", tr("VPN {n} Minuten pausieren", n=15), "media-playback-pause", 0.9)
                if state == "connected":
                    add("rotate", tr("Neue IP-Adresse (anderer Server im selben Land)"), "view-refresh", 0.8)
            else:
                add("fastest", tr("VPN verbinden (schnellster Server)"), "network-connect", 1.0)
            for p in self._b.profiles[:5]:
                add("profile:" + p["id"], tr("Profil „{name}“ verbinden", name=p["name"]), p.get("icon") or "bookmarks", 0.6)
            for l in self._b.serverLists[:5]:
                add("list:" + l["id"], tr("Liste „{name}“ verbinden", name=l["name"]), "view-list-details", 0.55)
            return results

        def add_own(fits):
            for p in self._b.profiles:
                if fits(_norm(p["name"])):
                    add("profile:" + p["id"], tr("Profil „{name}“ verbinden", name=p["name"]), p.get("icon") or "bookmarks", 0.7)
            for l in self._b.serverLists:
                if fits(_norm(l["name"])):
                    add("list:" + l["id"], tr("Liste „{name}“ verbinden", name=l["name"]), "view-list-details", 0.7)

        german = i18n.language() == "de"      # elsewhere "aus" is on the way to Austria
        pword, _, pnum = rest.partition(" ")
        if pword in ("pause", "pausieren"):
            minutes = int(pnum) if pnum.isdecimal() and len(pnum) <= 4 and 0 < int(pnum) <= 1440 else 15
            add(f"pause:{minutes}", tr("VPN {n} Minuten pausieren", n=minutes), "media-playback-pause", 1.0)
        elif rest in ("off", "trennen", "disconnect") or (german and rest == "aus"):
            add("disconnect", tr("VPN trennen"), "network-disconnect", 1.0)
        elif rest in ("on", "verbinden", "connect") or (german and rest == "an"):
            add("fastest", tr("VPN verbinden (schnellster Server)"), "network-connect", 1.0)
        elif rest in ("fortsetzen", "resume", "weiter"):
            add("resume", tr("VPN fortsetzen"), "media-playback-start", 1.0)
        elif rest in ("ip", "rotate", "wechseln") or (german and rest == "neu"):
            add("rotate", tr("Neue IP-Adresse"), "view-refresh", 1.0)
        elif "#" in rest:
            add("server:" + rest.upper(), tr("Mit Server {name} verbinden", name=rest.upper()), "network-connect", 1.0)
        if results:
            add_own(lambda name: name == rest)        # called like a command or a server
            return results
        folded = _fold(rest)
        for c in self._b.countries:
            if c["locked"]:
                continue
            names = country_names(c["code"], c["name"])
            by_code = c["code"].lower() == rest or (rest == "gb" and c["code"] == "UK")
            if by_code or any(n.startswith(folded) for n in names):
                add("country:" + c["code"], tr("Mit {country} verbinden", country=c["name"]), "network-connect",
                    1.0 if by_code or folded in names else 0.8)
        add_own(lambda name: rest in name)
        return results[:12]

    def _run(self, match_id: str):
        self._require_ready()
        kind, _, value = match_id.partition(":")
        b = self._b
        if kind == "fastest":
            b.quickConnect()
        elif kind == "disconnect":
            b.disconnect()
        elif kind == "pause":
            b.automation.pause(int(value or 15))
        elif kind == "resume":
            b.automation.resume()
        elif kind == "rotate":
            b.automation.rotate()
        elif kind == "country":
            b.connectCountry(value)
        elif kind == "server":
            b.connectServer(value)
        elif kind == "profile":
            b.connectProfile(value)
        elif kind == "list":
            b.connectList(value)
