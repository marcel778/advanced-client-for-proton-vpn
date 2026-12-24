# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Only one instance per D-Bus name (real app and demo count separately).

A lock file decides who runs: flock is atomic, so two starts in the same moment
(a double click in the menu) cannot both win, and the kernel releases it when
the process ends, even after a crash. A start that loses asks the running
instance over D-Bus to show its window and then ends.

The lock file lives in the user's own runtime directory (or, without one, in
the user's cache directory), never in a directory other users can write to.
Without D-Bus (no python3-gi, no session bus) only the lock file decides.
"""
import fcntl
import logging
import os
import stat
import time
from pathlib import Path

from .naming import APP_ID, xdg_dir

log = logging.getLogger(__name__)

PATH, IFACE = "/Client", "io.github.apvc.Client"
NO_LOCK = -1     # acquire() could not create the lock file: run without one


def private_dir() -> Path:
    """A folder of this user alone: the session's, or else one of the app's own."""
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if os.path.isabs(runtime):
        try:
            st = os.stat(runtime)
            if stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077:
                return Path(runtime)
        except OSError:
            pass
    cache = xdg_dir("XDG_CACHE_HOME", ".cache") / APP_ID
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    return cache


def _lock_path(bus_name: str) -> Path:
    return private_dir() / f"{APP_ID}.{bus_name}.lock"


def acquire(bus_name: str):
    """Returns the open lock file (keep it for the lifetime of the app), None if
    another instance holds it, or NO_LOCK if there can be no lock file."""
    try:
        path = _lock_path(bus_name)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError as exc:
        log.warning("No single-instance lock (%s): only D-Bus decides", exc)
        return NO_LOCK
    try:
        if os.fstat(fd).st_uid != os.getuid():
            log.warning("Lock file %s belongs to someone else: only D-Bus decides", path)
            os.close(fd)
            return NO_LOCK
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except OSError as exc:
        log.warning("No single-instance lock (%s): only D-Bus decides", exc)
        os.close(fd)
        return NO_LOCK
    try:
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
    except OSError:
        pass
    return fd


def _gi():
    """(bus, GLib, Gio), or None without python3-gi or a session bus."""
    try:
        from gi.repository import Gio, GLib
    except ImportError:
        return None
    try:
        return Gio.bus_get_sync(Gio.BusType.SESSION, None), GLib, Gio
    except Exception as exc:  # pylint: disable=broad-except
        log.warning("No session bus: %r", exc)
        return None


def name_taken(bus_name: str) -> bool:
    """True if some process owns the D-Bus name, e.g. an instance of a version
    from before the lock file."""
    gi = _gi()
    if gi is None:
        return False
    bus, GLib, _Gio = gi
    try:
        reply = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                              "NameHasOwner", GLib.Variant("(s)", (bus_name,)), None, 0, 2000, None)
        return bool(reply.unpack()[0])
    except GLib.Error:
        return False


def _activate(bus_name: str) -> bool:
    """Asks the running instance to show its window; False if it does not answer."""
    gi = _gi()
    if gi is None:
        return False
    bus, GLib, Gio = gi
    token = os.environ.get("XDG_ACTIVATION_TOKEN", "")
    try:
        try:
            bus.call_sync(bus_name, PATH, IFACE, "Activate", GLib.Variant("(s)", (token,)), None,
                          Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
        except GLib.Error as exc:
            remote = Gio.DBusError.get_remote_error(exc) or ""
            if not remote.endswith(("UnknownMethod", ".Failed")):
                raise
            # an older running version without Activate
            bus.call_sync(bus_name, PATH, IFACE, "ShowWindow", None, None,
                          Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
        return True
    except GLib.Error as exc:
        log.debug("Running instance did not answer: %s", exc.message)
        return False


def _answers(bus_name: str) -> bool:
    """Whether a working instance owns the name, not one that hangs or another program."""
    gi = _gi()
    if gi is None:
        return False
    bus, GLib, Gio = gi
    try:
        bus.call_sync(bus_name, PATH, IFACE, "Status", None, None, Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
        return True
    except GLib.Error as exc:
        log.debug("Running instance did not answer: %s", exc.message)
        return False


def notify(title: str, text: str):
    """A desktop notification without Qt, for errors before there is a window: nobody sees
    stderr when the app was started from the menu or at login."""
    gi = _gi()
    if gi is None:
        return
    bus, GLib, Gio = gi
    try:
        # the last value: it stays until it is closed
        bus.call_sync("org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                      "org.freedesktop.Notifications", "Notify",
                      GLib.Variant("(susssasa{sv}i)", (title, 0, "network-vpn", title, text, [], {}, 0)),
                      None, Gio.DBusCallFlags.NONE, 20000, None)
    except GLib.Error as exc:
        log.warning("No notification: %s", exc.message)


def hand_over(bus_name: str, show: bool = True, wait: float = 10.0, lock=None):
    """Called when another instance seems to run. Returns (outcome, lock):

    "free":    the other instance has ended meanwhile (it was just quitting);
               lock is now ours, start normally
    "shown":   the running instance showed its window
    "running": show=False and another instance runs (or is starting)
    "failed":  it did not answer for `wait` seconds. With show=False only if it owns the
               D-Bus name, because at login the other one may still be starting.

    The running instance may still be starting (no D-Bus name yet) or be
    quitting (name gone, lock still held), so this retries for `wait` seconds.
    """
    deadline = time.monotonic() + wait
    while True:
        if lock is None:
            lock = acquire(bus_name)
        taken = name_taken(bus_name)
        if lock is not None and not taken:
            return "free", lock
        if taken:
            if not show and _answers(bus_name):
                return "running", None
            if show and _activate(bus_name):
                return "shown", None
        if time.monotonic() >= deadline:
            return ("failed" if show or taken else "running"), None
        time.sleep(0.3)
