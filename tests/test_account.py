# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Start, sign-in and sign-out, the keyring behind them, and the periodic refresh of Proton's data."""
import asyncio
import os
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

try:
    from proton.keyring import Keyring
    from proton.loader import Loader
    from proton.session import exceptions
    from proton.sso.sso import ProtonSSO
    from proton.vpn.connection import events
    from proton.vpn.connection.persistence import ConnectionParameters
    from proton.vpn.core import api as core_api
    from proton.vpn.core.refresher.scheduler import RunAgain, Scheduler
    from proton.vpn.core.refresher.vpn_data_refresher import VPNDataRefresher

    from tests.fake_proton import ACCEPTED, CODE_NEEDED, WRONG, FakeSplitService, ProtonTest
    from tunnel import proton_service, shared_settings, wallet
except ImportError:                        # Proton's libraries are not installed
    raise unittest.SkipTest("Proton VPN's Python libraries are not installed") from None

PERMANENT = 2
CLOSED = RuntimeError("Loader: couldn't find an acceptable implementation for keyring.")


def api_error(http, code, text="Made up", kind=exceptions.ProtonAPIError):
    return kind(http, {}, {"Code": code, "Error": text})


NO_VPN = api_error(403, 86300, "Access denied", exceptions.ProtonAPIMissingScopeError)
TOO_MANY_CODES = api_error(422, 8002, kind=exceptions.ProtonAPIAuthenticationNeeded)
OFFLINE = exceptions.ProtonAPINotReachable("Connection error.")


class AccountTest(ProtonTest):
    async def sign_in(self, app, answer, order=None):
        """The user sends name and password (or order()), Proton answers."""
        app.api.answer = answer
        app.backend.update_account(busy=True, loginError="")
        (order or (lambda: app.service.login("me", "secret")))()
        await app.until(lambda: not app.backend.account["busy"])
        return app.backend.account["phase"], app.backend.account["loginError"]

    async def at_the_code_page(self, **options):
        app = await self.start_app(logged_in=False, **options)
        self.assertEqual(await self.sign_in(app, CODE_NEEDED), ("twofa", ""))
        return app

    async def sign_out(self, app):
        app.service.logout()
        await asyncio.sleep(0)
        await app.until(lambda: app.backend.account["phase"] != "leaving")
        return app.backend.account["phase"]

    async def failed_start(self, app, exc):
        """Loading fails; as in the real backend this is shown on the waiting page."""
        app.backend.fail_start = lambda exc, **_: app.backend.update_account(phase="error", busy=False, why=exc)
        app.api.refresher.enable.side_effect = exc
        await app.service._init()


