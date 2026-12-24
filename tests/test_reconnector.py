# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reconnecting after drops, and giving up when a connection drops right after it comes up."""
import asyncio
import threading
import unittest
from unittest import mock

from tests.helpers import JumpingLoop
from tunnel import reconnector as R


async def scenario(loop, drop_after, cycles, user_between, away):
    ev = {"attempts": 0, "given_up": 0, "dropped": 0}
    r = None

    async def attempt():
        ev["attempts"] += 1
        await up_and_down()

    async def up_and_down():
        r.connection_up()
        await asyncio.sleep(drop_after)
        ev["dropped"] = loop.time()
        r.connection_lost()

    async def network_ok():
        return not away[0] <= loop.time() - ev["dropped"] < away[1]

    r = R.Reconnector(loop, attempt, publish=lambda **k: None, is_enabled=lambda: True,
                      check_network=network_ok, on_restored=lambda: None,
                      on_given_up=lambda: ev.__setitem__("given_up", ev["given_up"] + 1))
    await up_and_down()                    # the user's own connection
    for _ in range(cycles):
        await asyncio.sleep(1.3)
        if user_between and ev["attempts"] == 1:
            r.user_action()                # the user connects by hand
            await up_and_down()
    if ev["given_up"]:
        r.connection_lost()                # it stays down, and says so again
    waiting = r.is_waiting
    await r.aclose()
    return ev, waiting


def play(drop_after, cycles, user_between=False, away=(0, 0)):
    """Every connection drops drop_after seconds after it came up.
    away: from when to when there is no network, in seconds after each drop."""
    return jump(lambda loop: scenario(loop, drop_after, cycles, user_between, away))


def jump(run):
    """run(loop), without waiting for the time that it sleeps."""
    loop = JumpingLoop()
    try:
        with mock.patch.object(R, "time", mock.Mock(time=loop.time, monotonic=loop.time)):
            return loop.run_until_complete(run(loop))
    finally:
        for task in asyncio.all_tasks(loop):       # an attempt that is still "connected"
            task.cancel()
        loop.run_until_complete(asyncio.sleep(0))
        loop.close()


@mock.patch.object(R, "FLAP_SECONDS", 0.5)
class FlapGuardTest(unittest.TestCase):
    def test_gives_up_after_drops_right_after_connecting(self):
        with self.assertLogs(R.log, "WARNING"):
            ev, waiting = play(0.05, 6)
        self.assertEqual(ev["given_up"], 1)
        self.assertEqual(ev["attempts"], R.MAX_FLAPS - 1)
        self.assertFalse(waiting, "no further attempt planned")

    def test_losses_of_the_network_do_not_count(self):
        for away in (0, 0.5), (0.5, 1.5):      # back before the first attempt, or missed only then
            with self.subTest(away):
                ev, _ = play(0.05, 12, away=away)
                self.assertEqual(ev["given_up"], 0)
                self.assertGreater(ev["attempts"], R.MAX_FLAPS)

    def test_keeps_retrying_drops_after_a_while(self):
        ev, _ = play(0.7, 5)
        self.assertEqual(ev["given_up"], 0)
        self.assertGreaterEqual(ev["attempts"], 3)

    def test_user_action_starts_the_count_again(self):
        with self.assertLogs(R.log, "WARNING"):
            ev, _ = play(0.05, 6, user_between=True)
        self.assertEqual(ev["given_up"], 1)
        self.assertEqual(ev["attempts"], R.MAX_FLAPS)

    def test_a_repeated_report_does_not_make_a_connection_young(self):
        async def run():
            r = R.Reconnector(asyncio.get_running_loop(), attempt=None, publish=lambda **k: None,
                              is_enabled=lambda: True, check_network=mock.AsyncMock(return_value=True))
            r.connection_up()
            r._up_at -= R.FLAP_SECONDS             # up for a while ...
            r.connection_up()                      # ... and the server repeats its status
            r.connection_lost()
            flaps = r._flaps
            r.connection_lost(retry=False)
            return flaps
        self.assertEqual(asyncio.run(run()), 0)


