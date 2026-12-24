# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The settings, the sign-in and the running connection the app shares with Proton's own app."""
import asyncio
import dataclasses
import logging
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    from proton.vpn.connection import events
    from proton.vpn.core.cache_handler import CacheHandler
    from proton.vpn.core.settings import SettingsPersistence
    from proton.vpn.session import VPNSession

    from tests.fake_proton import ProtonTest
    from tunnel import proton_service, reconnector, watch
    from tunnel.shared_settings import follow_file
except ImportError:                        # Proton's libraries are not installed
    raise unittest.SkipTest("Proton VPN's Python libraries are not installed") from None
try:
    from proton.vpn.backend.networkmanager.core.localagent_mixin import LocalAgentMixin
except ImportError:
    LocalAgentMixin = None

ON, PERMANENT = 1, 2


class FileTest(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)          # Proton's library reports each unreadable file
        self.addCleanup(logging.disable, logging.NOTSET)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "settings.json"
        self.ours = SettingsPersistence(CacheHandler(self.path))
        self.ours.get(0)                           # Proton's connector has read them already
        follow_file(types.SimpleNamespace(_settings_persistence=self.ours))
        self.other_app = SettingsPersistence(CacheHandler(self.path))

    def change_in_other_app(self, **values):
        self.other_app.save(dataclasses.replace(self.other_app.get(2), **values))

    def test_a_change_in_the_other_app_counts(self):
        self.change_in_other_app(killswitch=ON)
        self.assertEqual(self.ours.get(2).killswitch, ON)
        self.change_in_other_app(killswitch=PERMANENT)
        self.assertEqual(self.ours.get(2).killswitch, PERMANENT)

    def test_a_file_being_written_changes_nothing(self):
        self.change_in_other_app(killswitch=ON)
        self.ours.get(2)
        for content in ("", '{"protocol": "wire', "[1, 2]"):
            self.path.write_text(content, encoding="utf-8")
            with self.subTest(content):
                self.assertEqual(self.ours.get(2).killswitch, ON)

    def test_the_defaults_follow_the_plan(self):
        self.assertEqual(self.ours.get(0).features.netshield, 0)
        self.assertEqual(self.ours.get(2).features.netshield, 1, "signed in with a paid plan")