class SignInTest(AccountTest):
    async def test_the_password_and_the_code(self):
        app = await self.start_app(logged_in=False)
        self.assertEqual(await self.sign_in(app, WRONG), ("login", "Benutzername oder Passwort stimmt nicht."))
        self.assertEqual(await self.sign_in(app, CODE_NEEDED), ("twofa", ""))
        code = lambda: app.service.submit_2fa("123456")
        self.assertEqual(await self.sign_in(app, WRONG, code), ("twofa", "Der Code stimmt nicht."))
        self.assertEqual(await self.sign_in(app, ACCEPTED, code), ("ready", ""))

    async def test_a_wrong_password_and_a_wrong_code(self):
        app = await self.start_app(logged_in=False)
        self.assertEqual(await self.sign_in(app, WRONG), ("login", "Benutzername oder Passwort stimmt nicht."))
        await self.sign_in(app, CODE_NEEDED)
        self.assertEqual(await self.sign_in(app, WRONG, lambda: app.service.submit_2fa("1")), ("twofa", "Der Code stimmt nicht."))

    async def test_going_back_right_after_the_code_was_accepted(self):
        app = await self.at_the_code_page()
        await self.sign_in(app, ACCEPTED, lambda: app.service.submit_2fa("123456"))
        self.assertEqual(await self.sign_in(app, None, app.service.cancel_login), ("ready", ""))
        self.assertTrue(app.api.session.logged_in)

    async def test_going_back_from_the_code_page_ends_the_sign_in(self):
        app = await self.at_the_code_page()
        app.backend.update_account(phase="login")
        self.assertEqual(await self.sign_in(app, None, app.service.cancel_login), ("login", ""))
        self.assertEqual(app.api.session.ended, 1)
        self.assertEqual(await self.sign_in(app, ACCEPTED), ("ready", ""))

    async def test_a_code_that_is_answered_after_going_back_does_not_count(self):
        for answer in (ACCEPTED, WRONG, TOO_MANY_CODES):
            with self.subTest(answer=answer):
                app = await self.at_the_code_page()
                arrived, check = asyncio.Event(), app.api.submit_2fa_code

                async def slow(code):
                    await arrived.wait()
                    return await check(code)
                app.api.submit_2fa_code, app.api.answer = slow, answer
                app.service.submit_2fa("123456")
                await asyncio.sleep(0.01)
                app.backend.update_account(phase="login", busy=True, loginError="")
                app.service.cancel_login()
                await asyncio.sleep(0.01)
                self.assertTrue(app.backend.account["busy"], "the form waits for the end of the old sign-in")
                arrived.set()
                await app.until(lambda: not app.backend.account["busy"])
                self.assertEqual((app.backend.account["phase"], app.backend.account["loginError"]), ("login", ""))
                self.assertFalse(app.api.session.logged_in)

    async def test_too_many_wrong_codes_lead_back_to_the_password(self):
        app = await self.at_the_code_page()
        self.assertEqual(await self.sign_in(app, TOO_MANY_CODES, lambda: app.service.submit_2fa("000000")),
                         ("login", "Zu viele falsche Codes. Melde dich noch einmal mit deinem Passwort an."))

    async def test_an_account_without_vpn_is_signed_out_again(self):
        text = "Dieses Konto hat keinen Zugang zu Proton VPN."
        app = await self.start_app(logged_in=False)
        self.assertEqual(await self.sign_in(app, NO_VPN), ("login", text))
        self.assertEqual(app.api.session.ended, 1)
        app = await self.at_the_code_page()
        self.assertEqual(await self.sign_in(app, NO_VPN, lambda: app.service.submit_2fa("1")), ("login", text))
        self.assertEqual(app.api.session.ended, 1)
        app = await self.start_app(logged_in=False)
        app.api.session.logout = mock.AsyncMock(side_effect=OFFLINE)       # it runs out by itself
        self.assertEqual(await self.sign_in(app, NO_VPN), ("login", text))
        self.assertEqual(app.backend.messages, [])
        app = self.make_app()                      # stored by an earlier version of the app
        await self.failed_start(app, NO_VPN)
        self.assertEqual((app.backend.account["phase"], app.backend.account["loginError"]), ("login", text))
        self.assertFalse(app.api.session.logged_in)

    async def test_errors_are_explained(self):
        captcha = "Proton verlangt eine zusätzliche Prüfung"
        for error, text in (
                (api_error(422, 9001, "Please complete CAPTCHA"), captcha),       # what the library raises here ...
                (api_error(422, 9001, kind=exceptions.ProtonAPIHumanVerificationNeeded), captcha),    # ... or could
                (api_error(422, 12087), captcha),
                (api_error(429, 2028), "Zu viele Versuche."),
                (exceptions.ProtonAPINotAvailable("Made up."), "Proton ist nicht erreichbar."),
                (OFFLINE, "Proton ist nicht erreichbar."),
                (CLOSED, wallet.CLOSED),
                (exceptions.ProtonCryptoError("Invalid server proof"), "Proton meldet: Invalid server proof"),
                (api_error(422, 1, "Try [this]"), "Proton meldet: Try [this]"),
                (KeyError("Code"), "Mehr dazu steht im Problembericht.")):
            with self.subTest(error=error):
                app = await self.start_app(logged_in=False)
                phase, shown = await self.sign_in(app, error)
                self.assertEqual(phase, "login")
                self.assertIn(text, shown)
                self.assertNotIn("HTTP", shown)
                self.assertEqual(app.backend.messages, [], "said on the page")
        with mock.patch.object(app.api, "is_user_logged_in", side_effect=CLOSED):
            self.assertEqual(await self.sign_in(app, CLOSED), ("login", wallet.CLOSED))

    async def test_right_code_but_no_account_data(self):
        """The code is used up: the waiting page goes on by itself instead of asking for it again."""
        app = await self.at_the_code_page()

        async def accepted_then_offline(_code):
            app.api.log_in(True)
            raise OFFLINE
        app.api.submit_2fa_code = accepted_then_offline
        app.backend.fail_start = lambda exc, **_: app.backend.update_account(phase="error", busy=False)
        app.api.refresher.enable.side_effect = OFFLINE
        with mock.patch.object(proton_service, "START_RETRY_SECONDS", 0.01):
            await self.sign_in(app, None, lambda: app.service.submit_2fa("123456"))
            self.assertEqual((app.backend.account["phase"], app.backend.account["loginError"]), ("error", ""))
            app.api.refresher.enable.side_effect = None
            await app.until(lambda: app.backend.account["phase"] == "ready")

    async def test_a_security_key_is_mentioned(self):
        app = await self.at_the_code_page()
        self.assertFalse(app.backend.account["securityKey"])
        app = await self.start_app(logged_in=False)
        app.api.session.supports_fido2 = object()
        await self.sign_in(app, CODE_NEEDED)
        self.assertTrue(app.backend.account["securityKey"])

    async def test_the_next_start_takes_the_account_signed_in_last(self):
        """With Proton's own store and a dict as keyring; "old" is a sign-in that was never finished."""
        ring = {}
        with TemporaryDirectory() as folder, mock.patch.dict(os.environ, XDG_RUNTIME_DIR=folder), \
                mock.patch.object(ProtonSSO, "_keyring", ring):
            sso = ProtonSSO()
            self.addCleanup(sso._global_adv_lock.close)
            for name in ("old", "new"):
                sso._release_session_lock(name, {"AccountName": name})
            self.assertEqual(sso.sessions[0], "old")
            app = await self.start_app(logged_in=False)
            app.api._session_holder._proton_sso, app.api.account_name = sso, "new"
            await self.sign_in(app, ACCEPTED)
            self.assertEqual(sso.sessions, ["new", "old"])


