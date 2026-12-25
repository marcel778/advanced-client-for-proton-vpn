# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""
The app's ProtonService around Proton's real connector and state machine. Everything below them is made up:
account, servers, tunnels, kill switch and NetworkManager. Nothing leaves this process.

    class SomeTest(ProtonTest):
        async def test_something(self):
            app = await self.start_app()
            await app.connect("DE#1")

Needs Proton's libraries: importing this module raises ImportError without them.
"""
import asyncio
import copy
import functools
import logging
import types
import unittest
from unittest import mock

from tests import helpers

import proton.vpn.core.vpnconnector as vpnconnector
from proton.vpn.connection import VPNConnection, events, states
from proton.vpn.connection.events import ConnectionDetails, EventContext
from proton.vpn.core.registry import Registry
from proton.vpn.core.settings import Settings, SettingsPersistence
from proton.vpn.session.client_config import ClientConfig
from proton.vpn.session.dataclasses import LoginResult
from proton.vpn.session.servers.logicals import ServerList

from tunnel import leaktest, lost, nm, proton_service, watch
from tunnel.proton_service import ProtonService

LOOK_SECONDS = 0.01


class World:
    """What NetworkManager holds, and what Proton asked of it."""

    def __init__(self):
        self.running = True          # NetworkManager itself ...
        self.networking = True       # ... and not switched off as a whole
        self.tunnel = None           # the connection whose tunnel is up
        self.profiles = set()        # ids of connections that are known, up or not
        self.other_tunnel = False    # one of Proton's own app ...
        self.proton_app = False      # ... which is open
        self.blocks = set()          # "kill switch", "ipv6"
        self.permanent = False       # the kind of the first one
        self.rebooted = False        # the computer was restarted since the last connection was stored
        self.block_seconds = 0       # how long it takes to put it up
        self.listed_longer = 0       # so many looks a block is still listed after it has gone
        self.listed = {}             # name of such a block: looks left
        self.stale_dns = False       # NetworkManager holds on to the name server of an ended tunnel
        self.old_block = False       # a block that does not have its own routing table
        self.ended_block = False     # what is left of one that was ended in the network menu
        self.routes = []             # of the main table ...
        self.past = []               # ... and which of them programs take, as (range, card) pairs
        self.exit = {"wlan0"}        # the cards that packets take to the internet while nothing blocks
        self.calls = []              # everything that was ordered, in order
        self.cards = set()           # cards without a connection of ours
        self.tuns = set()            # (name, number) of OpenVPN's cards, also those of other programs
        self.own_cards = set()       # those that this app's routing table leads to
        self.failing = set()         # orders that fail, by name
        self.is_locked = lambda: True            # Proton handles no event now
        self.unlocked = []           # what was changed without that
        self.on_block_ended = lambda: None       # NetworkManager tells the app

    def order(self, name, *details):
        self.calls.append((name, *details))
        if name in ("tidy", "cut off", "enable", "disable", "enable ipv6", "disable ipv6") and not self.is_locked():
            self.unlocked.append(name)
        if name in self.failing or name == "disable" and self.ended_block:
            raise TimeoutError(name)

    def lift(self, block):
        if block in self.blocks:
            self.blocks.discard(block)
            self.on_block_ended()

    def changes(self):
        """What was asked of the kill switch."""
        return [call for call in self.calls if call[0] in ("enable", "disable")]

    def count(self, name):
        return sum(call[0] == name for call in self.calls)


class FakeNetworkManager:
    """In place of tunnel.nm.NetworkManager."""

    def __init__(self, world):
        self.world = world
        self.networking_off_at = None
        self.block_ended = asyncio.Event()
        world.on_block_ended = self.block_ended.set

    async def look(self, connection):
        w = self.world
        own = connection if connection is not None and connection is w.tunnel else None
        listed = {name for name, looks in w.listed.items() if looks}
        w.listed = {name: w.listed[name] - 1 for name in listed}
        return nm.View(running=w.running, active=own, names=set(w.cards) | listed, blocked=bool(w.blocks),
                       networking=w.networking, tunnel=w.tunnel is not None or w.other_tunnel,
                       permanent=w.permanent and "kill switch" in w.blocks, stale_dns=w.stale_dns)

    def ended(self, connection):
        self.world.order("ended", connection.server_name)

    async def tidy_blocks(self):
        self.world.order("tidy")
        self.world.ended_block = False

    async def remove_unfinished(self):
        self.world.order("remove unfinished")
        self.world.tunnel = None
        self.world.profiles.clear()

    async def has_passing_block(self):
        return "kill switch" in self.world.blocks and not self.world.permanent

    async def has_block_outside(self, table):
        return self.world.old_block

    async def cut_off(self, card):
        self.world.order("cut off", card)
        self.world.cards.discard(card)
        self.world.tuns = {tun for tun in self.world.tuns if tun[0] != card}

    def tun_cards(self):
        return set(self.world.tuns)

    @staticmethod
    def is_tun(card):
        return True


def kill_switch_class(world, kind):
    class FakeKillSwitch:
        protocol = kind

        async def enable(self, vpn_server=None, permanent=False):
            world.order("enable", kind, vpn_server and vpn_server.server_name, bool(permanent))
            if world.block_seconds:
                await asyncio.sleep(world.block_seconds)
            name, other = (nm.PERMANENT_BLOCK, nm.PASSING_BLOCK)[::1 if permanent else -1]
            if world.listed.get(name):
                return               # Proton takes it for a block that is up
            if "kill switch" in world.blocks and world.permanent != bool(permanent):
                world.listed[other] = world.listed_longer
            world.blocks.add("kill switch")
            world.permanent = bool(permanent)

        async def disable(self):
            world.order("disable")
            world.lift("kill switch")

        async def enable_ipv6_leak_protection(self, permanent=False):
            world.order("enable ipv6")
            world.blocks.add("ipv6")

        async def disable_ipv6_leak_protection(self):
            world.lift("ipv6")
    return FakeKillSwitch


class Persistence:
    """The file with the last connection. Each connection has an object of its own for it."""

    def __init__(self, first=None):
        self._first = first or self
        self.parameters = None

    def load(self):
        return self._first.parameters

    def save(self, parameters):
        self._first.parameters = parameters

    def remove(self):
        self._first.parameters = None


class FakeConnection(VPNConnection):
    """Reports the same events in the same order as Proton's classes for NetworkManager."""
    backend = "linuxnetworkmanager"
    ui_protocol = "fake"
    world = None                     # set for each test ...
    persistence = None
    answers = True                   # the VPN server answers after the tunnel is up
    refused = False                  # NetworkManager refuses the tunnel
    tuns = ()                        # cards that come with the tunnel, see World.tuns
    dead = ()                        # names of servers that cannot be reached at all
    found = states.Connected         # the state of the connection "left", which no test has made
    seen_from = ("203.0.113.7", "DE")        # the user's address and country as the VPN server sees them

    def __init__(self, *args, **kwargs):
        self.applied = []            # settings handed to this connection
        super().__init__(*args, connection_persistence=Persistence(self.persistence), **kwargs)

    def _initialize_persisted_connection(self, connection_id):
        found, tunnel = states.Disconnected, self.world.tunnel
        if connection_id == "left":
            found = self.found
        elif connection_id in self.world.profiles:
            found = states.Connected if tunnel and tunnel._unique_id == connection_id else states.Error
        if found is states.Connected:
            self.world.tunnel = self
        return found(states.StateContext(
            event=events.Initialized(EventContext(connection=self)), connection=self))

    def report(self, event, **context):
        """Something happens to the connection."""
        self._notify_subscribers(event(EventContext(connection=self, **context)))

    async def start(self):
        self.world.order("start", self.server_name)
        if self.server_name in self.dead:
            self.report(events.Timeout)
            return
        if self.refused:
            self.report(events.TunnelSetupFailed, error=1)      # a number, as Proton does it
            return
        self._unique_id = f"id of {self.server_name}"
        self.world.profiles.add(self._unique_id)
        self.world.tunnel = self
        self.world.tuns.update(self.tuns)
        if self.protocol != "wireguard":
            self.report(events.Connected)                       # only the interface
        if self.answers:
            self.answer()

    def answer(self):
        self.report(events.Connected, connection_details=ConnectionDetails(
            device_ip=self.seen_from[0], device_country=self.seen_from[1], server_ipv4="198.51.100.1", server_ipv6=None))

    async def stop(self):
        self.world.order("stop", self.server_name)
        self.end()
        self.forget_profile()

    def forget_profile(self):
        self.world.profiles.discard(self._unique_id)
        self._unique_id = None

    async def remove_persistence(self):
        await super().remove_persistence()
        self.forget_profile()

    def end(self, event=events.Disconnected):
        """The tunnel is gone and NetworkManager says so."""
        if self.world.tunnel is self:
            self.world.tunnel = None
        self.report(event)

    async def update_settings(self, settings):
        await super().update_settings(settings)
        self.applied.append(copy.deepcopy(settings))

    are_feature_updates_applied_when_active = True

    @classmethod
    def get_key(cls):
        return cls.protocol

    @classmethod
    def get_priority(cls):
        return 1

    @classmethod
    def validate(cls):
        return True

    @classmethod
    def get_protocol_group(cls):
        return "protun" if cls.protocol.startswith("protun") else "generic"


