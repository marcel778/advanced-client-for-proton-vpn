# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings saved in quick succession must all arrive (with a fake Proton API, no account)."""
import asyncio
import copy
import time
import unittest

from tests import helpers  # noqa: F401  (project path)

try:
    from proton.vpn.core.settings import Settings
    from tunnel.proton_service import ProtonService
except ImportError:                        # Proton's libraries are not installed
    Settings = None


class FakeAPI:
    def __init__(self):
        self.saved = Settings.default(user_tier=2)

    async def load_settings(self):
        await asyncio.sleep(0.05)
        return copy.deepcopy(self.saved)

    async def save_settings(self, settings):
        await asyncio.sleep(0.05)
        self.saved = copy.deepcopy(settings)


class FakeConnector:
    is_connected = False

    def iter_available_protocols(self, group):
        return []


class FakeBackend:
    def update_settings(self, value):
        pass

    def notify(self, *args):
        pass

    def error(self, *args):
        raise AssertionError(f"unexpected error: {args}")


@unittest.skipIf(Settings is None, "Proton VPN's Python libraries are not installed")
class ConcurrentSaveTest(unittest.TestCase):
    @staticmethod
    def stop(runner):
        runner.stop()
        if not runner.loop.is_running():
            runner.loop.close()

    def test_no_setting_is_lost(self):
        svc = ProtonService()
        svc._backend = FakeBackend()
        svc._api, svc._connector = FakeAPI(), FakeConnector()
        svc._runner.start()
        self.addCleanup(self.stop, svc._runner)
        svc.save_setting("customDnsServers", ["9.9.9.9"])
        svc.save_setting("customDnsEnabled", True)
        svc.save_setting("ipv6", False)
        svc.save_setting("customDnsEnabled", False)
        svc.save_setting("customDnsServers", [])
        svc.save_setting("moderateNat", True)
        time.sleep(2.5)
        s = svc._api.saved
        self.assertEqual((s.custom_dns.enabled, [e.ip for e in s.custom_dns.ip_list], s.ipv6,
                          s.features.moderate_nat), (False, [], False, True))