class ScheduleTest(unittest.TestCase):
    """When attempts start, and that those nobody wants any more do not. In seconds of the made-up clock."""

    def play(self, story, attempt=None, check=None):
        """story(r) with a reconnector whose connection has just dropped. Without attempt none of them ever ends."""
        self.shown, self.attempts, self.told = {}, [], []
        self.enabled = self.network = True

        async def attempted():
            self.attempts.append(asyncio.get_running_loop().time())
            await (attempt or asyncio.Event().wait)()

        async def network():
            return self.network

        async def run(loop):
            r = R.Reconnector(loop, attempted, publish=lambda **v: self.shown.update(v), is_enabled=lambda: self.enabled,
                              check_network=check or network, on_restored=lambda: self.told.append("restored"),
                              on_dropped=lambda: self.told.append("dropped"))
            r.start()
            r.connection_up()
            await asyncio.sleep(100)
            r.connection_lost()
            await asyncio.wait_for(story(r), 10_000)
            await r.aclose()
        with mock.patch.object(R.random, "uniform", return_value=1), self.assertLogs(R.log, "INFO"):
            jump(run)

    def test_the_pauses_grow(self):
        async def fail():
            raise OSError("made up")

        async def story(r):
            shown = []
            for _ in range(9):
                planned = self.shown["reconnectAt"] / 1000
                shown.append(self.shown["reconnectAttempt"])
                await asyncio.sleep(planned - asyncio.get_running_loop().time() + 0.1)
                self.assertAlmostEqual(self.attempts[-1], planned, 2)
                self.assertEqual(r.attempts, len(self.attempts))
            self.assertEqual(shown, list(range(1, 10)))
            pauses = [round(b - a) for a, b in zip([100, *self.attempts], self.attempts)]
            self.assertEqual(pauses, [1, 2, 4, 8, 16, 32, 64, 120, 120])
            r.connection_up()
            r.connection_up()
            self.assertEqual((self.told, r.attempts, r.is_waiting), (["dropped", "restored"], 0, False))
            self.assertEqual(self.shown, {"reconnectAttempt": 0, "reconnectAt": 0})
            await asyncio.sleep(1000)
            self.assertEqual(len(self.attempts), 9)
        self.play(story, fail)

    def test_the_attempt_under_way_is_shown(self):
        async def story(r):
            await asyncio.sleep(2)
            self.shown.clear()
            r.retry_now()
            await asyncio.sleep(0.1)
            self.assertEqual(self.shown, {"reconnectAttempt": 2})
        self.play(story)

    def test_one_attempt_at_a_time(self):
        async def story(r):
            r.connection_lost()                    # Proton reports it again
            r.start()
            await asyncio.sleep(1.5)
            self.assertEqual(len(self.attempts), 1)
            await asyncio.sleep(100)
            self.assertEqual(len(self.attempts), 1, "it may still get through")
            self.assertEqual(self.told, ["dropped"])
            r.connection_lost()                    # it has failed
            r.retry_now()
            await asyncio.sleep(100)
            self.assertEqual(len(self.attempts), 2)
        self.play(story)

    def test_an_attempt_that_nobody_wants_any_more(self):
        """The user connects elsewhere while the network is asked, or while Proton connects, and that drops, too."""
        for stop_at in ("the start", "the network", "the connection"):
            with self.subTest(stop_at):
                held, go_on = asyncio.Event(), asyncio.Event()

                async def hold(answer):
                    held.set()
                    await go_on.wait()
                    return answer

                async def check():
                    return await hold(True) if stop_at == "the network" and not held.is_set() else True

                async def attempt():
                    if stop_at == "the connection" and not held.is_set():
                        await hold(None)
                        raise OSError("made up")
                    await asyncio.Event().wait()

                async def story(r):
                    r.retry_now()
                    if stop_at != "the start":
                        await held.wait()
                    tried = len(self.attempts)
                    r.user_action()
                    r.connection_up()
                    await asyncio.sleep(60)
                    r.connection_lost(wait=30)
                    planned = self.shown["reconnectAt"]
                    go_on.set()
                    await asyncio.sleep(29)
                    self.assertEqual(len(self.attempts), tried)
                    self.assertEqual((self.shown["reconnectAt"], r.attempts), (planned, 0))
                    await asyncio.sleep(2)
                    self.assertEqual(len(self.attempts), tried + 1)
                self.play(story, attempt, check)

    def test_the_returning_network_ends_a_long_pause(self):
        async def story(r):
            self.network = False
            await asyncio.sleep(100)
            self.assertEqual(self.attempts, [])
            self.assertGreater(self.shown["reconnectAt"] / 1000, asyncio.get_running_loop().time() + 10)
            self.network = True
            await asyncio.sleep(R.NETWORK_POLL_SECONDS + 1)
            self.assertEqual((len(self.attempts), r.attempts), (1, 1))
        self.play(story)

    def test_the_returning_network_brings_nothing_back_after_a_disconnect(self):
        async def story(r):
            self.network = False
            await asyncio.sleep(1.5)
            asked, answer = asyncio.Event(), asyncio.get_running_loop().create_future()

            async def ask():
                asked.set()
                return await answer
            r._cancel_timer()                      # only the poller asks
            r._check_network = ask
            await asyncio.sleep(R.NETWORK_POLL_SECONDS)
            await asked.wait()
            r.user_action()
            answer.set_result(True)
            await asyncio.sleep(10)
            self.assertEqual((self.attempts, self.shown["reconnectAt"]), ([], 0))
        self.play(story)

    def test_switching_the_setting_off_and_on_again(self):
        async def story(r):
            r.connection_up()
            self.enabled = False
            await asyncio.sleep(R.NETWORK_POLL_SECONDS + 1)
            self.enabled = True
            r.connection_lost()
            self.assertTrue(r.is_waiting)
        self.play(story)

    def test_an_error_that_a_retry_cannot_fix(self):
        async def story(r):
            r.connection_lost(retry=False)
            r.connection_lost()
            self.assertFalse(r.is_waiting)
            for again in (lambda: r.connection_lost(retry=False), r.user_action):
                r.connection_up()
                again()
                await asyncio.sleep(R.FLAP_SECONDS)
                r.connection_up()
                r.connection_lost()
                self.assertEqual(r._flaps, 1, "the new connection was up for a moment only")
                r.user_action()
        self.play(story)


