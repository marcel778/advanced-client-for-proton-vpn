# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings saved in quick succession must all arrive (with a fake Proton API, no account)."""
import asyncio
import copy
import types
import unittest

from tests import helpers

try:
    from proton.vpn.core.settings import Settings
    from tunnel.proton_service import ProtonService
except ImportError:                        # Proton's libraries are not installed
    Settings = None


class FakeAPI:
    def __init__(self):
        self.saved = helpers.proton_settings()

    async def load_settings(self):
        await asyncio.sleep(0.01)
        return copy.deepcopy(self.saved)

    async def save_settings(self, settings):
        await asyncio.sleep(0.01)
        self.saved = copy.deepcopy(settings)


class Disconnected:
    context = types.SimpleNamespace(connection=None, reconnection=None, kill_switch_setting=0)


class FakeConnector:
    is_connected = is_connection_active = False
    current_state = Disconnected()

    def __init__(self):
        self._lock = asyncio.Lock()

    def iter_available_protocols(self, group):
        return []


class FakeBackend:
    status = {}

    def __init__(self):
        self.errors = []

    def update_account(self, **values):
        pass

    def update_settings(self, value):
        pass

    def notify(self, *args):
        pass

    def error(self, exc):
        self.errors.append(str(exc))


@unittest.skipIf(Settings is None, "Proton VPN's Python libraries are not installed")
class ConcurrentSaveTest(unittest.TestCase):
    @staticmethod
    def stop(runner):
        runner.stop()
        if not runner.loop.is_running():
            runner.loop.close()

    def service(self):
        svc = ProtonService()
        svc._backend = FakeBackend()
        svc._api, svc._connector = FakeAPI(), FakeConnector()
        svc._runner.start()
        self.addCleanup(self.stop, svc._runner)
        return svc

    @staticmethod
    def saved(svc):
        """The settings after all changes asked for so far."""
        async def after_all():
            async with svc._settings_lock:
                pass
        svc._runner.submit(after_all).result(10)
        return svc._api.saved

    def test_own_dns_needs_an_ipv4_address(self):
        svc = self.service()
        svc.save_setting("netShield", 1)
        svc.save_setting("customDnsServers", ["2620:fe::fe"])
        with self.assertLogs("tunnel.runner", "ERROR"):
            svc.save_setting("customDnsEnabled", True)
            saved = self.saved(svc)
        self.assertEqual((saved.custom_dns.enabled, saved.features.netshield), (False, 1), "refused, NetShield stays on")
        self.assertIn("IPv4", svc._backend.errors.pop())
        svc.save_setting("customDnsServers", ["2620:fe::fe", "9.9.9.9"])
        svc.save_setting("customDnsEnabled", True)
        saved = self.saved(svc)
        self.assertEqual((saved.custom_dns.enabled, saved.features.netshield), (True, 0))
        svc.save_setting("customDnsServers", ["2620:fe::fe"])
        self.assertFalse(self.saved(svc).custom_dns.enabled, "no IPv4 address is left")
        self.assertEqual(svc._backend.errors, [])

    def test_no_setting_is_lost(self):
        svc = self.service()
        svc.save_setting("customDnsServers", ["9.9.9.9"])
        svc.save_setting("customDnsEnabled", True)
        svc.save_setting("ipv6", False)
        svc.save_setting("customDnsEnabled", False)
        svc.save_setting("customDnsServers", [])
        svc.save_setting("moderateNat", True)

        s = self.saved(svc)
        self.assertEqual(svc._backend.errors, [])
        self.assertEqual((s.custom_dns.enabled, [e.ip for e in s.custom_dns.ip_list], s.ipv6,
                          s.features.moderate_nat), (False, [], False, True))