class StartTest(AccountTest):
    async def test_only_a_start_that_succeeds_goes_on(self):
        for logged_in, exc in ((True, None), (False, None), (True, OSError("made up")), (True, NO_VPN)):
            with self.subTest(logged_in=logged_in, exc=exc):
                app = self.make_app(logged_in=logged_in)
                await self.failed_start(app, exc)
                self.assertEqual(app.backend.autoconnect_if_wanted.called, logged_in and exc is None)
                self.assertIsNone(app.service._start_retry, "waiting would not help")
                self.assertFalse(app.backend.account["busy"])

    async def test_two_starts_at_once_and_a_second_sign_in_set_up_everything_once(self):
        app, pages, connectors = self.make_app(), [], []
        real, update = app.api.get_vpn_connector, app.backend.update_account

        def note(**values):
            if "phase" in values:
                pages.append((values["phase"], values["busy"]))
            update(**values)

        async def connector():
            connectors.append(await real())
            if len(connectors) == 1:
                app.connector.register = mock.Mock(side_effect=app.connector.register)
            await asyncio.sleep(0.02)
            return app.connector
        app.backend.update_account, app.api.get_vpn_connector = note, connector
        app.service.retry_start()
        app.service.retry_start()
        await app.until(lambda: pages.count(("ready", False)) == 2)
        self.assertEqual(pages, [("starting", True), ("loading", True), ("ready", False)] * 2)
        self.assertEqual(len(connectors), 1)
        reconnector = app.service._reconnector
        self.assertIsNotNone(reconnector._poll_task, "it has an eye on the network")
        app.backend.lost_before_start.assert_not_called()
        await self.sign_out(app)
        app.api.file.exists, app.api.saved.features.netshield = True, 2
        await self.sign_in(app, ACCEPTED)
        app.connector.register.assert_called_once()
        self.assertIs(app.service._reconnector, reconnector, "it may be waiting for a server")
        self.assertEqual(app.backend.settings["netShield"], 2, "the settings of this account")
        for callback in (app.api.refresher.set_server_list_updated_callback, app.api.refresher.set_server_loads_updated_callback):
            app.backend.countries = []
            callback.call_args.args[0]()
            self.assertTrue(app.backend.countries)

    async def test_an_unreachable_proton_is_asked_again(self):
        for exc in (OFFLINE, exceptions.ProtonAPINotAvailable("Made up.")):
            with self.subTest(exc=exc):
                app = self.make_app()
                await self.failed_start(app, exc)
                timer = app.service._start_retry
                app.service.retry_start()          # the user is faster
                await app.until(lambda: app.service._start_retry not in (timer, None))
                self.assertTrue(timer.cancelled(), "only one start at a time")
                app.api.refresher.enable.side_effect = None
                app.service.retry_start()
                await app.until(lambda: app.backend.account["phase"] == "ready")
                self.assertIsNone(app.service._start_retry)

    async def test_the_country_of_an_earlier_run_is_not_the_one_of_today(self):
        for home, isp, place in (("DE", "Example ISP", 51.0), ("", "Example ISP", 51.0), ("CH", "", 50.0)):
            with self.subTest(home):
                app = await self.start_app(homeOf=home)
                self.assertEqual([app.backend.account[key] for key in ("homeCountryCode", "homeIsp", "homeLat")], ["DE", isp, place])
        await self.sign_out(app)
        await self.sign_in(app, ACCEPTED)
        self.assertEqual((app.backend.config["homeOf"], app.backend.account["homeIsp"]), ("", "Example ISP"), "a new session")

    async def test_every_error_of_proton_has_its_explanation(self):
        explained = {event.__name__ for event in events.Error.__subclasses__()} - {"Timeout"}
        self.assertLessEqual(explained, set(proton_service.ERROR_TEXT))
        self.assertLessEqual({"AuthDenied", "NoSecrets", "MaximumSessionsReached", "TwoFARequired"}, proton_service.NO_RETRY)


