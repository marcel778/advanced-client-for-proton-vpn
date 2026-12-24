# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Split tunneling: which text stands for an app, and what reaches Proton's service."""
import asyncio
import types
import unittest
from unittest import mock

from tests.helpers import qt_app
from tunnel import apps, leaktest, watch
from tunnel.backend import Backend
from tunnel.config import AppConfig
from tunnel.history import History
from tunnel.latency import LatencyStore

try:
    from proton.vpn.connection import events
    from proton.vpn.split_tunneling.exceptions import SplitTunnelingError

    from tests.fake_proton import FakeSplitService, ProtonTest
except ImportError:                        # Proton's libraries are not installed
    ProtonTest = None

VLC, FIREFOX, GIMP = "/usr/bin/vlc", "/usr/bin/firefox", "/usr/bin/gimp"


class AppListTest(unittest.TestCase):
    """What Proton's service compares with the command of every program."""

    def entry(self, command):
        with mock.patch.object(apps.shutil, "which", lambda name: f"/usr/bin/{name}"):
            return apps._executable(types.SimpleNamespace(get_commandline=lambda: command))

    def test_an_app_is_known_by_its_program(self):
        for command, want in (
                ("/usr/bin/vlc --started-from-file %U", "/usr/bin/vlc"),
                ("firefox %u", "/usr/bin/firefox"),
                ("env -u GTK_MODULES LANG=C firefox %u", "/usr/bin/firefox"),
                ("/usr/bin/flatpak run --command=vlc org.videolan.VLC --started-from-file @@u %U @@",
                 "/usr/bin/flatpak run --command=vlc org.videolan.VLC --started-from-file"),
                ("env LANG=C flatpak run --command=vlc org.videolan.VLC @@u %U @@",
                 "/usr/bin/flatpak run --command=vlc org.videolan.VLC"),
                ("konsole", "/usr/bin/konsole"), ("/usr/bin/pythonista", "/usr/bin/pythonista"),
                ("'unclosed", ""), ("", "")):
            self.assertEqual(self.entry(command), want, command)

    def test_an_app_started_by_a_helper_is_not_the_helper(self):
        for command, want in (
                ("/usr/bin/python3 /usr/share/printer/main.py %F", "/usr/bin/python3 /usr/share/printer/main.py"),
                ("env WINEPREFIX=/home/u/.wine wine-stable 'C:\\Games\\one.exe'", "/usr/bin/wine-stable C:\\Games\\one.exe"),
                ("java -jar /opt/tool.jar --open=%f now", "/usr/bin/java -jar /opt/tool.jar"),
                ("sh -c 'cd /opt/game && ./start'", "/usr/bin/sh -c cd /opt/game && ./start"),
                ("electron32 /usr/lib/app.asar", "/usr/bin/electron32 /usr/lib/app.asar"),
                ("konsole -e htop", "/usr/bin/konsole -e htop"),
                # these would mean every program started that way
                ("python3 %f", ""), ("xdg-open https://example.org", ""), ("pkexec /usr/sbin/tool", ""),
                ("snap run firefox", ""),
                ("x-www-browser https://example.org", ""),
                # longer than what Proton's service sees of an argument: it would never match
                ("sh -c '" + 300 * "x" + "'", ""), ("konsole -e " + 300 * "x", "")):
            self.assertEqual(self.entry(command), want, command)

    def test_the_apps_of_a_snap_share_its_folder(self):
        for command, want in (
                ("/snap/bin/firefox %u", "/snap/firefox/"),
                ("/snap/bin/libreoffice.writer %U", "/snap/libreoffice/"),
                ("env BAMF_DESKTOP_FILE_HINT=/x.desktop /snap/bin/two-words.app %U", "/snap/two-words/")):
            self.assertEqual(self.entry(command), want, command)


    def test_a_program_goes_by_its_own_name(self):
        def launcher(name, command):
            return mock.Mock(get_display_name=lambda: name, get_commandline=lambda: command, get_icon=lambda: None)
        launchers = [launcher(*entry) for entry in (
            ("Docs", "/opt/chrome --profile-directory=Default --app-id=abc"), ("Google Chrome", "/opt/chrome %U"),
            ("Among Us", "/opt/steam steam://rungameid/945360"), ("Steam", "/opt/steam %U"),
            ("Writer", "/opt/office --writer %U"), ("Calc", "/opt/office --calc %U"))]
        gio = types.SimpleNamespace(AppInfo=types.SimpleNamespace(get_all=lambda: launchers))
        gi = types.SimpleNamespace(require_version=lambda *_: None, repository=types.SimpleNamespace(Gio=gio))
        with mock.patch.dict("sys.modules", {"gi": gi, "gi.repository": gi.repository}):
            found = apps.installed_apps()
        self.assertEqual([(app["name"], app["path"]) for app in found],
                         [("Calc", "/opt/office"), ("Google Chrome", "/opt/chrome"), ("Steam", "/opt/steam")])


