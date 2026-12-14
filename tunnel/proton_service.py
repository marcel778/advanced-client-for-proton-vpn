# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Real VPN service built on Proton's own Linux libraries
(python3-proton-vpn-api-core, installed with the official Proton VPN app).

Login, server list, certificates and the NetworkManager connection are all
handled by Proton's code; this module only translates between it and the UI.
The login session lives in the system keyring and is shared with the
official app.
"""
import asyncio
import logging
import re
from collections import defaultdict
from pathlib import Path

from . import leaktest, protocols
from .countries import country_name, entry_fields, sort_key
from .i18n import N_, tr
from .netshield_stats import fetch_stats
from .reconnector import Reconnector
from .runner import AsyncRunner

log = logging.getLogger(__name__)

ERROR_TEXT = {
    "Timeout": N_("Der Server hat nicht rechtzeitig geantwortet."),
    "AuthDenied": N_("Der Server hat die Anmeldung abgelehnt."),
    "DeviceDisconnected": N_("Die Netzwerkverbindung ist weggefallen."),
    "TunnelSetupFailed": N_("Der VPN-Tunnel konnte nicht aufgebaut werden."),
    "UnexpectedError": N_("Unerwarteter Fehler bei der Verbindung."),
    "ExpiredCertificate": N_("Das Verbindungszertifikat war abgelaufen und wird erneuert."),
    "MaximumSessionsReached": N_("Zu viele Geräte gleichzeitig verbunden. Trenne eins und versuch es erneut."),
    "TwoFARequired": N_("Proton verlangt eine neue Bestätigung. Melde dich ab und wieder an."),
}
CONNECTION_FAILED = N_("Die Verbindung ist fehlgeschlagen.")
FLAPPING = N_("Die Verbindung bricht direkt nach dem Aufbau immer wieder ab. Die App hat getrennt "
              "und versucht es nicht weiter. Wähle ein anderes Protokoll, etwa WireGuard.")

# Errors a new attempt cannot fix.
NO_RETRY = {"AuthDenied", "MaximumSessionsReached", "TwoFARequired"}

PLAN_TIERS = {0: "Free", 2: "Plus", 3: "Proton"}
STATS_INTERVAL = 30   # seconds between NetShield counter updates
START_RETRY_SECONDS = 30   # pause before startup is tried again when Proton was unreachable


class NoServerError(Exception):
    """No server matches the requested country / feature combination."""
VPN_INTERFACES = ("proton0", "tun0")


class ProtonService:
    def __init__(self):
        self._runner = AsyncRunner()
        self._api = None
        self._connector = None
        self._backend = None
        self._by_country = {}
        self._by_name = {}
        self._subscribed = False
        self._reconnector = None
        self._stats_task = None
        self._start_retry = None      # timer handle: startup is tried again
        self._refresher_on = False    # Proton's periodic refresh is scheduled
        self._last_country = ""       # exit country of the last connection attempt
        self._exit_ip = ""            # exit address the VPN server reported for this connection
        self._active_dns = None       # custom DNS servers the running connection was set up with
        self._flapping = False        # the reconnector gave up: keeps its error text
        # Every change to Proton's settings loads them, changes one value and
        # saves them all: two at once (quick clicks) would undo each other.
        self._settings_lock = asyncio.Lock()

    # ---------- lifecycle ----------
    def attach(self, backend):
        self._backend = backend

    def start(self):
        self._runner.start()
        self._submit(self._init)

    def shutdown(self):
        if self._stats_task is not None:
            try:
                self._runner.submit(self._stop_stats).result(timeout=2)
            except Exception:  # pylint: disable=broad-except
                pass
        if self._reconnector is not None:
            try:
                self._runner.submit(self._reconnector.aclose).result(timeout=2)
            except Exception:  # pylint: disable=broad-except
                pass
        if self._api is not None:
            try:
                self._runner.submit(self._api.refresher.disable).result(timeout=3)
            except Exception:  # pylint: disable=broad-except
                pass
        self._runner.stop()

    def _serialized(self, coro_fn):
        """coro_fn, run only while no other settings change is running."""
        async def run():
            async with self._settings_lock:
                await coro_fn()
        return run

    def _submit(self, coro_fn, *args):
        return self._runner.submit(coro_fn, *args, on_error=self._on_error)

    def _on_error(self, exc):
        self._backend.update_account(busy=False)
        self._backend.error(exc)

    def _ready(self) -> bool:
        """Connector and reconnector exist only once _init is through."""
        if self._connector is None or self._reconnector is None:
            self._backend.error(tr("Die App ist noch nicht bereit."))
            return False
        return True

    # ---------- startup and login ----------
    async def _init(self):
        """Startup. Safe to run again after a failure (retry_start)."""
        self._cancel_start_retry()
        try:
            self._backend.update_account(phase="starting", busy=True, loadError="")
            if self._api is None:
                from proton.vpn.core.api import ProtonVPNAPI
                from proton.vpn.core.session_holder import ClientTypeMetadata
                self._api = ProtonVPNAPI(ClientTypeMetadata(type="gui"))
            if self._connector is None:
                self._connector = await self._api.get_vpn_connector()
            b = self._backend
            if self._reconnector is None:
                self._reconnector = Reconnector(
                    asyncio.get_running_loop(),
                    attempt=self._reconnect,
                    publish=b.update_status,
                    is_enabled=lambda: bool(b.config_value("autoReconnect")),
                    on_restored=lambda: b.notify(tr("Verbindung wiederhergestellt.")),
                    on_dropped=lambda: b.notify(tr("VPN-Verbindung unterbrochen. Neuer Versuch läuft …"), "warning"),
                    on_given_up=self._gave_up,
                )

            loop = asyncio.get_running_loop()
            logged_in = await loop.run_in_executor(None, self._api.is_user_logged_in)
        except Exception as exc:  # pylint: disable=broad-except
            self._start_failed(exc)
            return
        if not logged_in:
            self._backend.update_account(phase="login", busy=False)
        elif await self._load():
            self._backend.post(self._backend.autoconnect_if_wanted)

    def _start_failed(self, exc):
        """Leaves the waiting page in a state the user can act on, and tries again
        by itself when Proton was merely unreachable (autostart before the network)."""
        log.error("Startup failed", exc_info=exc)
        self._backend.fail_start(exc)
        name = type(exc).__name__
        if "NotReachable" in name or "NotAvailable" in name:
            loop = asyncio.get_running_loop()
            self._start_retry = loop.call_later(
                START_RETRY_SECONDS, lambda: loop.create_task(self._init()))

    def _cancel_start_retry(self):
        if self._start_retry is not None:
            self._start_retry.cancel()
            self._start_retry = None

    def retry_start(self):
        """The user asked to try the failed startup again."""
        self._runner.submit(self._init)

    async def _load(self) -> bool:
        """Loads account, servers and settings. Returns False (phase "error") on failure."""
        self._cancel_start_retry()
        try:
            await self._load_data()
        except Exception as exc:  # pylint: disable=broad-except
            self._start_failed(exc)
            return False
        return True

    async def _load_data(self):
        b = self._backend
        b.update_account(phase="loading", busy=True, loadError="")
        refresher = self._api.refresher
        refresher.set_error_callback(lambda exc: b.error(exc))
        if not self._refresher_on:    # a retry after a later step failed must not schedule twice
            await refresher.enable()
            self._refresher_on = True
        refresher.set_server_list_updated_callback(self._push_countries)
        refresher.set_server_loads_updated_callback(self._push_countries)

        self._push_account()
        self._push_countries()
        await self._push_settings()
        await self._push_split_tunneling()
        if self._stats_task is None:
            self._stats_task = asyncio.get_running_loop().create_task(self._stats_loop())

        if not self._subscribed:
            self._connector.register(self)
            self._subscribed = True
            self._reconnector.start()
        self.status_update(self._connector.current_state)
        b.update_account(phase="ready", busy=False, loginError="")

    def login(self, username, password):
        async def run():
            try:
                result = await self._api.login(username, password)
            except Exception as exc:  # pylint: disable=broad-except
                self._backend.update_account(busy=False, loginError=_login_error(exc))
                return
            if result.twofa_required:
                self._backend.update_account(phase="twofa", busy=False)
            elif result.success:
                await self._load()
            else:
                self._backend.update_account(busy=False,
                                             loginError=tr("Benutzername oder Passwort stimmt nicht."))
        self._submit(run)

    def submit_2fa(self, code):
        async def run():
            try:
                result = await self._api.submit_2fa_code(code)
            except Exception as exc:  # pylint: disable=broad-except
                self._backend.update_account(busy=False, loginError=_login_error(exc))
                return
            if result.success:
                await self._load()
            else:
                self._backend.update_account(busy=False, loginError=tr("Der Code stimmt nicht."))
        self._submit(run)

    def logout(self):
        async def run():
            self._cancel_start_retry()
            if self._api is None:
                raise RuntimeError(tr("Die App ist noch nicht bereit."))
            try:
                await self._api.logout()
            except Exception:
                # Proton's logout stops the refresher before it talks to the API.
                # Still logged in: switch it back on, or server list, loads and
                # certificate would go stale until the next start.
                try:
                    loop = asyncio.get_running_loop()
                    if await loop.run_in_executor(None, self._api.is_user_logged_in):
                        await self._api.refresher.enable()
                except Exception as exc:  # pylint: disable=broad-except
                    log.warning("Could not re-enable the refresher: %r", exc)
                raise
            self._refresher_on = False
            self._backend.update_countries([])
            self._backend.update_status(state="disconnected", server="", countryCode="", entryCode="", entryName="", entryLat=0.0, entryLon=0.0)
            self._backend.update_account(phase="login", name="", plan="", busy=False)
        self._submit(run)

    # ---------- data ----------
    def _push_account(self):
        account = self._api.account_data
        loc = account.location
        tier = account.max_tier or 0
        self._backend.update_account(
            name=self._api.account_name or "",
            plan=getattr(account, "plan_title", "") or PLAN_TIERS.get(tier, ""),
            tier=tier,
            homeIp=getattr(loc, "IP", "") or "",
            homeCountry=country_name(loc.Country) if getattr(loc, "Country", None) else "",
            homeCountryCode=(getattr(loc, "Country", "") or "").upper(),
            homeIsp=getattr(loc, "ISP", "") or "",
            homeLat=float(loc.Lat) if getattr(loc, "Lat", None) is not None else 51.0,
            homeLon=float(loc.Long) if getattr(loc, "Long", None) is not None else 10.0,
        )

    def _push_countries(self):
        from proton.vpn.session.servers import ServerFeatureEnum as F

        server_list = self._api.server_list
        tier = server_list.user_tier
        by_country = defaultdict(list)
        by_name = {}
        for s in server_list.logicals:
            by_country[s.exit_country.upper()].append(s)
            by_name[s.name] = s

        countries = []
        for code, servers in by_country.items():
            standard = [s for s in servers if F.SECURE_CORE not in s.features]
            available = [s for s in standard if s.enabled and s.tier <= tier]
            located = standard or servers
            features = set()
            for s in servers:
                features.update(s.features)
            countries.append({
                "code": code,
                "name": country_name(code),
                "load": min((s.load for s in available), default=-1),
                "count": len(servers),
                "cities": len({s.city for s in standard if s.city}),
                "lat": sum(s.latitude for s in located) / len(located),
                "lon": sum(s.longitude for s in located) / len(located),
                "locked": not available,
                "p2p": F.P2P in features, "tor": F.TOR in features,
                "secureCore": F.SECURE_CORE in features, "streaming": F.STREAMING in features,
            })
        countries.sort(key=lambda c: sort_key(c["name"]))
        self._by_country = {code: servers for code, servers in by_country.items()}
        self._by_name = by_name
        self._backend.update_countries(countries)

    def servers_for(self, code):
        from proton.vpn.session.servers import ServerFeatureEnum as F

        tier = self._api.server_list.user_tier if self._api else 0
        result = []
        for s in self._by_country.get(code.upper(), []):
            sc = F.SECURE_CORE in s.features
            result.append({
                "name": s.name,
                "city": (tr("Secure Core über {country}", country=country_name(s.entry_country)) if sc else s.city)
                        or tr("Weitere"),
                "load": s.load,
                "enabled": s.enabled,
                "locked": s.tier > tier,
                "maintenance": not s.enabled,
                "p2p": F.P2P in s.features, "tor": F.TOR in s.features,
                "secureCore": sc, "streaming": F.STREAMING in s.features,
            })
        result.sort(key=lambda r: (r["secureCore"], r["city"], _server_number(r["name"])))
        return result

    def _tier(self) -> int:
        return (self._api.server_list.user_tier or 0) if self._api is not None else 0

    def candidates(self, entries, feature="", secure_core=False):
        """Usable servers for entries (country codes and server names; [] = all),
        as {"name", "country", "load", "score"}. Named servers are taken as they
        are; for countries, feature and Secure Core decide."""
        from proton.vpn.session.servers import ServerFeatureEnum as F

        tier = self._tier()
        wanted = {"p2p": F.P2P, "streaming": F.STREAMING, "tor": F.TOR}.get(feature or "")
        by_name, by_country = self._by_name, self._by_country
        pool, explicit = [], set()
        if not entries:
            pool = list(by_name.values())
        for entry in entries:
            entry = entry.strip()
            if "#" in entry:
                server = by_name.get(entry) or by_name.get(entry.upper())
                if server is not None:
                    pool.append(server)
                    explicit.add(server.name)
            else:
                pool.extend(by_country.get(entry.upper(), []))
        out, seen = [], set()
        for s in pool:
            if s.name in seen:
                continue
            seen.add(s.name)
            if not s.enabled or s.tier > tier:
                continue
            if s.name not in explicit:
                if (F.SECURE_CORE in s.features) != bool(secure_core):
                    continue
                if wanted is not None and wanted not in s.features:
                    continue
                if wanted is None and F.TOR in s.features:
                    continue
            out.append({"name": s.name, "country": s.exit_country.upper(), "load": s.load,
                        "score": s.score if s.score is not None else float("inf")})
        return out

    def server_usable(self, name) -> bool:
        server = self._by_name.get(name) or self._by_name.get(name.upper())
        return server is not None and server.enabled and server.tier <= self._tier()

    def latency_targets(self):
        """A few lightly loaded standard servers per country, with the address to ping."""
        from proton.vpn.session.servers import ServerFeatureEnum as F
        from .latency import PER_COUNTRY

        tier = self._tier()
        out = []
        for code, servers in self._by_country.items():
            usable = [s for s in servers if s.enabled and s.tier <= tier
                      and F.SECURE_CORE not in s.features and F.TOR not in s.features]
            usable.sort(key=lambda s: s.load)
            for s in usable[:PER_COUNTRY]:
                ip = next((ph.entry_ip for ph in s.physical_servers if ph.enabled and ph.entry_ip), "")
                if ip:
                    out.append({"name": s.name, "country": code, "ip": ip, "load": s.load})
        return out

    def connection_details(self):
        """Entry address and port of the current connection."""
        connection = self._connector.current_connection if self._connector else None
        if connection is None:
            return {}
        server = connection.server
        protocol = str(getattr(connection, "protocol", "") or "")
        ports = ""
        try:
            if protocol.startswith("openvpn"):
                proto = "tcp" if protocol.endswith("tcp") else "udp"
                ports = f"{proto.upper()} " + ", ".join(map(str, getattr(server.openvpn_ports, proto)))
            elif protocol == "wireguard":
                ports = f"UDP {server.wireguard_ports.udp[0]}"
            else:
                wg = server.wireguard_ports
                kinds = {"protun-udp": ("udp",), "protun-tcp": ("tcp",),
                         "protun-tls": ("tls",)}.get(protocol, ("udp", "tcp", "tls"))
                ports = ", ".join(f"{k.upper()} " + ", ".join(map(str, getattr(wg, k, None) or []))
                                  for k in kinds if getattr(wg, k, None))
        except (AttributeError, IndexError, TypeError):
            pass
        return {"entryIp": str(getattr(connection, "server_ip", "") or ""), "ports": ports,
                "protocolId": protocol, "backend": str(getattr(connection, "backend", "") or "")}

    def _available_protocol_ids(self) -> set:
        return {cls.protocol for group in ("generic", "protun")
                for cls in self._connector.iter_available_protocols(group)}

    async def _push_settings(self):
        settings = await self._api.load_settings()
        available = [(cls.protocol, cls.ui_protocol)
                     for group in ("generic", "protun")
                     for cls in self._connector.iter_available_protocols(group)]
        f = settings.features
        dns = settings.custom_dns
        servers = [e.convert_ip_to_short_format() for e in dns.ip_list]
        # The servers in use (the leak test compares against them): a running
        # connection keeps the DNS it started with until the next connection.
        in_use = self._dns_list(settings)
        if self._connector is not None and self._connector.is_connected:
            if self._active_dns is None:
                # a connection that was already up when the app started: it
                # runs with the settings as they are now, at the first load
                self._active_dns = in_use
            in_use = list(self._active_dns)
        self._backend.update_settings({
            "killSwitch": int(settings.killswitch),
            "customDns": {"enabled": bool(dns.enabled), "servers": servers},
            "customDnsList": in_use,
            "protocol": settings.protocol,
            "protocols": protocols.entries(available),
            "protunAvailable": any(protocols.is_protun(pid) for pid, _ in available),
            "protunPackage": protocols.PROTUN_PACKAGE,
            "netShield": int(f.netshield),
            "vpnAccelerator": bool(f.vpn_accelerator),
            "portForwarding": bool(f.port_forwarding),
            "moderateNat": bool(f.moderate_nat),
            "ipv6": bool(getattr(settings, "ipv6", True)),
        })

    @staticmethod
    def _dns_list(settings) -> list:
        dns = settings.custom_dns
        return [e.convert_ip_to_short_format() for e in dns.ip_list if e.enabled] if dns.enabled else []

    async def _save_settings(self, old, new):
        """Saves and applies new; if that fails, the old settings are put back.

        Proton writes the settings to disk before it applies them, so without
        this a failed change would stay saved while the UI shows the old value.
        """
        try:
            await self._api.save_settings(new)
        except Exception:
            try:
                await self._api.save_settings(old)
            except Exception as exc:  # pylint: disable=broad-except
                log.warning("Could not restore the previous settings: %r", exc)
            raise

    def save_setting(self, key, value):
        async def run():
            if self._api is None or self._connector is None:
                raise RuntimeError(tr("Die App ist noch nicht bereit."))
            old = await self._api.load_settings()
            settings = await self._api.load_settings()
            f = settings.features
            note = ""
            if key == "killSwitch":
                settings.killswitch = int(value)
            elif key == "protocol":
                settings.protocol = str(value)
            elif key == "netShield":
                f.netshield = int(value)
                if f.netshield and settings.custom_dns.enabled:
                    # NetShield filters through Proton's DNS: the two exclude each other
                    settings.custom_dns.enabled = False
                    note = tr("Eigener DNS ist aus, weil NetShield Protons DNS braucht.")
            elif key == "customDnsEnabled":
                settings.custom_dns.enabled = bool(value)
                if settings.custom_dns.enabled and f.netshield:
                    f.netshield = 0
                    note = tr("NetShield ist aus, weil eigener DNS aktiv ist.")
            elif key == "customDnsServers":
                from proton.vpn.core.settings import CustomDNSEntry
                entries = [CustomDNSEntry.new_from_string(str(ip).strip()) for ip in value or []]
                unique = {e.ip: e for e in entries}
                settings.custom_dns.ip_list = list(unique.values())
                if not settings.custom_dns.ip_list:
                    settings.custom_dns.enabled = False
            elif key == "vpnAccelerator":
                f.vpn_accelerator = bool(value)
            elif key == "portForwarding":
                f.port_forwarding = bool(value)
            elif key == "moderateNat":
                f.moderate_nat = bool(value)
            elif key == "ipv6":
                settings.ipv6 = bool(value)
            else:
                raise ValueError(tr("Unbekannte Einstellung: {key}", key=key))
            try:
                await self._save_settings(old, settings)
            finally:
                # also after a failure, so switches fall back to the real value
                await self._push_settings()
            dns_changed = (bool(old.custom_dns.enabled) != bool(settings.custom_dns.enabled)
                           or self._dns_list(old) != self._dns_list(settings))
            if self._connector.is_connected and key == "protocol":
                note = tr("Das neue Protokoll gilt ab der nächsten Verbindung.")
            elif self._connector.is_connected and dns_changed:
                note = " ".join(x for x in (note, tr("Der DNS-Server wechselt bei der nächsten Verbindung.")) if x)
            if note:
                self._backend.notify(note)
        self._submit(self._serialized(run))

    # ---------- connecting ----------
    def connect_fastest(self):
        if not self._ready():
            return
        self._reconnector.user_action()
        self._submit(self._connect, lambda sl: sl.get_fastest())

    def connect_country(self, code):
        if not self._ready():
            return
        self._reconnector.user_action()
        self._submit(self._connect, lambda sl: sl.get_fastest_in_country(code.upper()))

    def connect_server(self, name):
        if not self._ready():
            return
        self._reconnector.user_action()
        self._submit(self._connect, lambda sl: sl.get_by_name(name))

    def connect_best(self, code, feature, secure_core):
        if not self._ready():
            return
        self._reconnector.user_action()
        self._submit(self._connect, lambda sl: _pick_best(sl, code, feature, secure_core))

    def connect_profile(self, profile):
        if not self._ready():
            return
        self._reconnector.user_action()

        async def run():
            async with self._settings_lock:
                await self._apply_profile_settings(profile)
            await self._connect(lambda sl: _pick_best(
                sl, profile.get("country", ""), profile.get("feature", ""), profile.get("secureCore", False)))
        self._submit(run)

    async def _apply_profile_settings(self, profile):
        old = await self._api.load_settings()
        settings = await self._api.load_settings()
        f = settings.features
        changed = False
        wanted = profile.get("protocol") or ""
        if wanted and wanted != settings.protocol:
            if wanted in self._available_protocol_ids():
                settings.protocol = wanted
                changed = True
            else:
                # e.g. Stealth in a profile, but the beta package is gone
                self._backend.notify(tr("{protocol} ist auf diesem System nicht verfügbar. Das Profil nutzt das eingestellte Protokoll.",
                                        protocol=protocols.label(wanted)))
        if profile.get("netShield", -1) >= 0 and int(profile["netShield"]) != int(f.netshield):
            f.netshield = int(profile["netShield"])
            if f.netshield and settings.custom_dns.enabled:
                settings.custom_dns.enabled = False
                self._backend.notify(tr("Eigener DNS ist aus, weil NetShield Protons DNS braucht."))
            changed = True
        if profile.get("portForwarding") is not None and bool(profile["portForwarding"]) != bool(f.port_forwarding):
            f.port_forwarding = bool(profile["portForwarding"])
            changed = True
        if changed:
            try:
                await self._save_settings(old, settings)
            finally:
                await self._push_settings()

    async def _connect(self, pick):
        try:
            server = pick(self._api.server_list)
            self._last_country = server.exit_country.upper()
            # Show the target right away so the map can start animating.
            self._backend.update_status(state="connecting", **self._server_fields(server))
            vpn_server = self._connector.get_vpn_server(server, self._api.refresher.client_config)
            async with self._settings_lock:
                settings = await self._api.load_settings()
            protocol = settings.protocol
            if protocol not in self._available_protocol_ids():
                # e.g. Stealth was chosen, then the beta package was removed
                self._backend.notify(tr("{protocol} ist auf diesem System nicht verfügbar. Die App verbindet mit {fallback}.",
                                        protocol=protocols.label(protocol), fallback=protocols.label("wireguard")))
                # saved, not only passed on: Proton picks the kill switch by the
                # protocol in the settings, and the switch shows the real one
                async with self._settings_lock:
                    old = await self._api.load_settings()
                    settings = await self._api.load_settings()
                    settings.protocol = protocol = "wireguard"
                    try:
                        await self._save_settings(old, settings)
                    finally:
                        await self._push_settings()
            self._active_dns = self._dns_list(settings)
            await self._connector.connect(vpn_server, protocol=protocol)
        except Exception:
            # Nothing changed on Proton's side, so no status update will follow:
            # show what the connector really does (still connected to the old
            # server, or not connected at all) instead of "connecting" forever.
            self.status_update(self._connector.current_state, force=True)
            raise

    def disconnect(self):
        if not self._ready():
            return
        self._reconnector.user_action()
        self._submit(self._connector.disconnect)

    def retry_now(self):
        if self._reconnector is not None:
            self._reconnector.retry_now()

    async def _reconnect(self):
        """Reconnects to the server of the dropped connection (Reconnector callback)."""
        connection = self._connector.current_connection
        if connection is None:
            raise RuntimeError("No previous connection to restore")
        server_list = self._api.server_list
        try:
            server = server_list.get_by_id(connection.server_id)
        except Exception:  # pylint: disable=broad-except
            server = None      # Proton raises ServerNotFoundError for a removed server
        if server is None or not server.enabled:
            # Server gone or in maintenance: take the fastest one in the same country.
            old = self._by_name.get(connection.server_name)
            country = old.exit_country.upper() if old is not None else self._last_country
            if not country:
                raise RuntimeError(f"Server {connection.server_name} not found")
            server = server_list.get_fastest_in_country(country)
        self._last_country = server.exit_country.upper()
        self._backend.update_status(state="connecting", **self._server_fields(server))
        try:
            vpn_server = self._connector.get_vpn_server(server, self._api.refresher.client_config)
            self._active_dns = self._dns_list(await self._api.load_settings())
            await self._connector.connect(vpn_server, connection.protocol, connection.backend)
        except Exception:
            # back to "interrupted"; the reconnector schedules the next attempt
            self._backend.update_status(state="error")
            raise

    # ---------- split tunneling ----------
    async def _push_split_tunneling(self):
        settings = await self._api.load_settings()
        st = settings.features.split_tunneling
        config = st.get_config()
        self._backend.update_split_tunneling({
            "available": bool(self._connector.is_split_tunneling_available)
                         and (self._api.server_list.user_tier or 0) > 0,
            "enabled": bool(st.enabled),
            "mode": st.mode.value,
            "apps": list(config.app_paths),
            "ipRanges": list(config.ip_ranges),
        })

    def save_split_tunneling(self, data):
        async def run():
            from proton.vpn.core.settings.split_tunneling import SplitTunnelingConfig, SplitTunnelingMode
            if self._api is None or self._connector is None:
                raise RuntimeError(tr("Die App ist noch nicht bereit."))
            old = await self._api.load_settings()
            settings = await self._api.load_settings()
            st = settings.features.split_tunneling
            if "enabled" in data:
                st.enabled = bool(data["enabled"])
            if "mode" in data:
                st.mode = SplitTunnelingMode(data["mode"])
            if "apps" in data or "ipRanges" in data:
                current = st.get_config()
                st.config_by_mode[st.mode.value] = SplitTunnelingConfig(
                    mode=st.mode,
                    app_paths=list(data.get("apps", current.app_paths)),
                    ip_ranges=list(data.get("ipRanges", current.ip_ranges)),
                )
            await self._save_settings(old, settings)
            await self._push_split_tunneling()

        async def guarded():
            try:
                await run()
            except Exception:
                # the UI took the values over at once; show the real ones again
                try:
                    await self._push_split_tunneling()
                except Exception as exc:  # pylint: disable=broad-except
                    log.warning("Could not reload split tunneling: %r", exc)
                raise
        self._submit(self._serialized(guarded))

    # ---------- leak test ----------
    def run_leak_test(self):
        token = self._backend.leak_generation

        async def run():
            loop = asyncio.get_running_loop()
            connected_now = self._backend.status.get("state") == "connected"
            custom = self._backend.settings.get("customDnsList") or []
            kill_switch = int(self._backend.settings.get("killSwitch", 0))
            split = dict(self._backend.splitTunneling)
            maybe_outside = connected_now and leaktest.app_outside_tunnel(split, kill_switch)
            outside = maybe_outside
            dns, ipv6, dns_server, ks, webrtc = await asyncio.gather(
                loop.run_in_executor(None, leaktest.run_dns_check),
                loop.run_in_executor(None, leaktest.run_ipv6_check),
                loop.run_in_executor(None, leaktest.run_dns_server_check, custom),
                loop.run_in_executor(None, leaktest.run_kill_switch_check, kill_switch, connected_now),
                loop.run_in_executor(None, leaktest.run_webrtc_probe))
            try:
                from proton.vpn.session.utils import rest_api_request
                session = self._api._session_holder.session  # pylint: disable=protected-access
                data = await asyncio.wait_for(rest_api_request(session, "/vpn/v1/location"), 15)
                status = self._backend.status
                connected = status.get("state") == "connected"
                public_ip = data.get("IP", "")
                # the setting may not apply to the running connection yet: the
                # address the app really has decides
                if maybe_outside and public_ip and public_ip == self._exit_ip:
                    outside = False
                if not connected and public_ip and status.get("state") == "disconnected":
                    # without VPN this is the real address: keep it for later comparisons
                    self._backend.update_account(homeIp=public_ip, homeIsp=data.get("ISP", "") or "")
                if outside:
                    ip = leaktest.check("ip", tr("Öffentliche IP-Adresse"), "skip",
                                        tr("Split Tunneling „Nur diese“: Die App selbst läuft außerhalb "
                                           "des VPN und sieht deshalb {address}. Prüfe die Adresse im Browser.",
                                           address=public_ip or "?"))
                else:
                    ip = leaktest.ip_check(public_ip, self._backend.account.get("homeIp", ""),
                                           status.get("countryCode", ""), data.get("Country", ""),
                                           data.get("ISP", ""), exit_ip=self._exit_ip if connected else "",
                                           connected=connected)
            except Exception as exc:  # pylint: disable=broad-except
                log.info("Location check failed: %s", exc)
                ip = leaktest.check("ip", tr("Öffentliche IP-Adresse"), "skip", tr("Proton war nicht erreichbar."))
            checks = [ip, dns]
            if connected_now:
                checks.append(dns_server)
            checks += [ipv6, ks, leaktest.webrtc_check(
                connected_now, webrtc, home_ip=self._backend.account.get("homeIp", ""),
                exit_ip=self._exit_ip if connected_now else "",
                bypassing=leaktest.bypassing_browsers(split, kill_switch), outside=outside)]
            self._backend.update_leak_test(checks, token=token)
        self._runner.submit(
            run, on_error=lambda exc: self._backend.update_leak_test([], str(exc), token=token))

    # ---------- NetShield counter ----------
    async def _stats_loop(self):
        while True:
            await asyncio.sleep(STATS_INTERVAL if self._backend.netshield.get("available") else 5)
            await self.refresh_netshield_stats()

    async def refresh_netshield_stats(self):
        b = self._backend
        connection = self._connector.current_connection if self._connector else None
        if (not b.config_value("netshieldStats") or b.status.get("state") != "connected"
                or connection is None or not b.settings.get("netShield")):
            if b.netshield.get("available") or b.netshield.get("error"):
                b.update_netshield(available=False, error="")
            return
        try:
            creds = self._connector.credentials.pubkey_credentials
            stats = await fetch_stats(connection.server_domain, creds.certificate_pem, creds.get_ed25519_sk_pem())
            b.update_netshield(available=True, error="", **stats)
        except Exception as exc:  # pylint: disable=broad-except
            log.info("NetShield statistics unavailable: %r", exc)
            b.update_netshield(available=False, error=tr("Der VPN-Server liefert gerade keine Zahlen."))

    async def _stop_stats(self):
        self._stats_task.cancel()
        try:
            await self._stats_task
        except asyncio.CancelledError:
            pass

    def refresh_stats_now(self):
        self._runner.submit(self.refresh_netshield_stats)

    def _server_fields(self, server):
        from proton.vpn.session.servers import ServerFeatureEnum as F
        if server is None:
            return {}
        names = {F.P2P: "p2p", F.TOR: "tor", F.SECURE_CORE: "secureCore", F.STREAMING: "streaming"}
        return {
            "server": server.name,
            "countryCode": server.exit_country.upper(),
            "countryName": country_name(server.exit_country),
            "city": server.city or "",
            "load": server.load,
            "lat": server.latitude, "lon": server.longitude,
            "features": [names[x] for x in server.features if x in names],
            **entry_fields(server.entry_country, server.exit_country),
        }

    # Called by Proton's VPNConnector (from the asyncio thread).
    def status_update(self, state, force=False):
        kind = type(state).__name__.lower()
        connection = state.context.connection
        if kind == "disconnected" and getattr(state.context, "reconnection", None) and not force:
            # Only a stop on the way to the next server (switching servers,
            # reconnecting); Proton keeps the kill switch up and connects again
            # at once. Showing "not protected" in between would be wrong.
            return
        values = {"state": kind if kind in (
            "disconnected", "connecting", "connected", "disconnecting", "error") else "disconnected"}

        if connection is not None:
            server = self._by_name.get(connection.server_name)
            values.update(self._server_fields(server))
            values["server"] = connection.server_name
            values["protocolId"] = str(connection.protocol or "")
            values["protocol"] = protocols.label(values["protocolId"], getattr(connection, "ui_protocol", ""))

        event_ctx = getattr(state.context.event, "context", None)
        details = getattr(event_ctx, "connection_details", None)
        # device_ip is the user's own address as the VPN server sees it; the
        # address websites see is server_ipv4 / server_ipv6.
        exit_ip = (getattr(details, "server_ipv4", None) or getattr(details, "server_ipv6", None)
                   if details else None)
        if kind == "connected":
            if exit_ip:
                self._exit_ip = values["ip"] = str(exit_ip)
            elif not self._exit_ip and connection is not None:
                values["ip"] = getattr(connection, "server_ip", "")
            own_ip = str(details.device_ip) if details and details.device_ip else ""
            if own_ip and own_ip != self._backend.account.get("homeIp"):
                self._backend.update_account(homeIp=own_ip)
        else:
            self._exit_ip = ""
        values["forwardedPort"] = getattr(event_ctx, "forwarded_port", None) or 0

        if kind == "error":
            event_name = type(state.context.event).__name__
            source = ERROR_TEXT.get(event_name, CONNECTION_FAILED)
            values["error"], values["errorSource"] = tr(source), source
        else:
            values["error"] = values["errorSource"] = ""
        if kind == "disconnected":
            self._active_dns = None     # the next connection sets it again
            values.update(server="", countryCode="", countryName="", city="", ip="", load=-1,
                          entryCode="", entryName="", entryLat=0.0, entryLon=0.0)

        # The reconnector goes first, so the UI gets "retry in n s" together
        # with the error instead of a short "failed" in between.
        if self._reconnector is not None:
            self._feed_reconnector(state, kind)
        if kind in ("connecting", "connected", "disconnected"):
            self._flapping = False
        elif kind == "error" and self._flapping:
            values["error"], values["errorSource"] = tr(FLAPPING), FLAPPING
        self._backend.update_status(**values)

    def _gave_up(self):
        """The reconnector stopped: the connection drops right after it comes up.

        Disconnects, so Proton cleans up: in its error state it keeps the IPv6
        leak protection, whose DNS server (::1) leaves the system without name
        resolution. A permanent kill switch stays on, as with any disconnect."""
        self._flapping = True
        self._backend.update_status(error=tr(FLAPPING), errorSource=FLAPPING)
        self._backend.notify(tr(FLAPPING), "error")
        self._submit(self._connector.disconnect)

    def _feed_reconnector(self, state, kind):
        event_name = type(state.context.event).__name__
        if kind == "connected":
            self._reconnector.connection_up()
        elif kind == "error":
            if event_name == "ExpiredCertificate":
                self._api.refresher.force_refresh_certificate()
            self._reconnector.connection_lost(retry=event_name not in NO_RETRY)
        elif kind == "disconnected" and not getattr(state.context, "reconnection", None):
            # Disconnected by the user (here, in the official app or in the
            # network applet): nothing to restore.
            self._reconnector.user_action()

    @staticmethod
    def read_traffic():
        for name in VPN_INTERFACES:
            base = Path("/sys/class/net") / name / "statistics"
            try:
                rx = int((base / "rx_bytes").read_text())
                tx = int((base / "tx_bytes").read_text())
                return rx, tx
            except OSError:
                continue
        return None, None


def _pick_best(server_list, code, feature, secure_core):
    """Fastest server (lowest score) matching country, feature and Secure Core."""
    from proton.vpn.session.servers import ServerFeatureEnum as F

    wanted = {"p2p": F.P2P, "streaming": F.STREAMING, "tor": F.TOR}.get(feature or "")
    tier = server_list.user_tier or 0
    code = (code or "").upper()
    candidates = []
    for s in server_list.logicals:
        if not s.enabled or s.tier > tier or (code and s.exit_country.upper() != code):
            continue
        if (F.SECURE_CORE in s.features) != bool(secure_core):
            continue
        if wanted is not None and wanted not in s.features:
            continue
        if wanted is None and F.TOR in s.features:
            continue
        candidates.append(s)
    if not candidates:
        raise NoServerError(tr("Kein Server passt zu dieser Auswahl in {country}.", country=country_name(code))
                            if code else tr("Kein Server passt zu dieser Auswahl."))
    return min(candidates, key=lambda s: s.score if s.score is not None else float("inf"))


def _server_number(name: str) -> int:
    """CH#18-TOR -> 18, so the list reads CH#3, CH#4, ... CH#18-TOR."""
    match = re.search(r"#(\d+)", name)
    return int(match.group(1)) if match else 0


def _login_error(exc: BaseException) -> str:
    name = type(exc).__name__
    if "NotReachable" in name or "NotAvailable" in name:
        return tr("Proton ist nicht erreichbar. Prüfe deine Internetverbindung.")
    text = getattr(exc, "message", None) or str(exc)
    return text or tr("Die Anmeldung ist fehlgeschlagen.")