class SignOutTest(AccountTest):
    async def test_nothing_of_the_account_is_left(self):
        app = await self.start_app()
        await app.connect()
        app.api.saved.features.netshield = 2
        self.assertEqual(await self.sign_out(app), "login")
        self.assertEqual([app.backend.account[key] for key in ("name", "plan", "busy")], ["", "", False])
        self.assertEqual((app.backend.countries, app.backend.settings["netShield"]), ([], app.api.saved.features.netshield))
        self.assertEqual({key: value for key, value in app.backend.status.items() if key.startswith(
            ("state", "server", "country", "protocol", "entry", "error"))}, {
            "state": "disconnected", "server": "", "countryCode": "", "countryName": "", "protocol": "", "protocolId": "", "error": "",
            "errorSource": "", "entryCode": "", "entryName": "", "entryLat": 0.0, "entryLon": 0.0})

    async def test_nothing_starts_again_while_signing_out(self):
        app = self.make_app()
        await self.failed_start(app, OFFLINE)
        timer = app.service._start_retry
        self.assertEqual(await self.sign_out(app), "login")
        self.assertTrue(timer.cancelled())
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        app.connection.end(events.DeviceDisconnected)
        await app.shows("error")
        async with app.service._order_lock:
            app.service.logout()
            await app.until(lambda: app.backend.account["phase"] == "leaving")
            self.assertFalse(app.service._reconnector.is_waiting)
        await app.until(lambda: app.backend.account["phase"] == "login")
        app = self.make_app()
        app.service._api = None
        app.backend.update_account(phase="error")
        self.assertEqual(await self.sign_out(app), "error")
        self.assertEqual(app.backend.messages, [("error", "Die App ist noch nicht bereit.")])

    async def test_only_who_is_signed_in_can_sign_out(self):
        app = await self.start_app()
        with mock.patch.object(app.api, "logout", mock.AsyncMock()) as logout:
            for phase in ("login", "twofa", "starting", "loading", "leaving"):
                app.backend.update_account(phase=phase)
                await app.service._logout()
        logout.assert_not_called()
        self.assertFalse(app.service._is_ordered())

    async def test_the_vpn_ends_before_the_sign_in(self):
        for setting in (0, PERMANENT):
            with self.subTest(kill_switch=setting):
                app = await self.start_app(kill_switch=setting)
                await app.connect()
                before = []

                async def end_session():
                    before.append((app.state, set(self.world.blocks), self.world.tunnel))
                    app.api.log_in(False)
                app.api.session.logout = end_session
                self.assertEqual(await self.sign_out(app), "login")
                self.assertEqual(before, [("Disconnected", set(), None)], "the way to Proton is free")
                self.assertEqual(self.world.blocks, set())

    async def test_a_failed_disconnect_leaves_everything_as_it_is(self):
        app = await self.start_app()
        await app.connect()
        with mock.patch.object(app.connector, "disconnect", side_effect=TimeoutError):
            self.assertEqual(await self.sign_out(app), "ready")
        self.assertTrue(app.api.session.logged_in)
        self.assertEqual(app.backend.status["state"], "connected")
        app.api.refresher.disable.assert_not_called()
        (kind, text), = app.backend.messages
        self.assertEqual(kind, "error")
        self.assertIn("lässt sich gerade nicht trennen", text)
        self.assertEqual(await self.sign_out(app), "login")

    async def test_a_failed_step_of_the_disconnect_can_be_repeated(self):
        """Proton's state stays at "disconnecting", and there it ignores another disconnect."""
        for order in ("disconnect", "logout"):
            for setting in (0, 1, PERMANENT):
                with self.subTest(order=order, kill_switch=setting):
                    app = await self.start_app(kill_switch=setting)
                    await app.connect()
                    self.world.failing = {"stop"}
                    app.service.disconnect()
                    await app.until(lambda: app.backend.messages)
                    self.assertEqual(app.state, "Disconnecting")
                    self.world.failing = set()
                    if order == "logout":
                        self.assertEqual(await self.sign_out(app), "login")
                    else:
                        app.service.disconnect()
                    await app.shows("disconnected")
                    self.assertIsNone(self.world.tunnel)

    async def test_a_disconnect_that_never_ends_does_not_hold_up_for_ever(self):
        app = await self.start_app()
        await app.connect()
        with mock.patch.object(proton_service, "DISCONNECT_SECONDS", 0.02), \
                mock.patch.object(app.connection, "stop", mock.AsyncMock()):
            self.assertEqual(await self.sign_out(app), "ready")
        self.assertTrue(app.api.session.logged_in)

    async def test_a_server_asked_for_meanwhile_is_not_connected(self):
        app = await self.start_app()
        await app.connect()
        first = app.connection

        async def stop():
            app.service.connect_server("CH#3")
            await asyncio.sleep(0.02)
            first.end()
        with mock.patch.object(first, "stop", stop):
            self.assertEqual(await self.sign_out(app), "login")
        await app.looks()
        self.assertEqual((app.state, self.world.tunnel, self.world.count("start")), ("Disconnected", None, 1))

    async def test_nobody_is_signed_out_before_the_block_is_gone(self):
        """Proton changes its state first and takes its block down after that."""
        app = await self.start_app()
        await app.connect()
        block = app.connector.current_state.context.kill_switch
        lift = block.disable

        async def slowly():
            await asyncio.sleep(0.1)
            await lift()
        with mock.patch.object(block, "disable", slowly):
            self.assertEqual(await self.sign_out(app), "login")
        self.assertEqual([call[1:] for call in self.world.calls if call[0] == "sign out"], [()])

    async def test_signed_out_at_proton_is_signed_out_here(self):
        app = await self.start_app()
        app.api.refresher.disable.side_effect = lambda: app.api.log_in(False)
        app.api.session.logout = mock.AsyncMock(side_effect=OSError("a later step"))
        self.assertEqual(await self.sign_out(app), "login")
        self.assertEqual(app.backend.account["name"], "")
        self.assertIsNone(app.api.server_list)
        self.assertEqual((app.service.servers_for("DE")[0]["locked"], app.service.server_usable("DE#1")), (True, False))

    async def test_a_failed_sign_out_goes_on_with_the_start(self):
        app = self.make_app()
        with mock.patch.object(proton_service, "START_RETRY_SECONDS", 0.05):
            await self.failed_start(app, OFFLINE)
            app.api.refresher.enable.side_effect = None      # the network comes back a moment too late
            app.api.refresher.enable.reset_mock()
            app.api.session.logout = mock.AsyncMock(side_effect=OFFLINE)
            self.assertEqual(await self.sign_out(app), "error")
            self.assertFalse(app.backend.account["busy"])
            app.api.refresher.enable.assert_not_called()     # it was not on: the start does that, and only once
            await app.until(lambda: app.backend.account["phase"] == "ready")
            app.api.refresher.enable.assert_awaited_once()

    async def test_signing_in_after_a_start_that_did_not_get_far(self):
        app = self.make_app()
        with mock.patch.object(app.api, "get_vpn_connector", side_effect=OSError("made up")):
            await self.failed_start(app, None)
        self.assertIsNone(app.service._connector)
        self.assertEqual(await self.sign_out(app), "login")
        self.assertEqual(await self.sign_in(app, ACCEPTED), ("ready", ""))