class SharingTest(ProtonTest):
    async def test_a_setting_of_the_other_app_is_not_overwritten(self):
        app = await self.start_app()
        app.api.saved.killswitch = ON
        app.service.save_setting("moderateNat", True)
        await app.until(lambda: app.backend.settings["moderateNat"])
        self.assertEqual((app.api.saved.killswitch, app.backend.settings["killSwitch"]), (ON, ON))
        await app.connect()
        self.assertIn("kill switch", self.world.blocks, "the connection uses it")

    async def test_the_window_shows_what_the_other_app_changed(self):
        app = await self.start_app()
        app.api.saved.features.netshield = 2
        app.api.saved.features.split_tunneling.enabled = True
        async with app.service._settings_lock:     # a change is being saved
            app.service.refresh_settings()
            await asyncio.sleep(0.01)
            self.assertNotEqual(app.backend.settings["netShield"], 2)
        await app.until(lambda: app.backend.settings["netShield"] == 2)
        await app.until(lambda: app.backend.splitTunneling["enabled"])
        self.assertEqual(app.backend.messages, [])

    async def test_connecting_shows_the_kill_switch_it_uses(self):
        app = await self.start_app(autoReconnect=True)
        app.api.saved.features.netshield = 2
        await app.connect()
        self.assertEqual(app.backend.settings["netShield"], 2)
        app.service.disconnect()
        await app.shows("disconnected")
        app.api.saved.killswitch = ON
        await app.connect()
        self.assertEqual(app.backend.settings["killSwitch"], ON)
        app.api.saved.killswitch = PERMANENT
        with mock.patch.object(reconnector.random, "uniform", return_value=0.01):
            app.connection.end(events.DeviceDisconnected)
            await app.until(lambda: "error" in app.backend.states)
            await app.shows("connected")
        self.assertEqual(app.backend.settings["killSwitch"], PERMANENT)

    async def test_a_kill_switch_from_the_other_app_waits_for_the_next_connection(self):
        app = await self.start_app()
        await app.connect()
        app.api.saved.killswitch = ON
        app.service.refresh_settings()
        await app.until(lambda: app.backend.messages)
        app.service.refresh_settings()
        app.service.save_setting("moderateNat", True)
        await app.until(lambda: app.backend.settings["moderateNat"])
        self.assertEqual([kind for kind, _ in app.backend.messages], ["warning"], "said once")
        self.assertNotIn("kill switch", self.world.blocks, "it would block the VPN itself")
        self.assertEqual(app.api.saved.killswitch, ON)
        app.service.connect_server("DE#2")
        await app.until(lambda: app.connection.server_name == "DE#2" and app.backend.status["state"] == "connected")
        self.assertIn("kill switch", self.world.blocks)

    async def test_after_the_connection_the_block_is_as_the_other_app_has_set_it(self):
        for before, after in ((0, PERMANENT), (PERMANENT, 0), (PERMANENT, ON)):
            with self.subTest(before=before, after=after):
                app = await self.start_app(kill_switch=before)
                await app.connect()
                app.api.saved.killswitch = after
                app.service.refresh_settings()
                await app.until(lambda: app.backend.settings["killSwitch"] == after)
                app.service.disconnect()
                await app.shows("disconnected")
                await app.until(lambda: self.world.blocks == ({"kill switch"} if after == PERMANENT else set()))
                await app.looks()
                self.assertEqual(self.world.blocks, {"kill switch"} if after == PERMANENT else set())

    async def test_a_block_the_other_app_has_lifted_stays_away(self):
        app = await self.start_app(kill_switch=PERMANENT)
        await app.looks()
        app.api.saved.killswitch = 0
        self.world.blocks.clear()
        self.world.ended_block = True
        await app.until(lambda: app.backend.settings["killSwitchInForce"] == 0)
        await app.looks()
        self.assertEqual((self.world.blocks, app.backend.settings["killSwitch"]), (set(), 0))

    async def test_a_permanent_block_of_the_other_app_is_explained_or_goes(self):
        for setting in (PERMANENT, 0):             # 0: that app has signed out and left its block behind
            with self.subTest(setting):
                app = await self.start_app()
                await app.looks()
                app.api.saved.killswitch = setting
                self.world.calls.clear()
                self.world.blocks, self.world.permanent = {"kill switch"}, True
                if setting:
                    await app.until(lambda: app.backend.settings["killSwitchInForce"] == PERMANENT)
                    self.assertEqual((self.world.count("disable"), self.world.blocks), (0, {"kill switch"}))
                else:
                    await app.until(lambda: not self.world.blocks)

    async def test_a_permanent_block_of_a_running_connection_is_left_alone(self):
        app = await self.start_app()
        self.world.other_tunnel = True             # of Proton's app
        self.world.cards.add("proton0")
        self.world.blocks, self.world.permanent = {"kill switch"}, True
        self.world.calls.clear()
        await app.looks(12)
        self.assertEqual((self.world.calls, self.world.blocks), ([], {"kill switch"}))

    async def test_the_kill_switch_in_force_is_known(self):
        app = await self.start_app()
        await app.connect()

        def shown():
            return app.backend.settings["killSwitch"], app.backend.settings["killSwitchInForce"]
        app.api.saved.killswitch = ON
        app.service.refresh_settings()
        await app.until(lambda: shown() == (ON, 0))
        await app.service._follow_kill_switch()    # asked for by a disconnect that is over by now
        self.assertEqual(shown(), (ON, 0))
        app.service.connect_server("DE#2")
        await app.until(lambda: shown() == (ON, ON))
        app.api.saved.killswitch = 0
        app.service.refresh_settings()
        await app.until(lambda: shown() == (0, ON))
        app.service.disconnect()
        await app.until(lambda: shown() == (0, 0))

    async def test_the_first_sign_in_brings_the_defaults_of_the_plan(self):
        app = await self.start_app(logged_in=False)
        app.api._settings_persistence.delete()
        app.api._session_holder.user_tier = None
        await app.service._push_settings()
        self.assertEqual(app.backend.settings["netShield"], 0)
        app.api._session_holder.user_tier = 2
        app.api.log_in(True)
        await app.service._load()
        app.service.save_setting("moderateNat", True)
        await app.until(lambda: app.backend.settings["moderateNat"])
        self.assertEqual(app.api.saved.features.netshield, 1)

    async def test_proton_s_running_app_is_named(self):
        for runs in (False, True):
            with mock.patch.object(proton_service, "name_taken", return_value=runs):
                app = await self.start_app()
            self.assertEqual([kind for kind, _ in app.backend.messages], ["warning"] * runs)

    async def test_the_place_is_kept_without_waiting_for_proton_s_app(self):
        await self.start_app()
        session = VPNSession.__new__(VPNSession)
        session._vpn_account = types.SimpleNamespace(location=None)
        with mock.patch.object(VPNSession, "_requests_lock", side_effect=AssertionError("waits for the other app")):
            session.set_location("here")
        self.assertEqual(session.vpn_account.location, "here")

    @unittest.skipIf(LocalAgentMixin is None, "Proton's NetworkManager backend is not installed")
    async def test_switching_the_last_feature_off_reaches_the_server(self):
        app = await self.start_app()
        await app.connect()
        for key, on, off in (("netShield", 1, 0), ("portForwarding", True, False)):
            app.service.save_setting(key, on)
            app.service.save_setting(key, off)
        await app.until(lambda: app.backend.settings["portForwarding"] is False and len(app.connection.applied) >= 4)
        with mock.patch("proton.vpn.backend.networkmanager.core.localagent_mixin.AgentListener"):
            agent = LocalAgentMixin()
        agent._vpnserver = types.SimpleNamespace(label="")
        agent._agent_listener.request_features = mock.AsyncMock()
        await agent._request_connection_features(app.connection.applied[-1].features)
        sent = agent._agent_listener.request_features.call_args.args[0]
        self.assertEqual((sent.netshield_level, sent.port_forwarding), (0, False))


