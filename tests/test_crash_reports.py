# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Proton's crash reporting stays off (with Proton's real code for it, no account, nothing is sent)."""
import asyncio
import sys
import types
import unittest
from unittest import mock

from tests import helpers
from tunnel import proton_service
from tunnel.proton_service import ProtonService, _keep_silent

try:
    from proton.vpn.core import api as proton_api
    from proton.vpn.core.settings import SettingsPersistence
    from proton.vpn.core.usage import UsageReporting
except ImportError:                        # Proton's libraries are not installed
    proton_api = None


class FakeBackend:
    def config_value(self, _key):
        return False

    def update_status(self, *_args, **_values):
        pass

    update_account = update_settings = update_status


@unittest.skipIf(proton_api is None, "Proton VPN's Python libraries are not installed")
class CrashReportsTest(unittest.TestCase):
    def test_loading_and_saving_settings_does_not_start_them(self):
        self.assertTrue(helpers.proton_settings().anonymous_crash_reports, "Proton's default")
        file = mock.Mock(exists=False, load=lambda: None)

        class OfflineAPI(proton_api.ProtonVPNAPI):
            def __init__(self, client_type_metadata):       # without keyring and session
                self._session_holder = types.SimpleNamespace(user_tier=2)
                self._settings_persistence = SettingsPersistence(file)
                self._usage_reporting = UsageReporting(client_type_metadata)
                self._vpn_connector = mock.AsyncMock(is_connected=False)
                self._vpn_connector.iter_available_protocols = mock.Mock(return_value=[])

            def is_user_logged_in(self):
                return False

        service = ProtonService()
        self.addCleanup(service._runner.stop)
        service.attach(FakeBackend())
        service._watch._nm = mock.AsyncMock()                   # the real one would tidy up on this computer

        async def run():
            await service._init()
            api = service._api
            await api.save_settings(await api.load_settings())
            api.usage_reporting.report_error(RuntimeError("made up"))
            return api.usage_reporting.enabled

        with mock.patch.object(proton_api, "ProtonVPNAPI", OfflineAPI), \
                mock.patch.object(proton_service, "name_taken", return_value=False), \
                mock.patch.object(UsageReporting, "_start_sentry", return_value=True) as start, \
                mock.patch.object(UsageReporting, "_add_scope_metadata") as report:
            self.assertFalse(asyncio.run(run()))
        start.assert_not_called()
        report.assert_not_called()
        self.assertTrue(file.save.call_args.args[0]["anonymous_crash_reports"], "the setting shared with Proton's app stays as it is")


class SilenceTest(unittest.TestCase):
    def test_library_without_crash_reports(self):
        with self.assertLogs("tunnel.proton_service", "WARNING"):
            _keep_silent(types.SimpleNamespace())

    def test_retry_does_not_go_on_with_an_api_that_could_report(self):
        """The start is tried again after a failure; an API that could not be silenced must be gone by then."""
        modules = {name: mock.MagicMock() for name in
                   ("proton", "proton.vpn", "proton.vpn.core", "proton.vpn.core.api", "proton.vpn.core.session_holder")}
        service = ProtonService()
        self.addCleanup(service._runner.stop)
        service.attach(mock.Mock())
        with mock.patch.dict(sys.modules, modules), self.assertLogs("tunnel.proton_service", "ERROR"), \
                mock.patch("tunnel.proton_service._keep_silent", side_effect=TypeError("made up")):
            asyncio.run(service._init())
        self.assertIsNone(service._api)