class OrderTest(AccountTest):
    """What the service does first, and which lock."""

    async def test_the_start_asks_for_the_account_before_it_changes_anything(self):
        app = self.make_app()
        app.service._api, steps = None, []

        def step(name, result=None):
            def run(*_args):
                steps.append(name)
                return result
            return run
        connector = app.api.get_vpn_connector
        with mock.patch.object(wallet, "require", step("no text files")), \
                mock.patch.object(core_api, "ProtonVPNAPI", step("library", app.api)), \
                mock.patch.object(proton_service, "_keep_silent",
                                  lambda _api: steps.append(f"silent, in use: {app.service._api is not None}")), \
                mock.patch.object(app.api, "is_user_logged_in", step("account", True)), \
                mock.patch.object(proton_service.nm, "keep_proton_to_threads", step("threads")), \
                mock.patch.object(shared_settings, "follow_file", step("settings file")), \
                mock.patch.object(proton_service.guard, "install", step("routing tables")), \
                mock.patch.object(app.api, "get_vpn_connector", lambda: steps.append("connector") or connector()):
            await app.service._init()
        self.assertEqual(steps, ["no text files", "library", "silent, in use: False", "account", "threads",
                                 "settings file", "routing tables", "connector"])
        self.assertEqual(app.backend.account["phase"], "ready")

    async def test_the_locks_are_always_taken_in_the_same_order(self):
        """Two that are taken in different orders by two tasks could wait for each other for ever."""
        held, pairs = {}, set()

        class Noted(asyncio.Lock):
            def __init__(self, name):
                super().__init__()
                self.name = name

            async def acquire(self):
                mine = held.setdefault(asyncio.current_task(), [])
                pairs.update((before, self.name) for before in mine)
                await super().acquire()
                mine.append(self.name)
                return True

            def release(self):
                held[asyncio.current_task()].remove(self.name)
                super().release()

        app = self.make_app(kill_switch=PERMANENT, autoReconnect=True, split_service=FakeSplitService(self.world))
        for name in ("account", "order", "settings"):
            setattr(app.service, f"_{name}_lock", Noted(name))
        (await app.api.get_vpn_connector())._lock = Noted("connector")
        await app.service._init()
        await app.connect()
        app.service.connect_profile({"country": "DE", "netShield": 1})
        app.service.save_setting("moderateNat", True)
        await app.until(lambda: app.backend.settings["moderateNat"] and app.backend.status["state"] == "connected")
        app.connection.end(events.DeviceDisconnected)
        await app.shows("error")
        app.service.save_setting("protocol", "openvpn-udp")
        app.service.retry_now()
        await app.shows("connected")
        app.service.refresh_settings()
        app.api.session.logout = mock.AsyncMock(side_effect=OFFLINE)
        self.assertEqual(await self.sign_out(app), "ready")
        app.service.save_split_tunneling({"apps": ["/usr/bin/made-up"]})
        await app.until(lambda: app.backend.splitTunneling["apps"])
        app.api.session.logout = mock.AsyncMock(side_effect=lambda: app.api.log_in(False))
        self.assertEqual(await self.sign_out(app), "login")
        self.assertEqual(await self.sign_in(app, ACCEPTED), ("ready", ""))
        ranks = {"account": 0, "order": 1, "settings": 2, "connector": 3}
        self.assertEqual({pair for pair in pairs if ranks[pair[0]] >= ranks[pair[1]]}, set())
        self.assertLessEqual({("account", "order"), ("order", "settings"), ("settings", "connector")}, pairs, "the test has seen them all")