def server(number, country="DE", **fields):
    """fields: anything else in Proton's words, for example Features=1 for Secure Core, 2 for Tor, 4 for P2P."""
    name, domain = f"{country}#{number}", f"node-{country.lower()}-{number}.example.net"
    return {"ID": name, "Name": name, "EntryCountry": country, "ExitCountry": country, "Domain": domain, "Tier": 2,
            "Features": 0, "City": "Town", "State": None, "Location": {"Lat": 50.0, "Long": 9.0}, "Load": 20,
            "Score": float(number), "Status": 1, "HostCountry": None,
            "Servers": [{"ID": name, "EntryIP": f"192.0.2.{number}", "ExitIP": f"198.51.100.{number}",
                         "Domain": domain, "Status": 1, "Label": "", "X25519PublicKey": "x"}], **fields}


class SettingsFile:
    """The file both apps share, in memory. In place of Proton's CacheHandler."""

    def __init__(self):
        self.settings, self.exists = helpers.proton_settings(), True

    def load(self):
        return self.settings.to_dict() if self.exists else None

    def save(self, values):
        self.settings, self.exists = Settings.from_dict(copy.deepcopy(values), user_tier=2), True

    def remove(self):
        self.settings, self.exists = helpers.proton_settings(), False


class FakeSplitService:
    """Proton's split tunneling service."""

    def __init__(self, world):
        self.world = world
        self.config = None

    async def get_config(self):
        self.world.order("get split")
        return self.config

    async def set_config(self, config):
        self.world.order("set split")
        self.config = copy.deepcopy(config)

    async def clear_config(self):
        self.world.order("clear split")
        self.config = None


