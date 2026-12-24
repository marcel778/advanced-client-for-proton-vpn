# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Global keyboard shortcut through KDE's kglobalaccel (D-Bus). The shortcut then
also shows up in System Settings → Shortcuts under "Advanced Client for Proton VPN".
"""
import logging

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtDBus import QDBusConnection
from PySide6.QtGui import QKeySequence

from .i18n import tr, N_

log = logging.getLogger(__name__)

SERVICE = "org.kde.kglobalaccel"
COMPONENT = "advanced-client-for-proton-vpn"
ACTION = "toggle-vpn"
SLOT_PRESSED = "1_on_pressed(QString,QString,qlonglong)"   # Qt SLOT() form
FRIENDLY = ["Advanced Client for Proton VPN", N_("VPN verbinden oder trennen")]   # component, action
# KGlobalAccelD::SetShortcutFlag; without SET_PRESENT KDE only stores the key
SET_PRESENT, NO_AUTOLOADING, IS_DEFAULT = 2, 4, 8


def key_text(combo: int) -> str:
    return QKeySequence(combo).toString(QKeySequence.NativeText) if combo else ""


class GlobalShortcut(QObject):
    activated = Signal()

    def __init__(self, component=COMPONENT, parent=None):
        super().__init__(parent)
        self._component = component
        self._bus = QDBusConnection.sessionBus()
        self._connected_path = None
        self.available = True        # whether KDE's service answered the last register()

    def _action_id(self):
        return [self._component, ACTION, FRIENDLY[0], tr(FRIENDLY[1])]

    def _call(self, method, signature, *args):
        """Typed call through Gio: kglobalaccel wants exact D-Bus types (u, ai) that
        PySide's QtDBus can't express. Returns the unpacked reply, or raises GLib.Error."""
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(SERVICE, "/kglobalaccel", "org.kde.KGlobalAccel", method,
                              GLib.Variant(signature, args) if signature else None,
                              None, Gio.DBusCallFlags.NONE, 3000, None)
        return reply.unpack() if reply is not None else ()

    def register(self, combo: int, keep: bool = False):
        """Registers the action with the given key combination. Returns the active one, or
        None if it is taken or, with available False, KDE's service does not answer.

        keep (for the start of the app): what KDE has stored for the action wins over combo,
        because it may have been changed in System Settings; 0 means "no key" was chosen there."""
        from gi.repository import GLib
        self.available = True
        try:
            # KDE counts the app's own entry as an owner too, it stays when the app quits
            owners = self._call("getGlobalShortcutsByKey", "(i)", int(combo))[0]
            taken = any((o[2], o[0]) != (self._component, ACTION) for o in owners)
            if taken and not keep:
                log.info("Shortcut already used: %s", owners)
                return None
            self._call("doRegister", "(as)", self._action_id())
            path = self._call("getComponent", "(s)", self._component)[0]
            # first as default (so "reset to default" in KDE's settings restores it), then as active key
            self._call("setShortcut", "(asaiu)", self._action_id(), [int(combo)], IS_DEFAULT | NO_AUTOLOADING)
            active = self._call("setShortcut", "(asaiu)", self._action_id(), [int(combo)],
                                SET_PRESENT if keep else SET_PRESENT | NO_AUTOLOADING)[0]
        except GLib.Error as exc:
            log.warning("kglobalaccel: %s", exc.message)
            self.available = False
            return None
        active = next((key for key in active if key), 0)
        if active != combo and not (keep and (active or not taken)):
            log.info("kglobalaccel did not accept %s", key_text(combo))
            return None
        self._listen(path)
        return active

    def deactivate(self):
        """For the end of the app: KDE keeps the key stored, but other programs get it again."""
        if self._connected_path is None:
            return
        from gi.repository import GLib
        try:
            self._call("setInactive", "(as)", self._action_id())
        except GLib.Error as exc:
            log.warning("kglobalaccel: %s", exc.message)

    def unregister(self):
        if self._connected_path:
            self._bus.disconnect(SERVICE, self._connected_path, "org.kde.kglobalaccel.Component",
                                 "globalShortcutPressed", self, SLOT_PRESSED)
            self._connected_path = None
        from gi.repository import GLib
        try:
            self._call("unregister", "(ss)", self._component, ACTION)
        except GLib.Error as exc:
            log.warning("kglobalaccel: %s", exc.message)

    def _listen(self, path):
        if path == self._connected_path:
            return
        ok = self._bus.connect(SERVICE, path, "org.kde.kglobalaccel.Component", "globalShortcutPressed",
                               self, SLOT_PRESSED)
        if ok:
            self._connected_path = path
        else:
            log.warning("Could not listen to kglobalaccel at %s", path)

    @Slot(str, str, "qlonglong")
    def _on_pressed(self, component, action, _timestamp):
        if component == self._component and action == ACTION:
            self.activated.emit()