class SlowService:
    """Notes what is to be saved; the test case lets Proton answer later."""

    def attach(self, backend):
        self.backend = backend
        self.saved = {"enabled": True, "mode": "exclude", "exclude": [], "include": [GIMP]}
        self.orders = []

    def signed_in(self):
        return True

    def read_traffic(self):
        return None, None

    def save_split_tunneling(self, values):
        self.orders.append((self.backend.split_generation, values))

    def push(self, token=None):
        s = self.saved
        self.backend.update_split_tunneling({
            "available": True, "enabled": s["enabled"], "mode": s["mode"], "apps": list(s[s["mode"]]),
            "appsByMode": {mode: list(s[mode]) for mode in ("exclude", "include")}}, token=token)

    def answer(self, fails=False):
        """The oldest order is done."""
        token, values = self.orders.pop(0)
        if not fails:
            self.saved.update({key: values[key] for key in ("enabled", "mode") if key in values})
            if "apps" in values:
                self.saved[self.saved["mode"]] = list(values["apps"])
        self.push(token)


class BackendTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.service = SlowService()
        self.backend = Backend(self.service, config=AppConfig(path=None), history=History(path=None),
                               latency=LatencyStore(path=None))
        self.backend.update_account(phase="ready")
        self.service.push()

    @property
    def shown(self):
        return self.backend.splitTunneling

    def add(self, app):
        self.backend.setSplitTunneling({"apps": [*self.shown["apps"], app]})

    def answer_all(self):
        while self.service.orders:
            self.service.answer()

    def test_no_click_is_lost(self):
        self.add(VLC)
        self.add(FIREFOX)
        self.service.answer()                      # to the first click, late
        self.assertEqual(self.shown["apps"], [VLC, FIREFOX])
        self.add(GIMP)
        self.answer_all()
        self.assertEqual(self.shown["apps"], [VLC, FIREFOX, GIMP])
        self.assertEqual(self.service.saved["exclude"], [VLC, FIREFOX, GIMP])

    def test_a_change_of_mode_shows_its_own_list(self):
        self.add(VLC)
        self.backend.setSplitTunneling({"mode": "include"})
        self.assertEqual(self.shown["apps"], [GIMP])
        self.add(FIREFOX)
        self.backend.setSplitTunneling({"mode": "exclude"})
        self.assertEqual(self.shown["apps"], [VLC], "nothing of it is saved yet")
        self.answer_all()
        self.assertEqual((self.service.saved["exclude"], self.service.saved["include"]), ([VLC], [GIMP, FIREFOX]))

    def test_a_failed_change_of_mode_does_not_mix_the_lists(self):
        self.add(VLC)
        self.answer_all()
        self.backend.setSplitTunneling({"mode": "include"})
        self.add(FIREFOX)
        self.service.answer(fails=True)
        self.service.answer()
        self.assertEqual((self.service.saved["exclude"], self.service.saved["include"]), ([VLC], [GIMP, FIREFOX]))
        self.assertEqual((self.shown["mode"], self.shown["apps"]), ("include", [GIMP, FIREFOX]))

    def test_after_a_failure_the_saved_list_is_back(self):
        self.add(VLC)
        self.service.answer(fails=True)
        self.assertEqual(self.shown["apps"], [])

    def test_when_it_is_in_use(self):
        self.backend.setSplitTunneling({"mode": "include"})
        self.backend.update_settings({"killSwitch": 0})
        self.backend.update_status(state="connected", protocolId="wireguard")
        self.assertEqual(self.backend.split_in_use, "include")
        for changes in ({"protocolId": "openvpn-udp"}, {"state": "error"}):
            before = self.backend.status
            self.backend.update_status(**changes)
            self.assertEqual(self.backend.split_in_use, "", changes)
            self.backend.update_status(**{key: before[key] for key in changes})
        self.backend.update_settings({"killSwitch": 1})
        self.assertEqual(self.backend.split_in_use, "", "Proton leaves it out with the kill switch")
        self.backend.update_settings({"killSwitch": 0})
        self.backend.setSplitTunneling({"mode": "exclude"})
        self.assertEqual(self.backend.split_in_use, "", "no app, no effect")

    def test_the_hint_to_restart_apps_comes_once(self):
        messages = []
        self.backend.message.connect(lambda kind, text: messages.append(text))

        def go(*states):
            messages.clear()
            for state in states:
                self.backend.update_status(state=state, protocolId="wireguard")
            return sum("Split Tunneling" in text for text in messages)
        self.assertEqual(go("connecting", "connected"), 0, "no app on the list")
        go("disconnected")
        self.backend.setSplitTunneling({"mode": "include"})
        self.assertEqual(go("connecting", "connected"), 1)
        self.assertEqual(go("disconnecting", "connecting", "connected"), 0, "another server")
        self.assertEqual(go("error", "connecting", "connected"), 0, "after a drop")
        self.assertEqual(go("disconnected", "connecting", "connected"), 1)
        go("disconnected")
        self.backend.update_settings({"killSwitch": 1})
        self.assertEqual(go("connecting", "connected"), 0, "it does not work with the kill switch")
        self.backend.update_settings({"killSwitch": 0})
        self.assertEqual(sum("Split Tunneling" in text for text in messages), 1, "from now on it works")
        self.backend.update_settings({"killSwitch": 0, "ipv6": True})
        self.assertEqual(go("error", "connecting", "connected"), 0, "after a drop")


