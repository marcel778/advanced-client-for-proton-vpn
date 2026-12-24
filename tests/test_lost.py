# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The app ends without a VPN, in whatever way, and starts again: does the kill switch go on blocking?"""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    from proton.vpn.connection import events, persistence

    from tests import fake_proton
    from tests.fake_proton import ProtonTest
    from tunnel import lost, proton_service
except ImportError:                        # Proton's libraries are not installed
    raise unittest.SkipTest("Proton VPN's Python libraries are not installed") from None

ON, PERMANENT = 1, 2


class LostTest(ProtonTest):
    def left(self):
        """What is stored, and what NetworkManager has."""
        w = self.world
        return self.persistence.parameters, w.tunnel, set(w.profiles), set(w.blocks), w.permanent

    async def kill(self, app, left=None):
        """The app has ended without another step."""
        left = left or self.left()
        app.connector._handle_on_event = mock.AsyncMock(return_value=None)
        await app.service._reconnector.aclose()
        await app.service._watch.stop()
        for task in list(app.service._runner.tasks):
            task.cancel()
        await asyncio.sleep(0.01)
        w = self.world
        self.persistence.parameters, w.tunnel, w.profiles, w.blocks, w.permanent = left

    async def connected(self, **options):
        for protocol in self.protocols.values():
            protocol.answers = True
        app = await self.start_app(**options)
        await app.connect("DE#1")
        return app

    async def drop(self, app):
        """The VPN is lost, and the next attempt for the same server does not get through."""
        self.protocols[app.connection.protocol].answers = False
        self.world.tunnel = None
        app.connection.report(events.Timeout)
        await app.shows("error")

    def is_blocked(self):
        return "kill switch" in self.world.blocks and self.world.tunnel is None

    async def test_killed_on_the_way_back_after_a_drop(self):
        for setting in (ON, PERMANENT):
            for protocol in self.protocols:
                with self.subTest(setting=setting, protocol=protocol):
                    app = await self.connected(kill_switch=setting, protocol=protocol)
                    await self.drop(app)
                    app.service.connect_server("DE#2")
                    await app.until(lambda: self.world.tunnel and self.world.tunnel.server_name == "DE#2")
                    await self.kill(app)
                    app = await self.start_app(kill_switch=setting, protocol=protocol)
                    self.assertEqual(app.backend.status["server"], "DE#2")
                    self.assertIn("kill switch", self.world.blocks)
                    if protocol == "wireguard":
                        self.assertEqual((app.state, app.backend.status["state"]), ("Error", "error"))
                        self.assertIsNone(self.world.tunnel)
                        app.backend.lost_before_start.assert_called_once_with()
                    else:                          # these report the card before the server answers: the id may be stored
                        self.assertIn((app.state, app.backend.status["state"]),
                                      (("Error", "error"), ("Connected", "connecting")))
                    app.service.disconnect()
                    await app.shows("disconnected")
                    self.assertIsNone(self.persistence.parameters)

    async def test_killed_after_a_failed_attempt(self):
        """NetworkManager has refused it: Proton knows no id for what it stores."""
        app = await self.connected(kill_switch=ON)
        await self.drop(app)
        self.protocols["wireguard"].refused = True
        app.service.connect_server("DE#2")
        await app.until(lambda: app.state == "Error" and app.connection.server_name == "DE#2")
        await self.kill(app)
        app = await self.start_app(kill_switch=ON)
        self.assertEqual((app.state, app.backend.status["state"]), ("Error", "error"))
        self.assertTrue(self.is_blocked())

    async def test_killed_at_any_step_between_two_servers(self):
        """Before each order to NetworkManager, and after each change of what is stored."""
        for setting in (ON, PERMANENT):
            last = 0
            while True:
                last += 1
                app = await self.connected(kill_switch=setting)
                steps, left = [], []

                def note(step, steps=steps, left=left, last=last):
                    steps.append(step)
                    if len(steps) == last:
                        left.append(self.left())
                    if left:
                        raise RuntimeError("the app is gone")

                class File(type(self.persistence)):
                    def save(self, parameters):
                        super().save(parameters)
                        note("save")

                    def remove(self):
                        super().remove()
                        note("remove")
                with mock.patch.object(self.world, "order", lambda *step: note(step)), \
                        mock.patch.object(fake_proton, "Persistence", File):
                    app.connection._connection_persistence.__class__ = File
                    app.service.connect_server("DE#2")
                    await app.until(lambda: left or app.backend.status["server"] == "DE#2"
                                    and app.backend.status["state"] == "connected")
                    await self.kill(app, *left)
                if not left:
                    break
                with self.subTest(setting=setting, step=last, name=steps[last - 1]):
                    app = await self.start_app(kill_switch=setting)
                    self.assertIn(app.state, ("Error", "Connected"))
                    self.assertIn("kill switch", self.world.blocks)
            self.assertIn("save", steps)
            self.assertGreater(last, 5)

    async def test_the_user_has_ended_it(self):
        """No old note may block the internet then, or bring the VPN back."""
        async def disconnect(app):
            app.service.disconnect()
            await app.shows("disconnected")

        async def disconnect_after_a_drop(app):
            await self.drop(app)
            await disconnect(app)

        async def sign_out(app):
            app.service.logout()
            await app.until(lambda: app.backend.account["phase"] == "login")

        async def killed_while_disconnecting(app):
            with mock.patch.object(app.connection, "stop", mock.AsyncMock()):
                app.service.disconnect()
                await app.until(lambda: app.state == "Disconnecting")

        async def killed_while_signing_out(app):
            with mock.patch.object(app.connection, "stop", mock.AsyncMock()):
                app.service.logout()
                await app.until(lambda: app.state == "Disconnecting")

        async def disconnect_on_the_way(app):
            self.world.failing = {"enable"}        # Proton stops between the two servers
            app.service.connect_server("DE#2")
            await app.until(lambda: app.state == "Disconnected" and not app.connector._lock.locked())
            self.assertIsNotNone(self.persistence.parameters)
            self.world.failing = set()
            await disconnect(app)
        for setting in (ON, PERMANENT):
            for end in (disconnect, disconnect_after_a_drop, disconnect_on_the_way, sign_out,
                        killed_while_disconnecting, killed_while_signing_out):
                with self.subTest(setting=setting, end=end.__name__):
                    app = await self.connected(kill_switch=setting)
                    await end(app)
                    self.assertIsNone(self.persistence.parameters)
                    await self.kill(app)
                    app = await self.start_app(kill_switch=setting)
                    self.assertEqual((app.state, app.backend.status["state"]), ("Disconnected", "disconnected"))
                    self.assertEqual("kill switch" in self.world.blocks, setting == PERMANENT)
                    self.assertIsNone(self.world.tunnel)

    async def test_a_disconnect_counts_from_the_click(self):
        """Proton does not get to it for seconds while it waits for a server, or for its block."""
        async def silence(_connection):
            await over.wait()
        for setting in (ON, PERMANENT):
            for before in ("", "DE#1"):
                for busy_with in ("the server", "the block"):
                    with self.subTest(setting=setting, before=before, busy_with=busy_with):
                        if before:
                            app = await self.connected(kill_switch=setting)
                        else:
                            app = await self.start_app(kill_switch=setting)
                        self.world.calls.clear()
                        over = asyncio.Event()
                        self.world.block_seconds = 0.05 if busy_with == "the block" else 0
                        with mock.patch.object(self.protocols["wireguard"], "start", silence):
                            app.service.connect_server("DE#2")
                            await app.until(lambda: self.world.count("enable") if self.world.block_seconds
                                            else app.connection and app.connection.server_name == "DE#2")
                            app.service.disconnect()
                            await asyncio.sleep(0.01)
                            self.assertIsNone(self.persistence.parameters)
                            await app.until(lambda: app.state == "Connecting" or not self.world.block_seconds)
                            await asyncio.sleep(0.01)
                            self.assertTrue(app.connector._lock.locked())
                            left, app.connector._handle_on_event = self.left(), mock.AsyncMock(return_value=None)
                            over.set()
                            await app.idle()
                        self.world.block_seconds = 0
                        await self.kill(app, left)
                        await self.assert_forgotten(setting, {"kill switch"} if setting == PERMANENT else set())

    async def test_nothing_is_stored_after_the_click(self):
        """The server answers when the disconnect is already waiting for Proton."""
        over, stored, start = asyncio.Event(), [], self.protocols["wireguard"].start

        async def slow(connection):
            await over.wait()
            await start(connection)
        app = await self.start_app(kill_switch=ON)
        with mock.patch.object(self.protocols["wireguard"], "start", slow):
            app.service.connect_server("DE#1")
            await app.until(lambda: app.state == "Connecting")
            app.service.disconnect()
            await asyncio.sleep(0.01)
            with mock.patch.object(type(self.persistence), "save", lambda _file, parameters: stored.append(parameters)):
                over.set()
                await app.shows("disconnected")
        self.assertIn(("start", "DE#1"), self.world.calls)
        self.assertEqual(stored, [])

    async def test_a_disconnect_without_a_connection_leaves_the_one_of_protons_app_stored(self):
        await self.lost_on_the_way(ON)
        stored = self.persistence.parameters
        with mock.patch.object(proton_service, "name_taken", lambda name: True):
            app = await self.start_app(kill_switch=ON)
        app.service.disconnect()
        await app.idle()
        self.assertEqual((app.state, self.persistence.parameters), ("Disconnected", stored))

    async def lost_on_the_way(self, setting):
        app = await self.connected(kill_switch=setting)
        await self.drop(app)
        app.service.connect_server("DE#2")
        await app.until(lambda: self.world.tunnel and self.world.tunnel.server_name == "DE#2")
        await self.kill(app)
        self.assertIsNotNone(self.persistence.parameters)

    async def test_an_order_nothing_comes_of_leaves_it_to_the_reconnection(self):
        """The user clicks before the app has tried anything: it waits for a network, for example."""
        for automatic in (True, False):
            with self.subTest(automatic=automatic):
                await self.lost_on_the_way(ON)
                self.world.tunnel = None
                self.world.profiles.clear()
                app = await self.start_app(kill_switch=ON, autoReconnect=automatic)
                self.protocols["wireguard"].answers = True
                app.service.connect_country("FR")          # there is none
                await app.until(lambda: app.backend.refused)
                self.assertEqual((app.backend.status["state"], app.service._reconnector.is_waiting), ("error", automatic))
                self.assertTrue(self.is_blocked())
                if automatic:
                    await app.shows("connected")
                    self.assertEqual(app.connection.server_name, "DE#2")
                app.service.disconnect()
                await app.shows("disconnected")

    async def assert_forgotten(self, setting, blocks):
        app = await self.start_app(kill_switch=setting)
        self.assertEqual((app.state, app.backend.status["state"]), ("Disconnected", "disconnected"))
        self.assertEqual((self.world.tunnel, self.world.blocks & {"kill switch"}), (None, blocks))
        self.assertIsNone(self.persistence.parameters)

    async def test_what_ends_it_while_the_app_is_not_running(self):
        for setting, blocks in ((ON, set()), (PERMANENT, {"kill switch"})):
            with self.subTest("the computer was restarted", setting=setting):
                await self.lost_on_the_way(setting)
                self.world.tunnel, self.world.rebooted = None, True
                self.world.blocks &= blocks
                self.world.profiles.clear()
                await self.assert_forgotten(setting, blocks)
                self.world.rebooted = False
        with self.subTest("the kill switch was switched off"):
            await self.lost_on_the_way(ON)
            await self.assert_forgotten(0, set())
        with self.subTest("Proton's own app has lifted the block"):
            await self.lost_on_the_way(ON)
            self.world.tunnel, self.world.blocks = None, set()
            await self.assert_forgotten(ON, set())

    async def test_beside_protons_own_app_its_connection_stays_stored(self):
        await self.lost_on_the_way(ON)
        stored = self.persistence.parameters
        with mock.patch.object(proton_service, "name_taken", lambda name: True):
            app = await self.start_app(kill_switch=ON)
            self.assertEqual((app.state, self.persistence.parameters), ("Disconnected", stored))
            self.assertIsNotNone(self.world.tunnel)

    async def test_a_start_that_fails_does_not_forget_it(self):
        """Networking is switched off: the block is only a profile, and is removed before Proton starts."""
        await self.lost_on_the_way(ON)
        app = self.make_app(kill_switch=ON)
        app.backend.fail_start = lambda exc, **_: app.backend.update_account(phase="error", busy=False)

        async def tidy():
            self.world.blocks.clear()
        app.network.tidy_blocks = tidy
        self.world.failing = {"enable"}
        await app.service._init()
        self.assertEqual((app.backend.account["phase"], self.world.blocks & {"kill switch"}), ("error", set()))
        self.world.failing = set()
        await app.service._init()
        self.assertEqual((app.state, app.backend.status["state"]), ("Error", "error"))
        self.assertTrue(self.is_blocked())

    async def test_without_an_answer_the_block_stays(self):
        await self.lost_on_the_way(ON)
        app = self.make_app(kill_switch=ON)
        app.network.has_passing_block = mock.AsyncMock(side_effect=TimeoutError)
        await app.service._init()
        self.assertEqual(app.state, "Error")
        self.assertTrue(self.is_blocked())

    async def test_a_protocol_that_is_not_installed_any_more(self):
        for setting in (ON, 0):
            with self.subTest(setting=setting):
                app = await self.connected(kill_switch=setting, protocol="protun-tls")
                await self.kill(app)
                gone = self.protocols.pop("protun-tls")
                app = await self.start_app(kill_switch=setting)
                self.assertEqual((app.state, self.is_blocked()), ("Error", True) if setting else ("Disconnected", False))
                self.protocols["protun-tls"] = gone
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_a_disk_that_is_full_does_not_stop_a_connection(self):
        app = await self.start_app(kill_switch=ON)
        with mock.patch.object(type(self.persistence), "save", side_effect=OSError("No space left on device")):
            app.service.connect_server("DE#1")
            await app.until(lambda: self.world.tunnel)


class FileTest(unittest.TestCase):
    def test_stored_since_boot(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, persistence.ConnectionPersistence.FILENAME)
            real = persistence.ConnectionPersistence
            with mock.patch.object(persistence, "ConnectionPersistence", lambda: real(folder)):
                self.assertFalse(lost.stored_since_boot())
                file.write_text("{}")
                self.assertTrue(lost.stored_since_boot())
                before = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME) - 60
                os.utime(file, (before, before))
                self.assertFalse(lost.stored_since_boot())


if __name__ == "__main__":
    unittest.main()
