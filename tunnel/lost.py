# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Lets the next start know that the VPN was lost, however the app has ended.

Proton keeps the last connection in a file, shared with its own app. But between
two servers it forgets the old one first, and stores the next one when that is up
or has failed, then often without the id that NetworkManager knew it by. A start
that finds nothing there, or nothing that NetworkManager knows, is "disconnected"
for Proton, and it lifts the block of the kill switch.

So the next connection is stored here before it starts and takes the place of the
old one at once. Only a disconnect removes it, right at the click: Proton may be
busy for seconds before it gets to it. And a start that finds one takes it as lost
if the kill switch has gone on blocking since (ConnectionWatch.was_lost).
"""
import contextlib
import logging
import time
import types
from pathlib import Path

log = logging.getLogger(__name__)


async def hand_over(state, event):
    """Before Proton handles an event: the next connection is stored, and takes the file from the old one."""
    from proton.vpn.connection import events
    following = state.context.reconnection
    if type(event) is events.Up and type(state).__name__ == "Disconnected":
        following = event.context.connection
    if following is None:
        return
    try:
        await following.add_persistence()
    except Exception as exc:  # pylint: disable=broad-except
        log.warning("Could not store the next connection: %r", exc)
    _take_file_from(state.context.connection)


def forget(connector):
    """Nobody wants the stored connection back. Never raises."""
    try:
        file = connector._connection_persistence  # pylint: disable=protected-access
        if file.load() is not None:
            file.remove()
    except Exception as exc:  # pylint: disable=broad-except
        log.warning("Could not forget the last connection: %r", exc)
    _take_file_from(connector.current_connection)


def _take_file_from(connection):
    """The file is not about this connection any more: Proton's later steps for it neither fill nor remove it."""
    if connection is not None:
        connection._connection_persistence = types.SimpleNamespace(  # pylint: disable=protected-access
            save=lambda parameters: None, remove=lambda: None)


def stored_since_boot() -> bool:
    """Whether the stored connection is of this run of the computer."""
    from proton.vpn.connection.persistence import ConnectionPersistence
    file = Path(ConnectionPersistence()._connection_file_path)  # pylint: disable=protected-access
    try:
        return file.stat().st_mtime > time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)
    except FileNotFoundError:
        return False


async def start_connector(api, was_lost: bool):
    """Proton's connector. was_lost: a stored connection that NetworkManager does not know was not ended by anybody."""
    from proton.vpn.connection import states
    from proton.vpn.core.vpnconnector import VPNConnector
    find = getattr(VPNConnector, "_get_current_connection", None)
    if find is None:
        log.warning("Proton's library is not as expected: a lost connection passes for one that was ended")
        return await api.get_vpn_connector()

    def implementation(registry, protocol):
        with contextlib.suppress(RuntimeError):      # gone with Proton's beta package
            return registry.get(protocol)

    async def find_or_lost(self):
        stored = self._connection_persistence.load()
        known = implementation(self._registry, stored.protocol) if stored else None
        connection = await find(self) if known else None
        if connection is None and stored and was_lost:
            connection = (known or self._registry.get("wireguard"))(
                server=stored.server, credentials=self.credentials, settings=await self.get_settings())
            connection.initial_state = states.Error(connection.initial_state.context)
        return connection
    VPNConnector._get_current_connection = find_or_lost  # pylint: disable=protected-access
    try:
        return await api.get_vpn_connector()
    finally:
        VPNConnector._get_current_connection = find  # pylint: disable=protected-access
