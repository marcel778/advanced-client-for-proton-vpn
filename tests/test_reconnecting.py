# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which server and protocol the app tries after a drop, when it gives up, and what it says."""
import asyncio
import unittest
from unittest import mock

try:
    from proton.vpn.connection import events

    from tests.fake_proton import ProtonTest, server
    from tunnel import proton_service, reconnector
except ImportError:                        # Proton's libraries are not installed
    raise unittest.SkipTest("Proton VPN's Python libraries are not installed") from None
from tunnel.i18n import tr

ON = 1
SECURE_CORE, TOR, P2P = 1, 2, 4


class ReconnectingTest(ProtonTest):
    def setUp(self):
        super().setUp()
        self.pause(0.001)

    def pause(self, factor):
        """The pauses between the attempts, 1 is the real length."""
        patch = mock.patch.object(reconnector.random, "uniform", return_value=factor)
        patch.start()
        self.addCleanup(patch.stop)

    def starts(self):
        return [call[1] for call in self.world.calls if call[0] == "start"]

    async def lose(self, app, *dead):
        """The connection drops, and these servers cannot be reached any more."""
        for protocol in self.protocols.values():
            protocol.dead = dead
        shown = len(app.backend.states)
        app.connection.end(events.DeviceDisconnected)
        await app.until(lambda: len(app.backend.states) > shown)


class ServerTest(ReconnectingTest):
    async def test_a_dead_server_is_replaced_after_a_few_attempts(self):
        app = await self.start_app(kill_switch=ON, autoReconnect=True)
        await app.connect("DE#1")
        await self.lose(app, "DE#1")
        await app.shows("connected")
        self.assertEqual(self.starts(), ["DE#1"] * 4 + ["DE#2"])
        text = tr("Verbindung wiederhergestellt, jetzt über {server}.", server="DE#2")
        self.assertIn(("restored", text), app.backend.messages)
        await self.lose(app)
        await app.shows("connected")
        self.assertEqual(self.starts()[-1], "DE#2", "it is the server to return to now")
        self.assertEqual(app.backend.messages[-1], ("restored", tr("Verbindung wiederhergestellt.")))

    async def test_the_wanted_server_gets_every_second_attempt(self):
        app = await self.start_app(autoReconnect=True)
        app.offer(*(server(number) for number in (1, 2, 3)))
        await app.connect("DE#1")
        await self.lose(app, "DE#1", "DE#2", "DE#3")
        await app.until(lambda: len(self.starts()) >= 9)
        self.assertEqual(self.starts()[4:9], ["DE#2", "DE#1", "DE#3", "DE#1", "DE#2"])

    async def test_secure_core_and_tor_are_only_replaced_by_their_like(self):
        for features, name in ((SECURE_CORE, "Secure Core"), (TOR, "Tor")):
            with self.subTest(name):
                self.world.calls.clear()
                ordinary = server(1)
                wanted, like = (server(number, Features=features, EntryCountry="CH") for number in (7, 8))
                app = await self.start_app(kill_switch=ON, autoReconnect=True)
                app.offer(ordinary, wanted, like)
                await app.connect("DE#7")
                app.offer(ordinary, {**wanted, "Status": 0}, like)
                await self.lose(app)
                await app.shows("connected")
                self.assertEqual(self.starts(), ["DE#7", "DE#8"])

                app.offer(ordinary)
                await self.lose(app)
                await app.until(lambda: app.service._reconnector.attempts > 3)
                self.assertEqual(self.starts(), ["DE#7", "DE#8"], "no ordinary server")
                self.assertIn(name, app.backend.status["error"])
                self.assertEqual(app.backend.failures, [app.backend.status["error"]], "said once")
                self.assertIn("kill switch", self.world.blocks)
                app.offer(ordinary, like)
                await app.shows("connected")
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_the_replacement_can_do_the_same(self):
        app = await self.start_app(autoReconnect=True)
        app.offer(server(1, Features=P2P, City="A"), server(2, City="A"), server(3, Features=P2P, City="B"),
                  server(4, Features=P2P, City="A"), server(5, Features=TOR | P2P, City="A"))
        await app.connect("DE#1")
        await self.lose(app, "DE#1")
        await app.shows("connected")
        self.assertEqual(app.connection.server_name, "DE#4")