class NetworkTest(unittest.TestCase):
    def up(self, routes):
        """network_is_up() while "ip" prints these lines."""
        run = asyncio.create_subprocess_exec
        asked = []

        async def ip(*command, **kwargs):
            asked.append(command)
            return await run("printf", "%s", routes, **kwargs)
        with mock.patch.object(R.asyncio, "create_subprocess_exec", ip):
            result = asyncio.run(R.network_is_up())
        self.assertEqual(asked, [("ip", "route", "show", "default")])
        return result

    def test_only_routes_of_a_real_network_count(self):
        block = "default via 100.85.0.1 dev pvpnksintrf0 proto static metric 98\n"
        tunnel = "default dev proton0 proto static scope link metric 50\n"
        home = "default via 192.0.2.1 dev {} proto dhcp metric 600\n"
        for routes, up in (("", False), (block, False), (block + tunnel, False),
                           (home.format("wlan0"), True), (block + home.format("br0"), True),
                           ("default proto static\n\tnexthop via 192.0.2.1 dev eth0 weight 1\n", True)):
            with self.subTest(routes):
                self.assertEqual(self.up(routes), up)

    def test_a_command_that_hangs_or_is_missing_does_not_hold_the_attempts_up(self):
        run = asyncio.create_subprocess_exec
        started = []

        async def hangs(*_, **kwargs):
            started.append(await run("sleep", "60", **kwargs))
            return started[-1]
        with mock.patch.object(R, "COMMAND_SECONDS", 0.05), \
                mock.patch.object(R.asyncio, "create_subprocess_exec", hangs):
            self.assertTrue(asyncio.run(R.network_is_up()))
        self.assertIsNotNone(started[0].returncode, "ended, not left behind")
        with mock.patch.object(R.asyncio, "create_subprocess_exec", side_effect=FileNotFoundError):
            self.assertTrue(asyncio.run(R.network_is_up()))
        with mock.patch.object(R.asyncio, "create_subprocess_exec", lambda *_, **kwargs: run("false", **kwargs)):
            self.assertTrue(asyncio.run(R.network_is_up()), "it cannot tell")


