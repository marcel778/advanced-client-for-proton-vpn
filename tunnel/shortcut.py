# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Global keyboard shortcut through KDE's kglobalaccel (D-Bus). The shortcut then
also shows up in System Settings → Shortcuts under "Advanced Client for Proton VPN".
"""
import logging

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage
from PySide6.QtGui import QKeySequence

from .i18n import tr, N_

log = logging.getLogger(__name__)

SERVICE = "org.kde.kglobalaccel"
COMPONENT = "advanced-client-for-proton-vpn"
ACTION = "toggle-vpn"
SLOT_PRESSED = "1_on_pressed(QString,QString,qlonglong)"   # Qt SLOT() form
FRIENDLY = ["Advanced Client for Proton VPN", N_("VPN verbinden oder trennen")]   # component, action
# KGlobalAccel::SetShortcutFlag
IS_DEFAULT, NO_AUTOLOADING = 1, 4


def key_text(combo: int) -> str:
    return QKeySequence(combo).toString(QKeySequence.NativeText) if combo else ""


class GlobalShortcut(QObject):
    activated = Signal()

    def __init__(self, component=COMPONENT, parent=None):
        super().__init__(parent)
        self._component = component
        self._bus = QDBusConnection.sessionBus()
        self._connected_path = None
        self._iface = QDBusInterface(SERVICE, "/kglobalaccel", "org.kde.KGlobalAccel", self._bus)

    @property
    def available(self) -> bool:
        return self._iface.isValid()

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

    def register(self, combo: int) -> bool:
        """Registers the action with the given key combination. Returns False if taken or not possible."""
        if not self.available:
            return False
        reply = self._iface.call("isGlobalShortcutAvailable", int(combo), self._component)
        if reply.type() == QDBusMessage.ErrorMessage:
            log.warning("kglobalaccel: %s", reply.errorMessage())
            return False
        if reply.arguments() and reply.arguments()[0] is False:
            owners = self._iface.call("getGlobalShortcutsByKey", int(combo))
            log.info("Shortcut already used: %s", owners.arguments())
            return False
        from gi.repository import GLib
        try:
            self._call("doRegister", "(as)", self._action_id())
            # first as default (so "reset to default" in KDE's settings restores it), then as active key
            self._call("setShortcut", "(asaiu)", self._action_id(), [int(combo)], IS_DEFAULT | NO_AUTOLOADING)
            active = self._call("setShortcut", "(asaiu)", self._action_id(), [int(combo)], NO_AUTOLOADING)[0]
        except GLib.Error as exc:
            log.warning("kglobalaccel: %s", exc.message)
            return False
        if int(combo) not in active:
            log.info("kglobalaccel did not accept %s", key_text(combo))
            return False
        self._listen()
        return True

    def unregister(self):
        if not self.available:
            return
        if self._connected_path:
            self._bus.disconnect(SERVICE, self._connected_path, "org.kde.kglobalaccel.Component",
                                 "globalShortcutPressed", self, SLOT_PRESSED)
            self._connected_path = None
        from gi.repository import GLib
        try:
            self._call("unregister", "(ss)", self._component, ACTION)
        except GLib.Error as exc:
            log.warning("kglobalaccel: %s", exc.message)

    def _listen(self):
        reply = self._iface.call("getComponent", self._component)
        if reply.type() == QDBusMessage.ErrorMessage or not reply.arguments():
            return
        path = reply.arguments()[0]
        path = path.path() if hasattr(path, "path") else str(path)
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