class RefreshTest(AccountTest):
    """Proton's real refresher and scheduler with jobs that are always due."""

    def refresher(self, fails):
        self.asked = []

        def job(name):
            async def refresh():
                self.asked.append(name)
                if name in fails:
                    raise api_error(500, 2000, "Internal server error")
                return RunAgain(5)
            return types.SimpleNamespace(initial_refresh_delay=0, refresh=refresh)
        return VPNDataRefresher(
            types.SimpleNamespace(session=types.SimpleNamespace(loaded=True)), Scheduler(2),
            *(job(name) for name in ("config", "servers", "certificate", "flags", "notes")))

    async def start_with(self, fails):
        app = self.make_app()
        app.api.refresher = self.refresher(fails)
        await app.service._init()
        self.addAsyncCleanup(app.api.refresher.disable)
        return app

    async def test_an_error_does_not_end_it(self):
        fails = {"servers"}
        with mock.patch.object(proton_service, "REFRESH_PAUSE", 0.05):
            app = await self.start_with(fails)
            await app.until(lambda: app.service._refresh_retry)
            fails.clear()
            self.asked.clear()
            await app.until(lambda: self.asked.count("servers") > 2)
        self.assertEqual(app.backend.messages, [], "nothing the user could do")
        self.assertEqual(len(app.api.refresher._scheduler.task_list), 5, "each job once")

    async def test_the_end_of_the_sign_in_is_told(self):
        app = await self.start_app()
        self.assertTrue(app.service.signed_in())
        app.api.log_in(False)
        app.api.refresher.set_error_callback.call_args[0][0](
            api_error(401, 401, kind=exceptions.ProtonAPIAuthenticationNeeded))
        app.backend.session_ended.assert_called_once_with()
        self.assertEqual((app.service.signed_in(), app.service._refresh_retry), (False, None))

    async def test_the_pauses_grow_and_one_message_comes(self):
        pauses = []
        app = await self.start_app()
        failed = app.api.refresher.set_error_callback.call_args[0][0]
        app.api.refresher.enable.side_effect = lambda: failed(api_error(500, 2000))
        loop = asyncio.get_running_loop()
        with mock.patch.object(loop, "call_later", lambda pause, fn: pauses.append(pause) or mock.Mock()):
            failed(api_error(500, 2000))
            failed(api_error(500, 2000))           # another job at the same time
            for _ in range(5):
                await app.service._restart_refresher()
        self.assertEqual(pauses, [300, 600, 1200, 2400, 3600, 3600])
        (kind, text), = app.backend.messages
        self.assertEqual(kind, "warning")
        self.assertNotIn("HTTP", text)

    async def test_an_error_long_after_the_last_one_is_a_new_one(self):
        pauses, now = [], [1000.0]
        app = await self.start_app()
        loop = types.SimpleNamespace(call_later=lambda pause, fn: pauses.append(pause), time=lambda: now[0])
        with mock.patch.object(proton_service.asyncio, "get_running_loop", return_value=loop):
            for after in (0, 299, 299, 300):
                app.service._refresh_retry = None
                now[0] += after
                app.service._refresh_failed(CLOSED)
                await app.service._restart_refresher()
        self.assertEqual(pauses, [300, 600, 1200, 300])
        self.assertEqual(app.backend.messages, [("warning", wallet.CLOSED)])

    async def test_a_restart_that_fails_is_tried_again(self):
        app = await self.start_app()
        app.api.refresher.disable.reset_mock()
        async with app.service._account_lock:      # somebody is signing out, for example
            app.service._submit(app.service._restart_refresher)
            await asyncio.sleep(0.01)
            app.api.refresher.disable.assert_not_called()
        app.api.refresher.enable.side_effect = OFFLINE
        await app.service._restart_refresher()
        timer = app.service._refresh_retry
        self.assertIsNotNone(timer)
        await self.sign_out(app)
        self.assertTrue(timer.cancelled())
        app.service._refresh_failed(OFFLINE)       # the answer to a question from before
        self.assertIsNone(app.service._refresh_retry)

    async def test_signing_out_ends_it(self):
        with mock.patch.object(proton_service, "REFRESH_PAUSE", 0.05):
            app = await self.start_with({"servers"})
            await app.until(lambda: app.service._refresh_retry)
            app.service.logout()
            await app.until(lambda: app.backend.account["phase"] == "login")
            self.assertIsNone(app.service._refresh_retry)
            self.asked.clear()
            await app.service._restart_refresher()       # the timer went off just before the sign-out
            await asyncio.sleep(0.1)
        self.assertEqual(self.asked, [])


