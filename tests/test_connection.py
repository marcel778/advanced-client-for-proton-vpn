# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""What the window shows, and what the kill switch does, when a connection does not go by the book."""
import asyncio
import copy
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    from proton.session.exceptions import ProtonAPINotReachable
    from proton.vpn.connection import events, states
    from proton.vpn.connection.persistence import ConnectionParameters
    from proton.vpn.core.settings.custom_dns import CustomDNSEntry
    from proton.vpn.session import utils as session_utils

    from tests.fake_proton import FakeConnection, ProtonTest
    from tunnel import leaktest, proton_service, reconnector, watch
except ImportError:                        # Proton's libraries are not installed
    raise unittest.SkipTest("Proton VPN's Python libraries are not installed") from None

ON, PERMANENT = 1, 2


class WatchTest(ProtonTest):
    """The watch notices what Proton does not report."""

    async def test_an_everyday_connection_is_left_alone(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        self.world.calls.clear()
        await app.looks(12)
        self.assertEqual(self.world.calls, [])
        app.service.disconnect()
        await app.shows("disconnected")
        await app.looks(12)
        self.assertEqual(app.backend.states,
                         ["disconnected", "connecting", "connected", "disconnecting", "disconnected"])
        self.assertEqual(app.backend.messages, [])

    async def test_a_disconnect_that_stops_half_way_is_shown(self):
        app = await self.start_app()
        await app.connect()
        self.world.failing = {"disable"}           # its card is gone: Proton's last step fails
        app.service.disconnect()
        await app.until(lambda: app.state == "Disconnected")
        self.assertEqual(app.backend.status["state"], "disconnecting")
        self.world.failing = set()
        await app.shows("disconnected")
        await app.until(lambda: not self.world.blocks)
        self.assertEqual(self.world.blocks, set(), "nothing of the block is left")

    async def test_a_connection_whose_block_fails_is_shown(self):
        app = await self.start_app(kill_switch=ON)
        self.protocols["wireguard"].answers = False
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)
        self.world.failing = {"enable"}
        app.connection.answer()
        await app.shows("connected")

    async def test_a_vanished_tunnel_is_not_shown_as_connected(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        self.world.tunnel = None                   # NetworkManager was restarted, Proton hears nothing
        await app.shows("error")
        self.assertEqual(app.state, "Error")
        self.assertIn("kill switch", self.world.blocks)

    async def test_a_vanished_tunnel_comes_back(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        with mock.patch.object(reconnector.random, "uniform", return_value=0.01):
            self.world.tunnel = None
            await app.until(lambda: self.world.count("start") == 2)
        await app.shows("connected")

    async def test_a_stopped_network_manager_says_nothing_about_the_tunnel(self):
        app = await self.start_app()
        await app.connect()
        self.world.running, self.world.tunnel, self.world.blocks = False, None, set()
        await app.looks(12)
        self.assertEqual(app.backend.status["state"], "connected")
        with mock.patch.object(app.connection, "stop", mock.AsyncMock()):
            app.service.disconnect()
            await app.until(lambda: app.state == "Disconnecting")
        await app.looks(12)
        self.assertEqual(app.backend.status["state"], "disconnecting")
        self.world.running = True
        await app.shows("disconnected")

    async def test_nothing_is_put_right_without_network_manager(self):
        for state in ("error", "disconnected"):
            with self.subTest(state):
                app = await self.start_app(kill_switch=ON)
                await app.connect()
                self.world.failing = {"disable"}
                if state == "error":
                    app.connection.end(events.DeviceDisconnected)
                else:
                    app.service.disconnect()
                self.world.running = False
                await app.shows(state)
                self.world.blocks.clear()
                self.world.failing = set()
                await app.looks(1)
                self.world.calls.clear()
                await app.looks(12)
                self.assertEqual(self.world.calls, [])
                self.world.running = True

    async def test_a_server_that_repeats_its_status_is_nothing_new(self):
        app = await self.start_app()
        await app.connect()
        look = app.network.look

        async def meanwhile(connection):
            view, before = await look(connection), app.connector.current_state
            app.connection.answer()
            await app.until(lambda: app.connector.current_state is not before)
            return view
        with mock.patch.object(app.network, "look", meanwhile), self.assertNoLogs(watch.log):
            await app.looks()

    async def test_proton_is_not_disturbed_while_it_puts_up_its_block(self):
        app = await self.start_app(kill_switch=ON)
        self.world.block_seconds = 0.1
        with self.assertNoLogs(watch.log):
            await app.connect()
        self.assertNotIn("error", app.backend.states)

    async def test_an_everyday_permanent_block_is_left_alone(self):
        app = await self.start_app(kill_switch=PERMANENT)
        self.world.permanent = True
        self.world.calls.clear()
        with self.assertNoLogs(watch.log):
            await app.looks(5)
        self.assertEqual(self.world.calls, [])

    async def test_a_server_that_does_not_answer(self):
        app = await self.start_app(kill_switch=ON)
        with mock.patch.object(self.protocols["wireguard"], "answers", False), \
                mock.patch.dict(watch.LOOKS, {watch.STUCK: 5}):
            app.service.connect_server("DE#1")
            await app.shows("error")
        self.assertIn("nicht rechtzeitig", app.backend.status["error"])
        self.assertEqual(self.world.blocks, {"kill switch"})

    async def test_a_disconnect_without_an_answer_is_ended(self):
        app = await self.start_app()
        await app.connect()
        with mock.patch.object(app.connection, "stop", mock.AsyncMock()), \
                mock.patch.dict(watch.LOOKS, {watch.STUCK: 5}):
            app.service.disconnect()
            await app.shows("disconnected")
            self.assertEqual(self.world.blocks, set())
            await app.connect("DE#1")              # and on the way to another server
            with mock.patch.object(app.connection, "stop", mock.AsyncMock()):
                app.service.connect_server("DE#2")
                await app.until(lambda: app.backend.status["server"] == "DE#2" and app.backend.status["state"] == "connected")

    async def test_slow_steps_on_the_way_to_the_next_server_are_left_alone(self):
        app = await self.start_app()
        await app.connect("DE#1")
        ended = asyncio.Event()

        async def slowly():
            await ended.wait()
            app.connection.end()
        with mock.patch.object(app.connection, "stop", slowly), self.assertNoLogs(watch.log):
            self.world.block_seconds = 0.1
            app.service.connect_server("DE#2")
            await app.until(lambda: app.state == "Disconnecting")
            await app.looks()
            self.assertEqual((app.state, self.world.count("start")), ("Disconnecting", 1))
            ended.set()
            await app.until(lambda: self.world.count("start") == 2)
            await app.shows("connected")

    async def test_the_address_websites_see(self):
        app = await self.start_app()
        app.locations = ["198.51.100.9"]
        await app.connect()
        shown = app.backend.status
        self.assertEqual((shown["ip"], shown["ipFromServer"]), ("198.51.100.1", True), "what the server says of itself")
        await app.until(lambda: shown["ip"] == "198.51.100.9")
        self.assertFalse(shown["ipFromServer"])
        shown.clear()
        app.connection.answer()                    # as when the forwarded port changes
        await app.until(lambda: shown)
        self.assertEqual((shown["ip"], shown["ipFromServer"]), ("198.51.100.9", False))
        self.assertEqual(app.asked, 1)
        self.assertEqual(app.service._exit_ip, "198.51.100.1", "the leak test compares with the server's own words")

        app.locations = ["198.51.100.9", "192.0.2.9"]     # the first answer comes when the next server is up
        app.service.connect_server("DE#2")
        await app.until(lambda: shown["server"] == "DE#2" and shown["state"] == "connected")
        app.service.connect_server("CH#3")
        await app.until(lambda: shown["server"] == "CH#3" and shown["ip"] == "192.0.2.9")
        app.service.disconnect()
        await app.shows("disconnected")
        self.assertEqual((shown["ip"], shown["ipFromServer"]), ("", False))

    async def test_an_answer_that_comes_too_late_or_says_nothing(self):
        app = await self.start_app()
        answers = [asyncio.get_running_loop().create_future() for _ in range(2)]
        with mock.patch.object(app.service, "_ask_location", mock.Mock(side_effect=answers)) as asked:
            await app.connect("DE#1")
            await app.until(lambda: asked.call_count == 1)
            await app.connect("DE#2")
            await app.until(lambda: asked.call_count == 2)
            answers[0].set_result({"IP": "198.51.100.9"})          # as seen through the first server
            answers[1].set_result({})
            await app.idle()
        self.assertEqual((app.backend.status["ip"], app.backend.status["ipFromServer"]), ("198.51.100.1", True))

    async def test_a_question_without_an_answer(self):
        service = proton_service.ProtonService()
        self.addCleanup(service._runner.loop.close)
        service._api = mock.Mock()
        for answer, result in (({"IP": "192.0.2.1"}, {"IP": "192.0.2.1"}), (None, {}), (OSError("made up"), {})):
            with mock.patch.object(session_utils, "rest_api_request", mock.AsyncMock(side_effect=[answer])) as asked:
                self.assertEqual(await service._ask_location(), result)
            asked.assert_awaited_once_with(service._api._session_holder.session, "/vpn/v1/location")

    async def test_no_question_for_an_address_that_says_nothing(self):
        app = await self.start_app()
        app.locations = ["203.0.113.7"]            # the user's own: the question went past the tunnel
        await app.connect()
        await asyncio.sleep(0.04)
        self.assertEqual((app.backend.status["ip"], app.backend.status["ipFromServer"]), ("198.51.100.1", True))
        app.service.disconnect()
        await app.shows("disconnected")

        app.backend.splitTunneling = {"enabled": True, "available": True, "mode": "include", "apps": ["/usr/bin/vlc"]}
        await app.connect()
        await asyncio.sleep(0.04)
        self.assertEqual(app.asked, 1, "this app is outside the VPN")
        self.assertTrue(app.backend.status["ipFromServer"])
        app.service.disconnect()
        await app.shows("disconnected")

        app.backend.splitTunneling = {}
        with mock.patch.object(app.service, "_server_fields", lambda server: {"features": ["tor"]}):
            await app.connect()
            await asyncio.sleep(0.04)
        self.assertEqual(app.asked, 1, "the exit of the Tor network changes all the time")
        self.assertEqual((app.backend.status["ip"], app.backend.status["ipFromServer"]), ("", False))

    async def test_an_ended_block_comes_back(self):
        for setting, block in ((0, "ipv6"), (ON, "kill switch"), (PERMANENT, "kill switch")):
            with self.subTest(setting=setting):
                app = await self.start_app(kill_switch=setting)
                await app.connect()
                self.world.blocks.clear()          # ended in the network menu of the desktop
                self.world.calls.clear()
                await app.until(lambda: self.world.blocks)
                self.assertEqual(self.world.blocks, {block})
                self.assertEqual(self.world.calls[0], ("tidy",), "the ended one goes first")
                if setting:
                    self.assertIn(("enable", "wireguard", "DE#1", setting == PERMANENT), self.world.calls)
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_an_ended_block_does_not_wait_for_the_next_look(self):
        for setting, block, again in ((0, "ipv6", True), (ON, "kill switch", True),
                                      (PERMANENT, "kill switch", False)):       # without a connection
            app = await self.start_app(kill_switch=setting)
            if again:
                await app.connect()
            with self.subTest(setting=setting), mock.patch.object(watch, "LOOK_SECONDS", 60):
                await app.looks(0)              # the last short one
                self.world.calls.clear()
                async with app.connector._lock:    # Proton is at work on it
                    self.world.lift(block)
                    await asyncio.sleep(0.02)
                    self.world.blocks.add(block)
                app.network.block_ended.set()
                await asyncio.sleep(0.02)
                self.assertEqual(self.world.calls, [])
                self.world.lift(block)
                if again:
                    await app.until(lambda: self.world.blocks == {block})
                else:
                    await asyncio.sleep(0.05)
                    self.assertEqual(self.world.blocks, set())
                self.world.blocks.add(block)
                app.network.block_ended.set()               # the wait of a minute ends
            app.service.disconnect()
            await app.shows("disconnected")

    async def test_blocks_that_proton_ends_do_not_hurry_the_watch(self):
        app = await self.start_app()
        stored = asyncio.Event()                   # Proton is not through with its steps

        async def store(connection):
            if connection._unique_id:              # the first time, before it starts, it has none
                await stored.wait()
        with mock.patch.object(self.protocols["wireguard"], "add_persistence", store), \
                mock.patch.object(watch, "LOOK_SECONDS", 60), self.assertNoLogs(watch.log):
            await app.looks(0)                     # the last short one
            app.service.connect_server("DE#1")
            await app.until(lambda: app.state == "Connected")
            for _ in range(4):
                app.network.block_ended.set()
                await app.until(lambda: not app.network.block_ended.is_set())
            self.assertEqual(app.backend.status["state"], "connecting")
            stored.set()
            await app.shows("connected")
            app.network.block_ended.set()          # the wait of a minute ends

    async def test_a_block_that_ends_while_proton_is_at_work_does_not_wait_either(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        with mock.patch.object(watch, "LOOK_SECONDS", 60):
            await app.looks(0)                     # the last short one
            async with app.connector._lock:
                for _ in range(2):
                    self.world.lift("kill switch")
                    app.network.block_ended.set()
                    await app.until(lambda: not app.network.block_ended.is_set())
                    await asyncio.sleep(0.01)
            await app.until(lambda: self.world.blocks)
            app.network.block_ended.set()          # the wait of a minute ends

    async def test_an_early_look_does_not_repeat_a_repair(self):
        app = await self.start_app()
        self.world.failing = {"cut off"}
        with mock.patch.object(watch, "LOOK_SECONDS", 0.1):
            self.world.cards = {"proton0"}         # a tunnel that nobody ends
            await app.until(lambda: self.world.count("cut off"))
            for _ in range(3):
                app.network.block_ended.set()
                await app.until(lambda: not app.network.block_ended.is_set())
                await asyncio.sleep(0.005)
        self.assertEqual(self.world.count("cut off"), 1)

    async def test_without_a_report_a_second_look_comes_before_the_repair(self):
        app = await self.start_app()
        await app.connect()
        with mock.patch.object(app.network, "block_ended", asyncio.Event()):
            await app.looks(0)
            self.world.calls.clear()
            look, looks = app.network.look, []

            async def once(connection):
                looks.append(await look(connection))
                return looks[-1]._replace(blocked=len(looks) != 1)
            with mock.patch.object(app.network, "look", once):
                await app.looks()
        self.assertEqual(self.world.calls, [])

    async def test_diverted_traffic_is_told(self):
        app = await self.start_app()
        await app.connect()
        self.world.routes = [{"dst": "192.0.2.1", "dev": "wlan0"}, {"dst": "default", "dev": "wlan0"}]
        await app.looks()
        self.assertEqual(self.world.count("ask the kernel"), 0, "the way to the server and default routes are usual")

        self.world.routes = self.world.routes + [{"dst": "8.0.0.0/7", "dev": "wlan0"}]
        await app.looks()
        self.assertEqual(self.world.calls.count(("ask the kernel", "8.0.0.0/7")), 1, "once is enough")
        self.assertNotIn("diverted", app.backend.status, "the tunnel comes first")

        self.world.past = [("8.0.0.0/7", "wlan0")]
        self.world.routes = self.world.routes + [{"dst": "2000::/4", "dev": "wlan0"}]
        await app.until(lambda: app.backend.status.get("diverted") == ["8.0.0.0/7"])
        app.service.disconnect()
        await app.until(lambda: app.backend.status["diverted"] == [])

    async def test_the_way_to_an_earlier_server_is_no_diversion(self):
        """Without the tables of guard.py, Proton leaves it in the main one."""
        app = await self.start_app(kill_switch=PERMANENT)
        for number in (1, 2):
            await app.connect(f"DE#{number}")
            self.world.routes = self.world.routes + [{"dst": f"192.0.2.{number}", "dev": "wlan0"}]
            await app.looks()
        self.assertEqual(self.world.count("ask the kernel"), 0)

    async def test_unreadable_routes_do_not_stop_the_watch(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        self.world.routes = [{"dst": "8.0.0.0/7", "dev": "wlan0"}]
        with mock.patch.object(watch, "past_tunnel", side_effect=OSError("no ip")), \
                self.assertLogs(watch.log, "WARNING") as logs:
            self.world.blocks.clear()              # ended in the network menu
            await app.until(lambda: self.world.blocks == {"kill switch"})
            await app.looks()
        self.assertEqual(sum("past the tunnel" in line for line in logs.output), 1)

    async def test_an_old_block_is_renewed_behind_the_tunnel(self):
        for setting in (ON, PERMANENT):
            for foreign in (False, True):
                with self.subTest(setting=setting, foreign=foreign), \
                        mock.patch.object(watch.guard, "foreign_tunnel", return_value=foreign):
                    app = await self.start_app(kill_switch=setting)
                    self.world.old_block = True
                    self.world.calls.clear()
                    await app.connect()
                    await app.looks()
                    after = self.world.calls[self.world.calls.index(("start", "DE#1")) + 1:]
                    permanent = setting == PERMANENT
                    self.assertEqual(after, [("enable", "wireguard", None, permanent)] + ([] if foreign else [
                        ("enable ipv6",), ("disable",), ("enable", "wireguard", "DE#1", permanent)]),
                        "once, and never beside a tunnel in the main routing table")
                    self.assertEqual(self.world.blocks, {"kill switch"})
                    self.world.old_block = False
                    app.service.disconnect()
                    await app.shows("disconnected")

    async def test_an_old_block_is_renewed_without_a_tunnel(self):
        """After an error, and after a disconnect with the permanent kill switch. The other kind of block comes
        first: so there is always one. With "on", nothing blocks after a disconnect."""
        def block(permanent):
            return "enable", "wireguard", None, permanent
        for setting, lost, protons_own, orders in (
                (ON, True, [], [block(True), block(False)]), (ON, False, [("disable",)], []),
                (PERMANENT, True, [], [block(False), block(True)]),
                (PERMANENT, False, [block(True)], [block(False), block(True)])):
            for in_use in ("", "other_tunnel", "proton_app"):
                with self.subTest(setting=setting, lost=lost, in_use=in_use):
                    app = await self.start_app(kill_switch=setting)
                    await app.connect()
                    await app.looks()
                    self.world.old_block = True
                    self.world.calls.clear()
                    if in_use:
                        setattr(self.world, in_use, True)
                    if lost:
                        app.connection.end(events.DeviceDisconnected)
                        await app.shows("error")
                    else:
                        app.service.disconnect()
                        await app.shows("disconnected")
                    if in_use:
                        await app.looks()
                        self.assertEqual(self.world.changes(), protons_own, "it belongs to somebody else")
                        setattr(self.world, in_use, False)
                    await app.looks(20)
                    self.assertEqual(self.world.changes(), protons_own + orders, "once")
                    self.world.old_block = False
                    app.service.disconnect()
                    await app.shows("disconnected")

    async def test_a_block_that_protons_app_leaves_behind_is_renewed(self):
        """It was put up while this app was open and disconnected, long after the first look at the block."""
        app = await self.start_app(kill_switch=PERMANENT)
        await app.shows("disconnected")
        for _ in range(2):
            await app.looks()
            self.world.calls.clear()
            self.world.old_block = self.world.proton_app = True
            await app.looks()
            self.assertEqual(self.world.changes(), [], "it belongs to somebody else")
            self.world.proton_app = False
            await app.looks(20)
            self.assertEqual(self.world.changes(), [("enable", "wireguard", None, False),
                                                    ("enable", "wireguard", None, True)], "once")
            self.world.old_block = False

    async def test_a_renewed_block_is_of_the_right_kind(self):
        """Proton keeps a block that NetworkManager still lists, and the other kind would stay."""
        self.world.listed_longer = 3
        for setting, permanent in ((ON, False), (PERMANENT, True)):
            with self.subTest(setting=setting):
                app = await self.start_app(kill_switch=setting)
                await app.connect()
                await app.looks()
                self.world.old_block = True
                self.world.calls.clear()
                app.connection.end(events.DeviceDisconnected)
                await app.until(lambda: len(self.world.changes()) == 2)
                await app.looks()
                self.assertIs(self.world.permanent, permanent)
                self.world.old_block = False
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_the_watch_goes_on_while_an_old_block_has_to_wait(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        self.world.old_block = self.world.other_tunnel = True
        app.connection.end(events.DeviceDisconnected)
        await app.shows("error")
        await app.looks()
        self.world.calls.clear()
        async with app.connector._lock:            # Proton is busy
            self.world.other_tunnel = False
            await app.looks()
        self.assertEqual(self.world.changes(), [])
        await app.until(lambda: len(self.world.changes()) == 2)

    async def test_the_block_of_an_attempt_is_not_renewed(self):
        with mock.patch.object(self.protocols["wireguard"], "answers", False):
            app = await self.start_app(kill_switch=ON)
            app.service.connect_server("DE#1")
            await app.until(lambda: self.world.count("start"))
            self.world.old_block = True
            self.world.calls.clear()
            await app.service._watch.clear_the_way()
        self.assertEqual(self.world.count("enable"), 0, "it has the way to the server")

    async def test_a_failed_renewal_does_not_go_unnoticed(self):
        def ask():                                 # right before the new block
            if app.state == "Connected":
                self.world.failing.add("enable")
            return False
        app = await self.start_app(kill_switch=ON)
        self.world.old_block = True
        with mock.patch.object(watch.guard, "foreign_tunnel", ask):
            await app.connect()
            await app.until(lambda: not self.world.blocks)
            self.world.old_block, self.world.failing = False, set()
        await app.until(lambda: self.world.blocks == {"kill switch"})

    async def test_the_name_server_of_an_ended_tunnel_is_told(self):
        app = await self.start_app(protocol="openvpn-udp")
        await app.connect()
        look, seen = app.network.look, iter([True, False, True])

        async def changing(connection):            # never at two looks in a row
            return (await look(connection))._replace(stale_dns=next(seen, False))
        with mock.patch.object(app.network, "look", changing):
            await app.looks()
        self.assertNotIn("staleDns", app.backend.status)
        self.world.stale_dns = True
        await app.until(lambda: app.backend.status.get("staleDns"))
        app.service.disconnect()
        await app.shows("disconnected")
        await app.looks()
        self.assertTrue(app.backend.status["staleDns"], "the disconnect does not end it")
        self.world.stale_dns = False
        await app.until(lambda: not app.backend.status["staleDns"])

    async def test_a_way_that_is_only_open_while_connecting_is_not_told(self):
        app = await self.start_app()
        self.world.routes = [{"dst": "8.0.0.0/7", "dev": "wlan0"}]
        answers = iter([[("8.0.0.0/7", "wlan0")]])
        with mock.patch.object(watch, "past_tunnel", lambda ranges: next(answers, [])):
            await app.connect()
            await app.looks()
        self.assertNotIn("diverted", app.backend.status)

    async def test_an_answer_for_an_ended_connection_is_not_told(self):
        app = await self.start_app()
        await app.connect()
        asked, answered = [], threading.Event()

        def past_tunnel(ranges):
            asked.append(ranges)
            if len(asked) == 2:                    # it counts if it is still there at the second look
                answered.wait(10)
            return [("8.0.0.0/7", "wlan0")]
        with mock.patch.object(watch, "past_tunnel", past_tunnel), \
                mock.patch.object(watch.ConnectionWatch, "_look_at_block", mock.AsyncMock()):
            self.world.routes = [{"dst": "8.0.0.0/7", "dev": "wlan0"}]
            await app.until(lambda: len(asked) == 2)
            app.service.disconnect()
            await app.shows("disconnected")
            answered.set()
            await app.looks()
        self.assertNotIn("diverted", app.backend.status)

    async def test_openvpn_gets_its_block_without_a_way_around(self):
        app = await self.start_app(kill_switch=ON, protocol="openvpn-udp")
        await app.connect()
        self.world.blocks.clear()
        self.world.calls.clear()
        await app.until(lambda: self.world.blocks)
        self.assertIn(("enable", "other", None, False), self.world.calls)

    async def test_the_block_comes_before_the_old_tunnel_ends(self):
        """Also with the kill switch off: Proton itself blocks only once the tunnel is gone."""
        app = await self.start_app()
        await app.connect("DE#1")
        self.assertEqual(self.world.blocks, {"ipv6"})
        blocked, stop = [], FakeConnection.stop

        async def look_and_stop(connection):
            blocked.append("kill switch" in self.world.blocks)
            await stop(connection)
        with mock.patch.object(FakeConnection, "stop", look_and_stop):
            await app.connect("DE#2")
            app.connection.report(events.Timeout)              # its server goes silent, the tunnel stays
            await app.shows("error")
            self.assertEqual(self.world.blocks, {"ipv6"})
            await app.connect("DE#1")
            self.assertEqual(blocked, [True, True])
            self.assertEqual(self.world.blocks, {"ipv6"})
            app.service.disconnect()                           # nothing follows: no block
            await app.shows("disconnected")
        self.assertEqual((blocked, self.world.blocks), ([True, True, False], set()))

    async def test_the_block_comes_first_when_the_other_app_has_changed_the_kill_switch(self):
        """The new setting counts from this change on, but there is no block yet."""
        for setting in (ON, PERMANENT):
            with self.subTest(setting=setting):
                app = await self.start_app()
                await app.connect("DE#1")
                app.api.saved.killswitch = setting
                blocked, stop = [], FakeConnection.stop

                async def look_and_stop(connection, blocked=blocked, stop=stop):
                    blocked.append("kill switch" in self.world.blocks)
                    await stop(connection)
                with mock.patch.object(FakeConnection, "stop", look_and_stop):
                    await app.connect("DE#2")
                self.assertEqual(blocked, [True])

    async def test_the_kill_switch_stays_up_after_a_drop(self):
        for setting in (0, ON, PERMANENT):
            with self.subTest(setting=setting):
                app = await self.start_app(kill_switch=setting)
                await app.connect()
                app.connection.end(events.DeviceDisconnected)
                await app.shows("error")
                self.world.blocks.clear()          # ended in the network menu of the desktop
                self.world.networking = False      # nothing can be put up now
                await app.looks()
                self.assertEqual(self.world.blocks, set())
                self.world.networking = True
                await app.looks()
                self.assertEqual(self.world.blocks, {"kill switch"} if setting else set())
                self.assertEqual(app.backend.status["state"], "error")
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_the_block_comes_back_after_a_drop_that_cannot_be_stored(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        with mock.patch.object(app.connection, "add_persistence", side_effect=OSError("No space left on device")) as store:
            app.connection.end(events.DeviceDisconnected)
            await app.shows("error")
            self.world.blocks.clear()              # ended in the network menu of the desktop
            await app.until(lambda: self.world.blocks == {"kill switch"})
            await app.looks(12)
        store.assert_called_once()

    async def test_the_permanent_block_comes_back_without_a_connection(self):
        app = await self.start_app(kill_switch=PERMANENT)
        self.assertEqual(self.world.blocks, {"kill switch"})
        self.world.blocks.clear()                  # the window goes on saying that the internet is blocked
        await app.until(lambda: self.world.blocks)
        self.assertIn(("enable", "wireguard", None, True), self.world.calls)
        with mock.patch.object(self.world, "blocks", mock.MagicMock(__bool__=lambda _: False)):
            await app.looks(12)                    # each time it is gone again before the next look
        self.assertGreater(self.world.count("enable"), 4)
        await app.connect()
        app.service.disconnect()
        await app.shows("disconnected")
        self.world.blocks.clear()
        await app.until(lambda: self.world.blocks)

    async def test_an_attempt_without_a_block_ends_early(self):
        app = await self.start_app(kill_switch=ON)
        self.world.failing = {"enable"}            # Proton gives up before it starts the tunnel
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.count("enable"))
        self.world.failing = set()
        await app.shows("error")
        await app.until(lambda: self.world.blocks)
        self.assertEqual((self.world.blocks, self.world.count("start")), ({"kill switch"}, 0))

    async def test_a_block_that_cannot_be_lifted_is_tried_again(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        self.world.failing = {"disable"}
        app.service.disconnect()
        await app.shows("disconnected")
        self.assertIn("kill switch", self.world.blocks)
        await app.looks()                          # the second try has failed too
        self.world.failing = set()
        await app.until(lambda: not self.world.blocks)
        self.world.calls.clear()
        await app.looks(12)
        self.assertEqual(self.world.calls, [])

    async def test_the_steps_after_connecting_are_made_up_for(self):
        for protocol in ("wireguard", "protun-tls"):       # the second one reports twice that it is up
            with self.subTest(protocol):
                app = await self.start_app(protocol=protocol)
                self.world.failing = {"disable"}           # the block of connecting stays, and no id is stored
                app.service.connect_server("DE#1")
                await app.shows("connected")
                self.assertIsNone(self.persistence.parameters.connection_id)
                self.world.failing = set()
                await app.until(lambda: self.world.blocks == {"ipv6"})
                await app.until(lambda: self.persistence.parameters.connection_id)     # else the next start does not know it
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_a_disconnect_does_not_hide_a_block_that_stays(self):
        app = await self.start_app()
        await app.connect()
        self.world.failing = {"disable"}
        app.connection.end()
        await app.until(lambda: app.state == "Disconnected")
        app.service.disconnect()
        await app.shows("disconnected")
        self.world.failing = set()
        await app.until(lambda: not self.world.blocks)

    async def test_what_stays_wrong_does_not_fill_the_log(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        self.world.failing = {"disable"}
        with self.assertLogs(watch.log, "WARNING") as logs:
            app.service.disconnect()
            await app.shows("disconnected")
            self.world.calls.clear()
            await app.until(lambda: self.world.count("tidy") >= 4)
        for text in (watch.UNSETTLED, "Looking after the connection failed"):
            self.assertEqual(sum(text in line for line in logs.output), 1, logs.output)

    async def test_a_forgotten_tunnel_is_cut_off(self):
        app = await self.start_app()
        self.world.cards.add("proton0")
        await app.until(lambda: not self.world.cards)
        self.assertEqual(self.world.count("cut off"), 1)
        await app.looks(2)
        self.world.failing = {"cut off"}
        self.world.cards.add("proton0")
        with self.assertLogs(watch.log, "WARNING"):
            await app.looks(20)
        self.assertEqual(self.world.count("cut off"), 2, "not again and again")

    async def test_the_card_of_openvpn_stays_the_own_one(self):
        app = await self.start_app(protocol="openvpn-udp")
        self.protocols["openvpn-udp"].tuns = {("tun1", "9")}
        await app.connect()
        self.world.tuns = {("tun2", "10")}         # another program's, while ours is gone
        app.connection.answer()
        await app.looks(1)
        self.world.tuns.add(("tun1", "9"))
        self.world.cards, self.world.tunnel = {"tun1", "tun2"}, None
        await app.shows("error")
        self.assertEqual(self.world.cards, {"tun2"})

    async def test_a_forgotten_tunnel_is_cut_off_before_connecting(self):
        app = await self.start_app()
        with mock.patch.object(watch, "LOOK_SECONDS", 60):
            self.world.cards.add("proton0")
            await app.connect()
        orders = [call[0] for call in self.world.calls]
        self.assertLess(orders.index("cut off"), orders.index("start"))

    async def test_nothing_gets_out_while_a_forgotten_tunnel_is_replaced(self):
        app = await self.start_app()
        await app.connect("DE#1")
        self.world.cards.add("proton0")            # survives NetworkManager's restart
        self.world.tunnel = None
        await app.shows("error")
        self.assertEqual(self.world.count("cut off"), 1)
        self.world.cards.add("proton0")
        self.world.calls.clear()
        app.service.connect_server("DE#2")
        await app.shows("connected")
        orders = [call[0] for call in self.world.calls]
        self.assertLess(orders.index("enable"), orders.index("cut off"))

    async def test_ended_blocks_go_before_every_change(self):
        app = await self.start_app()
        self.assertEqual(self.world.calls[0], ("tidy",))
        for order, state, name in ((lambda: app.service.connect_server("DE#1"), "connected", "DE#1"),
                                   (lambda: app.service.connect_server("DE#2"), "connected", "DE#2"),
                                   (app.service.disconnect, "disconnected", "")):
            self.world.calls.clear()
            order()
            await app.until(lambda: (app.backend.status["state"], app.backend.status["server"]) == (state, name))
            self.assertEqual(self.world.calls[0], ("tidy",))
        self.world.calls.clear()
        app.service.logout()
        await app.until(lambda: app.backend.account["phase"] == "login")
        self.assertEqual(self.world.calls[0], ("tidy",))

    async def test_only_the_own_card_of_openvpn_is_cut_off(self):
        for protocol, cards, cut in (("openvpn-udp", {("tun1", "9")}, {"tun1"}),
                                     ("openvpn-udp", {("tun1", "11"), ("tun2", "12")}, set()),     # which one is it?
                                     ("wireguard", {("tun1", "13")}, set())):
            with self.subTest(protocol, cards=cards):
                app = await self.start_app(protocol=protocol)
                self.world.tuns = {("tun0", "5")}              # another program's VPN
                for number in (0, 100):                        # the next one has a new number
                    self.protocols[protocol].tuns = {(name, f"{number}{index}") for name, index in cards}
                    await app.connect("DE#2" if number else "DE#1")
                    self.world.tuns.add(("tun3", f"{number}3"))            # another program again
                    app.connection.answer()
                    before = {"tun0", "tun1", "tun2", "tun3"}
                    self.world.cards = set(before)
                    self.world.tunnel = None                   # NetworkManager was restarted
                    await app.shows("error")
                    self.assertEqual(before - self.world.cards, cut)
                    self.world.tuns = {("tun0", "5")}
                self.world.cards = set()

    async def test_nothing_gets_out_before_a_lost_connection_is_replaced(self):
        for setting, reconnect, orders in ((0, True, ["enable", "cut off"]), (0, False, ["cut off"]),
                                           (ON, True, ["cut off"])):
            with self.subTest(setting=setting, reconnect=reconnect):
                app = await self.start_app(kill_switch=setting, autoReconnect=reconnect)
                await app.connect()
                self.world.calls.clear()
                self.world.cards.add("proton0")
                self.world.tunnel = None
                await app.shows("error")
                self.assertEqual([call[0] for call in self.world.calls], orders)
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_nothing_gets_out_when_a_tunnel_vanishes_on_the_way_to_the_next_server(self):
        app = await self.start_app()
        await app.connect("DE#1")
        self.world.calls.clear()
        with mock.patch.object(app.connection, "stop", mock.AsyncMock()):
            app.service.connect_server("DE#2")
            await app.until(lambda: app.state == "Disconnecting")
            self.world.cards.add("proton0")
            self.world.tunnel = None
            await app.until(lambda: self.world.count("cut off"))
        orders = [call[0] for call in self.world.calls]
        self.assertIn("enable", orders[:orders.index("cut off")])
        await app.until(lambda: app.backend.status["server"] == "DE#2" and app.backend.status["state"] == "connected")

    async def test_nothing_is_put_right_for_a_state_that_is_over(self):
        """Something else has happened while the watch was waiting for the connector's lock."""
        app = await self.start_app(kill_switch=ON)
        watcher = app.service._watch
        await app.connect("DE#1")
        first = app.connector.current_state
        app.service.connect_server("DE#2")
        await app.until(lambda: app.state == "Connected" and app.connection is not first.context.connection)
        await app.idle()
        with mock.patch.object(watch, "LOOK_SECONDS", 60):
            await app.looks(0)                     # the last short one
            for wrong in (watch.NO_BLOCK, watch.UNSETTLED, watch.GONE):
                self.world.calls.clear()
                await watcher._put_right(first, wrong)
                self.assertEqual((self.world.calls, app.state), ([], "Connected"), wrong)
            second = app.connector.current_state
            app.service.disconnect()
            await app.shows("disconnected")
            await app.idle()
            self.world.cards.add("proton0")
            for wrong in (watch.NO_BLOCK, watch.UNSETTLED, watch.GONE, watch.LEFT_OVER):
                self.world.calls.clear()
                await watcher._put_right(second, wrong)
                self.assertEqual((self.world.calls, self.world.blocks), ([], set()), wrong)
            app.network.block_ended.set()          # the wait of a minute ends

    async def test_after_a_drop_a_forgotten_tunnel_waits_for_the_next_attempt(self):
        app = await self.start_app()
        await app.connect()
        app.connection.end(events.DeviceDisconnected)
        await app.shows("error")
        self.world.cards.add("proton0")
        await app.looks()
        self.assertEqual(self.world.count("cut off"), 0, "without it the traffic would go out unprotected")

    async def test_a_failure_while_tidying_up_does_not_stop_a_connection(self):
        self.world.failing = {"tidy", "remove unfinished", "cut off"}
        for setting in (0, PERMANENT):             # only the permanent block can be an old one here
            app = await self.start_app(kill_switch=setting)
            self.world.cards.add("proton0")
            with mock.patch.object(app.network, "has_block_outside", side_effect=OSError("made up")):
                await app.connect()
            self.assertGreater(self.world.count("cut off"), 0)

    async def test_a_foreign_card_of_the_same_name_stays(self):
        app = await self.start_app()
        app.network.is_tun = lambda card: False    # WireGuard in the kernel: not a left-over of Proton's
        self.world.cards.add("proton0")
        await app.looks()
        await app.connect()
        self.assertEqual(self.world.count("cut off"), 0)

    async def test_the_first_refusal_after_a_cut_off_is_repeated(self):
        app = await self.start_app()
        self.protocols["wireguard"].answers = False
        self.world.cards.add("proton0")
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)
        self.protocols["wireguard"].answers = True
        app.connection.end(events.UnexpectedError)
        await app.shows("connected")
        self.assertNotIn("error", app.backend.states)

    async def test_a_refusal_without_a_cut_off_is_an_error(self):
        app = await self.start_app()
        await app.connect()
        app.connection.end(events.UnexpectedError)
        await app.shows("error")
        self.world.cards.add("proton0")
        await app.connect()
        self.assertEqual(self.world.count("cut off"), 1)
        app.connection.end(events.UnexpectedError)
        await app.shows("error")                   # the attempt after the cut off has worked
        self.world.cards.add("proton0")
        self.protocols["wireguard"].answers = False
        app.service.connect_server("DE#1")
        for start in (3, 4):
            await app.until(lambda: self.world.count("start") == start and self.world.tunnel)
            app.connection.end(events.UnexpectedError)
        await app.shows("error")                   # refused twice
        await app.looks()
        self.assertEqual(self.world.count("start"), 4, "no third time")

    async def test_a_refusal_does_not_undo_a_disconnect(self):
        app = await self.start_app()
        self.protocols["wireguard"].answers = False
        self.world.cards.add("proton0")
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)
        with mock.patch.object(app.connection, "stop", mock.AsyncMock()):
            app.service.disconnect()
            await app.until(lambda: app.state == "Disconnecting")
        app.connection.end(events.UnexpectedError)     # how NetworkManager reports a tunnel that was removed
        await app.shows("disconnected")
        await app.looks()
        self.assertEqual((self.world.count("start"), app.state), (1, "Disconnected"))

    async def test_a_refusal_does_not_overtake_a_disconnect(self):
        app = await self.start_app()
        self.protocols["wireguard"].answers = False
        self.world.cards.add("proton0")
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)
        stored = asyncio.Event()
        with mock.patch.object(app.connection, "add_persistence", stored.wait):
            app.connection.end(events.UnexpectedError)
            await app.until(lambda: app.state == "Error")
            app.service.disconnect()               # Proton is still busy with the refusal
            await asyncio.sleep(0.02)
            stored.set()
            await app.shows("disconnected")
        await app.looks()
        self.assertEqual((self.world.count("start"), app.state), (1, "Disconnected"))

    async def test_an_attempt_without_an_end_is_ended(self):
        app = await self.start_app()
        self.protocols["wireguard"].answers = False
        self.protocols["protun-tls"].answers = False       # its card is up, and nothing else
        for protocol in ("wireguard", "protun-tls"):
            app = await self.start_app(protocol=protocol)
            with self.subTest(protocol), mock.patch.dict(watch.LOOKS, {watch.STUCK: 5}):
                app.service.connect_server("DE#1")
                await app.shows("connecting")
                await app.shows("error")
                self.assertEqual(app.state, "Error")
                self.assertEqual(len(app.backend.failures), 1)
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_the_next_server_starts_after_a_failed_step(self):
        app = await self.start_app()
        await app.connect("DE#1")
        self.world.failing = {"enable"}            # the block between two servers
        app.service.connect_server("DE#2")
        await app.until(lambda: app.state == "Disconnected")
        self.world.failing = set()
        await app.until(lambda: app.backend.status.get("server") == "DE#2")
        await app.shows("connected")
        self.assertIs(self.world.tunnel, app.connection)

    async def test_what_goes_wrong_again_is_logged_again(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        with self.assertLogs(watch.log, "WARNING") as logs:
            for _ in range(2):
                self.world.blocks.clear()
                await app.until(lambda: self.world.blocks)
                await app.looks()
        self.assertEqual(sum(watch.NO_BLOCK in line for line in logs.output), 2)

    async def test_a_failing_look_is_logged_once(self):
        app = await self.start_app()
        with mock.patch.object(app.network, "look", side_effect=TimeoutError), \
                self.assertLogs(watch.log, "WARNING") as logs:
            await app.looks(10)
        self.assertEqual(len(logs.output), 1)
        await app.connect()
        self.world.tunnel = None
        await app.shows("error")                   # it still watches


class StartTest(ProtonTest):
    """The app finds what an earlier run of it has left."""

    def leave_connection(self, protocol="wireguard", state=states.Connected):
        connection = self.protocols[protocol]
        connection.found = state
        self.persistence.parameters = ConnectionParameters("left", connection.backend, protocol, self.vpn_server())

    @staticmethod
    def vpn_server():
        server = mock.Mock(server_id="DE#1", server_ip="192.0.2.1", label="")
        server.server_name = "DE#1"
        return server

    async def test_the_kill_switch_of_the_last_run_keeps_proton_unreachable(self):
        """It is named as the reason, and the start goes on once it is switched off."""
        unreachable = ProtonAPINotReachable("offline")
        for setting in (ON, PERMANENT):
            with self.subTest(kill_switch=setting):
                self.leave_connection(state=states.Error)
                app = self.make_app(kill_switch=setting)
                app.backend.fail_start = lambda exc, blocked, app=app: app.backend.update_account(
                    phase="error", busy=False, blocked=blocked)

                async def enable():
                    if self.world.blocks:
                        raise unreachable
                app.api.refresher.enable = enable
                self.world.blocks.add("kill switch")
                self.world.permanent = setting == PERMANENT
                await app.service._init()
                self.assertEqual((app.backend.account["phase"], app.backend.account["blocked"]), ("error", True))
                self.world.blocks.clear()
                self.world.exit = {"wlan0", "ipv6leakintrf0"}
                app.api.refresher.enable = mock.AsyncMock(side_effect=unreachable)
                await app.service._init()
                self.assertFalse(app.backend.account["blocked"])
                app.api.refresher.enable = enable
                with self.cards():                     # Proton puts up its IPv6 protection now
                    app.service.save_setting("killSwitch", 0)
                    await app.until(lambda: app.backend.account["phase"] == "ready")       # well before the next try
                await app.close()

    def cards(self):
        return mock.patch.object(watch.socket, "if_nameindex", lambda: [(2, "wlan0")] + [
            (3, "ipv6leakintrf0")] * ("ipv6" in self.world.blocks))

    async def test_the_ipv6_protection_of_the_last_run_does_not_stop_the_start(self):
        """After a drop without the kill switch it is still up, and nobody finds a name, Proton's own neither."""
        self.leave_connection(state=states.Error)
        app = self.make_app(connectOnStart=False, autoReconnect=False)
        app.backend.fail_start = lambda exc, **_: app.backend.update_account(phase="error", busy=False)

        async def enable():
            if self.world.blocks or not network:
                raise ProtonAPINotReachable("no such name")
        app.api.refresher.enable = enable
        with self.cards():
            network, self.world.exit = False, {"ipv6leakintrf0"}
            await app.service._init()
            self.assertEqual((app.backend.account["phase"], self.world.blocks), ("error", {"ipv6"}), "no network at all")
            network, self.world.exit = True, {"wlan0", "ipv6leakintrf0"}
            await app.service._init()
            await app.until(lambda: app.backend.account["phase"] == "ready")
        self.assertEqual(app.state, "Error", "the lost connection is still known and can be restored")

    async def test_a_protection_that_does_not_go_is_not_ended_over_and_over(self):
        self.leave_connection(state=states.Error)
        app = self.make_app(connectOnStart=False, autoReconnect=False)
        app.backend.fail_start = lambda exc, **_: app.backend.update_account(phase="error", busy=False)
        app.api.refresher.enable = mock.AsyncMock(side_effect=ProtonAPINotReachable("no such name"))
        self.world.exit = {"wlan0", "ipv6leakintrf0"}
        with self.cards(), mock.patch.object(watch.asyncio, "sleep", mock.AsyncMock()):
            await app.api.get_vpn_connector()
            app.connector.current_state.context.kill_switch.disable_ipv6_leak_protection = mock.AsyncMock()
            await app.service._init()
        self.assertEqual((app.backend.account["phase"], app.api.refresher.enable.await_count), ("error", 1))

    async def test_a_found_connection_counts_when_its_server_has_answered(self):
        self.leave_connection()
        app = await self.start_app()
        self.assertEqual(app.backend.status["state"], "connecting")
        app.connection.answer()
        await app.shows("connected")
        self.assertNotIn("start", [call[0] for call in self.world.calls])
        self.assertTrue(app.backend.status["resumed"], "not a new connection")
        app.service.connect_server("DE#2")
        await app.until(lambda: app.backend.status["server"] == "DE#2" and app.backend.status["state"] == "connected")
        self.assertFalse(app.backend.status["resumed"])

    async def test_an_old_permanent_block_is_renewed_without_a_gap(self):
        self.world.old_block = True
        permanent = ("enable", "wireguard", None, True)
        for setting, orders in ((PERMANENT, [permanent] * 2 + [("enable", "wireguard", None, False), permanent]),
                                (ON, [("disable",)] * 2)):
            with self.subTest(setting=setting):                     # twice each: Proton's own steps
                self.world.calls.clear()
                await self.start_app(kill_switch=setting)
                self.assertEqual([call for call in self.world.calls if call[0] in ("enable", "disable")], orders)

    async def test_ways_to_earlier_servers_go_before_a_connect(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        names = [call[0] for call in self.world.calls]
        self.assertLess(names.index("remove old ways"), names.index("start"))
        self.assertEqual(names.count("remove old ways"), 1)
        self.world.failing.add("remove old ways")
        with self.assertLogs(watch.log, "WARNING"):
            await app.connect("DE#2")

    async def test_old_ipv6_protection_goes_with_the_next_server(self):
        app = await self.start_app()
        await app.connect()
        self.world.old_block, self.world.blocks = True, {"old", "ipv6"}
        await app.service._watch.clear_the_way()
        self.assertEqual(self.world.blocks, {"old", "kill switch"})

    async def test_openvpns_card_of_the_last_run_is_cut_off(self):
        """NetworkManager was restarted since, and has forgotten the tunnel. Nobody else's card is touched."""
        for own, left in ((("tun1", "9"), {"tun0"}), (("tun1", "7"), {"tun0"}), (None, {"tun0", "tun1"})):
            with self.subTest(own=own):
                self.world.tuns = {("tun0", "5"), own or ("tun1", "9")}
                self.world.own_cards = {own[0]} if own else set()
                self.world.cards = {"tun0", "tun1"}
                app = await self.start_app()
                await app.looks()
                self.assertEqual(self.world.cards, left)

    async def test_the_card_of_a_found_connection_is_known(self):
        self.leave_connection("openvpn-udp")
        self.world.tuns, self.world.own_cards = {("tun0", "5"), ("tun1", "9")}, {"tun1"}
        app = await self.start_app(protocol="openvpn-udp")
        app.connection.answer()
        await app.shows("connected")
        self.assertEqual(self.world.count("cut off"), 0)
        self.world.cards, self.world.tunnel = {"tun0", "tun1"}, None         # NetworkManager is restarted now
        await app.shows("error")
        self.assertEqual(self.world.cards, {"tun0"})

    async def test_without_an_answer_no_card_is_openvpns(self):
        self.world.tuns, self.world.cards = {("tun0", "5")}, {"tun0"}
        with mock.patch.object(watch, "cards_of_table", side_effect=OSError), self.assertLogs(watch.log, "WARNING"):
            app = await self.start_app()
        await app.looks()
        self.assertEqual(self.world.cards, {"tun0"})

    async def test_quitting_at_once_leaves_a_found_connection_alone(self):
        self.leave_connection()
        app = await self.start_app()
        await app.service._finish_connection()
        self.assertEqual((app.state, self.world.count("stop")), ("Connected", 0))

    async def test_a_found_connection_without_a_server_is_lost(self):
        self.leave_connection()
        app = await self.start_app()
        app.connection.report(events.Timeout)
        await app.shows("error")
        self.assertNotIn("connected", app.backend.states)

    async def test_the_kill_switch_of_a_found_connection_is_complete(self):
        self.leave_connection()
        await self.start_app(kill_switch=ON, protocol="openvpn-udp")     # changed since it was set up
        self.assertEqual(self.world.calls[-1], ("enable", "wireguard", "DE#1", False))
        with mock.patch.object(watch.ConnectionWatch, "put_up_block", side_effect=OSError("made up")):
            await self.start_app(kill_switch=ON)   # the watch goes on from here

    async def test_unfinished_connections_go(self):
        await self.start_app()
        self.assertEqual(self.world.count("remove unfinished"), 1)

    async def test_the_official_app_keeps_its_connection(self):
        with mock.patch.object(proton_service, "name_taken", return_value=True):
            await self.start_app()
        self.assertEqual(self.world.count("remove unfinished"), 0)

    async def test_a_lost_connection_is_reported(self):
        self.leave_connection(state=states.Error)
        app = await self.start_app()
        app.backend.lost_before_start.assert_called_once_with()
        self.assertEqual(app.backend.failures, [], "that says it already")

    async def test_a_lost_connection_comes_back(self):
        self.leave_connection(state=states.Error)
        app = await self.start_app(autoReconnect=True)
        with mock.patch.object(reconnector.random, "uniform", return_value=0.01):
            app.service.restore_lost()
            await app.shows("connected")
        self.assertEqual(app.backend.status["server"], "DE#1")


class EndTest(ProtonTest):
    """Drops, disconnects from elsewhere, and quitting."""

    async def flap(self, app):
        """The connection drops right after it came up, until the app gives up."""
        with mock.patch.object(reconnector.random, "uniform", return_value=0.001):
            await app.connect()
            for attempt in range(1, reconnector.MAX_FLAPS + 1):
                await app.until(lambda: self.world.count("start") == attempt and
                                app.backend.status["state"] == "connected")
                app.connection.answer()            # the server repeats its status
                shown = len(app.backend.states)
                app.connection.end(events.DeviceDisconnected)
                await app.until(lambda: len(app.backend.states) > shown)

    async def test_giving_up_keeps_the_kill_switch(self):
        for setting in (ON, PERMANENT):
            with self.subTest(setting=setting):
                self.world.calls.clear()
                app = await self.start_app(kill_switch=setting, autoReconnect=True)
                await self.flap(app)
                await app.looks()
                self.assertIn("kill switch", self.world.blocks)
                self.assertEqual(app.backend.status["state"], "error")
                self.assertEqual(app.backend.status["errorSource"], proton_service.FLAPPING_BLOCKED)
                self.assertIn(("error", proton_service.FLAPPING_BLOCKED), app.backend.messages)
                self.assertEqual(app.backend.failures, [], "said once")
                app.service.save_setting("moderateNat", True)
                await app.until(lambda: app.backend.settings["moderateNat"])
                await app.looks()
                self.assertEqual(app.backend.status["errorSource"], proton_service.FLAPPING_BLOCKED)
                self.assertIn("kill switch", self.world.blocks)
                app.service.disconnect()
                await app.shows("disconnected")
                self.assertEqual(app.backend.status["error"], "")

    async def test_giving_up_without_kill_switch_disconnects(self):
        app = await self.start_app(autoReconnect=True)
        await self.flap(app)
        await app.shows("disconnected")
        self.assertEqual(self.world.blocks, set())
        self.assertEqual(app.backend.status["errorSource"], proton_service.FLAPPING, "the reason stays on the screen")
        await app.connect()
        self.assertEqual(app.backend.status["error"], "")
        app.connection.report(events.MaximumSessionsReached)
        await app.shows("error")
        self.assertEqual(app.backend.status["errorSource"], proton_service.ERROR_TEXT["MaximumSessionsReached"])

    async def test_switching_the_kill_switch_off_after_giving_up_frees_the_internet(self):
        app = await self.start_app(kill_switch=ON, autoReconnect=True)
        await self.flap(app)
        await app.until(lambda: app.backend.status.get("errorSource") == proton_service.FLAPPING_BLOCKED)
        app.service.save_setting("killSwitch", 0)
        await app.shows("disconnected")
        self.assertEqual(self.world.blocks, set())
        self.assertEqual(app.backend.status["errorSource"], proton_service.FLAPPING)

    async def test_giving_up_after_the_kill_switch_was_switched_off(self):
        """Switched off during the last attempt: it goes only with the drop, after the app has given up."""
        app = await self.start_app(kill_switch=ON, autoReconnect=True)
        self.protocols["wireguard"].answers = False
        with mock.patch.object(reconnector.random, "uniform", return_value=0.001):
            app.service.connect_server("DE#1")
            for attempt in range(1, reconnector.MAX_FLAPS + 1):
                await app.until(lambda: self.world.count("start") == attempt and self.world.tunnel)
                if attempt == reconnector.MAX_FLAPS:
                    app.service.save_setting("killSwitch", 0)
                    await app.until(lambda: app.backend.settings["killSwitch"] == 0)
                app.connection.answer()
                app.connection.end(events.DeviceDisconnected)
            await app.shows("disconnected")
        self.assertEqual(self.world.blocks, set())
        self.assertEqual(app.backend.status["errorSource"], proton_service.FLAPPING)

    async def test_the_reason_for_giving_up_goes_with_the_account(self):
        app = await self.start_app(autoReconnect=True)
        await self.flap(app)
        await app.shows("disconnected")
        app.service.logout()
        await app.until(lambda: app.backend.account["phase"] == "login")
        self.assertEqual(app.backend.status["error"], "")
        app.service.status_update(app.connector.current_state, force=True)       # as with the next sign-in
        self.assertEqual(app.backend.status["error"], "")

    async def test_ended_outside_is_said(self):
        for setting, sentences in ((0, 1), (ON, 2), (PERMANENT, 1)):
            with self.subTest(setting=setting):
                app = await self.start_app(kill_switch=setting, autoReconnect=True)
                await app.connect()
                app.connection.end()
                await app.shows("disconnected")
                (kind, text), = app.backend.messages
                self.assertEqual((kind, text.count(".")), ("warning", sentences))
                await app.looks()
                self.assertEqual(app.state, "Disconnected", "no reconnect")
                self.assertFalse(app.service._reconnector._armed)

    async def test_ended_long_after_the_network_was_lost_is_no_drop(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        app.network.networking_off_at = watch.time.monotonic() - watch.NETWORK_LOSS_SECONDS
        app.connection.end()
        await app.shows("disconnected")

    async def test_switched_off_networking_is_a_drop(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        app.network.networking_off_at = watch.time.monotonic()
        app.connection.end()
        await app.until(lambda: app.backend.status["state"] == "error")
        self.assertTrue(app.service._reconnector.is_waiting)
        app.service.disconnect()
        await app.shows("disconnected")
        self.assertFalse(app.service._reconnector.is_waiting)

        self.protocols["wireguard"].answers = False
        app.service.connect_server("DE#1")
        await app.until(lambda: app.state == "Connecting" and self.world.tunnel)
        app.network.networking_off_at = watch.time.monotonic()
        app.connection.end()
        await app.shows("error")

    async def test_a_disconnect_while_networking_is_switched_off(self):
        app = await self.start_app(kill_switch=ON, autoReconnect=True)
        await app.connect()
        app.connection.report(events.Connected)
        self.assertEqual(app.state, "Connected")
        app.network.networking_off_at = watch.time.monotonic()
        app.connection.answer()                    # nothing but the end of the tunnel is a drop
        await app.looks()
        self.assertEqual(app.state, "Connected")
        app.service.disconnect()
        await app.shows("disconnected")
        await app.looks()
        self.assertEqual((app.state, self.world.blocks), ("Disconnected", set()))

    async def test_the_block_stays_when_networking_is_switched_off(self):
        for setting, reconnect in ((ON, True), (ON, False), (PERMANENT, True)):
            with self.subTest(setting=setting, reconnect=reconnect):
                app = await self.start_app(kill_switch=setting, autoReconnect=reconnect)
                await app.connect()
                self.world.calls.clear()
                app.network.networking_off_at = watch.time.monotonic()
                app.connection.end()
                await app.shows("error")
                await app.looks()
                self.assertEqual((app.state, self.world.blocks), ("Error", {"kill switch"}))
                self.assertEqual((self.world.count("disable"), self.world.count("ended")), (0, 1))

    async def test_a_library_without_this_step_still_starts(self):
        app = await self.start_app()
        app.service._connector = object()
        with self.assertLogs(proton_service.log, "WARNING"):
            app.service._look_over_events()
        with mock.patch.object(proton_service.ProtonService, "_look_over_events"):
            app = await self.start_app()
        await app.connect()
        self.world.failing = {"disable"}
        app.service.disconnect()
        await app.until(lambda: app.state == "Disconnected")
        self.world.failing = set()
        await app.until(lambda: not self.world.blocks)

    async def test_without_kill_switch_and_reconnect_a_lost_network_ends_the_connection(self):
        app = await self.start_app()
        await app.connect()
        app.network.networking_off_at = watch.time.monotonic()
        app.connection.end()
        await app.shows("disconnected")
        self.assertEqual(self.world.blocks, set())

    async def test_a_late_report_does_not_end_the_wait_for_the_network(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        steps = asyncio.Event()                    # Proton's own steps take longer than two looks
        with mock.patch.object(states.Disconnected, "run_tasks", lambda state: steps.wait()):
            app.network.networking_off_at = watch.time.monotonic()
            app.connection.end()
            await app.shows("error")
            steps.set()
            await app.looks(4)
        self.assertEqual(app.backend.status["state"], "error")
        self.assertTrue(app.service._reconnector.is_waiting)

    async def test_logging_out_ends_the_wait_for_the_network(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        app.network.networking_off_at = watch.time.monotonic()
        app.connection.end()
        await app.shows("error")
        app.service.logout()
        await app.until(lambda: app.backend.account["phase"] == "login")
        self.assertFalse(app.service._reconnector.is_waiting)
        self.assertEqual(app.backend.status["state"], "disconnected")

    async def test_an_attempt_that_ends_after_signing_out_shows_no_error(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        tidied = asyncio.Event()                   # holds the attempt up right before Proton starts it
        with mock.patch.object(reconnector.random, "uniform", return_value=0.001), \
                mock.patch.object(app.service._watch, "clear_the_way", tidied.wait):
            app.connection.end(events.DeviceDisconnected)
            await app.until(lambda: app.backend.states[-2:] == ["error", "connecting"])
            app.service.logout()
            await asyncio.sleep(0.02)
            tidied.set()
            await app.until(lambda: app.backend.account["phase"] == "login")
            await app.looks()
        self.assertEqual((app.backend.status["state"], self.world.count("start")), ("disconnected", 1))

    async def test_an_attempt_that_fails_after_a_new_order_changes_nothing(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect("DE#1")
        held = asyncio.Queue()                     # both are held up right before Proton starts them

        async def hold():
            step = asyncio.get_running_loop().create_future()
            held.put_nowait(step)
            await step
        with mock.patch.object(reconnector.random, "uniform", return_value=0.001), \
                mock.patch.object(app.service._watch, "clear_the_way", hold):
            app.connection.end(events.DeviceDisconnected)
            attempt = await held.get()
            app.service.connect_server("CH#3")
            app.service.keep_trying()              # as for every connection the app starts by itself
            await asyncio.sleep(0.02)
            shown = len(app.backend.states)
            attempt.set_exception(RuntimeError("too late"))
            order = await held.get()
            await app.looks()
            self.assertEqual(app.backend.states[shown:], [])
            self.assertFalse(app.service._reconnector.is_waiting)
            order.set_result(None)
            await app.shows("connected")
        self.assertEqual(app.backend.status["server"], "CH#3")

    async def test_disconnect_on_the_way_to_the_next_server(self):
        app = await self.start_app()
        await app.connect("DE#1")
        with mock.patch.object(app.connection, "stop", mock.AsyncMock()):
            app.service.connect_server("DE#2")
            await app.until(lambda: app.state == "Disconnecting")
            app.service.disconnect()
            await asyncio.sleep(0.02)
        app.connection.end()
        await app.shows("disconnected")
        self.assertEqual(self.world.count("start"), 1, "the second server is not wanted any more")
        self.assertEqual(self.world.blocks, set())

    async def test_signing_out_on_the_way_to_the_next_server(self):
        app = await self.start_app()
        await app.connect("DE#1")
        with mock.patch.object(app.connection, "stop", mock.AsyncMock()):
            app.service.connect_server("DE#2")
            await app.until(lambda: app.state == "Disconnecting")
            app.service.logout()
            await asyncio.sleep(0.02)
        app.connection.end()
        await app.until(lambda: app.backend.account["phase"] == "login")
        await app.looks()
        self.assertEqual((self.world.count("start"), app.state), (1, "Disconnected"))
        self.assertEqual(app.backend.status["state"], "disconnected")

    async def test_disconnect_after_a_failed_step(self):
        app = await self.start_app()
        await app.connect("DE#1")
        self.world.failing = {"enable"}
        app.service.connect_server("DE#2")
        await app.until(lambda: app.state == "Disconnected")
        app.service.disconnect()
        await app.shows("disconnected")
        self.assertIsNone(app.connector.current_state.context.reconnection)
        self.assertEqual(self.world.blocks, set())

    async def test_a_block_that_stays_after_a_failed_step_is_tried_again(self):
        app = await self.start_app()
        await app.connect("DE#1")
        with mock.patch.dict(watch.LOOKS, {watch.STRANDED: 10_000}):
            self.world.failing = {"enable"}
            app.service.connect_server("DE#2")
            await app.until(lambda: app.state == "Disconnected")
            self.world.failing = {"disable"}
            self.world.blocks.add("kill switch")
            app.service.disconnect()
            await app.shows("disconnected")
            await app.looks()
            self.world.failing = set()
            await app.until(lambda: not self.world.blocks)

    async def test_quitting_while_connecting_frees_the_internet(self):
        app = await self.start_app()
        self.protocols["wireguard"].answers = False
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)
        await app.service._finish_connection()
        self.assertEqual((self.world.tunnel, self.world.blocks), (None, set()))

        app = await self.start_app()               # this time NetworkManager takes a while
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)

        async def stop(connection=app.connection):
            asyncio.get_running_loop().call_later(0.05, connection.end)
        with mock.patch.object(app.connection, "stop", stop):
            await app.service._finish_connection()
        self.assertEqual((self.world.tunnel, self.world.blocks), (None, set()))

    async def test_quitting_between_two_servers_waits_for_the_block(self):
        app = await self.start_app()
        await app.connect("DE#1")
        app.api.saved.killswitch = PERMANENT       # by Proton's app: the next connection is the first with it
        self.world.block_seconds = 0.05
        app.service.connect_server("DE#2")
        await app.until(lambda: app.state == "Disconnected")
        await app.service._finish_connection()
        self.assertEqual((self.world.blocks & {"kill switch"}, self.world.permanent), ({"kill switch"}, True))
        async with app.connector._lock:            # the real app has ended here
            pass

    async def test_quitting_waits_for_a_disconnect(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        app.service.disconnect()
        await asyncio.sleep(0)
        await app.service._finish_connection()
        self.assertEqual((self.world.tunnel, self.world.blocks), (None, set()))

    async def test_quitting_waits_until_a_new_connection_is_stored(self):
        app = await self.start_app()
        store = self.protocols["wireguard"].add_persistence

        async def store_later(connection):
            await asyncio.sleep(0.05)
            await store(connection)
        with mock.patch.object(self.protocols["wireguard"], "add_persistence", store_later):
            app.service.connect_server("DE#1")
            await app.until(lambda: app.state == "Connected")
            await app.service._finish_connection()
        self.assertIsNotNone(self.persistence.parameters.connection_id, "the next start would not know the connection")

    async def test_a_tunnel_that_comes_up_after_quitting_is_found(self):
        """With the kill switch the attempt goes on: NetworkManager needs no app for that."""
        self.protocols["wireguard"].answers = False
        for setting in (ON, PERMANENT):
            for before in ((), ("DE#1",)):
                with self.subTest(setting=setting, before=before):
                    app = await self.start_app(kill_switch=setting)
                    for name in before:
                        app.service.connect_server(name)
                        await app.until(lambda: self.world.tunnel)
                        app.connection.answer()
                        await app.shows("connected")
                    app.service.connect_server("DE#2")
                    await app.until(lambda: self.world.tunnel and self.world.tunnel.server_name == "DE#2")
                    await app.service._finish_connection()
                    app = await self.start_app(kill_switch=setting)
                    self.assertEqual((app.state, app.backend.status["server"]), ("Connected", "DE#2"))
                    self.assertIs(self.world.tunnel, app.connection)
                    self.assertIn("kill switch", self.world.blocks)
                    app.connection.answer()
                    await app.shows("connected")
                    app.service.disconnect()
                    await app.shows("disconnected")

    async def test_quitting_between_two_servers_stores_the_next_one(self):
        """The old tunnel is still on its way out, and nothing is known of the next one yet."""
        for setting in (ON, PERMANENT):
            with self.subTest(setting=setting):
                self.protocols["wireguard"].answers = True
                app = await self.start_app(kill_switch=setting)
                await app.connect("DE#1")
                old = app.connection
                self.protocols["wireguard"].answers = False
                with mock.patch.object(old, "stop", mock.AsyncMock()):
                    app.service.connect_server("DE#2")
                    await app.until(lambda: app.connector.current_state.context.reconnection)
                    quitting = asyncio.create_task(app.service._finish_connection())
                    await asyncio.sleep(0.02)
                    self.assertFalse(quitting.done())
                    old.end()
                    await asyncio.wait_for(quitting, 5)
                self.assertEqual(self.world.tunnel.server_name, "DE#2")
                self.assertEqual(self.persistence.parameters.server.server_name, "DE#2")
                self.assertIn("kill switch", self.world.blocks)
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_quitting_lifts_a_block_that_a_failed_step_has_left(self):
        app = await self.start_app()
        await app.connect()
        self.world.failing = {"disable"}
        self.world.blocks.add("kill switch")
        app.service.disconnect()
        await app.until(lambda: app.state == "Disconnected")
        await asyncio.sleep(0)
        self.world.failing = set()
        await app.service._finish_connection()
        self.assertEqual(self.world.blocks, set())

    async def test_quitting_after_a_disconnect_and_an_order_nothing_comes_of(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        async with app.connector._lock:            # Proton is busy
            app.service.disconnect()
            app.service.connect_country("FR")      # there is none
            await app.until(lambda: app.backend.refused)
            self.assertTrue(app.service._is_ending(), "nothing is stored any more")
            quitting = asyncio.create_task(app.service._finish_connection())
            await asyncio.sleep(0.01)
        await asyncio.wait_for(quitting, 5)
        self.assertEqual((app.state, self.world.tunnel, self.world.blocks), ("Disconnected", None, set()))

    async def test_quitting_before_the_login(self):
        app = await self.start_app(logged_in=False)
        await asyncio.wait_for(app.service._finish_connection(), 1)

    async def test_quitting_leaves_the_rest_alone(self):
        app = await self.start_app(kill_switch=ON)
        await asyncio.wait_for(app.service._finish_connection(), 1)
        await app.connect()
        self.world.calls.clear()
        await app.service._finish_connection()
        self.protocols["wireguard"].answers = False
        app.connection.end(events.DeviceDisconnected)
        await app.shows("error")
        await app.service._finish_connection()
        self.assertEqual(self.world.calls, [], "neither a working connection nor the kill switch is touched")
        self.assertIn("kill switch", self.world.blocks)

    async def test_a_refused_tunnel_is_an_error(self):
        app = await self.start_app()
        self.protocols["wireguard"].refused = True
        app.service.connect_server("DE#1")
        await app.shows("error")
        self.assertEqual(app.backend.status["errorSource"], proton_service.ERROR_TEXT["TunnelSetupFailed"])


class DetailsTest(ProtonTest):
    """What the window and the user's commands are told about the connection."""

    async def test_a_state_is_told_once(self):
        app = await self.start_app()
        await app.connect()
        with mock.patch.object(app.backend, "update_status", wraps=app.backend.update_status) as shown:
            app.service.status_update(app.connector.current_state)
            shown.assert_not_called()
            app.service.status_update(app.connector.current_state, force=True)
        shown.assert_called_once()

    async def test_only_an_address_the_server_reported_is_shown(self):
        self.protocols["openvpn-udp"].answers = False
        app = await self.start_app(protocol="openvpn-udp")
        await app.connect()
        self.assertEqual(app.backend.status["ip"], "", "not that of the way in")
        app.connection.answer()
        await app.until(lambda: app.backend.status["ip"] == "198.51.100.1")
        app.service.connect_server("DE#2")
        await app.until(lambda: app.backend.status["server"] == "DE#2" and app.backend.status["state"] == "connected")
        self.assertEqual(app.backend.status["ip"], "", "not that of the last server")

    async def test_an_exit_with_ipv6_only(self):
        app = await self.start_app()
        await app.connect()
        await app.idle()
        app.connection.report(events.Connected, connection_details=events.ConnectionDetails(
            device_ip=None, device_country=None, server_ipv4=None, server_ipv6="2001:db8::7"))
        await app.until(lambda: app.backend.status["ip"] == "2001:db8::7")
        self.assertEqual(app.backend.account["homeIp"], "203.0.113.7")

    async def test_a_new_connection_is_not_cleaned_up(self):
        app = await self.start_app()
        await app.connect()                        # right after the app has given up
        await app.service._clean_up()
        self.assertEqual(app.state, "Connected")

    async def test_a_server_that_proton_s_list_has_lost(self):
        app = await self.start_app()
        await app.connect()
        app.offer()
        app.service.status_update(app.connector.current_state, force=True)
        self.assertEqual((app.backend.status["server"], app.backend.status["state"]), ("DE#1", "connected"))

    async def test_the_forwarded_port(self):
        app = await self.start_app()
        await app.connect()
        self.assertEqual(app.backend.status["forwardedPort"], 0)
        app.connection.report(events.Connected, forwarded_port=38389)
        await app.until(lambda: app.backend.status["forwardedPort"] == 38389)
        app.service.disconnect()
        await app.shows("disconnected")
        self.assertEqual(app.backend.status["forwardedPort"], 0)

    async def test_the_card_that_is_counted(self):
        app = await self.start_app()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(leaktest, "NET_DIR", folder), \
                mock.patch.object(proton_service.asyncio, "sleep", mock.AsyncMock()) as sleep:
            for number, card in enumerate(("proton0", "proton1"), 1):
                statistics = Path(folder) / card / "statistics"
                statistics.mkdir(parents=True)
                (statistics / "rx_bytes").write_text(f"{number}0\n")
                (statistics / "tx_bytes").write_text(f"{number}\n")

            async def watch_traffic(*cards, connection):
                sleep.reset_mock()
                with mock.patch.object(app.service, "_find_tunnel_card", side_effect=cards):
                    await app.service._watch_traffic(connection)
                return app.service.read_traffic(), [call.args[0] for call in sleep.await_args_list]
            here = types.SimpleNamespace(is_connected=True, current_connection=object())
            with mock.patch.object(app.service, "_connector", here), mock.patch.object(app.service, "_tunnel_card", ""):
                now = here.current_connection
                self.assertEqual(await watch_traffic("", "", "", connection=now), ((None, None), [0, 2, 10]))
                self.assertEqual(await watch_traffic("proton0", connection=object()), ((None, None), [0]), "the next one is up")
                self.assertEqual(await watch_traffic("", "proton0", connection=now), ((10, 1), [0, 2]), "NetworkManager was late")
                self.assertEqual(await watch_traffic("proton1", connection=now), ((20, 2), [0]))
                here.is_connected = False
                self.assertEqual(await watch_traffic("proton0", connection=now), ((20, 2), [0]))
                app.service._tunnel_card = "proton9"
                self.assertEqual(app.service.read_traffic(), (None, None), "it is gone")
        for card in ("proton0", ""):
            with mock.patch.object(leaktest, "tunnel_card", return_value=card):
                self.assertIs(app.service.tunnel_exists(), bool(card))

    async def test_the_load_of_the_server_in_use_is_renewed(self):
        app = await self.start_app()
        await app.connect()
        self.assertEqual([app.backend.status[key] for key in ("load", "server", "protocol", "protocolId")],
                         [20, "DE#1", "WireGuard (UDP)", "wireguard"])
        for server in app.api.server_list.logicals:
            server._data["Load"] = 97
        app.service._push_countries()
        self.assertEqual(app.backend.status["load"], 97)
        app.backend.status.update(server="DE#2", load=20)          # the way to the next one is shown already
        app.service._push_countries()
        self.assertEqual(app.backend.status["load"], 20)
        app.service.disconnect()
        await app.shows("disconnected")
        app.service._push_countries()
        self.assertEqual(app.backend.status["load"], -1)


class ConnectingTest(ProtonTest):
    async def test_the_interface_alone_is_not_a_connection(self):
        app = await self.start_app(protocol="protun-tls")
        self.protocols["protun-tls"].answers = False
        app.service.connect_server("DE#1")
        await app.until(lambda: app.state == "Connected")
        await app.looks()
        self.assertEqual(app.backend.states, ["disconnected", "connecting"])
        app.connection.answer()
        await app.shows("connected")
        app.connection.report(events.Connected)    # a later report without details
        await app.looks(2)
        self.assertEqual(app.backend.status["state"], "connected")

    async def test_no_wireguard_with_the_other_kill_switch(self):
        app = await self.start_app(kill_switch=ON, protocol="openvpn-udp")
        await app.connect("DE#1")
        profile = {"country": "CH", "protocol": "wireguard", "netShield": 0}
        before = copy.deepcopy(app.api.saved)
        app.service.connect_profile(profile)
        await app.until(lambda: app.backend.messages)
        self.assertEqual(app.backend.messages[0][0], "error")
        self.assertEqual((app.state, app.connection.server_name), ("Connected", "DE#1"))
        self.assertEqual((app.backend.states[-1], app.backend.refused), ("connected", [True]))
        self.assertEqual(app.backend.states.count("connecting"), 1, "that of the first connection")
        self.assertEqual(app.api.saved.protocol, before.protocol)
        self.assertEqual(app.api.saved.features.netshield, before.features.netshield)
        saved, app.api.saved.protocol = app.api.saved.protocol, "protun-tcp"     # it is gone: WireGuard would replace it
        app.service.connect_server("DE#2")
        await app.until(lambda: len(app.backend.refused) == 2)
        self.assertEqual((app.backend.refused[1], [kind for kind, _ in app.backend.messages]), (True, ["error"] * 2))
        app.api.saved.protocol = saved
        app.service.connect_server("DE#2")         # with OpenVPN as before
        await app.until(lambda: app.connection.server_name == "DE#2" and app.backend.status["state"] == "connected")
        app.service.disconnect()
        await app.shows("disconnected")
        app.service.connect_profile(profile)
        await app.shows("connected")
        self.assertIn(("enable", "wireguard", "CH#3", False), self.world.calls)

    async def test_no_wireguard_after_the_setting_was_changed(self):
        app = await self.start_app(kill_switch=ON, protocol="openvpn-udp")
        await app.connect("DE#1")
        app.service.save_setting("protocol", "wireguard")
        await app.until(lambda: app.api.saved.protocol == "wireguard")
        app.service.connect_server("DE#2")
        await app.until(lambda: any(kind == "error" for kind, _ in app.backend.messages))
        self.assertEqual(app.connection.server_name, "DE#1")

    async def test_the_kill_switch_is_not_switched_on_under_a_connection(self):
        app = await self.start_app()
        await app.connect()
        app.backend.settings["killSwitch"] = ON    # the window takes it over at once
        app.service.save_setting("killSwitch", ON)
        await app.until(lambda: app.backend.messages)
        self.assertEqual(app.backend.settings["killSwitch"], 0)
        self.assertEqual(app.backend.messages[0][0], "error")
        self.assertEqual(app.api.saved.killswitch, 0)
        self.assertEqual(self.world.blocks, {"ipv6"})
        app.service.disconnect()
        await app.shows("disconnected")
        app.service.save_setting("killSwitch", ON)
        await app.until(lambda: app.api.saved.killswitch == ON)

    async def test_the_kill_switch_becomes_permanent_under_a_connection(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        app.service.save_setting("killSwitch", PERMANENT)
        await app.until(lambda: app.backend.settings["killSwitchInForce"] == PERMANENT)
        self.assertEqual((app.api.saved.killswitch, app.backend.messages), (PERMANENT, []))
        self.assertIn("kill switch", self.world.blocks)

    async def test_a_setting_that_cannot_be_applied(self):
        app = await self.start_app()
        error = OSError("the reason")
        error.__cause__ = TimeoutError()
        with mock.patch.object(app.api, "save_settings", side_effect=[error, OSError("neither can the old ones")]) as save:
            app.service.save_setting("moderateNat", True)
            await app.until(lambda: app.backend.messages)
        self.assertEqual(app.backend.messages, [("error", "the reason")])
        self.assertEqual([call.args[0].features.moderate_nat for call in save.call_args_list], [True, False])

    async def test_a_setting_waits_for_the_steps_of_a_disconnect(self):
        app = await self.start_app(kill_switch=PERMANENT)
        await app.connect()
        kill_switch, up = type(states.StateContext.kill_switch), asyncio.Event()
        enable = kill_switch.enable

        async def slowly(*args, **kwargs):
            await up.wait()
            await enable(*args, **kwargs)
        with mock.patch.object(kill_switch, "enable", slowly), mock.patch.object(watch, "LOOK_SECONDS", 60):
            app.service.disconnect()
            await app.until(lambda: app.state == "Disconnected")      # Proton is still putting the block up
            app.service.save_setting("killSwitch", 0)
            await asyncio.sleep(0.02)
            up.set()
            await app.until(lambda: app.backend.settings["killSwitch"] == 0)
            await app.shows("disconnected")
        self.assertEqual(self.world.blocks, set())

    async def test_an_attempt_waits_for_a_setting_being_saved(self):
        app = await self.start_app(protocol="openvpn-udp", autoReconnect=True)
        await app.connect()
        self.protocols["wireguard"].answers = False
        saved, save = asyncio.Event(), app.service._write_settings

        async def slowly(settings):
            await saved.wait()
            await save(settings)
        with mock.patch.object(app.service, "_write_settings", slowly), \
                mock.patch.object(app.connector, "connect", side_effect=app.connector.connect) as connect, \
                mock.patch.object(reconnector.random, "uniform", return_value=0.05):
            app.connection.end(events.DeviceDisconnected)
            await app.until(lambda: app.backend.status["state"] == "error")
            app.service.save_setting("protocol", "wireguard")
            await app.until(lambda: app.backend.states[-1] == "connecting")
            await asyncio.sleep(0.02)
            self.assertEqual(self.world.count("start"), 1)
            saved.set()
            await app.until(lambda: self.world.count("start") > 1 and app.backend.settings["protocol"] == "wireguard")
            await app.idle()
        self.assertIn("kill switch", self.world.blocks, "the block while connecting stays")
        self.assertEqual({call.args[1] for call in connect.call_args_list}, {"wireguard"}, "not the one of before")

    async def test_a_setting_applies_to_the_order_after_it(self):
        """Also while the attempt before gets no answer, and however fast the two clicks are."""
        self.protocols["wireguard"].answers = False
        for kill_switch in (0, ON, PERMANENT):
            for after, quick in ((lambda app: app.service.connect_server("DE#2"), True),
                                 (lambda app: app.service.connect_server("DE#2"), False),
                                 (lambda app: app.service.connect_profile({"country": "CH", "netShield": 2}), False)):
                with self.subTest(kill_switch=kill_switch, quick=quick):
                    app = await self.start_app(kill_switch=kill_switch)
                    app.service.connect_server("DE#1")
                    await app.until(lambda: self.world.tunnel)
                    self.world.calls.clear()
                    app.service.save_setting("protocol", "protun-tls")
                    app.service.save_setting("vpnAccelerator", False)
                    if not quick:
                        await app.until(lambda: not app.api.saved.features.vpn_accelerator)
                    after(app)
                    await app.shows("connected")
                    self.assertEqual(app.connection.protocol, "protun-tls")
                    self.assertFalse(app.connection.settings.features.vpn_accelerator)
                    orders = [call[0] for call in self.world.calls]
                    self.assertNotIn("disable", orders[:orders.index("start")])
                    app.service.disconnect()
                    await app.shows("disconnected")

    async def test_a_setting_waits_for_an_order_before_it(self):
        """Proton takes the protocol, its kill switch and the rest from the file, one after the other."""
        app = await self.start_app()
        self.protocols["wireguard"].answers = False
        tidied = asyncio.Event()                   # Proton knows nothing of the new connection yet
        with mock.patch.object(app.network, "tidy_blocks", tidied.wait):
            app.service.connect_server("DE#1")
            app.service.save_setting("protocol", "openvpn-udp")
            await asyncio.sleep(0.05)
            self.assertEqual(app.api.saved.protocol, "wireguard")
            tidied.set()
            await app.until(lambda: app.api.saved.protocol == "openvpn-udp")
        self.assertIn(("enable", "wireguard", "DE#1", False), self.world.calls)
        self.assertEqual(app.connection.protocol, "wireguard")

    async def test_saving_never_opens_a_connection_being_set_up(self):
        changes = {"protocol": "protun-tls", "netShield": 2, "vpnAccelerator": False, "moderateNat": True,
                   "portForwarding": True, "ipv6": False, "customDnsServers": ["192.0.2.53"], "customDnsEnabled": True}
        for kill_switch, others in ((0, ()), (ON, (0, PERMANENT)), (PERMANENT, (0, ON))):
            app = await self.start_app(kill_switch=kill_switch)
            self.protocols["wireguard"].answers = False
            app.service.connect_server("DE#1")
            await app.until(lambda: self.world.tunnel)
            self.world.calls.clear()
            for key, value in (*changes.items(), *(("killSwitch", other) for other in others)):
                app.service.save_setting(key, value)
            await app.until(lambda: app.backend.settings["customDns"]["enabled"]
                            and app.backend.settings["killSwitch"] == (others or (0,))[-1])
            self.assertEqual((app.state, self.world.count("disable")), ("Connecting", 0), "the block stays")
            self.assertIn("kill switch", self.world.blocks)
            app.connection.answer()
            await app.until(lambda: app.connection.applied)
            features = app.connection.settings.features
            self.assertEqual((features.vpn_accelerator, features.moderate_nat), (False, True), "it has them once it is up")
            await app.until(lambda: app.backend.settings["killSwitchInForce"] == (others or (0,))[-1])
            self.assertEqual("kill switch" in self.world.blocks, bool(others))
            self.assertEqual([kind for kind, _ in app.backend.messages if kind == "error"], [])
            app.service.disconnect()
            await app.shows("disconnected")

    async def test_the_kill_switch_can_be_switched_off_during_an_attempt(self):
        """The block stays until it is known what comes of the attempt."""
        app = await self.start_app(kill_switch=ON)
        self.protocols["wireguard"].answers = False
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)
        app.service.save_setting("killSwitch", 0)
        await app.until(lambda: app.backend.settings["killSwitch"] == 0)
        self.assertIn("kill switch", self.world.blocks)
        app.connection.end(events.Timeout)
        await app.until(lambda: "kill switch" not in self.world.blocks)
        self.assertEqual(app.backend.status["state"], "error")

    async def test_a_setting_leaves_the_block_of_a_failed_attempt_alone(self):
        app = await self.start_app()
        self.protocols["wireguard"].dead = ("DE#1",)
        app.service.connect_server("DE#1")
        await app.shows("error")
        app.service.save_setting("moderateNat", True)
        await app.until(lambda: app.backend.settings["moderateNat"])
        self.assertIn("kill switch", self.world.blocks)
        await app.connect("DE#2")
        self.assertTrue(app.connection.settings.features.moderate_nat)

    async def test_the_kill_switch_of_the_other_app_does_not_open_a_failed_attempt(self):
        """Proton's app has switched it on in the file. This connection has none, so its block has to stay."""
        app = await self.start_app()
        self.protocols["wireguard"].answers = False
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)
        app.service.save_setting("moderateNat", True)
        await app.until(lambda: app.backend.settings["moderateNat"])
        app.api.saved.killswitch = ON
        self.world.calls.clear()
        app.connection.end(events.Timeout)
        await app.shows("error")
        app.service.save_setting("killSwitch", 0)
        await app.until(lambda: app.api.saved.killswitch == 0)
        self.assertEqual(self.world.count("disable"), 0)
        self.assertIn("kill switch", self.world.blocks)

    async def test_what_cannot_be_applied_later_is_taken_back(self):
        app = await self.start_app()
        self.protocols["wireguard"].answers = False
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)
        app.service.save_setting("moderateNat", True)
        await app.until(lambda: app.backend.settings["moderateNat"])
        with mock.patch.object(app.connection, "update_settings", side_effect=[TimeoutError("no"), None]):
            app.connection.answer()
            await app.until(lambda: app.backend.messages)
        self.assertEqual((app.backend.messages[0][0], len(app.backend.messages)), ("error", 1))
        self.assertFalse(app.api.saved.features.moderate_nat or app.backend.settings["moderateNat"])

    async def test_settings_reach_a_new_attempt_once_it_is_up(self):
        app = await self.start_app(autoReconnect=True)
        await app.connect()
        self.protocols["wireguard"].answers = False
        with mock.patch.object(reconnector.random, "uniform", return_value=0.01):
            app.connection.end(events.DeviceDisconnected)
            await app.until(lambda: self.world.count("start") == 2)
        self.assertTrue(app.service._reconnector.is_waiting)
        app.service.save_setting("moderateNat", True)
        await app.until(lambda: app.backend.settings["moderateNat"])
        self.assertIn("kill switch", self.world.blocks, "the block while connecting stays")
        self.assertEqual(app.connection.applied, [])
        app.connection.answer()
        await app.until(lambda: app.connection.applied)
        self.assertTrue(app.connection.settings.features.moderate_nat)

    async def test_the_next_server_gets_changed_settings(self):
        app = await self.start_app()
        await app.connect("DE#1")
        with mock.patch.object(app.connection, "stop", mock.AsyncMock()):
            app.service.connect_server("DE#2")
            await app.until(lambda: app.connector.current_state.context.reconnection)
            waiting = app.connector.current_state.context.reconnection
            self.world.calls.clear()
            app.service.save_setting("vpnAccelerator", False)
            await app.until(lambda: waiting.applied)
        self.assertFalse(waiting.settings.features.vpn_accelerator)
        self.assertEqual(self.world.count("disable"), 0)

    async def test_the_leak_test_knows_the_dns_servers_in_use(self):
        app = await self.start_app()

        async def save(*servers):
            custom = app.api.saved.custom_dns
            custom.enabled, custom.ip_list = True, [CustomDNSEntry.new_from_string(s) for s in servers]
            await app.service._push_settings()
            return app.backend.settings["customDnsList"]
        await save("192.0.2.53")
        await app.connect()
        self.assertEqual(await save("192.0.2.54"), ["192.0.2.53"], "only the next connection takes the new list")
        with mock.patch.object(app.connector, "connect", side_effect=RuntimeError):
            app.service.connect_server("DE#2")
            await app.until(lambda: app.backend.messages)
        self.assertEqual(await save("192.0.2.54"), ["192.0.2.53"], "the old connection goes on")
        app.service.connect_server("DE#2")
        await app.until(lambda: app.backend.settings["customDnsList"] == ["192.0.2.54"])
        app.service.disconnect()
        await app.shows("disconnected")
        self.assertEqual(await save("192.0.2.55"), ["192.0.2.55"])