class NewSplitTunneling:
    """Proton's settings from version 6 of its library on: tuples, and no config_by_mode."""

    def __init__(self):
        from proton.vpn.core.settings.split_tunneling import SplitTunnelingMode as Mode
        self.enabled, self.mode = False, Mode.EXCLUDE
        self.exclude = types.SimpleNamespace(mode=Mode.EXCLUDE, app_paths=(), ip_ranges=("192.0.2.0/24",))
        self.include = types.SimpleNamespace(mode=Mode.INCLUDE, app_paths=(), ip_ranges=())

    def get_config(self):
        return getattr(self, self.mode.value)


@unittest.skipIf(ProtonTest is None, "Proton VPN's Python libraries are not installed")
class ServiceTest(ProtonTest or unittest.TestCase):
    """What the app saves, and what Proton's split tunneling service gets."""

    async def start(self, *apps, **kwargs):
        """The app, with these apps excluded."""
        self.split = FakeSplitService(self.world)
        app = await self.start_app(split_service=self.split, **kwargs)
        if apps:
            await self.exclude(app, *apps)
        return app

    @staticmethod
    async def exclude(app, *apps):
        app.service.save_split_tunneling({"enabled": True, "apps": list(apps)})
        await app.until(lambda: app.backend.splitTunneling["apps"] == list(apps))

    @staticmethod
    def saved(app):
        return app.api.saved.features.split_tunneling

    async def test_it_changes_only_while_disconnected(self):
        app = await self.start(VLC)
        self.assertEqual((self.saved(app).enabled, list(self.saved(app).exclude.app_paths)), (True, [VLC]))
        self.protocols["wireguard"].answers = False

        async def refused(state):
            self.assertEqual(app.state, state)
            app.backend.messages.clear()
            app.service.save_split_tunneling({"enabled": False})
            await app.until(lambda: app.backend.messages)
            self.assertIn("Trenne zuerst", app.backend.messages[0][1])
            self.assertTrue(self.saved(app).enabled)
            self.assertTrue(app.backend.splitTunneling["enabled"], "the page shows what is in force")
        app.service.connect_server("DE#1")
        await app.until(lambda: self.world.tunnel)
        app.connection.answer()
        await app.shows("connected")
        await refused("Connected")
        app.connection.end(events.DeviceDisconnected)
        await app.shows("error")
        await refused("Error")
        app.service.disconnect()
        await app.shows("disconnected")
        app.service.save_split_tunneling({"enabled": False})
        await app.until(lambda: not self.saved(app).enabled)

    async def test_it_does_not_change_between_two_servers(self):
        app = await self.start(VLC)
        await app.connect("DE#1")
        waiting = type("Disconnected", (), {"context": types.SimpleNamespace(
            reconnection=object(), kill_switch_setting=0)})()
        with mock.patch.object(type(app.connector), "current_state", waiting):
            app.service.save_split_tunneling({"enabled": False})
            app.service.save_setting("killSwitch", 1)      # Proton's service would keep the list that way
            await app.until(lambda: len(app.backend.messages) == 2)
        for _kind, text in app.backend.messages:
            self.assertIn("Trenne zuerst", text)
        self.assertTrue(self.saved(app).enabled)
        self.assertFalse(app.api.saved.killswitch)

    async def test_a_connect_waits_for_the_clicks_before_it(self):
        app = await self.start()
        save = app.api.save_settings

        async def slow(settings):
            await asyncio.sleep(0.05)
            await save(settings)
        with mock.patch.object(app.api, "save_settings", slow):
            for number, data in enumerate(({"enabled": True}, {"apps": [VLC]}, {"apps": [VLC, FIREFOX]}), 1):
                app.backend.split_generation = number
                app.service.save_split_tunneling(data)
                await asyncio.sleep(0.01)
            await app.connect()
        self.assertEqual(app.backend.messages, [])
        self.assertEqual(list(self.saved(app).exclude.app_paths), [VLC, FIREFOX])
        self.assertEqual(self.split.config.app_paths, [VLC, FIREFOX])
        self.assertEqual(app.backend.splitTunneling["apps"], [VLC, FIREFOX])

    async def test_every_version_of_the_settings(self):
        for new in (False, True):
            with self.subTest(new=new):
                app = await self.start()
                if new:
                    file = app.api.file
                    file.settings.features.split_tunneling = NewSplitTunneling()
                    app.api._settings_persistence = types.SimpleNamespace(      # as it is: this version cannot store them
                        get=lambda _tier, file=file: file.settings,
                        save=lambda settings, file=file: setattr(file, "settings", settings))
                else:
                    self.saved(app).exclude.ip_ranges = ["192.0.2.0/24"]
                app.service.save_split_tunneling({"enabled": True, "mode": "exclude", "apps": [VLC, GIMP]})
                await app.until(lambda: app.backend.splitTunneling.get("apps") == [VLC, GIMP])
                config = self.saved(app).exclude
                self.assertEqual(config.app_paths, (VLC, GIMP) if new else [VLC, GIMP])
                self.assertEqual(list(config.ip_ranges), ["192.0.2.0/24"], "the page has no addresses, they stay")
                app.service.save_split_tunneling({"mode": "include", "apps": [FIREFOX]})
                await app.until(lambda: app.backend.splitTunneling["mode"] == "include")
                self.assertEqual(app.backend.splitTunneling["appsByMode"], {"exclude": [VLC, GIMP], "include": [FIREFOX]})
                self.assertEqual(app.backend.messages, [])

    async def test_a_slow_service_takes_nothing_back(self):
        app = await self.start(VLC)
        await app.connect()
        for cause, kept in ((asyncio.TimeoutError(), True), (OSError(), False)):
            error = SplitTunnelingError("no answer")
            error.__cause__ = cause
            app.backend.messages.clear()
            before = app.api.saved.features.moderate_nat
            with mock.patch.object(self.split, "set_config", side_effect=[error, None]) as set_config:
                app.service.save_setting("moderateNat", not before)
                await app.until(lambda: set_config.called and not app.service._settings_lock.locked())
            self.assertEqual(app.api.saved.features.moderate_nat, before != kept, cause)
            self.assertEqual(app.backend.messages == [], kept, cause)

    async def test_the_users_rules_are_left_alone(self):
        app = await self.start(VLC)
        await app.connect()
        await app.until(lambda: self.world.count("get split"))
        await asyncio.sleep(0.02)
        self.assertEqual((self.world.count("set split"), app.backend.messages), (1, []))

    async def test_rules_that_differ_are_corrected(self):
        app = await self.start()
        foreign = types.SimpleNamespace(mode=self.saved(app).mode, app_paths=[FIREFOX], ip_ranges=[])
        self.split.config = foreign                 # split tunneling is off
        await app.connect("DE#1")
        await app.until(lambda: self.split.config is None)
        self.assertEqual([kind for kind, _ in app.backend.messages], ["warning"])
        app.service.disconnect()
        await app.shows("disconnected")

        await self.exclude(app, VLC)
        app.backend.messages.clear()
        await app.connect("DE#1")
        self.split.config = foreign                 # right after Proton has set the user's
        found = await app.service._sync_split_tunneling(app.connector.current_state)
        self.assertEqual((found["foreign"], found["apps"]), (True, [FIREFOX]))
        self.assertEqual(self.split.config.app_paths, [VLC])
        self.assertEqual(len(app.backend.messages), 1)
        self.assertFalse((await app.service._sync_split_tunneling(app.connector.current_state))["foreign"])

    async def test_the_rules_of_each_moment(self):
        """Under the kill switch no app may leave the tunnel; rules that Proton has left in force are taken back quietly."""
        app = await self.start(VLC, kill_switch=1)
        await app.connect("DE#1")
        await app.idle()
        self.assertEqual((self.split.config, app.backend.messages), (None, []))
        self.split.config = self.saved(app).exclude
        self.assertEqual(await app.service._sync_split_tunneling(app.connector.current_state),
                         {"enabled": True, "mode": "exclude", "apps": [VLC], "available": True, "foreign": False})
        self.assertEqual((self.split.config, app.backend.messages), (None, []))
        self.split.config = types.SimpleNamespace(mode=self.saved(app).mode, app_paths=[""], ip_ranges=["192.0.2.0/24"])
        self.assertEqual((await app.service._sync_split_tunneling(app.connector.current_state))["enabled"], False, "no app is in it")
        self.world.calls.clear()
        old = type("Connected", (), {"context": app.connector.current_state.context})()
        self.assertEqual((await app.service._sync_split_tunneling(old), self.world.calls), ({}, []), "Proton is further by now")

    async def test_it_needs_a_plan_and_proton_s_service(self):
        app = await self.start_app()
        self.assertFalse(app.backend.splitTunneling["available"])
        app = await self.start()
        for tier, available in ((0, False), (None, False), (1, True), (2, True)):
            app.offer(tier=tier)
            await app.service._push_split_tunneling()
            self.assertEqual(app.backend.splitTunneling["available"], available, tier)
        self.assertEqual({key: value for key, value in app.backend.splitTunneling.items() if key != "available"},
                         {"enabled": False, "mode": "exclude", "apps": [], "appsByMode": {"exclude": [], "include": []}})

    async def test_rules_from_before_the_connection_are_cleared_first(self):
        """Proton only replaces them: programs that are running would keep what they had by then."""
        app = await self.start(VLC)
        self.split.config = types.SimpleNamespace(mode=self.saved(app).mode, app_paths=[FIREFOX], ip_ranges=[])
        self.world.calls.clear()
        await app.connect("DE#1")
        await app.until(lambda: self.world.count("get split") == 2)
        self.assertEqual([name for name, *_ in self.world.calls if name in ("clear split", "set split")],
                         ["clear split", "set split"])
        self.assertEqual(self.split.config.app_paths, [VLC])
        self.assertEqual([kind for kind, _ in app.backend.messages], ["warning"])

    async def test_rules_that_cannot_be_corrected_still_count(self):
        app = await self.start()
        await app.connect()
        self.split.config = types.SimpleNamespace(mode=self.saved(app).mode, app_paths=[FIREFOX], ip_ranges=[])
        with mock.patch.object(self.split, "clear_config", side_effect=SplitTunnelingError("no")):
            found = await app.service._sync_split_tunneling(app.connector.current_state)
        self.assertEqual((found.get("foreign"), found.get("apps")), (True, [FIREFOX]))

    async def test_nothing_is_compared_without_a_connection(self):
        """The leak test may ask while the connection is just ending."""
        app = await self.start(VLC)
        self.assertEqual(await app.service._sync_split_tunneling(app.connector.current_state), {})
        self.assertEqual((self.split.config, app.backend.messages), (None, []))

    async def test_a_service_without_an_answer_is_no_alarm(self):
        app = await self.start(VLC)
        await app.connect()
        with mock.patch.object(self.split, "get_config", side_effect=SplitTunnelingError("gone")):
            self.assertEqual(await app.service._sync_split_tunneling(app.connector.current_state), {})
        self.assertEqual(app.backend.messages, [])

    async def test_an_error_says_whether_the_internet_is_blocked(self):
        """The kernel knows: a tunnel whose server is silent holds the traffic without any block, too."""
        app = await self.start()
        await app.connect()
        self.world.exit = {"proton0", "ipv6leakintrf0"}
        app.connection.end(events.DeviceDisconnected)
        await app.shows("error")
        await app.until(lambda: app.backend.status["blocked"])
        self.world.exit = {"wlan0", "ipv6leakintrf0"}                  # that tunnel was ended in the network menu
        cards = [(1, "lo"), (2, "wlan0"), (3, "ipv6leakintrf0")]
        with mock.patch.object(watch.socket, "if_nameindex", lambda: cards):
            await app.until(lambda: app.backend.status["noNames"])     # Proton's IPv6 protection takes them
            self.assertFalse(app.backend.status["blocked"])
            self.world.exit = {"ipv6leakintrf0"}                       # the network is gone: nothing to tell
            app.service.save_setting("moderateNat", True)
            await app.looks()
            self.assertFalse(app.backend.status["blocked"])
            self.world.exit = {"tun5"}                                 # another VPN
            cards = cards[:2] + [(4, "tun5")]
            await app.until(lambda: not app.backend.status["noNames"])
            self.assertFalse(app.backend.status["blocked"])
            self.world.exit, cards = {"wlan0", "ipv6leakintrf0"}, cards[:2] + [(3, "ipv6leakintrf0")]
            await app.until(lambda: app.backend.status["noNames"])
            await app.connect()
            self.assertFalse(app.backend.status["noNames"], "it is about the error only")

    async def test_a_card_without_its_routes_yet_is_looked_at_again(self):
        app = await self.start()
        await app.connect()
        app.connection.end(events.DeviceDisconnected)
        await app.shows("error")
        await app.looks()
        ways = mock.Mock(side_effect=[[{"wlan0"}], [{"pvpnksintrf0"}]])
        with mock.patch.object(watch.socket, "if_nameindex", lambda: [(2, "wlan0"), (3, "pvpnksintrf0")]), \
                mock.patch.object(watch, "ways_out", ways):
            await app.until(lambda: app.backend.status["blocked"])
            await app.looks()
        self.assertEqual(ways.call_count, 2, "it is not asked at every look")

    async def test_the_kill_switch_blocks_after_a_drop_also_without_a_network(self):
        for networking in (True, False):
            with self.subTest(networking=networking):
                app = await self.start(kill_switch=1, autoReconnect=True)
                await app.connect()
                if networking:
                    app.connection.end(events.DeviceDisconnected)
                else:
                    app.network.networking_off_at = watch.time.monotonic()
                    app.connection.end()
                await app.shows("error")
                self.assertTrue(app.backend.status["blocked"])
                app.service.disconnect()
                await app.shows("disconnected")

    async def test_a_failed_attempt_says_whether_the_internet_is_blocked(self):
        app = await self.start(autoReconnect=True)
        await app.connect()
        app.connection.end(events.DeviceDisconnected)
        await app.shows("error")
        self.assertFalse(app.backend.status["blocked"])
        self.world.blocks.add("kill switch")
        with mock.patch.object(leaktest, "kill_switch_cards", lambda: ["pvpnksintrf0"]), \
                mock.patch.object(app.connector, "connect", side_effect=OSError("broken")) as connect:
            app.service.retry_now()
            await app.until(lambda: connect.called and app.backend.status["state"] == "error")
        self.assertTrue(app.backend.status["blocked"])
        self.assertEqual(app.backend.failures, [], "it goes on trying")


if __name__ == "__main__":
    unittest.main()