class FakeSession:
    """Somebody is signed in, or on the way there."""

    supports_fido2 = None            # what a security key has to sign, if the account has one

    def __init__(self, account):
        self.logged_in, self.vpn_account, self.ended = True, account, 0

    def set_location(self, location):
        pass

    async def logout(self):
        self.logged_in = False
        self.ended += 1


ACCEPTED = LoginResult(success=True, authenticated=True, twofa_required=False)
WRONG = LoginResult(success=False, authenticated=False, twofa_required=False)
CODE_NEEDED = LoginResult(success=False, authenticated=True, twofa_required=True)


class FakeAPI:
    """The parts of ProtonVPNAPI the service uses."""

    def __init__(self, world, persistence, protocols):
        self.file = SettingsFile()
        self._settings_persistence = SettingsPersistence(self.file)
        self._world = world
        self.split_service = None    # a FakeSplitService, before the start
        self.answer = ACCEPTED       # to a password or a code: a LoginResult or an exception
        self._servers = ServerList.from_dict(
            {"LogicalServers": [server(1), server(2), server(3, "CH")], "MaxTier": 2})
        self.account_name = "tester"
        self.account_data = types.SimpleNamespace(
            max_tier=2, plan_title="VPN Plus", vpn_credentials=None,
            location=types.SimpleNamespace(IP="203.0.113.7", Country="DE", ISP="Example ISP", Lat=51.0, Long=10.0))
        self.session = FakeSession(self.account_data)
        self._session_holder = types.SimpleNamespace(
            session=self.session, user_tier=2, vpn_credentials=None, _proton_sso=mock.Mock())
        self.refresher = mock.Mock(client_config=ClientConfig.default(), enable=mock.AsyncMock(),
                                   disable=mock.AsyncMock())
        self._persistence, self._protocols, self.connector = persistence, protocols, None

    def log_in(self, yes):
        self.session.logged_in = yes

    def is_user_logged_in(self):
        return self.session.logged_in

    @property
    def server_list(self):
        return self._servers if self.session.logged_in else None

    async def login(self, *_):
        await asyncio.sleep(0)
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is ACCEPTED:
            self.log_in(True)
        return self.answer

    submit_2fa_code = login

    async def get_vpn_connector(self):
        if self.connector is None:
            registry = Registry()
            for protocol in self._protocols:
                registry.register(protocol)
            connector = vpnconnector.VPNConnector(
                self._session_holder, self._settings_persistence,
                usage_reporting=mock.Mock(), registry=registry, connection_persistence=self._persistence,
                split_tunneling=self.split_service, port_forward_file_handler=mock.Mock())
            await connector.initialize_state()
            self.connector = connector
        return self.connector

    @property
    def saved(self):
        """What the settings file holds."""
        return self.file.settings

    async def load_settings(self):
        return copy.deepcopy(await asyncio.get_running_loop().run_in_executor(
            None, self._settings_persistence.get, self._session_holder.user_tier or 0))

    async def save_settings(self, settings):
        await asyncio.get_running_loop().run_in_executor(None, self._settings_persistence.save, settings)
        await self.connector.apply_settings(settings)

    async def logout(self):
        await self.refresher.disable()
        self._world.order("sign out", *sorted(self._world.blocks))
        await self.session.logout()
        self._settings_persistence.delete()
        await (await self.get_vpn_connector()).disconnect()


