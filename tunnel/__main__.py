# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

import signal
import sys


def _missing_package(exc) -> int:
    """After a system upgrade with a new Python .venv no longer fits. Started at login the
    app would be missing without a word, and the VPN with it."""
    from . import cli, single
    from .i18n import tr
    from .naming import APP_NAME
    cli.set_language()
    text = tr("Die App kann nicht starten: {error}. Führe install.sh im Programmordner noch einmal aus.", error=exc)
    print(text, file=sys.stderr)
    single.notify(APP_NAME, text)
    return 1


# Ctrl+C ends the app at once until main() handles it: Python's KeyboardInterrupt gets lost in Qt's callbacks
signal.signal(signal.SIGINT, signal.SIG_DFL)
try:
    from .app import main
    code = main()
except ImportError as error:
    code = _missing_package(error)
sys.exit(code)
