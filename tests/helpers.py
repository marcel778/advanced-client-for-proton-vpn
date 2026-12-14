# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared set-up: project path, one Qt application without a screen, event loop helpers."""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def qt_app():
    """The one Qt application of the test run (Qt allows only one per process)."""
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv[:1])


def run_for(ms):
    """Lets the Qt event loop run for ms milliseconds."""
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait_for(cond, ms=6000):
    """Runs the event loop until cond() is true or ms have passed."""
    end = time.time() + ms / 1000
    while time.time() < end:
        if cond():
            return True
        run_for(50)
    return cond()
