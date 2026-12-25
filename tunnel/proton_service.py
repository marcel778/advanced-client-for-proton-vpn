# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Real VPN service built on Proton's own Linux libraries
(python3-proton-vpn-api-core, installed with the official Proton VPN app).

Login, server list, certificates and the NetworkManager connection are all
handled by Proton's code; this module only translates between it and the UI.
The login session lives in the system keyring (see wallet.py) and is shared
with the official app.
"""
import asyncio
import copy
import logging
import re
import time
from collections import defaultdict, deque
from functools import lru_cache
from pathlib import Path

from . import guard, leaktest, lost, memory, nm, protocols, wallet
from .blocked_names import BlockedNames
from .countries import PROTECTION, country_name, entry_fields, iso_code, protection, sort_key
from .filters import fits, matches
from .i18n import N_, tr
from .netshield_stats import Unsupported, fetch_stats
from .reconnector import Reconnector
from .runner import AsyncRunner, daemon_job
from .single import name_taken
from .watch import PERMANENT, ConnectionWatch

log = logging.getLogger(__name__)

ERROR_TEXT = {
    "Timeout": N_("Der Server hat nicht rechtzeitig geantwortet."),
    "AuthDenied": N_("Der Server hat die Anmeldung abgelehnt."),
    "NoSecrets": N_("Dieses Protokoll holt seinen Schlüssel aus dem Schlüsselbund deines Systems, und der ist gesperrt "
                    "oder fehlt. Öffne ihn und verbinde neu, oder wähle WireGuard."),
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

# The same with the kill switch on: disconnecting would lift its block.
FLAPPING_BLOCKED = N_("Die Verbindung bricht direkt nach dem Aufbau immer wieder ab. Die App versucht es nicht "
                      "weiter, und der Kill Switch hält das Internet gesperrt. Trenne, wähle ein anderes "
                      "Protokoll, etwa WireGuard, und verbinde neu.")

SESSION_ENDED = N_("Deine Sitzung bei Proton ist abgelaufen. Melde dich ab und dann neu an. "
                   "„Abmelden“ findest du in den Einstellungen unter „Konto“.")

# Errors a new attempt cannot fix. With NoSecrets each one would ask for the keyring's password again.
NO_RETRY = {"AuthDenied", "NoSecrets", "MaximumSessionsReached", "TwoFARequired"}

CERTIFICATE_SECONDS = 30.0    # a new certificate reaches the running tunnel by itself, usually within 12 s
SAME_SERVER_ATTEMPTS = 3      # after so many failures every second attempt goes to another server

PLAN_TIERS = {0: "Free", 2: "Plus", 3: "Proton"}
STATS_INTERVAL = 30   # seconds between NetShield counter updates
START_RETRY_SECONDS = 30   # pause before startup is tried again when Proton was unreachable
REFRESH_PAUSE, MAX_REFRESH_PAUSE = 300, 3600     # seconds before the periodic refresh starts again, doubled each time
SIGN_OUT_SECONDS = 15      # an unused sign-in is ended within this time or left to expire
QUIT_SECONDS = 10     # quitting waits at most this long for a connection being ended
DISCONNECT_SECONDS = 20    # signing out waits so long: Proton's own steps take up to 10 s, the watch helps after that
PROTON_APP = "proton.vpn.app.gtk"     # D-Bus name of Proton's own app


class NoServerError(Exception):
    """No server matches the requested country / feature combination."""


class DisconnectFirst(Exception):
    """The connection asked for cannot replace the running one."""


class SessionEnded(Exception):
    """Proton does not accept the stored sign-in any more."""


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
        self._stats_failure = ""      # why the NetShield counter has no numbers, "" if it has or was not asked
        self._blocked_names = BlockedNames(
            on_names=lambda names: self._backend.add_blocked_names(names),
            on_state=lambda state: self._backend.update_blocked_names(state),
            is_filtering=self._is_filtering)
        self._names_tried = False     # the password is asked for once, then only when the user wants it
        self._watch = ConnectionWatch(
            tell=lambda state: self.status_update(state, force=True),
            is_unanswered=self._is_unanswered,
            will_reconnect=lambda: bool(self._backend.config_value("autoReconnect")),
            on_diverted=lambda ranges: self._backend.update_status(diverted=ranges),
            on_exit=lambda blocked, no_names: self._backend.update_status(blocked=blocked, noNames=no_names),
            follow_setting=self._follow_kill_switch,
            proton_app_runs=self._proton_app_runs,
            on_stale_dns=lambda stale: self._backend.update_status(staleDns=stale))
        # Whoever needs several of these locks takes them in this order: _account_lock, _order_lock,
        # _settings_lock, and the connector's own one last.
        self._account_lock = asyncio.Lock()     # start, sign-in and sign-out: one after the other
        # Connecting, trying again, disconnecting and signing out run one after the other: Proton ignores a
        # disconnect on the way to the next server. The newest one counts, those it overtakes give up.
        self._order_lock = asyncio.Lock()
        self._order = None            # task of the newest one ...
        self._ending = None           # ... of the last disconnect ...
        self._attempt = None          # ... and of the last attempt of the reconnector
        self._getting_back = False    # a lost connection, until another order gets through or the user disconnects
        self._start_retry = None      # timer handle: startup is tried again
        self._refresher_on = False    # Proton's periodic refresh is scheduled
        self._refresh_retry = None    # timer handle: the refresh starts again after an error
        self._refresh_failures = 0    # ... which is this one in a row
        self._refresh_started = 0.0   # ... and the last one started again at this time
        self._code_page = 0           # goes up when the user leaves it: answers to older codes no longer count
        self._wanted = None           # the server that was asked for, from Proton's list
        self._stand_ins = {}          # servers tried in its place after a drop, by name: how often
        self._up = None               # the connection that is up, also while the window shows the next server already
        self._exit_ip = ""            # exit address the VPN server reported for this connection
        self._visible_ip = ""         # the address websites see, once Proton has told it ...
        self._ip_asked_for = None     # ... and the connection it was asked for
        self._active_dns = None       # custom DNS servers the running connection was set up with
        self._tunnel_card = ""        # network card of the running tunnel, for the traffic counter
        self._given_up = ""           # why there are no more attempts: FLAPPING, FLAPPING_BLOCKED or SESSION_ENDED
        self._reported = ""           # the failure the user was told about last
        self._starting = None         # connection whose server has not answered yet ...
        self._interface_up = None     # ... and the event that only says its interface is up
        # Every change to Proton's settings loads them, changes one value and
        # saves them all: two at once (quick clicks) would undo each other. Connecting holds it, too, from
        # reading them until Proton has the connection: a change comes before that or after it, never between.
        self._settings_lock = asyncio.Lock()
        self._unapplied = None        # Proton's settings before the changes that are only in the file yet
        self._split_changes = deque()           # clicks on the split tunneling page that are not saved yet

    # ---------- lifecycle ----------
    def attach(self, backend):
        self._backend = backend

    def start(self):
        self._runner.start()
        self._submit(self._init)

    def shutdown(self):
        if self._reconnector is not None:
            try:
                self._runner.submit(self._reconnector.aclose).result(timeout=2)
                self._runner.submit(self._finish_connection).result(timeout=QUIT_SECONDS)
            except Exception as exc:  # pylint: disable=broad-except
                log.warning("Quit before the connection was cleaned up: %r", exc)
        if self._stats_task is not None:
            try:
                self._runner.submit(self._stop_stats).result(timeout=2)
            except Exception:  # pylint: disable=broad-except
                pass
        if self._api is not None:
            try:
                self._runner.submit(self._api.refresher.disable).result(timeout=3)
            except Exception:  # pylint: disable=broad-except
                pass
        self._runner.stop()

    async def _finish_connection(self):
        """Quitting leaves a working connection as it is. But Proton blocks the internet while connecting and
        after a failure, also with the kill switch off: without the app nothing would explain or lift that
        block. A disconnect that is already running is waited for."""
        if self._order is not None:
            await asyncio.wait({self._order})
        state = self._connector.current_state
        kind = type(state).__name__
        # one that was found at the start was working before: it just has not been asked yet
        unfinished = self._is_unanswered(state) and state.context.event is self._interface_up
        if kind in ("Connecting", "Error") or state.context.reconnection or unfinished:
            if state.context.kill_switch_setting:
                # The kill switch keeps its promise, once its block is up; the window has asked. Between two
                # servers the next tunnel is only just coming.
                await self._until(lambda: not self._connector.current_state.context.reconnection)
                async with self._connector._lock:  # pylint: disable=protected-access
                    state = self._connector.current_state
                    if type(state).__name__ == "Connecting":
                        # NetworkManager goes on without the app, and the next start has to find that tunnel
                        await state.context.connection.add_persistence()
                return
            await self._disconnect()
        if type(self._connector.current_state).__name__ != "Connected":
            await self._until(self._is_disconnected)
            await self._follow_kill_switch()
        await self._watch.finish_steps()

    async def _until(self, reached):
        """Waits for a state of Proton's, and until its steps for that are through: with a disconnect, the block
        goes a moment after the state has changed."""
        while True:
            async with self._connector._lock:  # pylint: disable=protected-access
                if reached():
                    return
            await asyncio.sleep(0.05)

    def _serialized(self, coro_fn):
        """coro_fn, run only while no other settings change is running."""
        async def run():
            async with self._settings_lock:
                await coro_fn()
        return run

    def _is_ordered(self) -> bool:
        """A connect or disconnect is on its way; Proton may not know of it yet."""
        return self._order is not None and not self._order.done()

    def _submit(self, coro_fn, *args):
        return self._runner.submit(coro_fn, *args, on_error=self._on_error)

    def _on_error(self, exc):
        self._backend.update_account(busy=False)
        self._backend.error(exc)

    def _ready(self) -> bool:
        """The reconnector is the last thing _init sets up, after the connector."""
        if self._reconnector is None:
            self._backend.error(tr("Die App ist noch nicht bereit."))
            return False
        return True

    # ---------- startup and login ----------
    async def _init(self):
        """Startup. Safe to run again after a failure (retry_start)."""
        async with self._account_lock:
            self._cancel_start_retry()
            b = self._backend
            try:
                b.update_account(phase="starting", busy=True, loadError="")
                logged_in = await self._prepare()
            except Exception as exc:  # pylint: disable=broad-except
                await self._start_failed(exc)
                return
            b.update_account(plainSignIn=bool(wallet.plain_files()) and not b.config_value("keepPlainSignIn"))
            if not logged_in:
                b.update_account(phase="login", busy=False)
            elif await self._load():
                b.post(b.autoconnect_if_wanted)

    async def _prepare(self) -> bool:
        """Sets up what is still missing for a connection. Returns whether somebody is signed in."""
        if self._api is None:
            wallet.require()
            memory.skip_compiler()
            from proton.vpn.core.api import ProtonVPNAPI
            from proton.vpn.core.session_holder import ClientTypeMetadata
            api = ProtonVPNAPI(ClientTypeMetadata(type="gui"))
            _keep_silent(api)
            self._api = api      # only now: a retry must not go on with one that may send reports
        # Before anything is changed: without the keyring Proton would take the VPN of the last run
        # for nobody's and lift its kill switch. It may wait here for the user to unlock it.
        logged_in = await daemon_job(self._api.is_user_logged_in)
        b = self._backend
        if self._connector is None:
            from .shared_settings import follow_file
            _allow_refused_tunnels()
            _keep_location_in_memory()
            nm.keep_proton_to_threads()
            follow_file(self._api)
            guard.install(self._api)
            other_app = await self._proton_app_runs()      # it may be connecting right now
            was_lost = not other_app and await self._watch.was_lost((await self._api.load_settings()).killswitch)
            await self._watch.tidy_blocks()     # each ended block would make Proton's start fail
            self._connector = self._watch.connector = await lost.start_connector(self._api, was_lost)
            self._look_over_events()
            if other_app:
                b.notify(tr("Die offizielle Proton-App läuft noch, vielleicht nur im Systembereich. "
                            "Beende sie, denn beide steuern dieselbe Verbindung."), "warning")
        if self._reconnector is None:
            self._reconnector = Reconnector(
                asyncio.get_running_loop(),
                attempt=self._reconnect,
                publish=b.update_status,
                is_enabled=lambda: bool(b.config_value("autoReconnect")),
                on_restored=self._restored,
                on_dropped=lambda: b.notify(tr("VPN-Verbindung unterbrochen. Neuer Versuch läuft …"), "warning"),
                on_given_up=self._gave_up,
            )
        await self._push_settings()      # a permanent kill switch blocks the sign-in and the start, too
        return logged_in

    def _look_over_events(self):
        """Networking was switched off, and nobody wished the VPN to go with it. Proton's WireGuard class
        reports that as an ordered disconnect: the block would be lifted, and Proton's steps wait ten seconds
        for cards that cannot come up, while the network is back and open. So it becomes the event that the
        other protocols report in this case. Between two servers the block comes before the old tunnel ends. And
        the watch gets to know when Proton's steps stop half-way."""
        from proton.vpn.connection import events
        connector = self._connector
        handle = getattr(connector, "_handle_on_event", None)
        if handle is None:
            log.warning("Proton's library is not as expected: the block goes when networking is switched off")
            return

        async def handle_event(event):
            state = connector.current_state
            if (type(event) is events.Disconnected and self._watch.network_was_lost
                    and type(state).__name__ in ("Connecting", "Connected")
                    and (state.context.kill_switch_setting or self._backend.config_value("autoReconnect"))):
                self._watch.lost_with_network(state.context.connection)
                event = events.DeviceDisconnected(event.context)
            if type(event) is events.Up:
                await self._watch.block_before_change()
            await lost.hand_over(state, event)
            if self._is_ending():       # a disconnect is waiting for Proton to be through with this
                lost.forget(connector)
            try:
                return await handle(event)
            except Exception:
                if connector.current_state is not state:
                    self._watch.stopped_half_way(connector.current_state)
                raise
        connector._handle_on_event = handle_event  # pylint: disable=protected-access

    async def _start_failed(self, exc):
        """Leaves the waiting page in a state the user can act on, and tries again
        by itself when Proton was merely unreachable (autostart before the network)."""
        log.error("Startup failed", exc_info=exc)
        name = type(exc).__name__
        unreachable = "NotReachable" in name or "NotAvailable" in name
        if unreachable and self._connector is not None and await self._watch.free_names():
            self.retry_start()       # it waits until this attempt is over
            return
        self._backend.fail_start(exc, blocked=unreachable and await self._watch.finds_only_blocks())
        if unreachable:
            self._plan_start_retry()

    def _plan_start_retry(self):
        loop = asyncio.get_running_loop()
        self._start_retry = loop.call_later(START_RETRY_SECONDS, lambda: loop.create_task(self._init()))

    def _cancel_start_retry(self):
        if self._start_retry is not None:
            self._start_retry.cancel()
            self._start_retry = None

    def retry_start(self):
        """The user asked to try the failed startup again."""
        self._runner.submit(self._init)

    async def _load(self, signed_in=False) -> bool:
        """Loads account, servers and settings. Returns False on failure (phase "error", or
        "login" if this account cannot use the VPN). signed_in: just now, so everything in
        Proton's session is new."""
        if signed_in:
            self._keep_home_of("")
        try:
            if self._connector is None:      # signed out before the start had come that far
                await self._prepare()
            await self._load_data("" if signed_in else self._backend.config_value("homeOf"))
        except Exception as exc:  # pylint: disable=broad-except
            if type(exc).__name__ == "ProtonAPIMissingScopeError":
                await self._sign_in_failed(exc)
            else:
                await self._start_failed(exc)
            return False
        return True

    async def _load_data(self, home_of):
        b = self._backend
        b.update_account(phase="loading", busy=True, loadError="")
        refresher = self._api.refresher
        refresher.set_error_callback(self._refresh_failed)
        if not self._refresher_on:    # a retry after a later step failed must not schedule twice
            await refresher.enable()
            self._refresher_on = True
        refresher.set_server_list_updated_callback(self._push_countries)
        refresher.set_server_loads_updated_callback(self._push_countries)

        self._push_account()
        self._push_countries()
        country = b.account.get("homeCountryCode")
        if home_of and country and country != home_of:      # abroad since an earlier run
            b.update_account(homeIsp="", **self._home_in(country))
        await self._push_settings()
        await self._push_split_tunneling()
        if self._stats_task is None:
            self._stats_task = asyncio.get_running_loop().create_task(self._stats_loop())

        if not self._subscribed:
            await self._take_over(self._connector.current_state)
            self._connector.register(self)
            self._subscribed = True
            self._reconnector.start()
            self._watch.start()
        state = self._connector.current_state
        if type(state).__name__ == "Connected":
            self._up = state.context.connection
        self.status_update(state, force=True)
        b.update_account(phase="ready", busy=False, loginError="")
        if type(state).__name__ == "Connected":
            self._reconnector.connection_up()      # it was up before, so losing it is worth a retry
        elif type(state).__name__ == "Error":
            self._getting_back = True              # also while nothing is tried yet, as without a network
            b.post(b.lost_before_start)

    @staticmethod
    async def _proton_app_runs() -> bool:
        return await asyncio.get_running_loop().run_in_executor(None, name_taken, PROTON_APP)

    async def _take_over(self, state):
        """Start-up: deals with what an earlier run of the app has left behind."""
        await self._watch.find_own_tun()
        kind, connection = type(state).__name__, state.context.connection
        found = connection is not None and connection._unique_id is not None  # pylint: disable=protected-access
        if not found and not await self._proton_app_runs():       # it may be connecting right now
            await self._watch.remove_unfinished()
            if kind == "Disconnected":
                async with self._connector._lock:  # pylint: disable=protected-access
                    lost.forget(self._connector)
                    await self._watch.renew_block()
        if kind == "Disconnected":
            return
        try:
            async with self._connector._lock:  # pylint: disable=protected-access
                # Proton chose the kill switch by the protocol in the settings, which
                # may have changed since; the one of another protocol blocks WireGuard.
                if (connection.protocol == "wireguard") != ((await self._api.load_settings()).protocol == "wireguard"):
                    self._connector._set_ks_impl(connection.protocol)  # pylint: disable=protected-access
                if kind == "Connected" and state.context.kill_switch_setting:
                    await self._watch.put_up_block(state)
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Could not set up the kill switch of the running connection: %r", exc)

    def _refresh_failed(self, exc):
        """Proton drops a periodic job for good after an answer it does not know (server list,
        certificate ...): all of them start again after a pause."""
        log.warning("Updating Proton's data failed: %r", exc)
        if type(exc).__name__ == "ProtonAPIAuthenticationNeeded":
            self._backend.session_ended()
            return
        if self._refresh_retry is not None or not self._refresher_on:
            return
        loop = asyncio.get_running_loop()
        # what is overdue runs right after the start, so an error soon after it is still the same one
        same = self._refresh_failures and loop.time() - self._refresh_started < REFRESH_PAUSE
        self._refresh_failures = self._refresh_failures + 1 if same else 1
        pause = min(REFRESH_PAUSE * 2 ** (self._refresh_failures - 1), MAX_REFRESH_PAUSE)
        self._refresh_retry = loop.call_later(pause, lambda: self._submit(self._restart_refresher))
        if self._refresh_failures == 3:
            self._backend.notify(tr(wallet.CLOSED) if wallet.is_closed(exc) else tr(
                "Proton liefert gerade keine neuen Daten. Serverliste und Auslastung können veraltet sein. "
                "Die App versucht es weiter."), "warning")

    async def _restart_refresher(self):
        async with self._account_lock:
            self._refresh_retry = None
            if not self._refresher_on:      # signed out meanwhile
                return
            self._refresh_started = asyncio.get_running_loop().time()
            try:
                await self._api.refresher.disable()
                await self._api.refresher.enable()
            except Exception as exc:  # pylint: disable=broad-except
                self._refresh_failed(exc)

    def login(self, username, password):
        async def run():
            async with self._account_lock:
                try:
                    result = await self._api.login(username, password)
                except Exception as exc:  # pylint: disable=broad-except
                    await self._sign_in_failed(exc)
                    return
                if result.twofa_required:
                    session = self._api._session_holder.session  # pylint: disable=protected-access
                    # not api.supports_fido2: that says no as well where the library for such keys is missing
                    self._backend.update_account(phase="twofa", busy=False,
                                                 securityKey=bool(getattr(session, "supports_fido2", None)))
                elif result.success:
                    await self._signed_in()
                else:
                    self._backend.update_account(busy=False,
                                                 loginError=tr("Benutzername oder Passwort stimmt nicht."))
        self._submit(run)

    def submit_2fa(self, code):
        page = self._code_page

        async def run():
            async with self._account_lock:
                result = failure = None
                try:
                    result = await self._api.submit_2fa_code(code)
                except Exception as exc:  # pylint: disable=broad-except
                    failure = exc
                if page != self._code_page:
                    return      # the user went back: cancel_login() ends this sign-in
                if failure is not None:
                    await self._sign_in_failed(failure)
                elif result.success:
                    await self._signed_in()
                else:
                    self._backend.update_account(busy=False, loginError=tr("Der Code stimmt nicht."))
        self._submit(run)

    def cancel_login(self):
        """The user goes back from the page for the code."""
        self._code_page += 1

        async def run():
            async with self._account_lock:       # waits for a code that is being checked
                if not self._refresher_on:       # else it was accepted right before the click
                    await self._end_session()
                self._backend.update_account(busy=False)
        self._submit(run)

    async def _signed_in(self):
        # Proton takes the first of the stored accounts at the next start: let that be this one
        try:
            self._api._session_holder._proton_sso.set_default_account(  # pylint: disable=protected-access
                self._api.account_name)
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Could not make this account the default one: %r", exc)
        await self._load(signed_in=True)

    async def _sign_in_failed(self, exc):
        log.warning("Sign-in failed: %r", exc)
        name, page = type(exc).__name__, {}
        if name == "ProtonAPIMissingScopeError":
            await self._end_session()            # the password was right, so it is stored already
            page = {"phase": "login"}
        elif await self._is_logged_in(unknown=False):
            await self._signed_in()              # only the account data are missing: the waiting page tries again
            return
        elif name == "ProtonAPIAuthenticationNeeded":
            page = {"phase": "login"}            # Proton has ended this sign-in
        self._backend.update_account(busy=False, loginError=_login_error(exc), **page)

    async def _is_logged_in(self, unknown: bool) -> bool:
        """unknown: the answer if the keyring does not give one."""
        try:
            return await daemon_job(self._api.is_user_logged_in)
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Could not ask for the sign-in: %r", exc)
            return unknown

    async def _end_session(self):
        """Ends a sign-in that will not be used, as Proton's own app does. Not with
        api.logout(): that would delete the shared settings as well."""
        try:
            session = self._api._session_holder.session  # pylint: disable=protected-access
            await asyncio.wait_for(session.logout(), SIGN_OUT_SECONDS)
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Could not end the unused sign-in: %r", exc)

    def logout(self):
        self._submit(self._logout)

    async def _logout(self):
        async with self._account_lock:
            phase = self._backend.account.get("phase")
            if phase not in ("ready", "error"):
                return
            # nothing connects from here on, network rules and Wi-Fi protection included
            self._order = asyncio.current_task()
            self._backend.update_account(phase="leaving", busy=True)
            retry = self._start_retry is not None
            self._cancel_start_retry()
            if self._reconnector is not None:
                self._reconnector.user_action()     # it may be waiting for the network
            try:
                if self._api is None:
                    raise RuntimeError(tr("Die App ist noch nicht bereit."))
                async with self._order_lock:
                    await self._log_out()
                    self._order = asyncio.current_task()     # whoever waits for the lock connects without an account
            except Exception:
                if retry:
                    self._plan_start_retry()
                self._backend.update_account(phase=phase, busy=False)
                raise
            self._backend.update_countries([])
            self._given_up, self._unapplied = "", None
            if self._connector is not None:
                await self._push_settings()              # Proton has deleted them
            self._backend.update_status(state="disconnected", error="", server="", countryCode="", protocol="",
                                        protocolId="", entryCode="", entryName="", entryLat=0.0, entryLon=0.0)
            self._backend.update_account(phase="login", name="", plan="", busy=False)

    async def _log_out(self):
        """The VPN goes first: once nobody is signed in, there is no way to end it. Raises if the user
        is still signed in. Call it with the order lock."""
        before = None
        try:
            if self._connector is None:      # the start did not get so far: the VPN of the last run may be on
                await self._prepare()
            await self._end_connection()
            await asyncio.wait_for(self._until(self._is_disconnected), DISCONNECT_SECONDS)
            before = await self._lift_permanent_block()
        except Exception as exc:  # pylint: disable=broad-except
            log.warning("Could not disconnect before signing out: %r", exc)
            if self._subscribed:             # a VPN that is still up is restored after a drop again
                self.keep_trying()
                self.status_update(self._connector.current_state, force=True)
            if wallet.is_closed(exc):
                raise
            if self._connector is not None or await daemon_job(self.tunnel_exists):
                raise RuntimeError(tr("Das VPN lässt sich gerade nicht trennen, deshalb bleibst du angemeldet. "
                                      "Versuch es gleich noch einmal.")) from exc
        was_on, self._refresher_on = self._refresher_on, False
        if self._refresh_retry is not None:
            self._refresh_retry.cancel()
            self._refresh_retry = None
        try:
            await self._api.logout()
        except Exception as exc:  # pylint: disable=broad-except
            if not await self._is_logged_in(unknown=True):
                log.warning("Signed out, but a later step failed: %r", exc)
                return
            if before is not None:
                await self._restore_settings(before)
            if was_on:
                # Proton's logout stops the refresher before it talks to the API: without it server list,
                # loads and certificate would go stale. It may wait for the network, so nothing waits for it.
                self._refresher_on = True
                self._submit(self._restart_refresher)
            raise

    async def _lift_permanent_block(self):
        """Without the VPN the permanent kill switch would block the way to Proton, for the next sign-in, too.
        Returns the settings of before, None if nothing had to be changed."""
        async with self._settings_lock:
            before, settings = await self._api.load_settings(), await self._api.load_settings()
            # Proton's app may have switched it off since it went up
            if PERMANENT not in (before.killswitch, self._connector.current_state.context.kill_switch_setting):
                return None
            settings.killswitch = 0
            await self._save_settings(before, settings)
        return before

    async def _restore_settings(self, settings):
        async with self._settings_lock:
            try:
                async with self._connector._lock:  # pylint: disable=protected-access
                    await self._apply_settings(settings)
            except Exception as exc:  # pylint: disable=broad-except
                log.warning("Could not restore the previous settings: %r", exc)
            await self._push_settings()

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

    def _show_home(self, ip, country, isp=""):
        """The user's own address has changed, with it the provider ("" = not known) and maybe the country."""
        b = self._backend
        values = {"homeIp": ip, "homeIsp": isp or ""}
        before = b.account.get("homeCountryCode", "")
        if country and iso_code(country) != iso_code(before):
            values.update(self._home_in(country))
            if not b.config_value("homeOf"):
                self._keep_home_of(before)
        b.update_account(**values)

    def _home_in(self, country) -> dict:
        """The user's place when only the country is known: in the middle of its servers."""
        place = next((c for c in self._backend.countries if iso_code(c["code"]) == iso_code(country)), None)
        return {"homeCountryCode": country.upper(), "homeCountry": country_name(country),
                **({"homeLat": place["lat"], "homeLon": place["lon"]} if place else {})}

    def _keep_home_of(self, country):
        self._backend.post(lambda: self._backend.setAppConfig("homeOf", country))

    def _push_countries(self):
        server_list = self._api.server_list
        tier = server_list.user_tier
        by_country = defaultdict(list)
        by_name = {}
        for s in server_list.logicals:
            by_country[s.exit_country.upper()].append(s)
            by_name[s.name] = s

        countries = []
        for code, servers in by_country.items():
            standard = [s for s in servers if "secureCore" not in _features(s)]
            located = standard or servers
            usable = [s for s in servers if s.enabled and s.tier <= tier]
            plain = [s for s in usable if fits(_features(s))]
            countries.append({
                "code": code,
                "name": country_name(code),
                "load": min((s.load for s in plain), default=-1),
                "count": len(servers),
                "cities": len({s.city for s in standard if s.city}),
                "lat": sum(s.latitude for s in located) / len(located),
                "lon": sum(s.longitude for s in located) / len(located),
                "locked": not plain,
                # the plan includes servers here, they only don't work at the moment
                "maintenance": not plain and any(s.tier <= tier and fits(_features(s)) for s in servers),
                **matches(_features(s) for s in usable),
            })
        countries.sort(key=lambda c: sort_key(c["name"]))
        self._by_country = {code: servers for code, servers in by_country.items()}
        self._by_name = by_name
        self._backend.update_countries(countries)
        # the server in use has a new load, too
        if self._connector is not None and self._connector.is_connected:
            server = by_name.get(self._connector.current_connection.server_name)
            if server is not None and self._backend.status.get("server") == server.name:     # else the next one is shown
                self._backend.update_status(load=server.load)
        memory.give_back()

    def servers_for(self, code):
        tier = self._tier()
        result = []
        for s in self._by_country.get(code.upper(), []):
            has = _features(s)
            sc, enabled = "secureCore" in has, s.enabled
            result.append({
                "name": s.name,
                "city": (tr("Secure Core über {country}", country=country_name(s.entry_country)) if sc else s.city)
                        or tr("Weitere"),
                "load": s.load,
                "enabled": enabled,
                "locked": s.tier > tier,
                "maintenance": not enabled,
                "p2p": "p2p" in has, "tor": "tor" in has,
                "secureCore": sc, "streaming": "streaming" in has,
            })
        result.sort(key=lambda r: (r["secureCore"], r["city"], _server_number(r["name"])))
        return result

    def _tier(self) -> int:
        server_list = getattr(self._api, "server_list", None)      # None: nobody is signed in
        return (server_list.user_tier or 0) if server_list is not None else 0

    def candidates(self, entries, feature="", secure_core=False):
        """Usable servers for entries (country codes and server names; [] = all),
        as {"name", "country", "load", "score"}. Named servers are taken as they
        are; for countries, feature and Secure Core decide."""
        tier = self._tier()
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
            if s.name not in explicit and not fits(_features(s), feature, secure_core):
                continue
            out.append({"name": s.name, "country": s.exit_country.upper(), "load": s.load,
                        "score": _score(s)})
        return out

    def server_usable(self, name) -> bool:
        server = self._by_name.get(name) or self._by_name.get(name.upper())
        return server is not None and server.enabled and server.tier <= self._tier()

    def latency_targets(self):
        """A few lightly loaded standard servers per country, with the address to ping."""
        from .latency import PER_COUNTRY

        tier = self._tier()
        out = []
        for code, servers in self._by_country.items():
            usable = [s for s in servers if s.enabled and s.tier <= tier and fits(_features(s))]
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
        return {"entryIp": str(getattr(connection, "server_ip", "") or ""), "ports": ports}

    def _available_protocol_ids(self) -> set:
        return {cls.protocol for group in ("generic", "protun")
                for cls in self._connector.iter_available_protocols(group)}

    def refresh_settings(self):
        """The window comes up: Proton's own app may have changed something meanwhile."""
        async def run():
            if self._connector is None:
                return
            async with self._settings_lock:
                shown = self._backend.settings.get("killSwitch")
                settings = await self._api.load_settings()
                setting = settings.killswitch
                if self._is_disconnected():      # Proton's app has put up its block or lifted it already
                    self._set_kill_switch(settings)
                await self._push_settings()
                await self._push_split_tunneling()
            state = self._connector.current_state
            if (setting != shown and setting != state.context.kill_switch_setting
                    and type(state).__name__ != "Disconnected"):
                self._backend.notify(tr("Der Kill Switch wurde in der offiziellen Proton-App umgestellt. "
                                        "Hier gilt das ab der nächsten Verbindung."), "warning")
        self._submit(run)

    def _set_kill_switch(self, settings):
        """Tells Proton's library, while there is no connection, what the settings file says."""
        from proton.vpn.connection.enum import KillSwitchSetting
        self._connector._set_ks_setting(  # pylint: disable=protected-access
            KillSwitchSetting(settings.killswitch), settings.protocol)

    async def _follow_kill_switch(self):
        """Proton's library has left the block as the kill switch was during the connection. Proton's app may
        have changed it meanwhile, and without a connection the window goes by the settings file."""
        async with self._settings_lock:
            settings = await self._api.load_settings()
            async with self._connector._lock:  # pylint: disable=protected-access
                state = self._connector.current_state
                if not self._is_disconnected() or settings.killswitch == state.context.kill_switch_setting:
                    return
                self._set_kill_switch(settings)
                try:
                    await self._watch.finish(state)
                finally:                         # the watch tries it again, and the window must not say otherwise
                    await self._push_settings()

    def _kill_switch_in_force(self) -> int:
        """The one of the running connection; the setting may have been changed in Proton's app since."""
        return int(self._connector.current_state.context.kill_switch_setting or 0)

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
        if self._connector.is_connected:
            if self._active_dns is None:
                # a connection that was already up when the app started: it
                # runs with the settings as they are now, at the first load
                self._active_dns = in_use
            in_use = list(self._active_dns)
        self._backend.update_settings({
            "killSwitch": int(settings.killswitch),
            "killSwitchInForce": self._kill_switch_in_force(),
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
        """Saves new, and applies it as soon as that does no harm; if it fails, the old settings are put back.

        Proton writes the settings to disk before it applies them, so without
        this a failed change would stay saved while the UI shows the old value.
        """
        # Proton changes its state first and its blocks after that, with the settings of before:
        # both at once would leave a block that no setting explains, or lift the one just asked for.
        async with self._connector._lock:  # pylint: disable=protected-access
            now = self._may_apply(old, new)
            store = self._apply_settings if now else self._write_settings
            try:
                await store(new)
            except Exception:
                try:
                    await store(old)
                except Exception as exc:  # pylint: disable=broad-except
                    log.warning("Could not restore the previous settings: %r", exc)
                raise
            self._unapplied = None if now else self._unapplied or old
            waiting = self._connector.current_state.context.reconnection
            if waiting is not None:      # made with the settings of before, and not started yet
                await waiting.update_settings(new)
        if self._given_up == FLAPPING_BLOCKED and not self._is_blocked(self._connector.current_state):
            self._given_up = FLAPPING      # as if it had given up without the kill switch
            self._submit(self._clean_up)

    def _may_apply(self, old, new) -> bool:
        """Applying takes down the block that Proton puts up, also with the kill switch off, while a connection is
        being set up or changed, and leaves there if that fails. Until that is over the file is enough: the next
        connection takes the settings from there, and this one gets them once it is up (_apply_saved)."""
        if type(self._connector.current_state).__name__ == "Error":
            # nothing else matters without a connection; and one without the kill switch cannot get it any more
            return old.killswitch != new.killswitch and not self._runs_without_kill_switch()
        return self._connector.is_connected or self._is_disconnected()

    async def _apply_saved(self):
        """Proton gets what could only be saved while it was busy with a connection."""
        async with self._settings_lock:
            old, new = self._unapplied, await self._api.load_settings()
            if old is None or not self._may_apply(old, new):
                return               # the next state leads here again
            self._unapplied = None
            try:
                await self._save_settings(old, new)
            finally:
                await self._push_settings()

    async def _apply_settings(self, settings):
        """Call it with the connector's lock."""
        if self._tier() > 0:
            # Proton's library sends nothing if the features equal those of the free plan, so
            # switching one back while connected would never reach the VPN server.
            settings.features.are_free_tier_defaults = lambda: False
        now = settings
        if settings.killswitch and self._runs_without_kill_switch():
            # switched on in Proton's app: under this connection its block would stop the VPN itself
            now = copy.deepcopy(settings)
            now.killswitch = 0
        try:
            await self._api.save_settings(now)
        except Exception as exc:  # pylint: disable=broad-except
            # Split tunneling is Proton's last step, and its service carries the order out, however late.
            if (type(exc).__name__ != "SplitTunnelingError"
                    or not isinstance(exc.__cause__, (TimeoutError, asyncio.TimeoutError))):
                raise
            log.warning("Proton's split tunneling service is slow: %r", exc)
        if now is not settings:
            await self._write_settings(settings)
        if self._backend.status.get("state") == "error":
            self._backend.update_status(blocked=self._internet_blocked())

    async def _write_settings(self, settings):
        """Only into the file: Proton reads it for the next connection."""
        await asyncio.get_running_loop().run_in_executor(
            None, self._api._settings_persistence.save, settings)  # pylint: disable=protected-access

    def _runs_without_kill_switch(self) -> bool:
        """Proton prepares its block, with the way around it for WireGuard's own packets, only while connecting."""
        return not self._is_disconnected() and not self._connector.current_state.context.kill_switch_setting

    def save_setting(self, key, value):
        async def run():
            if self._api is None or self._connector is None:
                raise RuntimeError(tr("Die App ist noch nicht bereit."))
            old = await self._api.load_settings()
            settings = await self._api.load_settings()
            f = settings.features
            note = ""
            if key == "killSwitch":
                if int(value) and self._runs_without_kill_switch():
                    # the window locks this; the connection was only just asked for
                    await self._push_settings()
                    raise RuntimeError(tr("Trenne zuerst, dann lässt sich der Kill Switch einschalten."))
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
                if value and not settings.custom_dns.get_enabled_ipv4_ips():
                    await self._push_settings()
                    raise RuntimeError(tr("Füge auch eine IPv4-Adresse hinzu, sonst fragt der Tunnel weiter Protons DNS-Server."))
                settings.custom_dns.enabled = bool(value)
                if settings.custom_dns.enabled and f.netshield:
                    f.netshield = 0
                    note = tr("NetShield ist aus, weil eigener DNS aktiv ist.")
            elif key == "customDnsServers":
                from proton.vpn.core.settings import CustomDNSEntry
                entries = [CustomDNSEntry.new_from_string(str(ip).strip()) for ip in value or []]
                unique = {e.ip: e for e in entries}
                settings.custom_dns.ip_list = list(unique.values())
                if settings.custom_dns.enabled and not settings.custom_dns.get_enabled_ipv4_ips():
                    settings.custom_dns.enabled = False
                    note = tr("Eigener DNS ist aus, weil keine IPv4-Adresse mehr in der Liste steht.")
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
            retrying = key == "protocol" and self._reconnector.is_waiting
            try:
                await self._save_settings(old, settings)
            finally:
                # also after a failure, so switches fall back to the real value
                await self._push_settings()
            if key == "killSwitch" and self._start_retry is not None:
                self.retry_start()             # the block may have been what kept Proton unreachable
            dns_changed = self._dns_list(old) != self._dns_list(settings)
            if retrying:
                if self._retry_protocol(settings) == settings.protocol:
                    self._reconnector.retry_now()
                else:
                    note = tr("Das neue Protokoll gilt erst, wenn du abbrichst und neu verbindest.")
            elif self._connector.is_connection_active and key == "protocol":
                note = tr("Das neue Protokoll gilt ab der nächsten Verbindung.")
            elif self._connector.is_connection_active and dns_changed:
                note = " ".join(x for x in (note, tr("Der DNS-Server wechselt bei der nächsten Verbindung.")) if x)
            if note:
                self._backend.notify(note)
        self._submit(self._serialized(run))

    # ---------- connecting ----------
    def _connect_to(self, pick, profile=None):
        """pick chooses the server from Proton's list."""
        if not self._ready():
            return
        self._getting_back = self._getting_back or self._reconnector.is_waiting      # else gone with the second click
        self._reconnector.user_action()
        self._submit(self._connect, pick, profile)

    def connect_fastest(self):
        self._connect_to(lambda sl: sl.get_fastest())

    def connect_country(self, code):
        self._connect_to(lambda sl: sl.get_fastest_in_country(code.upper()))

    def connect_server(self, name):
        self._connect_to(lambda sl: sl.get_by_name(name))

    def connect_best(self, code, feature, secure_core):
        self._connect_to(lambda sl: _pick_best(sl, code, feature, secure_core))

    def connect_profile(self, profile):
        self._connect_to(lambda sl: _pick_best(
            sl, profile.get("country", ""), profile.get("feature", ""), profile.get("secureCore", False)), profile)

    async def _apply_profile_settings(self, profile):
        old = await self._api.load_settings()
        settings = await self._api.load_settings()
        f = settings.features
        changed = False
        if not self._tier() and (profile.get("netShield", -1) > 0 or profile.get("portForwarding")):
            # Proton's servers refuse both without a subscription
            profile = {**profile, "netShield": 0, "portForwarding": False}
            self._backend.notify(tr("NetShield und Port Forwarding sind im kostenlosen Tarif nicht enthalten."))
        wanted = profile.get("protocol") or ""
        if wanted and wanted != settings.protocol:
            if wanted in self._available_protocol_ids():
                self._check_protocol_change(wanted, settings)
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

    def _must_disconnect_first(self, protocol, settings) -> bool:
        """Proton chooses its kill switch by the protocol, but only when really disconnected:
        the one for the other protocols would swallow WireGuard's own packets."""
        state = self._connector.current_state
        return bool(protocol == "wireguard" and settings.killswitch
                    and (type(state).__name__ != "Disconnected" or state.context.reconnection)
                    and state.context.connection.protocol != "wireguard")

    def _check_protocol_change(self, protocol, settings):
        if self._must_disconnect_first(protocol, settings):
            raise DisconnectFirst(tr("Mit eingeschaltetem Kill Switch geht der Wechsel zu WireGuard nur ohne "
                                  "Verbindung. Trenne zuerst."))

    def signed_in(self) -> bool:
        return self._api is not None and self._api.is_user_logged_in()

    def _check_session(self):
        """Without a session Proton refuses every attempt, and no new one can change that."""
        if not self.signed_in():
            raise SessionEnded(tr(SESSION_ENDED))

    async def _connect(self, pick, profile=None):
        order = self._order = asyncio.current_task()
        try:
            self._check_session()
            server = pick(self._api.server_list)      # first: without one, a profile changes no setting
            if self._order_lock.locked() or self._settings_lock.locked():
                # the click shows even if something else has to end first
                self._backend.update_status(state="connecting", ahead=True, **self._server_fields(server))
            async with self._order_lock, self._settings_lock:
                if self._order is order:
                    await self._start_connection(server, profile, order)
            if self._order is order:
                self._getting_back = False
        except Exception as exc:  # pylint: disable=broad-except
            if self._order is not order:
                log.info("An overtaken connection failed: %r", exc)
                return
            if self._ending is not None and not self._ending.done():
                self._order = self._ending           # the disconnect before this order goes on
            if isinstance(exc, SessionEnded):
                self._given_up = SESSION_ENDED
            elif self._getting_back:
                self._reconnector.keep_trying()      # nothing came of this order
            # Nothing changed on Proton's side, so no status update will follow:
            # show what the connector really does (still connected to the old
            # server, or not connected at all) instead of "connecting" forever.
            self.status_update(self._connector.current_state, force=True)
            self._backend.connect_refused(isinstance(exc, DisconnectFirst))
            raise

    async def _start_connection(self, server, profile, order):
        """Call it with the settings lock."""
        if profile is not None:
            await self._apply_profile_settings(profile)
        settings = await self._api.load_settings()
        await self._push_settings()      # Proton's app may have changed them
        protocol = settings.protocol
        available = protocol in self._available_protocol_ids()
        self._check_protocol_change(protocol if available else "wireguard", settings)
        if self._order is not order:
            return
        # Show the target right away so the map can start animating.
        self._backend.update_status(state="connecting", ahead=True, **self._server_fields(server))
        vpn_server = self._connector.get_vpn_server(server, self._api.refresher.client_config)
        if not available:
            # e.g. Stealth was chosen, then the beta package was removed
            self._backend.notify(tr("{protocol} ist auf diesem System nicht verfügbar. Die App verbindet mit {fallback}.",
                                    protocol=protocols.label(protocol), fallback=protocols.label("wireguard")))
            # saved, not only passed on: Proton picks the kill switch by the
            # protocol in the settings, and the switch shows the real one
            old = copy.deepcopy(settings)
            settings.protocol = protocol = "wireguard"
            try:
                await self._save_settings(old, settings)
            finally:
                await self._push_settings()
        await self._watch.clear_the_way()
        if self._order is order:
            self._stand_ins.clear()
            await self._connector.connect(vpn_server, protocol=protocol)
            self._wanted = server        # Proton reports it only when the connection before has ended
            self._unapplied = None       # it was made with what is in the file

    def disconnect(self):
        if not self._ready():
            return
        self._getting_back = False
        self._reconnector.user_action()
        self._submit(self._disconnect)

    async def _disconnect(self):
        self._order = self._ending = asyncio.current_task()
        self._forget_connection()
        async with self._order_lock:
            await self._end_connection()

    async def _clean_up(self):
        """Disconnects after giving up, unless something newer has begun."""
        async with self._order_lock:
            if self._given_up:
                await self._end_connection()

    def _is_ending(self) -> bool:
        """The user's last order is a disconnect, and Proton is not through with it."""
        return self._order is self._ending and self._is_ordered()

    def _forget_connection(self):
        """It ends because somebody wants it to. Without one, what is stored is that of Proton's own app."""
        state = self._connector.current_state
        if type(state).__name__ != "Disconnected" or state.context.reconnection:
            lost.forget(self._connector)

    async def _end_connection(self):
        """Ends the connection, also one that Proton is only on the way to (call it with the order lock)."""
        async with self._connector._lock:  # pylint: disable=protected-access
            self._forget_connection()
            await self._watch.tidy_blocks()
            state = self._connector.current_state
            waiting, state.context.reconnection = state.context.reconnection, None
            if type(state).__name__ == "Disconnected":
                # Proton has nothing to end and would report nothing: the network took the
                # VPN with it, or a step of Proton's failed on the way to the next server.
                try:
                    if waiting is not None:
                        await self._watch.finish(state)
                finally:
                    self.status_update(state, force=True)
                return
            if type(state).__name__ == "Disconnecting":
                await state.run_tasks()      # Proton ignores a second order, also if its step for the first one failed
                return
        await self._connector.disconnect()

    def restore_lost(self):
        """The connection that ended while the app was not running comes back, as after any drop."""
        self._reconnector.restore()

    def retry_now(self):
        if self._reconnector is not None:
            self._reconnector.retry_now()

    def keep_trying(self):
        """Call right after connect_*: retry even if the first attempt fails."""
        if self._reconnector is not None:
            self._reconnector.keep_trying()

    async def _repeat(self, refused):
        """Connects again, unless something newer was ordered than the attempt Proton has refused."""
        if self._order is refused:
            await self._reconnect()

    async def _reconnect(self):
        """Brings the dropped connection back (Reconnector callback)."""
        if self._is_ordered() and self._order is not self._attempt:
            return      # the user wants something else; if nothing comes of it, the attempts go on
        order = self._order = self._attempt = asyncio.current_task()
        async with self._order_lock:
            if self._order is not order:
                return
            try:
                self._check_session()
                await self._try_again(order)
            except SessionEnded:
                self._reconnector.user_action()
                self._given_up = SESSION_ENDED
                self.status_update(self._connector.current_state, force=True)
                self._report(tr(SESSION_ENDED), advise=False)
            except Exception as exc:
                if self._order is order:      # else something newer shows what comes of it
                    if not self._reconnector.is_waiting:
                        self.status_update(self._connector.current_state, force=True)
                    elif isinstance(exc, NoServerError):
                        self._backend.update_status(state="error", error=str(exc), blocked=self._internet_blocked())
                        self._report(str(exc))
                    else:
                        # back to "interrupted"; the reconnector schedules the next attempt
                        self._backend.update_status(state="error", blocked=self._internet_blocked())
                raise

    async def _try_again(self, order):
        connection = self._connector.current_connection
        if connection is None:
            raise RuntimeError("No previous connection to restore")
        server = self._server_to_retry()
        self._backend.update_status(state="connecting", ahead=True, **self._server_fields(server))
        vpn_server = self._connector.get_vpn_server(server, self._api.refresher.client_config)
        async with self._settings_lock:
            protocol = self._retry_protocol(await self._api.load_settings())
            await self._push_settings()
            await self._watch.clear_the_way()
            if self._order is order:
                await self._connector.connect(vpn_server, protocol,
                                              connection.backend if protocol == connection.protocol else None)
                self._unapplied = None

    def _server_to_retry(self):
        """The server that was asked for. If it is gone, or after some failures every second time, another one of its
        kind: with everything blocked, Proton's list never learns that a server has failed."""
        wanted, attempts = self._wanted, self._reconnector.attempts
        if wanted is None:
            raise NoServerError(tr("Kein passender Server verfügbar."))
        server_list = self._api.server_list
        server = next((s for s in server_list.logicals if s.id == wanted.id and s.enabled), None)
        if server is None or attempts > SAME_SERVER_ATTEMPTS and attempts % 2 == 0:
            other = _stand_in(server_list, wanted, self._stand_ins)
            if other is not None:
                self._stand_ins[other.name] = self._stand_ins.get(other.name, 0) + 1
                return other
        if server is None:
            country, kind = country_name(wanted.exit_country), protection(_features(wanted))
            raise NoServerError(tr("In {country} ist kein anderer Server mit {kind} frei.",
                                   country=country, kind=PROTECTION[kind])
                                if kind else tr("Kein Server in {country} verfügbar.", country=country))
        return server

    def _retry_protocol(self, settings) -> str:
        """The protocol of the lost connection, or the one chosen since: a network may block the first one."""
        before = self._connector.current_connection.protocol
        if (settings.protocol not in self._available_protocol_ids()
                or self._must_disconnect_first(settings.protocol, settings)):
            return before
        return settings.protocol

    def _restored(self):
        name = self._connector.current_connection.server_name
        self._backend.notify(tr("Verbindung wiederhergestellt, jetzt über {server}.", server=name) if name in self._stand_ins
                             else tr("Verbindung wiederhergestellt."), "restored")

    def _report(self, reason, advise=True):
        """Tells the user once why there is no VPN, also with the window closed."""
        if reason != self._reported:
            self._reported = reason
            self._backend.connection_failed(reason, advise)

    # ---------- split tunneling ----------
    async def _push_split_tunneling(self, token=None):
        """token: Backend.split_generation of the change this answers."""
        settings = await self._api.load_settings()
        st = settings.features.split_tunneling
        self._backend.update_split_tunneling({
            "available": bool(self._connector.is_split_tunneling_available)
                         and (self._api.server_list.user_tier or 0) > 0,
            "enabled": bool(st.enabled),
            "mode": st.mode.value,
            "apps": list(st.get_config().app_paths),
            "appsByMode": {"exclude": list(st.exclude.app_paths), "include": list(st.include.app_paths)},
        }, token=token)

    def save_split_tunneling(self, data):
        self._split_changes.append((self._backend.split_generation, data))

        async def run():
            # All that were clicked so far, also while saving: each save takes up to a second, and
            # a connection asked for after the last click must not start before the last one is saved.
            while self._split_changes:
                changes = [self._split_changes.popleft() for _ in range(len(self._split_changes))]
                try:
                    await self._save_split_changes([data for _, data in changes])
                finally:
                    # also after a failure: the UI took the values over at once
                    await self._push_split_tunneling(changes[-1][0])
        self._submit(self._serialized(run))

    async def _save_split_changes(self, changes):
        from proton.vpn.core.settings.split_tunneling import SplitTunnelingMode
        if not self._is_disconnected():
            # Proton's service would leave programs that are running where they are, and
            # hear nothing at all of a change while the VPN is not up.
            raise RuntimeError(tr("Trenne zuerst das VPN, dann lässt sich Split Tunneling ändern."))
        old = await self._api.load_settings()
        settings = await self._api.load_settings()
        st = settings.features.split_tunneling
        for data in changes:
            if "enabled" in data:
                st.enabled = bool(data["enabled"])
            if "mode" in data:
                st.mode = SplitTunnelingMode(data["mode"])
            if "apps" in data:
                # In place: this works with every version of Proton's library, some keep lists and
                # some tuples. Addresses stay as they are; Proton's service does not use them.
                config = st.get_config()
                config.app_paths = type(config.app_paths)(data["apps"])
        await self._save_settings(old, settings)

    def _is_disconnected(self) -> bool:
        """Really, not only on the way to the next server."""
        state = self._connector.current_state
        return type(state).__name__ == "Disconnected" and not state.context.reconnection

    async def _sync_split_tunneling(self, state) -> dict:
        """Compares the rules that Proton's split tunneling service has with the user's, and puts those
        back in force if they differ. state: "connecting" or "connected". Returns what it
        found in the form of Backend.splitTunneling, with "foreign" if it was not the user's; {} without an answer."""
        kind, context = type(state).__name__, state.context
        service, setting = context.split_tunneling, context.split_tunneling_setting
        if service is None:
            return {}

        def rules(config):
            apps = sorted(filter(None, config.app_paths)) if config else []
            return {"enabled": True, "mode": config.mode.value, "apps": apps} if apps else {"enabled": False}
        async with self._connector._lock:  # pylint: disable=protected-access
            if self._connector.current_state is not state or kind not in ("Connecting", "Connected"):
                return {}        # Proton gives or clears the rules on its way to the next state
            own = setting.get_config() if setting.enabled else None
            # Proton gives them once connected. While connecting there are none yet, or still the
            # user's from the last server. Others would hold on to the programs that are running.
            wanted = own if kind == "Connected" and not context.kill_switch_setting else None
            try:
                found = rules(await asyncio.wait_for(service.get_config(), 5))
            except Exception as exc:  # pylint: disable=broad-except
                log.warning("Could not ask for the rules for split tunneling: %r", exc)
                return {}
            # Proton itself leaves the user's in force if the kill switch comes on after an error
            foreign = found not in (rules(wanted), rules(own))
            if foreign:
                log.warning("Proton's split tunneling service had other rules than the setting")
                self._backend.notify(
                    tr("Protons Split-Tunneling-Dienst hatte andere Regeln als du. Die App stellt deine wieder "
                       "her. Starte offene Apps danach neu."), "warning")
            if foreign or kind == "Connected" and found != rules(wanted):
                try:
                    await service.clear_config()     # only from scratch does it look at programs already running
                    if wanted is not None:
                        await service.set_config(wanted)
                except Exception as exc:  # pylint: disable=broad-except
                    log.warning("Could not correct the rules for split tunneling: %r", exc)
        return {**found, "available": True, "foreign": foreign}

    # ---------- leak test ----------
    def _find_tunnel_card(self) -> str:
        """Asks NetworkManager for the network card of the current connection (blocks)."""
        connection = self._connector.current_connection
        if connection is None:
            return ""
        # Proton offers no public way to the UUID; without it the card is found by its name
        return leaktest.tunnel_card(getattr(connection, "_unique_id", None) or "")

    async def _ask_location(self) -> dict:
        """The address Proton's API sees, {} if it cannot be reached."""
        try:
            from proton.vpn.session.utils import rest_api_request
            session = self._api._session_holder.session  # pylint: disable=protected-access
            return await asyncio.wait_for(rest_api_request(session, "/vpn/v1/location"), 15) or {}
        except Exception as exc:  # pylint: disable=broad-except
            log.info("Location check failed: %r", exc)
            return {}

    async def _find_visible_ip(self, connection):
        """Replaces the address the VPN server names for itself by the one websites see."""
        b = self._backend
        if leaktest.app_outside_tunnel(dict(b.splitTunneling), self._kill_switch_in_force(),
                                       str(connection.protocol or "")):
            return
        address = (await self._ask_location()).get("IP", "")
        if self._ip_asked_for is connection and address and address != b.account.get("homeIp"):
            self._visible_ip = address
            b.update_status(ip=address, ipFromServer=False)

    def run_leak_test(self):
        b = self._backend
        token = b.leak_generation     # changes with everything the result depends on

        async def run():
            status = b.status
            state, protocol = status.get("state"), status.get("protocolId", "")
            connected = state == "connected"
            in_force = self._kill_switch_in_force()
            kill_switch = int(b.settings.get("killSwitch", 0)) or in_force       # it blocks although it is off by now
            tunnel = await daemon_job(self._find_tunnel_card) if state != "disconnected" else ""
            server_ip = self.connection_details().get("entryIp")
            servers = [server_ip, *self._watch.servers] if server_ip else list(self._watch.servers)
            rows = [
                daemon_job(leaktest.run_dns_check, tunnel),
                daemon_job(leaktest.run_ipv6_check, tunnel),
                # after a drop the kill switch must block too, not only while connected
                daemon_job(leaktest.run_kill_switch_check, kill_switch, state in ("connected", "error"), tunnel, servers)]
            if connected:
                rows += [daemon_job(leaktest.run_dns_server_check, tunnel, b.settings.get("customDnsList") or [],
                                    protocol.startswith("openvpn")),
                         daemon_job(leaktest.run_routes_check, servers, tunnel)]
            # all at once: in a dead tunnel each of the slow ones waits for its time limit
            location, probe, rows = await asyncio.gather(
                self._ask_location(), daemon_job(leaktest.run_webrtc_probe, tunnel), asyncio.gather(*rows))
            if token != b.leak_generation:
                return     # the connection or a setting changed meanwhile

            public_ip = location.get("IP", "")
            if public_ip and state == "disconnected":
                # without VPN this is the real address: keep it for later comparisons
                self._show_home(public_ip, location.get("Country"), location.get("ISP"))
            split = b.splitTunneling
            if connected:
                split = {**split, **await self._sync_split_tunneling(self._connector.current_state)}
            # "only these apps" may let this app through all the same (see run.sh):
            # the address the app really has decides
            outside = (connected and leaktest.app_outside_tunnel(split, in_force, protocol)
                       and not leaktest.near(public_ip, self._exit_ip))
            common = {"home_ip": b.account.get("homeIp", ""), "exit_ip": self._exit_ip, "connected": connected,
                      "tor": "tor" in (status.get("features") or []),
                      # after an error a silent tunnel may hold the traffic, too
                      "blocked": status["blocked"] if state == "error" else bool(leaktest.kill_switch_cards())}
            if outside:
                ip = leaktest.check("ip", "skip",
                                    tr("Split Tunneling „Nur diese“: Die App selbst läuft außerhalb "
                                       "des VPN und sieht deshalb {address}. Prüfe die Adresse im Browser.",
                                       address=public_ip or "?"))
            else:
                ip = leaktest.ip_check(public_ip, server_country=status.get("countryCode", ""),
                                       seen_country=location.get("Country", ""), isp=location.get("ISP", ""), **common)
            webrtc = leaktest.webrtc_check(
                probe=probe, split=split if leaktest.split_active(split, in_force, protocol) else None, **common)
            order = ("ip", "dns", "dnsserver", "ipv6", "routes", "killswitch", "webrtc")
            b.update_leak_test(sorted([ip, webrtc, *rows], key=lambda c: order.index(c["id"])), token=token)
        self._runner.submit(run, on_error=lambda exc: b.update_leak_test([], str(exc), token=token))

    # ---------- NetShield counter ----------
    async def _stats_loop(self):
        while True:
            asked = self._backend.netshield.get("available") or self._stats_failure
            await asyncio.sleep(STATS_INTERVAL if asked else 5)
            if self._backend.config_value("netshieldNames") and not self._names_tried and self._is_filtering():
                await self._watch_names(True)
            await self.refresh_netshield_stats()

    def _is_filtering(self) -> bool:
        """The lookups of this computer go to NetShield."""
        b = self._backend
        return (b.status.get("state") == "connected" and bool(b.settings.get("netShield"))
                and not (b.settings.get("customDns") or {}).get("enabled"))

    async def _watch_names(self, on: bool):
        self._names_tried = True
        await (self._blocked_names.start() if on else self._blocked_names.stop())

    def watch_blocked_names(self, on: bool):
        """The user has switched the list of blocked addresses on or off, or wants to be asked again."""
        self._runner.submit(self._watch_names, on)

    async def refresh_netshield_stats(self):
        b = self._backend
        connection = self._connector.current_connection if self._connector else None
        if (not b.config_value("netshieldStats") or b.status.get("state") != "connected"
                or connection is None or not b.settings.get("netShield")):
            if b.netshield.get("available") or b.netshield.get("error"):
                b.update_netshield(available=False, error="")
            self._stats_failure = ""
            return
        try:
            creds = self._connector.credentials.pubkey_credentials
            stats = await fetch_stats(connection.server_domain, creds.certificate_pem, creds.get_ed25519_sk_pem())
            b.update_netshield(source=connection.server_domain, available=True, error="", **stats)
            self._stats_failure = ""
        except Exception as exc:  # pylint: disable=broad-except
            if repr(exc) != self._stats_failure:     # one line per reason, not one per attempt
                self._stats_failure = repr(exc)
                log.info("NetShield statistics unavailable: %r", exc)
            b.update_netshield(available=False, error=(
                tr("Mit der installierten Version von Protons Bibliothek geht der Zähler nicht.")
                if isinstance(exc, Unsupported) else tr("Der VPN-Server liefert gerade keine Zahlen.")))

    async def _stop_stats(self):
        await self._watch.stop()
        await self._blocked_names.stop()
        self._stats_task.cancel()
        try:
            await self._stats_task
        except asyncio.CancelledError:
            pass

    def refresh_stats_now(self):
        self._runner.submit(self.refresh_netshield_stats)

    def _server_fields(self, server):
        if server is None:
            return {}
        return {
            "server": server.name,
            "countryCode": server.exit_country.upper(),
            "countryName": country_name(server.exit_country),
            "city": server.city or "",
            "load": server.load,
            "lat": server.latitude, "lon": server.longitude,
            "features": list(_features(server)),
            **entry_fields(server.entry_country, server.exit_country),
        }

    # Called by Proton's VPNConnector (from the asyncio thread).
    def status_update(self, state, force=False):
        before = self._watch.told
        if state is before and not force:
            return      # Proton's own steps took so long that the watch has shown it already
        self._watch.heard(state)
        if self._watch.refused_once(state):
            if not self._is_ordered():      # else something newer is on its way already
                self._submit(self._repeat, self._order)
            return
        kind = type(state).__name__.lower()
        connection = state.context.connection
        if kind == "disconnected" and getattr(state.context, "reconnection", None) and not force:
            # Only a stop on the way to the next server (switching servers,
            # reconnecting); Proton keeps the kill switch up and connects again
            # at once. Showing "not protected" in between would be wrong.
            return
        if kind == "disconnected" and type(before).__name__ == "Connected":
            # Proton goes through "disconnecting" for every disconnect ordered here.
            self._say_ended_outside(state)
        elif kind == "connecting":
            self._starting, self._interface_up = connection, None
        elif kind == "connected" and self._is_unanswered(state):
            kind = "connecting"
        values = {"state": kind if kind in (
            "disconnected", "connecting", "connected", "disconnecting", "error") else "disconnected"}

        server = self._by_name.get(connection.server_name) if connection is not None else None
        if connection is not None:
            values.update(self._server_fields(server))
            values["server"] = connection.server_name
            values["protocolId"] = str(connection.protocol or "")
            values["protocol"] = protocols.label(values["protocolId"], getattr(connection, "ui_protocol", ""))

        if kind == "connecting" and connection is not None:
            # the servers this tunnel is set up with; the leak test compares with them
            self._active_dns = self._dns_list(connection.settings)
            self._backend.update_settings({"customDnsList": list(self._active_dns)})
        in_force = self._kill_switch_in_force()
        if self._backend.settings.get("killSwitchInForce") != in_force:      # new with each connection
            self._backend.update_settings({"killSwitchInForce": in_force})
        if kind == "disconnected":
            self._submit(self._follow_kill_switch)
        if kind in ("connecting", "connected"):
            self._runner.submit(self._sync_split_tunneling, state)
        if kind != "connected":
            self._tunnel_card = ""
        elif not self._tunnel_card:
            self._runner.submit(self._watch_traffic, connection)

        event_ctx = getattr(state.context.event, "context", None)
        details = getattr(event_ctx, "connection_details", None)
        # device_ip is the user's own address as the VPN server sees it. Websites
        # do not see server_ipv4 / server_ipv6, but a neighbour of it.
        exit_ip = (getattr(details, "server_ipv4", None) or getattr(details, "server_ipv6", None)
                   if details else None)
        if kind == "connected":
            if exit_ip:
                self._exit_ip = str(exit_ip)
            tor = "tor" in values.get("features", ())
            if self._ip_asked_for is not connection and not tor:
                self._ip_asked_for, self._visible_ip = connection, ""
                self._runner.submit(self._find_visible_ip, connection)
            values["ip"] = "" if tor else self._visible_ip or self._exit_ip
            values["ipFromServer"] = not tor and not self._visible_ip
            own_ip = str(details.device_ip) if details and details.device_ip else ""
            if own_ip and own_ip != self._backend.account.get("homeIp"):
                self._show_home(own_ip, details.device_country)
        else:
            self._exit_ip, self._ip_asked_for = "", None
            values["ip"], values["ipFromServer"] = "", False
        values["forwardedPort"] = getattr(event_ctx, "forwarded_port", None) or 0

        if kind == "error":
            event_name = _event_name(state)
            source = ERROR_TEXT.get(event_name, CONNECTION_FAILED)
            values["error"], values["errorSource"] = tr(source), source
            values["blocked"] = self._internet_blocked()
        else:
            values["error"] = values["errorSource"] = ""
            values["blocked"] = values["noNames"] = False
        if kind == "disconnected":
            self._active_dns = None     # the next connection sets it again
            values.update(server="", countryCode="", countryName="", city="", load=-1, protocol="", protocolId="",
                          entryCode="", entryName="", entryLat=0.0, entryLon=0.0)

        # The reconnector goes first, so the UI gets "retry in n s" together
        # with the error instead of a short "failed" in between.
        if self._reconnector is not None:
            self._feed_reconnector(state, kind)
        if kind == "connected":
            self._stand_ins.clear()
        if server is not None and server.name not in self._stand_ins:
            self._wanted = server
        if kind in ("connecting", "connected") or (kind == "disconnected" and self._given_up == FLAPPING_BLOCKED):
            self._given_up = ""       # the user has disconnected: nothing is blocked any more
        elif kind in ("error", "disconnected") and self._given_up:      # the reason stays until the next connection
            values["error"], values["errorSource"] = tr(self._given_up), self._given_up
        resumed = kind == "connected" and connection is self._up
        if kind != "connecting":      # one found at the start is shown like that until its server has answered
            self._up = connection if kind == "connected" else None
        self._backend.update_status(resumed=resumed, **values)
        if self._unapplied is not None:
            self._submit(self._apply_saved)
        if kind != "error":
            self._reported = ""
        elif not (state is before or before is None or self._given_up      # known, found at the start, or said already
                  or self._reconnector.is_waiting or self._is_ordered()):
            self._report(values["error"], advise=event_name not in ("TwoFARequired", "ExpiredCertificate", "NoSecrets"))

    def _is_unanswered(self, state) -> bool:
        """Proton says "connected", but its VPN server has not answered yet; the answer (or an error) is the next
        event. With Stealth, Smart and Proton WireGuard the first one only says that the interface is up, and at
        the start of the app Proton asks the server of the connection it has found."""
        if type(state).__name__ != "Connected":
            return False
        event, connection = state.context.event, state.context.connection
        if type(event).__name__ == "Initialized":
            return True
        if (connection is self._starting and self._interface_up is None and protocols.is_protun(connection.protocol)
                and event.context.connection_details is None):
            self._interface_up = event
        return event is self._interface_up

    def _say_ended_outside(self, state):
        text = tr("Das VPN wurde außerhalb der App getrennt.")
        if state.context.kill_switch_setting == 1:
            text += " " + tr("Der Kill Switch sperrt deshalb nicht.")
        self._backend.notify(text, "warning")

    def _gave_up(self):
        """The reconnector stopped: the connection drops right after it comes up.

        With the kill switch on, the error state stays and with it the block: a
        disconnect would lift it. Otherwise disconnects, so Proton cleans up: in
        its error state it keeps the IPv6 leak protection, whose DNS server (::1)
        leaves the system without name resolution."""
        blocked = self._is_blocked(self._connector.current_state)
        self._given_up = FLAPPING_BLOCKED if blocked else FLAPPING
        self._backend.notify(tr(self._given_up), "error")
        if not blocked:
            self._submit(self._clean_up)

    @staticmethod
    def _is_blocked(state) -> bool:
        """After a drop: whether the kill switch keeps the internet blocked. If Proton has gone on
        to "disconnected", only the permanent one stays."""
        setting = state.context.kill_switch_setting or 0
        return setting == PERMANENT or bool(setting) and type(state).__name__ != "Disconnected"

    def _internet_blocked(self) -> bool:
        """After an error: by the kill switch, or by the block that Proton puts up while
        connecting, also with the kill switch off, and leaves there if that fails. That is what
        can be said at once; the watch asks the kernel, and corrects it."""
        self._runner.submit(self._watch.look_at_exit, True)
        return self._is_blocked(self._connector.current_state) or bool(leaktest.kill_switch_cards())

    def _feed_reconnector(self, state, kind):
        event_name = _event_name(state)
        if kind == "connected":
            self._reconnector.connection_up()
        elif kind == "error":
            wait = None
            if event_name == "ExpiredCertificate" and not self._given_up:
                if self._api.is_user_logged_in():
                    self._api.refresher.force_refresh_certificate()
                    wait = CERTIFICATE_SECONDS
                else:                    # there will be no new one
                    self._given_up = SESSION_ENDED
                    self._report(tr(SESSION_ENDED), advise=False)
            self._reconnector.connection_lost(retry=event_name not in NO_RETRY and not self._given_up, wait=wait)
        elif kind == "disconnected" and not getattr(state.context, "reconnection", None):
            # Disconnected by the user (here, in the official app or in the
            # network applet): nothing to restore.
            self._reconnector.user_action()

    async def _watch_traffic(self, connection):
        """Finds the card for read_traffic(); it changes with every connection."""
        for pause in (0, 2, 10):      # tried again in case NetworkManager is late with the address
            await asyncio.sleep(pause)
            card = await daemon_job(self._find_tunnel_card)
            if not self._connector.is_connected or self._connector.current_connection is not connection:
                return
            if card:
                self._tunnel_card = card
                return

    @staticmethod
    def tunnel_exists() -> bool:
        """For the time without a session: the last run may have left the VPN on."""
        return bool(leaktest.tunnel_card(""))

    def read_traffic(self):
        """Bytes received and sent through the tunnel, None while they are not known."""
        if not self._tunnel_card:
            return None, None
        try:
            base = Path(leaktest.NET_DIR) / self._tunnel_card / "statistics"
            return int((base / "rx_bytes").read_text()), int((base / "tx_bytes").read_text())
        except OSError:
            return None, None


def _event_name(state) -> str:
    """The key for ERROR_TEXT and NO_RETRY."""
    event = state.context.event
    name = type(event).__name__
    if name == "AuthDenied" and getattr(getattr(event.context, "reason", None), "value_nick", "") == "no-secrets":
        return "NoSecrets"        # no server was asked: NetworkManager got no key for the tunnel
    return name


def _allow_refused_tunnels():
    """When NetworkManager refuses the tunnel, Proton hands its state machine a number as the error, which cannot
    be raised: it stays at "connecting" for good. The event alone says enough."""
    from proton.vpn.connection import events
    events.TunnelSetupFailed.check_for_errors = lambda self: None


def _keep_location_in_memory():
    """Proton stores the address a VPN server reports with every connection. For that it waits, on the thread
    that does everything here, for a lock its own app may hold for as long as it runs."""
    from proton.vpn.session import VPNSession

    def set_location(session, location):
        session.vpn_account.location = location
    VPNSession.set_location = set_location


def _keep_silent(api):
    """Keeps Proton's crash reporting from starting: this app has no telemetry.

    Proton's library switches it on with every load of the settings unless the
    user switched it off in Proton's app. That setting is shared, so it is left
    alone. Once started, the reporting would also add its headers to all HTTP
    requests of this process, the speed test included."""
    reporting = getattr(api, "usage_reporting", None)
    if reporting is None:
        log.warning("This version of Proton's library has no crash reporting that this app knows")
        return

    class Silent(type(reporting)):
        enabled = property(lambda self: False, lambda self, value: None)
    reporting.__class__ = Silent


@lru_cache(maxsize=64)
def _feature_names(bits: int) -> tuple:
    from proton.vpn.session.servers import ServerFeatureEnum as F

    names = {F.SECURE_CORE: "secureCore", F.TOR: "tor", F.P2P: "p2p", F.STREAMING: "streaming"}
    return tuple(name for feature, name in names.items() if bits & feature)


def _features(server) -> tuple:
    """Not server.features: Proton works that out anew each time, too slow for thousands of servers."""
    return _feature_names(server.data.get("Features", 0))


def _score(server) -> float:
    return server.score if server.score is not None else float("inf")


def _matching(server_list, code, feature, secure_core) -> list:
    """The servers this account can use now that match country, feature and Secure Core."""
    tier = server_list.user_tier or 0
    code = (code or "").upper()
    return [s for s in server_list.logicals
            if s.enabled and s.tier <= tier and (not code or s.exit_country.upper() == code)
            and fits(_features(s), feature, secure_core)]


def _pick_best(server_list, code, feature, secure_core):
    """Fastest server (lowest score) matching country, feature and Secure Core."""
    servers = _matching(server_list, code, feature, secure_core)
    if not servers:
        raise NoServerError(tr("Kein Server passt zu dieser Auswahl in {country}.", country=country_name(code))
                            if code else tr("Kein Server passt zu dieser Auswahl."))
    return min(servers, key=_score)


def _stand_in(server_list, wanted, tried):
    """The best other server of the same kind in the same country, None if there is none:
    the least tried (by name) first, then one with P2P if wanted has it, then the same city."""
    has = _features(wanted)
    kind = protection(has)
    servers = [s for s in _matching(server_list, wanted.exit_country, "tor" if kind == "tor" else "", kind == "secureCore")
               if s.id != wanted.id]
    return min(servers, default=None, key=lambda s: (
        tried.get(s.name, 0), "p2p" in has and "p2p" not in _features(s), s.city != wanted.city, _score(s)))


def _server_number(name: str) -> int:
    """CH#18-TOR -> 18, so the list reads CH#3, CH#4, ... CH#18-TOR."""
    match = re.search(r"#(\d+)", name)
    return int(match.group(1)) if match else 0


def _login_error(exc: BaseException) -> str:
    name = type(exc).__name__
    if wallet.is_closed(exc):
        return tr(wallet.CLOSED)
    if "NotReachable" in name or "NotAvailable" in name:
        return tr("Proton ist nicht erreichbar. Prüfe deine Internetverbindung.")
    if name == "ProtonAPIMissingScopeError":
        return tr("Dieses Konto hat keinen Zugang zu Proton VPN.")
    code = getattr(exc, "body_code", 0)
    if code == 8002:          # a wrong password is no error for Proton's library, too many wrong codes are one
        return tr("Zu viele falsche Codes. Melde dich noch einmal mit deinem Passwort an.")
    if code in (9001, 12087):     # a CAPTCHA; Proton's class for it is not used while signing in
        return tr("Proton verlangt eine zusätzliche Prüfung, die diese App nicht zeigen kann. Versuch es "
                  "später oder in einem anderen Netzwerk noch einmal.")
    if getattr(exc, "http_code", 0) == 429:
        return tr("Zu viele Versuche. Warte ein paar Minuten und versuch es dann noch einmal.")
    text = re.sub(r"^\[HTTP/[^]]*\]\s*", "", getattr(exc, "message", None) or "")
    if text:
        return tr("Die Anmeldung ist fehlgeschlagen. Proton meldet: {error}", error=text)
    return tr("Die Anmeldung ist fehlgeschlagen. Mehr dazu steht im Problembericht.")