class SigningOutTest(ProtonTest):
    def signed_out_behind(self):
        """What was blocked when the app told Proton to sign out."""
        return [call[1:] for call in self.world.calls if call[0] == "sign out"]

    async def test_a_permanent_kill_switch_goes_first(self):
        app = await self.start_app(kill_switch=PERMANENT)
        await app.until(lambda: self.world.blocks == {"kill switch"})
        app.service.logout()
        await app.until(lambda: app.backend.account["phase"] == "login")
        await app.looks()
        self.assertEqual((self.signed_out_behind(), self.world.blocks), ([()], set()))
        self.assertEqual(app.backend.settings["killSwitch"], 0)

    async def test_a_block_of_the_other_app_goes_first_too(self):
        """The watch would lift it later: too late for the sign-out."""
        for before, after in ((0, PERMANENT), (PERMANENT, 0)):
            with self.subTest(before=before), mock.patch.object(watch, "LOOK_SECONDS", 60):
                app = await self.start_app(kill_switch=before)
                await app.until(lambda: self.world.blocks == ({"kill switch"} if before else set()))
                if after:
                    self.world.blocks, self.world.permanent = {"kill switch"}, True
                self.world.calls.clear()
                app.api.saved.killswitch = after
                settings, api, sign_out = [], app.api, app.api.logout

                async def noted(settings=settings, api=api, sign_out=sign_out):
                    settings.append(api.saved.killswitch)
                    await sign_out()
                with mock.patch.object(api, "logout", noted):
                    app.service.logout()
                    await app.until(lambda: app.backend.account["phase"] == "login")
                self.assertEqual((settings, self.signed_out_behind(), self.world.blocks), ([0], [()], set()))

    async def test_a_sign_out_that_nobody_can_confirm_has_failed(self):
        app = await self.start_app()
        with mock.patch.object(app.api, "logout", side_effect=OSError("no network")), \
                mock.patch.object(app.api, "is_user_logged_in", side_effect=OSError("no keyring")):
            app.service.logout()
            await app.until(lambda: app.backend.messages)
        self.assertEqual(app.backend.account["phase"], "ready")

    async def test_after_a_failed_connection_the_block_goes_first(self):
        app = await self.start_app(kill_switch=ON)
        await app.connect()
        app.connection.end(events.DeviceDisconnected)
        await app.shows("error")
        app.service.logout()
        await app.until(lambda: app.backend.account["phase"] == "login")
        self.assertEqual((self.signed_out_behind(), self.world.blocks), ([()], set()))

    async def test_a_failed_sign_out_puts_the_kill_switch_back(self):
        app = await self.start_app(kill_switch=PERMANENT)
        app.api.refresher.enable.reset_mock()
        app.api.refresher.enable.side_effect = asyncio.Event().wait         # it waits for the network, too
        with mock.patch.object(app.api, "logout", side_effect=OSError("no network")):
            app.service.logout()
            await app.until(lambda: app.backend.messages and app.api.refresher.enable.called)
        app.api.refresher.enable.assert_called_once()
        self.assertEqual((app.api.saved.killswitch, app.backend.settings["killSwitch"]), (PERMANENT, PERMANENT))
        self.assertIn("kill switch", self.world.blocks)
        self.assertEqual(app.backend.account["phase"], "ready")

    async def test_a_vpn_that_cannot_be_ended_stays_as_it_was(self):
        for protocol in ("wireguard", "openvpn-udp"):
            with self.subTest(protocol):
                app = await self.start_app(kill_switch=PERMANENT, protocol=protocol, autoReconnect=True)
                await app.connect()
                self.world.calls.clear()
                app.backend.messages.clear()
                with mock.patch.object(app.connector, "disconnect", side_effect=OSError("made up")):
                    app.service.logout()
                    await app.until(lambda: app.backend.messages)
                self.assertEqual((app.state, app.api.saved.killswitch), ("Connected", PERMANENT))
                self.assertEqual(self.signed_out_behind(), [], "still signed in")
                self.assertIn("kill switch", self.world.blocks)
                self.assertEqual(self.world.count("disable"), 0, "no gap")
                self.assertEqual(app.connector.current_state.context.kill_switch_setting, PERMANENT)
                app.connection.end(events.DeviceDisconnected)
                await app.shows("error")
                self.assertTrue(app.service._reconnector.is_waiting, "still reconnects by itself")
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_a_drop_while_signing_out_fails_is_repaired(self):
        app = await self.start_app(kill_switch=PERMANENT, autoReconnect=True)
        await app.connect()

        async def fail():
            app.connection.end(events.DeviceDisconnected)
            await app.shows("error")
            raise OSError("made up")
        with mock.patch.object(app.connector, "disconnect", fail):
            app.service.logout()
            await app.until(lambda: app.service._reconnector.is_waiting)
        self.assertIn("kill switch", self.world.blocks)
        app.service.retry_now()
        await app.shows("connected")

    async def test_signing_out_of_a_running_vpn_frees_the_internet(self):
        for protocol in ("wireguard", "openvpn-udp"):
            with self.subTest(protocol):
                app = await self.start_app(kill_switch=PERMANENT, protocol=protocol)
                await app.connect()
                app.service.logout()
                await app.until(lambda: app.backend.account["phase"] == "login")
                await app.looks()
                self.assertEqual((self.world.tunnel, self.world.blocks), (None, set()))
                self.assertEqual(app.backend.settings["killSwitch"], 0)
                self.assertFalse(app.api.file.exists, "Proton's defaults come with the next sign-in")

    async def test_the_sign_in_page_can_lift_the_block(self):
        app = await self.start_app(kill_switch=PERMANENT, logged_in=False)
        self.assertEqual(app.backend.settings["killSwitch"], PERMANENT, "the page can say why nothing works")
        self.assertIn("kill switch", self.world.blocks)
        app.service.save_setting("killSwitch", 0)
        await app.until(lambda: app.backend.settings["killSwitch"] == 0)
        self.assertEqual(self.world.blocks, set())
