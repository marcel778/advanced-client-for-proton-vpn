# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Demo service with made-up servers. Nothing touches the network or your
Proton account. Start with:  ./run.sh --demo
"""
import asyncio
import math
import os
import random
import time

from . import leaktest, protocols
from .countries import country_name, entry_fields, sort_key
from .filters import fits, matches
from .i18n import N_, tr
from .reconnector import Reconnector
from .runner import AsyncRunner

# code, lat, lon, cities
DEMO_COUNTRIES = [
    ("AT", 48.21, 16.37, ["Vienna"]), ("AU", -33.87, 151.21, ["Sydney", "Melbourne"]),
    ("BE", 50.85, 4.35, ["Brussels"]), ("BR", -23.55, -46.63, ["São Paulo"]),
    ("CA", 43.65, -79.38, ["Toronto", "Vancouver", "Montreal"]), ("CH", 47.37, 8.54, ["Zurich", "Geneva"]),
    ("CZ", 50.08, 14.44, ["Prague"]), ("DE", 50.11, 8.68, ["Frankfurt", "Berlin"]),
    ("DK", 55.68, 12.57, ["Copenhagen"]), ("ES", 40.42, -3.70, ["Madrid", "Barcelona"]),
    ("FI", 60.17, 24.94, ["Helsinki"]), ("FR", 48.86, 2.35, ["Paris", "Marseille"]),
    ("UK", 51.50, -0.13, ["London", "Manchester"]), ("IE", 53.35, -6.26, ["Dublin"]),
    ("IS", 64.15, -21.94, ["Reykjavík"]), ("IT", 45.46, 9.19, ["Milan", "Rome"]),
    ("JP", 35.68, 139.69, ["Tokyo", "Osaka"]), ("NL", 52.37, 4.90, ["Amsterdam"]),
    ("NO", 59.91, 10.75, ["Oslo"]), ("PL", 52.23, 21.01, ["Warsaw"]),
    ("PT", 38.72, -9.14, ["Lisbon"]), ("SE", 59.33, 18.07, ["Stockholm"]),
    ("SG", 1.35, 103.82, ["Singapore"]), ("US", 40.71, -74.01, ["New York", "Los Angeles", "Chicago", "Miami"]),
    ("ZA", -26.20, 28.05, ["Johannesburg"]), ("AR", -34.60, -58.38, ["Buenos Aires"]),
    ("IN", 19.08, 72.88, ["Mumbai"]), ("HK", 22.32, 114.17, ["Hong Kong"]),
]

HOME = {"homeIp": "203.0.113.42", "homeCountry": "Deutschland", "homeIsp": "Example ISP",
        "homeLat": 51.31, "homeLon": 9.48}


def _features(server) -> list:
    return [name for name in ("p2p", "tor", "secureCore", "streaming") if server[name]]


DEMO_BLOCKED = {f"{sub}.{name}.example": kind for name, kind in
                (("adnetwork", "ads"), ("tracking", "trackers"), ("metrics", "trackers")) for sub in
                ("ads", "cdn", "pixel", "sync", "banner", "events")}


class DemoService:
    def __init__(self):
        self._runner = AsyncRunner()
        self._backend = None
        self._servers = {}
        self._task = None
        self._current = None        # server dict of the current connection
        self._fail_next = False     # demo: the first reconnection attempt fails
        self._reconnector = None
        self._settings = {
            "killSwitch": 0, "protocol": "wireguard",
            "protocols": [],
            "netShield": 2, "vpnAccelerator": True, "portForwarding": False,
            "moderateNat": False, "ipv6": True,
            "customDns": {"enabled": False, "servers": ["9.9.9.9", "149.112.112.112"]},
            "customDnsList": [],
            # APVC_DEMO_NO_PROTUN=1 shows the app as without the beta package
            "protunAvailable": os.environ.get("APVC_DEMO_NO_PROTUN") != "1",
            "protunPackage": protocols.PROTUN_PACKAGE,
        }
        ids = ["wireguard", "openvpn-udp", "openvpn-tcp"]
        if self._settings["protunAvailable"]:
            ids += ["protun-auto", "protun-udp", "protun-tcp", "protun-tls"]
        self._settings["protocols"] = protocols.entries([(i, "") for i in ids])
        self._stats_task = None
        self._blocked = {"ads": 0, "trackers": 0, "malware": 0}
        self._names_on = False
        self._rx = 0
        self._tx = 0
        self._t0 = time.monotonic()
        self._by_ip = {}
        rnd = random.Random(7)
        for code, lat, lon, cities in DEMO_COUNTRIES:
            servers = []
            n = 1
            for city in cities:
                for _ in range(rnd.randint(4, 9)):
                    feats = rnd.random()
                    servers.append({
                        "name": f"{code}#{n}", "city": city, "load": rnd.randint(8, 95),
                        "enabled": rnd.random() > 0.04, "locked": False,
                        "p2p": feats < 0.35, "tor": 0.35 <= feats < 0.42, "secureCore": False,
                        "streaming": feats > 0.7,
                        "lat": lat + rnd.uniform(-0.3, 0.3), "lon": lon + rnd.uniform(-0.3, 0.3),
                    })
                    n += 1
            if code not in ("CH", "IS", "SE"):
                for entry in ("CH", "IS", "SE"):
                    servers.append({
                        "name": f"{entry}-{code}#1", "city": "", "entry": entry,   # city: see _city()
                        "load": rnd.randint(10, 60), "enabled": True, "locked": False,
                        "p2p": False, "tor": False, "secureCore": True, "streaming": False,
                        "lat": lat, "lon": lon,
                    })
            for s in servers:
                s["maintenance"] = not s["enabled"]
                s["ip"] = f"198.51.100.{len(self._by_ip) % 254 + 1}" if len(self._by_ip) < 254 \
                    else f"203.0.113.{len(self._by_ip) % 254 + 1}"
                self._by_ip[s["ip"]] = s
            self._servers[code] = servers

    def attach(self, backend):
        self._backend = backend

    def start(self):
        self._runner.start()
        b = self._backend

        async def network_ok():
            return True
        self._reconnector = Reconnector(
            self._runner.loop,
            attempt=self._reconnect,
            publish=b.update_status,
            is_enabled=lambda: bool(b.config_value("autoReconnect")),
            check_network=network_ok,
            on_restored=lambda: b.notify(tr("Verbindung wiederhergestellt."), "restored"),
            on_dropped=lambda: b.notify(tr("VPN-Verbindung unterbrochen. Neuer Versuch läuft …"), "warning"),
        )
        self._reconnector.start()
        # the real service names the home country in the app's language too
        b.update_account(phase="ready", name="demo@example.org", plan="Plus (Demo)", tier=2,
                         demo=True, **{**HOME, "homeCountry": country_name("DE"), "homeCountryCode": "DE"})
        b.update_settings(self._settings)
        b.update_split_tunneling({"available": True})
        b.update_countries(self._countries())
        b.update_status(state="disconnected")
        b.post(lambda: b.set_fake_wifi("Corner Café", ""))
        self._stats_task = self._runner.submit(self._stats_loop)

    def shutdown(self):
        if self._stats_task is not None:
            self._stats_task.cancel()
        if self._reconnector is not None:
            try:
                self._runner.submit(self._reconnector.aclose).result(timeout=2)
            except Exception:  # pylint: disable=broad-except
                pass
        self._runner.stop()

    def _countries(self):
        out = []
        for code, lat, lon, cities in DEMO_COUNTRIES:
            servers = self._servers[code]
            usable = [s for s in servers if s["enabled"]]
            out.append({
                "code": code, "name": country_name(code), "load": self._pick(code)["load"],
                "count": len(servers), "cities": len(cities), "lat": lat, "lon": lon, "locked": False,
                "maintenance": False, **matches(map(_features, usable)),
            })
        out.sort(key=lambda c: sort_key(c["name"]))
        return out

    @staticmethod
    def _city(server) -> str:
        """Secure Core servers name their entry country, in the language of the moment."""
        if server.get("entry"):
            return tr("Secure Core über {country}", country=country_name(server["entry"]))
        return server["city"]

    def servers_for(self, code):
        return [{**{k: v for k, v in s.items() if k not in ("lat", "lon", "ip", "entry")}, "city": self._city(s)}
                for s in self._servers.get(code.upper(), [])]

    # ---------- server choice, latency, details (fake) ----------
    def _all(self):
        return [s for servers in self._servers.values() for s in servers]

    def candidates(self, entries, feature="", secure_core=False):
        pool, explicit = [], set()
        if not entries:
            pool = self._all()
        for entry in entries:
            entry = entry.strip()
            if "#" in entry:
                hit = next((s for s in self._all() if s["name"] == entry.upper()), None)
                if hit:
                    pool.append(hit)
                    explicit.add(hit["name"])
            else:
                pool.extend(self._servers.get(entry.upper(), []))
        out = []
        for s in pool:
            if not s["enabled"]:
                continue
            if s["name"] not in explicit and not fits(_features(s), feature, secure_core):
                continue
            out.append({"name": s["name"], "country": s["name"].split("#")[0].split("-")[-1],
                        "load": s["load"], "score": s["load"]})
        return out

    def server_usable(self, name):
        return any(s["name"] == name.upper() and s["enabled"] for s in self._all())

    def latency_targets(self):
        out = []
        for code, servers in self._servers.items():
            usable = sorted((s for s in servers if s["enabled"] and fits(_features(s))),
                            key=lambda s: s["load"])
            for s in usable[:3]:
                out.append({"name": s["name"], "country": code, "ip": s["ip"], "load": s["load"]})
        return out

    def fake_ping(self, ip):
        """Grows with the distance from the demo home, plus some noise."""
        time.sleep(random.uniform(0.02, 0.12))
        s = self._by_ip.get(ip)
        if s is None:
            return None
        dlat, dlon = s["lat"] - HOME["homeLat"], (s["lon"] - HOME["homeLon"]) * math.cos(math.radians(HOME["homeLat"]))
        km = 111 * math.hypot(dlat, dlon)
        return round(6 + km / 95 + random.uniform(0, 6), 1)

    def connection_details(self):
        s = self._current
        if s is None:
            return {}
        ports = {"wireguard": "UDP 51820", "openvpn-udp": "UDP 1194, 80, 443", "openvpn-tcp": "TCP 443, 7770, 8443",
                 "protun-udp": "UDP 51820", "protun-tcp": "TCP 443", "protun-tls": "TLS 443"}
        # the protocol of the running connection, not a setting changed since
        pid = self._backend.status.get("protocolId") or self._settings["protocol"]
        return {"entryIp": s["ip"], "ports": ports.get(pid, "UDP 51820, TCP 443, TLS 443")}

    def speedtest(self, progress=None, cancel=None):
        """Pretends to run the speed test (about six seconds)."""
        from .speedtest import Cancelled
        vpn = self._backend.status.get("state") == "connected"
        down_max, up_max = (380.0, 36.0) if vpn else (480.0, 42.0)
        if progress:
            progress("ping", 0.0, 0.0)
        time.sleep(0.6)
        for phase, top in (("download", down_max), ("upload", up_max)):
            for i in range(1, 13):
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                time.sleep(0.22)
                if progress:
                    progress(phase, top * (1 - 0.6 ** i) + random.uniform(-4, 4) * top / 100, i / 12)
        return {"ping": round(random.uniform(14, 24) if vpn else random.uniform(8, 12), 1),
                "down": round(down_max * random.uniform(0.94, 1.0), 1),
                "up": round(up_max * random.uniform(0.94, 1.0), 1)}

    def login(self, username, password):
        self._backend.update_account(phase="ready", busy=False)

    def submit_2fa(self, code):
        self._backend.update_account(phase="ready", busy=False)

    def cancel_login(self):
        self._backend.update_account(busy=False)

    def signed_in(self):
        return True

    def logout(self):
        self._backend.notify(tr("Im Demo-Modus gibt es keine Abmeldung."))

    def refresh_settings(self):
        pass

    def save_setting(self, key, value):
        changed = {}
        dns = dict(self._settings["customDns"])
        if key == "customDnsEnabled":
            dns["enabled"] = bool(value) and any(":" not in ip for ip in dns["servers"])
            if dns["enabled"] and self._settings["netShield"]:
                changed["netShield"] = 0
                self._backend.notify(tr("NetShield ist aus, weil eigener DNS aktiv ist."))
        elif key == "customDnsServers":
            dns["servers"] = list(dict.fromkeys(str(v).strip() for v in value or []))
            dns["enabled"] = dns["enabled"] and any(":" not in ip for ip in dns["servers"])
        else:
            changed[key] = value
            if key == "netShield" and value and dns["enabled"]:
                dns["enabled"] = False
                self._backend.notify(tr("Eigener DNS ist aus, weil NetShield Protons DNS braucht."))
        changed["customDns"] = dns
        changed["customDnsList"] = dns["servers"] if dns["enabled"] else []
        self._settings.update(changed)
        self._backend.update_settings(changed)

    def connect_fastest(self):
        self._reconnector.user_action()
        self._start(self._pick())

    def connect_country(self, code):
        self._reconnector.user_action()
        best = self._pick(code)
        if best is None:
            self._backend.error(tr("Kein Server in {country} verfügbar.", country=country_name(code)))
            return
        self._start(best)

    def connect_server(self, name):
        self._reconnector.user_action()
        for servers in self._servers.values():
            for s in servers:
                if s["name"] == name:
                    self._start(s)
                    return

    def connect_best(self, code, feature, secure_core, profile=None):
        self._reconnector.user_action()
        server = self._pick(code, feature, secure_core)
        if server is None:
            self._backend.error(tr("Kein Server passt zu dieser Auswahl in {country}.", country=country_name(code))
                                if code else tr("Kein Server passt zu dieser Auswahl."))
            return
        if profile is not None:
            self._apply_profile_settings(profile)
        self._start(server)

    def connect_profile(self, profile):
        self.connect_best(profile.get("country", ""), profile.get("feature", ""), profile.get("secureCore", False), profile)

    def _apply_profile_settings(self, profile):
        for key, setting in (("protocol", "protocol"), ("netShield", "netShield"),
                             ("portForwarding", "portForwarding")):
            value = profile.get(key)
            if value in (None, "", -1):
                continue
            if key == "protocol" and value not in {p["value"] for p in self._settings["protocols"]}:
                self._backend.notify(tr("{protocol} ist auf diesem System nicht verfügbar. Das Profil nutzt das eingestellte Protokoll.",
                                        protocol=protocols.label(value)))
                continue
            self.save_setting(setting, value)

    def _pick(self, code="", feature="", secure_core=False):
        pool = self._servers.get(code.upper(), []) if code else self._all()
        cands = [s for s in pool if s["enabled"] and fits(_features(s), feature, secure_core)]
        return min(cands, key=lambda s: s["load"], default=None)

    # ---------- split tunneling, leak test, NetShield counter (fake) ----------
    @staticmethod
    def installed_apps():
        """A fixed app list for the split tunneling picker (not this machine's apps)."""
        return [{"name": "Firefox", "path": "/usr/bin/firefox", "icon": "internet-web-browser"},
                {"name": "KTorrent", "path": "/usr/bin/ktorrent", "icon": "ktorrent"},
                {"name": "Thunderbird", "path": "/usr/bin/thunderbird", "icon": "internet-mail"},
                {"name": "VLC media player", "path": "/usr/bin/vlc", "icon": "vlc"}]

    def save_split_tunneling(self, data):
        """Nothing to save: the window shows the change already."""

    def run_leak_test(self):
        token = self._backend.leak_generation

        async def run():
            await asyncio.sleep(1.2)
            st = self._backend.status
            if st["state"] != "connected":
                checks = [
                    leaktest.ip_check(HOME["homeIp"], HOME["homeIp"], "", "", "", connected=False),
                    leaktest.check("dns", "fail",
                                   tr("DNS-Anfragen laufen über {interface}.", interface="wlp1s0")),
                    leaktest.check("ipv6", "ok",
                                   tr("Dein Netz hat kein öffentliches IPv6. Nichts kann am Tunnel vorbei.")),
                    leaktest.kill_switch_check(self._settings["killSwitch"], False, []),
                    leaktest.webrtc_check(False, {"v4": HOME["homeIp"]}, home_ip=HOME["homeIp"]),
                ]
            else:
                split = dict(self._backend.splitTunneling)
                if not leaktest.split_active(split, self._settings["killSwitch"], st["protocolId"]):
                    split = None
                checks = [
                    leaktest.ip_check(st["ip"], HOME["homeIp"], st["countryCode"], st["countryCode"], "Proton AG",
                                      exit_ip=st["ip"]),
                    leaktest.check("dns", "ok", tr("Alle Anfragen gehen an den DNS-Server im Tunnel.")),
                    leaktest.dns_server_check([{"ifname": "proton0", "servers": [{"addressString": leaktest.PROTON_DNS}]}],
                                              "proton0"),
                    leaktest.check("ipv6", "ok", tr("Protons IPv6-Schutz fängt alles außerhalb des Tunnels ab.")),
                    leaktest.routes_check([]),
                    leaktest.kill_switch_check(self._settings["killSwitch"], True,
                                               ["pvpnksintrf0"] if self._settings["killSwitch"] else []),
                    leaktest.webrtc_check(True, {"v4": st["ip"]}, home_ip=HOME["homeIp"], exit_ip=st["ip"],
                                          split=split),
                ]
            self._backend.update_leak_test(checks, token=token)
        self._runner.submit(run, on_error=lambda exc: self._backend.update_leak_test([], str(exc), token=token))

    async def _stats_loop(self):
        while True:
            await asyncio.sleep(1)
            b = self._backend
            if b.status.get("state") != "connected" or not b.config_value("netshieldStats") \
                    or not self._settings.get("netShield"):
                self._blocked = {"ads": 0, "trackers": 0, "malware": 0}
                continue
            level = self._settings["netShield"]
            if level >= 2:
                self._blocked["ads"] += random.choice((0, 1, 1, 2, 3))
                self._blocked["trackers"] += random.choice((0, 0, 1, 1, 2))
            if random.random() < 0.03:
                self._blocked["malware"] += 1
            saved = (self._blocked["ads"] * 200 + self._blocked["trackers"] * 50 + self._blocked["malware"] * 750) * 1024
            b.update_netshield(source=b.status.get("server"), available=True, error="", savedBytes=saved, **self._blocked)
            if self._names_on and level >= 2:
                b.add_blocked_names({name: (1, time.time(), DEMO_BLOCKED[name]) for name in random.sample(list(DEMO_BLOCKED), 2)})

    def refresh_stats_now(self):
        pass

    def watch_blocked_names(self, on: bool):
        """The demo asks for no password and listens to nothing."""
        self._names_on = on
        self._backend.update_blocked_names("running" if on else "off")

    def _start(self, server):
        self._fail_next = False     # only a reconnection after simulate_drop may fail
        self._current = server
        self._runner.submit(self._connect_to, server)

    def _fields(self, server):
        code = server["name"].split("#")[0].split("-")[-1]
        fields = {
            "server": server["name"], "countryCode": code, "countryName": country_name(code),
            "city": server["city"], "load": server["load"], "lat": server["lat"], "lon": server["lon"],
            "features": _features(server),
            "protocolId": self._settings["protocol"],
            "protocol": protocols.label(self._settings["protocol"]),
            "error": "", "errorSource": "",
            **entry_fields(server["name"].split("-")[0] if server["secureCore"] else "", code),
        }
        return fields

    async def _connect_to(self, server):
        fields = self._fields(server)
        self._backend.update_status(state="connecting", ip="", since=0, **fields)
        await asyncio.sleep(1.6)
        if self._current is not server:
            return  # the user picked something else meanwhile
        if self._fail_next:
            self._fail_next = False
            self._reconnector.connection_lost(retry=True)
            source = N_("Der Server hat nicht rechtzeitig geantwortet.")
            # Proton leaves its block there after a failed attempt, also with the kill switch off
            self._show_drop(source, blocked=True)
            return
        ip = "" if server["tor"] else f"185.{random.randint(100, 250)}.{random.randint(0, 255)}.{random.randint(1, 254)}"
        port = random.randint(32000, 65000) if self._settings.get("portForwarding") and server["p2p"] else 0
        self._backend.update_status(state="connected", ip=ip, forwardedPort=port, **fields)
        self._reconnector.connection_up()

    async def _reconnect(self):
        if self._current is None:
            raise RuntimeError("No previous connection to restore")
        await self._connect_to(self._current)

    def retry_now(self):
        self._reconnector.retry_now()

    def keep_trying(self):
        self._reconnector.keep_trying()

    def simulate_drop(self):
        """Pretends the connection dropped; the first retry fails, the second works."""
        if self._backend.status["state"] != "connected":
            self._backend.notify(tr("Verbinde dich zuerst, dann kann der Abbruch simuliert werden."))
            return
        # the first retry fails; without automatic reconnection there is no retry to fail
        self._fail_next = bool(self._backend.config_value("autoReconnect"))
        self._show_drop(N_("Die Netzwerkverbindung ist weggefallen."), blocked=bool(self._settings["killSwitch"]))
        self._reconnector.connection_lost(retry=True)

    def _show_drop(self, source, blocked):
        self._backend.update_status(state="error", error=tr(source), errorSource=source, blocked=blocked)
        if not self._backend.config_value("autoReconnect"):
            self._backend.connection_failed(tr(source))

    def disconnect(self):
        self._reconnector.user_action()
        self._current = None
        self._fail_next = False

        async def run():
            self._backend.update_status(state="disconnecting")
            await asyncio.sleep(0.6)
            if self._current is not None:
                return  # the user picked a server meanwhile
            self._backend.update_status(state="disconnected", server="", countryCode="", protocol="", protocolId="",
                                        countryName="", city="", ip="", load=-1, forwardedPort=0,
                                        entryCode="", entryName="", entryLat=0.0, entryLon=0.0, error="")
        self._runner.submit(run)

    def tunnel_exists(self):
        return self._backend.status["state"] == "connected"

    def read_traffic(self):
        t = time.monotonic() - self._t0
        self._rx += int(1_500_000 + 1_200_000 * (1 + math.sin(t / 3)) + random.randint(0, 400_000))
        self._tx += int(150_000 + 90_000 * (1 + math.cos(t / 2)))
        return self._rx, self._tx