class ProtocolTest(ReconnectingTest):
    async def test_a_protocol_chosen_while_waiting_is_tried_at_once(self):
        self.pause(1000)
        app = await self.start_app(kill_switch=ON, protocol="openvpn-udp", autoReconnect=True)
        await app.connect()
        await self.lose(app)
        self.world.calls.clear()
        app.service.save_setting("protocol", "protun-tls")
        await app.shows("connected")
        self.assertEqual(app.connection.protocol, "protun-tls")
        self.assertEqual(app.backend.settings["protocol"], "protun-tls")
        self.assertEqual(self.world.count("disable"), 0)

    async def test_a_protocol_chosen_during_an_attempt_leaves_the_block_alone(self):
        app = await self.start_app(autoReconnect=True)       # Proton blocks while connecting, too
        await app.connect()
        self.protocols["wireguard"].answers = False
        await self.lose(app)
        await app.until(lambda: app.state == "Connecting" and self.world.tunnel)
        self.world.calls.clear()
        app.service.save_setting("protocol", "protun-tls")
        await app.until(lambda: self.starts())
        orders = [call[0] for call in self.world.calls]
        self.assertNotIn("disable", orders[:orders.index("start")])
        await app.shows("connected")
        self.assertEqual(app.connection.protocol, "protun-tls")

    async def test_a_protocol_that_is_gone_is_not_tried(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        app.api.saved.protocol = "protun-tcp"      # its package was removed
        await self.lose(app)
        await app.shows("connected")
        self.assertEqual((app.connection.protocol, self.starts()), ("wireguard", ["DE#1"] * 2))

    async def test_wireguard_has_to_wait_for_a_disconnect_with_the_kill_switch(self):
        self.pause(1000)
        app = await self.start_app(kill_switch=ON, protocol="openvpn-udp", autoReconnect=True)
        await app.connect()
        await self.lose(app)
        app.service.save_setting("protocol", "wireguard")
        text = tr("Das neue Protokoll gilt erst, wenn du abbrichst und neu verbindest.")
        await app.until(lambda: ("info", text) in app.backend.messages)
        app.service.retry_now()
        await app.shows("connected")
        self.assertEqual(app.connection.protocol, "openvpn-udp")


class GivingUpTest(ReconnectingTest):
    async def test_a_final_drop_is_told_once(self):
        for reconnect, event in ((False, events.DeviceDisconnected), (True, events.MaximumSessionsReached)):
            with self.subTest(event.__name__):
                app = await self.start_app(autoReconnect=reconnect)
                await app.connect()
                app.connection.report(event)
                await app.shows("error")
                await app.looks()
                self.assertEqual(app.backend.failures, [app.backend.status["error"]])
                app.service.disconnect()
                await app.shows("disconnected")
                self.assertEqual(len(app.backend.failures), 1)

    async def test_a_first_attempt_that_fails_is_told_once(self):
        for kind in ("dead", "refused"):
            with self.subTest(kind), mock.patch.object(
                    self.protocols["wireguard"], kind, ("DE#1",) if kind == "dead" else True):
                app = await self.start_app(autoReconnect=True)
                app.service.connect_server("DE#1")
                await app.shows("error")
                await app.looks()
                self.assertEqual(app.backend.failures, [app.backend.status["error"]])
                app.service.disconnect()
                await app.shows("disconnected")
                app.service.connect_server("DE#1")
                await app.shows("error")
                await app.idle()
                self.assertEqual(len(app.backend.failures), 2, "a new attempt")

    async def test_a_drop_that_is_retried_is_no_failure(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        await self.lose(app, "DE#1")
        await app.shows("connected")
        self.assertEqual(app.backend.failures, [])

    async def test_an_ended_session_ends_the_attempts(self):
        app = await self.start_app(kill_switch=ON, autoReconnect=True)
        await app.connect()
        app.api.log_in(False)
        await self.lose(app)
        await app.until(lambda: app.backend.failures)
        await app.looks()
        self.assertEqual(self.starts(), ["DE#1"])
        self.assertFalse(app.service._reconnector.is_waiting)
        self.assertEqual((app.backend.status["state"], app.backend.status["errorSource"]),
                         ("error", proton_service.SESSION_ENDED))
        self.assertEqual((app.backend.failures, app.backend.advised), ([tr(proton_service.SESSION_ENDED)], [False]))
        self.assertIn("kill switch", self.world.blocks)

    async def test_a_certificate_without_a_session_ends_the_attempts(self):
        """The usual way to notice it: the certificate runs out, and there is no new one."""
        with mock.patch.object(proton_service, "CERTIFICATE_SECONDS", 0.01):
            app = await self.start_app(kill_switch=ON, autoReconnect=True)
            await app.connect()
            app.api.log_in(False)
            app.connection.report(events.ExpiredCertificate)
            await app.shows("error")
            await app.looks()
            app.service.connect_server("DE#1")
            await app.until(lambda: app.backend.messages)
            await app.looks()
        self.assertFalse(app.service._reconnector.is_waiting)
        self.assertEqual(self.starts(), ["DE#1"])
        self.assertEqual((app.backend.failures, app.backend.advised), ([tr(proton_service.SESSION_ENDED)], [False]))
        self.assertEqual(app.backend.messages, [("error", tr(proton_service.SESSION_ENDED))])
        self.assertEqual(app.backend.status["errorSource"], proton_service.SESSION_ENDED)
        app.api.refresher.force_refresh_certificate.assert_not_called()

    async def test_an_expired_certificate_does_not_undo_giving_up(self):
        with mock.patch.object(proton_service, "CERTIFICATE_SECONDS", 0.01):
            app = await self.start_app(kill_switch=ON, autoReconnect=True)
            self.protocols["wireguard"].answers = False
            app.service.connect_server("DE#1")
            await app.until(lambda: self.world.tunnel)
            app.connection.report(events.ExpiredCertificate)
            await app.shows("error")
            app.api.log_in(False)                  # noticed by the next attempt
            await app.until(lambda: app.backend.failures)
            await app.looks()
        self.assertFalse(app.service._reconnector.is_waiting)
        self.assertEqual(app.backend.failures, [tr(proton_service.SESSION_ENDED)])

    async def test_connecting_without_a_session_says_what_to_do(self):
        app = await self.start_app()
        await app.connect("DE#1")
        app.api.log_in(False)
        app.service.connect_server("DE#2")
        await app.until(lambda: app.backend.messages)
        self.assertEqual(app.backend.messages, [("error", tr(proton_service.SESSION_ENDED))])
        self.assertEqual((app.connection.server_name, app.backend.status["state"]), ("DE#1", "connected"))
        app.service.disconnect()
        await app.shows("disconnected")
        app.service.connect_server("DE#2")
        await app.until(lambda: app.backend.status["errorSource"] == proton_service.SESSION_ENDED)

    async def test_an_expired_certificate_gets_time(self):
        app = await self.start_app(kill_switch=ON, autoReconnect=True)
        self.protocols["wireguard"].answers = False
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)
        app.connection.report(events.ExpiredCertificate)
        await app.shows("error")
        await app.looks()
        app.api.refresher.force_refresh_certificate.assert_called_once()
        self.assertTrue(app.service._reconnector.is_waiting)
        app.connection.answer()                    # the tunnel got the new one
        await app.shows("connected")
        self.assertEqual(self.starts(), ["DE#1"])


    async def test_an_expired_certificate_is_no_reason_to_connect_again(self):
        app = await self.start_app()               # without automatic reconnection
        self.protocols["wireguard"].answers = False
        with mock.patch.object(app.backend, "connection_failed") as failed:
            app.service.connect_server("DE#1")
            await app.until(lambda: self.world.tunnel)
            app.connection.report(events.ExpiredCertificate)
            await app.shows("error")
        failed.assert_called_once_with(app.backend.status["error"], False)


class RefusedOrderTest(ReconnectingTest):
    async def test_a_profile_that_cannot_be_saved_leaves_the_reconnection_on(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect("DE#1")
        with mock.patch.object(app.api, "save_settings", side_effect=OSError("full")):
            app.service.connect_profile({"country": "CH", "netShield": 2})
            await app.until(lambda: app.backend.messages)
        self.assertEqual((app.connection.server_name, app.backend.refused), ("DE#1", [False]))
        self.assertEqual(app.backend.states[-2:], ["connecting", "connected"])
        self.assertTrue(app.backend.status["resumed"], "the connection has never ended")
        await self.lose(app)
        await app.shows("connected")
        self.assertEqual(self.starts(), ["DE#1", "DE#1"])

    async def test_an_order_nothing_comes_of_does_not_end_the_attempts(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect("DE#1")
        self.pause(0.05)
        await self.lose(app)
        app.service.connect_country("FR")          # there is none
        await app.until(lambda: app.backend.refused)
        await app.shows("connected")
        self.assertEqual(app.connection.server_name, "DE#1")

    async def test_nor_do_two_of_them(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect("DE#1")
        self.pause(0.05)
        await self.lose(app)
        async with app.service._order_lock:        # an attempt is under way
            app.service.connect_server("DE#2")
            await app.until(lambda: app.backend.status["state"] == "connecting")
            app.service.connect_country("FR")      # there is none, and the first click is overtaken
            await app.until(lambda: app.backend.refused)
        await app.shows("connected")
        self.assertEqual((app.connection.server_name, app.service._getting_back), ("DE#1", True))
        app.service.connect_server("DE#2")
        await app.until(lambda: app.connection.server_name == "DE#2")
        await app.idle()
        self.assertFalse(app.service._getting_back)

    async def test_they_end_the_attempts_after_a_disconnect(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect("DE#1")
        self.pause(1000)
        await self.lose(app)
        async with app.service._order_lock:
            app.service.connect_server("DE#2")
            app.service.disconnect()
            app.service.connect_country("FR")
            await app.until(lambda: app.backend.refused)
            self.assertFalse(app.service._reconnector.is_waiting)
        await app.shows("disconnected")


class OrderTest(ReconnectingTest):
    """The newest order counts, whatever Proton is doing."""

    async def hold(self, app, order):
        """order() while an attempt is about to hand its server to Proton."""
        go = asyncio.Event()
        with mock.patch.object(app.service._watch, "clear_the_way", go.wait):
            await self.lose(app)
            await app.until(lambda: app.backend.states[-1] == "connecting")
            order()
            await asyncio.sleep(0.02)
            go.set()
            await asyncio.sleep(0.02)

    async def test_an_attempt_does_not_overtake_the_user(self):
        """The old connection asks for a new certificate just after the click on another server."""
        app = await self.start_app(autoReconnect=True)
        await app.connect("DE#1")
        async with app.service._order_lock:
            app.service.connect_server("DE#2")
            await app.until(lambda: app.backend.status["state"] == "connecting")
            app.connection.report(events.ExpiredCertificate)
            await app.until(lambda: app.service._reconnector.is_waiting)
            app.service.retry_now()
            await asyncio.sleep(0.02)
        await app.until(lambda: app.connection.server_name == "DE#2")
        await app.shows("connected")
        self.assertEqual(self.starts(), ["DE#1", "DE#2"])

    async def test_nor_does_it_go_back_while_the_old_connection_ends(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect("DE#1")
        old = app.connection
        with mock.patch.object(old, "stop", mock.AsyncMock()):
            app.service.connect_server("DE#2")
            old.report(events.ExpiredCertificate)
            await app.until(lambda: app.state == "Disconnecting" and not app.service._is_ordered())
            self.assertTrue(app.service._reconnector.is_waiting)
            app.service.retry_now()
            await asyncio.sleep(0.02)
        old.end()
        await app.shows("connected")
        self.assertEqual((app.connection.server_name, self.starts()), ("DE#2", ["DE#1", "DE#2"]))

    async def test_a_click_shows_ahead_of_proton(self):
        app = await self.start_app()
        with mock.patch.object(app.backend, "update_status", wraps=app.backend.update_status) as update:
            async with app.service._order_lock:
                app.service.connect_server("DE#1")
                await app.until(lambda: app.backend.status.get("state") == "connecting")
            await app.shows("connected")
        shown = [call.kwargs.get("ahead", False) for call in update.mock_calls if call.kwargs.get("state") == "connecting"]
        self.assertEqual(shown[:3], [True, True, False])

    async def test_every_order_waits_for_its_turn(self):
        self.pause(1000)
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        await self.lose(app)
        async with app.service._order_lock:
            app.service._submit(app.service._reconnect)
            await asyncio.sleep(0.02)
            self.assertEqual((self.starts(), app.backend.status["state"]), (["DE#1"], "error"))
            app.service._order = None              # something newer
        await app.idle()
        self.assertEqual((self.starts(), app.backend.status["state"]), (["DE#1"], "error"))
        async with app.service._order_lock:
            app.service._given_up = proton_service.FLAPPING
            app.service._submit(app.service._clean_up)
            await asyncio.sleep(0.02)
            self.assertEqual(app.state, "Error")
            app.service.disconnect()
            self.assertFalse(app.service._reconnector.is_waiting, "no attempt from here on")
        await app.shows("disconnected")

    async def test_an_overtaken_order_shows_nothing_more(self):
        app = await self.start_app()
        async with app.service._settings_lock:
            app.service.connect_server("DE#1")
            await asyncio.sleep(0.02)              # it waits for the settings
            app.service.connect_server("DE#2")
            await app.until(lambda: app.backend.status.get("server") == "DE#2")
            with mock.patch.object(app.backend, "update_status", wraps=app.backend.update_status) as shown:
                app.service._settings_lock.release()
                await app.until(lambda: self.starts())
                await app.service._settings_lock.acquire()
        self.assertEqual({call.kwargs["server"] for call in shown.call_args_list if "server" in call.kwargs}, {"DE#2"})
        self.assertEqual(self.starts(), ["DE#2"])

    async def test_an_overtaken_order_that_fails_is_not_told(self):
        app = await self.start_app()
        go = asyncio.Event()

        async def fail(*_):
            await go.wait()
            raise OSError("made up")
        with mock.patch.object(app.service, "_start_connection", fail):
            app.service.connect_server("DE#1")
            await asyncio.sleep(0.01)
            app.service._order = None              # something newer
            go.set()
            await app.idle()
        self.assertEqual((app.backend.messages, app.backend.refused), ([], []))

    async def test_nothing_between_two_servers_looks_unprotected(self):
        app = await self.start_app()
        await app.connect("DE#1")
        app.backend.states.clear()
        app.service.connect_server("DE#2")
        await app.until(lambda: app.backend.states[-1:] == ["connected"])
        self.assertNotIn("disconnected", app.backend.states)

    async def test_an_error_while_something_newer_is_on_its_way_is_not_told(self):
        app = await self.start_app()
        await app.connect()
        await app.idle()
        with mock.patch.object(app.service, "_order", asyncio.get_running_loop().create_future()):
            await self.lose(app)
            await app.shows("error")
        self.assertEqual(app.backend.failures, [])

    async def test_a_server_chosen_by_hand_is_no_stand_in(self):
        app = await self.start_app(autoReconnect=True)
        self.protocols["wireguard"].answers = False
        app.service._stand_ins["DE#2"] = 1         # tried for another one before
        app.service.connect_server("DE#2")
        await app.until(lambda: self.world.tunnel)
        self.assertEqual(app.service._wanted.name, "DE#2")

    async def test_a_failed_repetition_shows_what_is_there(self):
        app = await self.start_app()
        await app.connect()
        for protocol, backend in (("wireguard", app.connection.backend), ("openvpn-udp", None)):     # it belongs to the protocol
            app.api.saved.protocol = protocol
            with mock.patch.object(app.connector, "connect", side_effect=OSError("made up")) as connect, self.assertRaises(OSError):
                await app.service._reconnect()
            self.assertEqual(connect.call_args.args[1:], (protocol, backend))
        self.assertEqual((app.backend.states[-2:], app.backend.status["errorSource"]), (["connecting", "connected"], ""))
        app.offer(server(2, "CH"))
        with self.assertRaisesRegex(proton_service.NoServerError, r"^Kein Server in Deutschland verfügbar\.$"):
            await app.service._reconnect()
        app.service._wanted = None                 # found at the start, and Proton's list does not have it
        with self.assertRaisesRegex(proton_service.NoServerError, "Server"):
            await app.service._reconnect()

    async def test_disconnecting_during_an_attempt(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        await self.hold(app, app.service.disconnect)
        await app.shows("disconnected")
        await app.looks()
        self.assertEqual((self.starts(), app.state, self.world.blocks), (["DE#1"], "Disconnected", set()))

    async def test_disconnecting_before_proton_is_asked_starts_nothing(self):
        app = await self.start_app()
        go = asyncio.Event()
        with mock.patch.object(app.service._watch, "clear_the_way", go.wait):
            app.service.connect_server("DE#1")
            await app.shows("connecting")
            app.service.disconnect()
            await asyncio.sleep(0.02)
            go.set()
            await app.shows("disconnected")
            await app.looks()
        self.assertEqual((self.starts(), app.state), ([], "Disconnected"))

    async def test_an_attempt_waits_for_a_disconnect(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        with mock.patch.object(app.connection, "stop", mock.AsyncMock()):
            app.service.connect_server("DE#2")
            await app.until(lambda: app.state == "Disconnecting")
            app.service.disconnect()
            app.service._submit(app.service._repeat, app.service._order)       # Proton refused what is over by now
            await asyncio.sleep(0.02)
        app.connection.end()
        await app.shows("disconnected")
        await app.looks()
        self.assertEqual((self.starts(), app.state), (["DE#1"], "Disconnected"))

    async def test_an_order_waits_until_proton_has_the_one_before(self):
        """Proton reads the settings before its state changes: a disconnect in between would find nothing to end."""
        for order, phase in (("disconnect", "ready"), ("logout", "login")):
            with self.subTest(order):
                app = await self.start_app()
                self.world.calls.clear()
                asked, go, read = asyncio.Event(), asyncio.Event(), app.connector.get_settings

                async def held():
                    asked.set()
                    await go.wait()
                    return await read()
                with mock.patch.object(app.connector, "get_settings", held):
                    app.service.connect_server("DE#1")
                    await asked.wait()
                    getattr(app.service, order)()
                    await asyncio.sleep(0.02)
                    go.set()
                    await app.until(lambda: self.world.count("stop") and app.backend.account["phase"] == phase)
                    await app.shows("disconnected")
                    await app.looks()
                self.assertEqual((app.state, self.world.tunnel, self.world.blocks), ("Disconnected", None, set()))

    async def test_connecting_right_after_signing_out_is_not_wanted(self):
        app = await self.start_app()
        await app.connect()
        asked, go, sign_out = asyncio.Event(), asyncio.Event(), app.api.logout

        async def held():
            asked.set()
            await go.wait()
            await sign_out()
        with mock.patch.object(app.api, "logout", held):
            app.service.logout()
            await asked.wait()
            app.service.connect_server("DE#2")
            await asyncio.sleep(0.02)
            go.set()
            await app.until(lambda: app.backend.account["phase"] == "login")
            await app.looks()
        self.assertEqual((app.state, app.backend.status["state"]), ("Disconnected", "disconnected"))
        self.assertEqual(self.starts(), ["DE#1"])
        self.assertEqual(app.backend.messages, [], "no complaint about the missing sign-in")