class FakeBackend:
    """Notes what the service tells the window."""

    def __init__(self, config):
        self.config = {"autoReconnect": False, "netshieldStats": False, **config}
        self.status, self.account, self.settings, self.netshield, self.splitTunneling = {}, {}, {}, {}, {}
        self.countries = []
        self.split_generation = 0
        self.states = []             # every state shown, without repetitions
        self.failures = []           # why there is no VPN, as told
        self.advised = []            # ... and whether to say that connecting again or disconnecting helps
        self.refused = []            # orders to connect nothing came of: whether a disconnect would help
        self.messages = []           # (kind, text)
        self.autoconnect_if_wanted = mock.Mock()
        self.lost_before_start = mock.Mock()
        self.session_ended = mock.Mock()

    def config_value(self, key):
        return self.config.get(key)

    def post(self, fn):
        fn()

    def setAppConfig(self, key, value):  # noqa: N802 (Qt API)
        self.config[key] = value

    def notify(self, text, kind="info"):
        self.messages.append((kind, text))

    def connection_failed(self, reason, advise=True):
        self.failures.append(reason)
        self.advised.append(advise)

    def connect_refused(self, disconnect_first=False):
        self.refused.append(disconnect_first)

    def error(self, exc):
        self.notify(str(exc), "error")

    def update_status(self, **values):
        self.status.update(values)
        if "state" in values and self.states[-1:] != [values["state"]]:
            self.states.append(values["state"])

    def update_account(self, **values):
        self.account.update(values)

    def update_settings(self, values):
        self.settings.update(values)

    def update_blocked_names(self, state):
        pass

    def update_netshield(self, source="", **values):
        self.netshield.update(values)

    def fail_start(self, exc, **_):
        raise exc

    def update_countries(self, countries):
        self.countries = countries

    def update_split_tunneling(self, values, token=None):
        if token in (None, self.split_generation):
            self.splitTunneling.update(values)