class KeyringTest(AccountTest):
    def setUp(self):
        super().setUp()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "Proton"
        patch = mock.patch.dict(os.environ, XDG_CONFIG_HOME=folder.name)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop(wallet.OVERRIDES, None)

    def test_a_locked_keyring_is_an_error_and_no_text_file(self):
        plain = dict((c.class_name, c.cls) for c in Loader.get_all("keyring"))["json"]
        locked = type("Locked", (Keyring,), {"_get_priority": classmethod(lambda cls: 5),
                                             "_validate": classmethod(lambda cls: False)})
        self.addCleanup(Loader.reset)
        Loader.set_all("keyring", {"secretservice": locked, "json": plain})
        with mock.patch.object(plain, "_validate", return_value=True):
            for chosen, entry in ((None, "keyring=-json"), ("other=x", "other=x keyring=-json"),
                                  ("keyring=-kwallet", "keyring=-kwallet keyring=-json")):
                with self.subTest(chosen=chosen):
                    if chosen:
                        os.environ[wallet.OVERRIDES] = chosen
                    for _ in range(2):
                        wallet.require()
                    self.assertEqual(os.environ[wallet.OVERRIDES], entry)
                    with self.assertRaises(RuntimeError) as error:
                        Loader.get("keyring")
                    self.assertTrue(wallet.is_closed(error.exception))
            os.environ[wallet.OVERRIDES] = "keyring=json"        # what the README names for computers without one
            wallet.require()
            self.assertIs(Loader.get("keyring"), plain)

    async def test_the_start_excludes_text_files_before_it_uses_the_library(self):
        app = self.make_app()
        app.service._api, chosen = None, []

        def library(_client):
            chosen.append(os.environ.get(wallet.OVERRIDES))
            return app.api
        with mock.patch.object(core_api, "ProtonVPNAPI", library):
            await app.service._init()
        self.assertEqual((chosen, app.backend.account["phase"]), (["keyring=-json"], "ready"))

    async def test_a_locked_keyring_changes_nothing(self):
        app = self.make_app(kill_switch=1)
        app.backend.fail_start = lambda exc, **_: app.backend.update_account(phase="error", busy=False, why=exc)
        with mock.patch.object(app.api, "is_user_logged_in", side_effect=CLOSED):
            await app.service._init()
        self.assertEqual(app.backend.account["phase"], "error")
        self.assertTrue(wallet.is_closed(app.backend.account["why"]))
        self.assertIsNone(app.connector)
        self.assertEqual(self.world.calls, [], "tunnel and kill switch of the last run stay")
        await app.service._init()
        self.assertEqual(app.backend.account["phase"], "ready")

    async def test_signing_out_after_a_locked_start_ends_the_vpn_of_the_last_run(self):
        self.persistence.parameters = ConnectionParameters("left", "linuxnetworkmanager", "wireguard", mock.Mock(
            server_id="DE#1", server_name="DE#1", server_ip="192.0.2.1", label=""))
        app = self.make_app()
        app.backend.fail_start = lambda exc, **_: app.backend.update_account(phase="error", busy=False)
        with mock.patch.object(app.api, "is_user_logged_in", side_effect=CLOSED):
            await app.service._init()
            self.assertEqual(await self.sign_out(app), "error")       # still locked
            self.assertEqual((self.world.calls, app.api.session.ended), ([], 0))
            self.assertIn("keyring", app.backend.messages[-1][1])
        self.assertEqual(await self.sign_out(app), "login")
        self.assertEqual((self.world.count("stop"), self.world.tunnel), (1, None))
        self.assertEqual(app.api.session.ended, 1)

    async def test_signing_out_when_the_start_cannot_get_far(self):
        """The way out if the stored account is the reason, but not with a VPN left on."""
        app = self.make_app()
        with mock.patch.object(app.api, "get_vpn_connector", side_effect=OSError("made up")):
            await self.failed_start(app, None)
            with mock.patch.object(app.service, "tunnel_exists", return_value=True):
                self.assertEqual(await self.sign_out(app), "error")
            self.assertTrue(app.api.session.logged_in)
            with mock.patch.object(app.service, "tunnel_exists", return_value=False):
                self.assertEqual(await self.sign_out(app), "login")
        self.assertIsNone(app.connector)
        self.assertEqual(await self.sign_in(app, ACCEPTED), ("ready", ""))
        await app.connect()

    async def test_old_text_files_are_reported(self):
        self.folder.mkdir()
        (self.folder / "keyring-proton-sso-accounts.json").write_text("[]")
        app = await self.start_app()
        self.assertTrue(app.backend.account["plainSignIn"])
        app = await self.start_app(keepPlainSignIn=True)
        self.assertFalse(app.backend.account["plainSignIn"])
        os.environ[wallet.OVERRIDES] = "keyring=json"
        self.assertEqual(wallet.plain_files(), [])
        app = await self.start_app()
        self.assertFalse(app.backend.account["plainSignIn"])

    async def test_a_tunnel_without_its_key_names_the_keyring(self):
        for reason, key in (("no-secrets", "NoSecrets"), ("login-failed", "AuthDenied")):
            with self.subTest(reason=reason):
                app = await self.start_app(protocol="protun-tls", autoReconnect=True)
                await app.connect()
                app.connection.report(events.AuthDenied, reason=types.SimpleNamespace(value_nick=reason))
                await app.shows("error")
                await app.until(lambda: app.backend.status["errorSource"] == proton_service.ERROR_TEXT[key])
                self.assertFalse(app.service._reconnector.is_waiting)
                self.assertEqual(app.backend.failures, [app.backend.status["error"]])
                self.assertEqual(app.backend.advised, [key == "AuthDenied"], "a locked keyring needs something else")
