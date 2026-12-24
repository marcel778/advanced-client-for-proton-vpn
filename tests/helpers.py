# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared set-up: project path, one Qt application without a screen, event loop helpers."""
import asyncio
import gc
import os
import selectors
import sys
import time
from asyncio import constants
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# asyncio's debug mode notes for every callback where it comes from: with ten lines each, that takes half the time
constants.DEBUG_STACK_DEPTH = 2


def qt_app():
    """The one Qt application of the test run (Qt allows only one per process)."""
    from PySide6.QtWidgets import QApplication
    # Python collects garbage in whichever thread is running. The Qt objects of finished tests
    # must go in Qt's own thread, or Qt crashes: so only here, once per test class.
    gc.disable()
    gc.collect()
    return QApplication.instance() or QApplication(sys.argv[:1])


def proton_settings():
    """Proton's default settings for a paid plan; newer versions of the library have no default()."""
    from proton.vpn.core.settings import Settings
    return Settings.default(user_tier=2) if hasattr(Settings, "default") else Settings.from_dict({})


def shorten_sleeps(test_class, factor):
    """For all tests of the class: the demo service takes its time as a real server does."""
    real = asyncio.sleep
    patch = mock.patch("asyncio.sleep", lambda seconds, *args: real(seconds / factor, *args))
    patch.start()
    test_class.addClassCleanup(patch.stop)


class JumpingLoop(asyncio.SelectorEventLoop):
    """Does not wait for its timers: its clock jumps to the next one. Only for tests in one thread."""

    class Selector(selectors.DefaultSelector):
        now = 0.0

        def select(self, timeout=None):
            events = super().select(0)
            if not events:
                self.now += timeout or 0
            return events

    def __init__(self):
        super().__init__(self.Selector())

    def time(self):
        return self._selector.now


def run_for(ms):
    """Lets the Qt event loop run for ms milliseconds."""
    from PySide6.QtCore import QEventLoop, QTimer
    loop, timer = QEventLoop(), QTimer(singleShot=True, interval=ms)
    timer.timeout.connect(loop.quit)
    timer.start()
    loop.exec()


def settle():
    """Everything that is due has happened, and what came of it too."""
    for _ in range(3):
        run_for(0)


class Orders:
    """What a service with a thread of its own has been asked to do from now on."""

    def __init__(self, runner):
        self._submit, self._open = runner.submit, set()
        runner.submit = self.submit

    def submit(self, *args, **kwargs):
        future = self._submit(*args, **kwargs)
        self._open.add(future)
        future.add_done_callback(self._open.discard)
        return future

    def rest(self):
        """All of it is done, and what came of it too."""
        settle()
        while self._open:
            if not wait_for(lambda: not self._open):
                raise AssertionError("still at work")
            settle()


def wait_for(cond, ms=6000):
    """Runs the event loop until cond() is true or ms have passed."""
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        if cond():
            return True
        run_for(5)
    return cond()