@mock.patch.object(R, "NETWORK_POLL_SECONDS", 0.02)
class PollerTest(unittest.IsolatedAsyncioTestCase):
    def start(self, attempt):
        self.network, self.enabled, self.shown = True, True, {}

        async def network():
            return self.network
        self.r = R.Reconnector(asyncio.get_running_loop(), attempt, publish=lambda **v: self.shown.update(v),
                               is_enabled=lambda: self.enabled, check_network=network)
        self.addAsyncCleanup(self.r.aclose)
        self.r.start()
        self.r.connection_up()
        self.r.connection_lost()

    async def test_switching_the_setting_off_ends_the_wait(self):
        attempt = mock.AsyncMock()
        self.start(attempt)
        self.assertTrue(self.shown["reconnectAt"])
        self.enabled = False
        await asyncio.sleep(0.05)
        self.assertEqual((self.r.is_waiting, self.shown["reconnectAt"]), (False, 0))
        attempt.assert_not_called()

    async def test_reports_come_from_any_thread(self):
        seen = asyncio.Queue()
        r = R.Reconnector(asyncio.get_running_loop(), None, is_enabled=lambda: True,
                          publish=lambda **_: seen.put_nowait(threading.current_thread()))
        await asyncio.to_thread(r.user_action)
        self.assertIs(await seen.get(), threading.current_thread())

    async def test_the_returning_network_does_not_start_a_second_attempt(self):
        attempts = []

        async def attempt():
            attempts.append(self.network)
            await asyncio.sleep(0.1)               # five looks of the poller
        self.start(attempt)
        self.network = False
        self.r.retry_now()
        await asyncio.sleep(0.05)                  # no network: it waits
        self.assertEqual(attempts, [])
        self.network = True
        schedule = self.r._schedule
        with mock.patch.object(self.r, "_schedule", lambda delay=None: schedule(0.03)):
            self.r.retry_now()                     # an attempt starts just before the poller sees the network
            await asyncio.sleep(0.09)
        self.assertEqual(attempts, [True])

    async def test_no_attempt_starts_once_the_app_ends(self):
        attempt = mock.AsyncMock()
        with mock.patch.object(R.random, "uniform", return_value=0.02):
            self.start(attempt)
        poller = self.r._poll_task
        self.r.start()                             # after another sign-in
        self.assertIs(self.r._poll_task, poller)
        await self.r.aclose()
        self.assertTrue(poller.done())
        self.assertFalse(self.r.is_waiting)
        await asyncio.sleep(0.05)
        attempt.assert_not_called()

    async def test_attempts_without_a_network_do_not_count(self):
        """The service goes to another server after some failures, and a missing network says nothing about the first."""
        seen = []

        async def attempt():
            seen.append(self.r.attempts)
        self.start(attempt)
        self.network = False
        with mock.patch.object(R, "NETWORK_POLL_SECONDS", 60):       # the attempt sees the network before the poller
            await asyncio.sleep(0.03)
            for _ in range(5):
                self.r.retry_now()
                await asyncio.sleep(0.01)
            self.network = True
            self.r.retry_now()
            await asyncio.sleep(0.01)
            self.r.retry_now()
            await asyncio.sleep(0.01)
        self.assertEqual(seen, [1, 2])