class LoopRunner:
    """AsyncRunner on the loop of the test."""

    def __init__(self):
        self.loop = asyncio.get_running_loop()
        self.tasks = set()

    def submit(self, coro_fn, *args, on_error=None):
        async def run():
            try:
                await coro_fn(*args)
            except Exception as exc:  # pylint: disable=broad-except
                if on_error is None:
                    raise
                on_error(exc)
        task = self.loop.create_task(run())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task


class App:
    def __init__(self, world, api, config):
        self.world, self.api = world, api
        self.backend = FakeBackend(config)
        with mock.patch.object(proton_service, "AsyncRunner", LoopRunner):
            self.service = ProtonService()
        self.service.attach(self.backend)
        self.service._api = api
        self.service._ask_location = self.ask_location
        self.asked = 0
        self.locations = []          # what Proton answers to the next questions for the visible address
        self.network = self.service._watch._nm = FakeNetworkManager(world)
        self.looked = 0              # how often the watch has looked around
        self._next_look, self.service._watch._next_look = self.service._watch._next_look, self._count_look

    @property
    def connector(self):
        return self.api.connector

    @property
    def state(self):
        """Proton's own state."""
        return type(self.connector.current_state).__name__ if self.connector is not None else ""

    @property
    def connection(self):
        return self.connector.current_connection

    async def ask_location(self):
        self.asked += 1
        await asyncio.sleep(0.02)
        return {"IP": self.locations.pop(0)} if self.locations else {}

    async def until(self, condition, seconds=15):
        """Waits until condition() is true."""
        end = asyncio.get_running_loop().time() + seconds
        while not condition():
            if asyncio.get_running_loop().time() > end:
                raise AssertionError(f"not reached; shown {self.backend.status.get('state')}, Proton {self.state}, "
                                     f"messages {self.backend.messages}, orders {self.world.calls[-8:]}")
            await asyncio.sleep(0.002)

    def offer(self, *servers, tier=2):
        """Proton's list has only these servers now. tier: 2 is a paid plan, 0 the free one."""
        self.api._servers = ServerList.from_dict({"LogicalServers": list(servers), "MaxTier": tier})
        self.service._push_countries()

    async def shows(self, state):
        await self.until(lambda: self.backend.status.get("state") == state)

    async def _count_look(self):
        self.looked += 1
        return await self._next_look()

    async def idle(self):
        """The service is through with all that was asked of it."""
        while self.service._runner.tasks:
            await asyncio.wait(self.service._runner.tasks)

    async def looks(self, count=8):
        """The watch looks around so many times, after the look it may be busy with."""
        end = self.looked + count + 1
        await self.until(lambda: self.looked >= end)

    async def connect(self, name="DE#1"):
        """From another server, too: that one is still shown as connected for a moment."""
        self.service.connect_server(name)
        await self.until(lambda: self.backend.status.get("server") == name)
        await self.shows("connected")

    async def close(self):
        if self.service._reconnector is not None:
            await self.service._reconnector.aclose()
        if self.service._stats_task is not None:
            await self.service._stop_stats()
        if self.state == "Disconnected":
            async with self.connector._lock:       # its last step comes after the report
                pass


