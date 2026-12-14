# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reconnecting after drops, and giving up when a connection drops right after it comes up."""
import asyncio
import unittest
from unittest import mock

from tests import helpers  # noqa: F401  (project path)
from tunnel import reconnector as R


async def scenario(drop_after, cycles, user_between=False):
    """Every connection drops drop_after seconds after it came up."""
    loop = asyncio.get_running_loop()
    ev = {"attempts": 0, "given_up": 0}
    r = None

    async def attempt():
        ev["attempts"] += 1
        r.connection_up()
        await asyncio.sleep(drop_after)
        r.connection_lost()

    async def network_ok():
        return True

    r = R.Reconnector(loop, attempt, publish=lambda **k: None, is_enabled=lambda: True,
                      check_network=network_ok, on_restored=lambda: None,
                      on_given_up=lambda: ev.__setitem__("given_up", ev["given_up"] + 1))
    r.connection_up()                      # the user's own connection
    await asyncio.sleep(drop_after)
    r.connection_lost()
    for _ in range(cycles):
        await asyncio.sleep(1.3)
        if user_between and ev["attempts"] == 1:
            r.user_action()                # the user connects by hand
            r.connection_up()
            await asyncio.sleep(drop_after)
            r.connection_lost()
    return ev, r.is_waiting


@mock.patch.object(R, "FLAP_SECONDS", 0.5)
class FlapGuardTest(unittest.TestCase):
    def test_gives_up_after_drops_right_after_connecting(self):
        with self.assertLogs(R.log, "WARNING"):
            ev, waiting = asyncio.run(scenario(0.05, 6))
        self.assertEqual(ev["given_up"], 1)
        self.assertEqual(ev["attempts"], R.MAX_FLAPS - 1)
        self.assertFalse(waiting, "no further attempt planned")

    def test_keeps_retrying_drops_after_a_while(self):
        ev, _ = asyncio.run(scenario(0.7, 5))
        self.assertEqual(ev["given_up"], 0)
        self.assertGreaterEqual(ev["attempts"], 3)

    def test_user_action_starts_the_count_again(self):
        with self.assertLogs(R.log, "WARNING"):
            ev, _ = asyncio.run(scenario(0.05, 6, user_between=True))
        self.assertEqual(ev["given_up"], 1)
        self.assertEqual(ev["attempts"], R.MAX_FLAPS)