class ProtonTest(unittest.IsolatedAsyncioTestCase):
    """protocols of the made-up installation: "wireguard", "openvpn-udp", "protun-tls"."""

    def setUp(self):
        self.world = World()
        self.addCleanup(lambda: self.assertEqual(self.world.unlocked, [], "changed while Proton could handle an event"))
        self.app = None              # the latest one that was started
        self.persistence = Persistence()
        attributes = {"world": self.world, "persistence": self.persistence}
        self.protocols = {
            name: type("Fake", (FakeConnection,), {"protocol": name, **attributes})
            for name in ("wireguard", "openvpn-udp", "protun-tls")}
        for patch in (
                mock.patch.object(logging, "lastResort", logging.NullHandler()),     # failures are part of the plan
                mock.patch.object(watch, "LOOK_SECONDS", LOOK_SECONDS),
                # with looks this short it would come within half a second, and hide that something else is missing
                mock.patch.dict(watch.LOOKS, {watch.STUCK: 100_000}),
                # nothing asks this computer: its own VPN may be on or off
                mock.patch.object(leaktest, "_run", side_effect=AssertionError("a real command")),
                mock.patch.object(leaktest, "tunnel_card", lambda uuid: "fake0" if self.world.tunnel else ""),
                mock.patch.object(leaktest, "kill_switch_cards", list),
                mock.patch.object(lost, "stored_since_boot", lambda: not self.world.rebooted),
                mock.patch.object(watch, "main_routes", lambda: list(self.world.routes)),
                mock.patch.object(watch, "past_tunnel", self.past_tunnel),
                mock.patch.object(watch, "cards_of_table", lambda table: set(self.world.own_cards)),
                mock.patch.object(watch, "ways_out", lambda: [
                    {"pvpnksintrf0"} if "kill switch" in self.world.blocks else self.world.exit]),
                mock.patch.object(watch.guard, "foreign_tunnel", lambda: self.world.other_tunnel),
                mock.patch.object(watch.guard, "remove_old_ways", self.remove_old_ways),
                mock.patch.object(proton_service, "name_taken", lambda name: self.world.proton_app),
                mock.patch.object(proton_service, "Reconnector", functools.partial(
                    proton_service.Reconnector, check_network=mock.AsyncMock(return_value=True))),
                mock.patch.object(vpnconnector, "KillSwitch", types.SimpleNamespace(
                    get=lambda protocol=None, **_: kill_switch_class(
                        self.world, "wireguard" if protocol == "wireguard" else "other")))):
            patch.start()
            self.addCleanup(patch.stop)
        # Proton keeps these on the class: the next test starts without them
        self.addCleanup(setattr, states.StateContext, "kill_switch", None)
        self.addCleanup(setattr, states.StateContext, "kill_switch_setting", None)
        self.addCleanup(setattr, states.StateContext, "split_tunneling", None)
        self.addCleanup(setattr, states.StateContext, "split_tunneling_setting", None)

    async def asyncSetUp(self):
        loop = asyncio.get_running_loop()

        def next_turn(_executor, function, *args):
            """In place of a thread: on a busy computer that can take longer than two of the watch's short looks."""
            answer = loop.create_future()

            def run():
                if not answer.done():
                    try:
                        answer.set_result(function(*args))
                    except Exception as exc:  # pylint: disable=broad-except
                        answer.set_exception(exc)
            loop.call_soon(run)
            return answer
        loop.run_in_executor = next_turn

    async def remove_old_ways(self):
        self.world.order("remove old ways")

    def past_tunnel(self, ranges):
        self.world.order("ask the kernel", *(net for net, _card in ranges))
        return self.world.past

    def make_app(self, kill_switch=0, protocol="wireguard", logged_in=True, split_service=None, **config):
        """The app before its start; config: the app's own settings."""
        api = FakeAPI(self.world, self.persistence, self.protocols.values())
        api.split_service = split_service
        api.saved.killswitch, api.saved.protocol = kill_switch, protocol
        api.log_in(logged_in)
        app = App(self.world, api, config)
        self.world.is_locked = lambda: app.service._connector is None or app.connector._lock.locked()
        self.addAsyncCleanup(app.close)
        return app

    async def start_app(self, logged_in=True, **options):
        """The app after its start, in place of an earlier one; options: see make_app()."""
        if self.app is not None:
            await self.app.close()   # Proton keeps the kill switch on a class: the two would disturb each other
        app = self.app = self.make_app(logged_in=logged_in, **options)
        await app.service._init()
        self.assertEqual(app.backend.account["phase"], "ready" if logged_in else "login")
        return app
