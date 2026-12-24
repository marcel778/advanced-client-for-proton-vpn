# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The real window with the demo service, without a screen, for tests that look at it or use it."""
import unittest

from tests.helpers import qt_app, settle, shorten_sleeps, wait_for
from PySide6.QtCore import QMetaObject, QObject, QPoint, QPointF, Qt, QUrl, qInstallMessageHandler
from PySide6.QtGui import QAccessible, QWindow
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from tunnel.app import QML_DIR, WindowWatcher, register_image_providers
from tunnel.backend import Backend
from tunnel.config import AppConfig
from tunnel.demo_service import DemoService
from tunnel.history import demo_history
from tunnel.latency import LatencyStore


def items(root):
    out, stack, seen = [], [root], set()
    while stack:
        o = stack.pop()
        if hash(o) in seen:
            continue
        seen.add(hash(o))
        out.append(o)
        stack.extend(o.children())
        if hasattr(o, "childItems"):
            stack.extend(o.childItems())
    return out


def shown_items(root):
    out, stack = [], [root]
    while stack:
        o = stack.pop()
        if o.isVisible():
            out.append(o)
            stack.extend(o.childItems())
    return out


def has(o, name):
    # not o.metaObject(): PySide keeps that wrapper after the object is gone, and takes an
    # object that later gets the same address for it
    return o.property(name) is not None


def evaluate(obj, js):
    expr = QQmlExpression(QQmlEngine.contextForObject(obj), obj, js)
    value = expr.evaluate()[0]
    if expr.hasError():
        raise AssertionError(expr.error().toString())
    return value


def spoken(o):
    """The name a screen reader gets."""
    face = QAccessible.queryAccessibleInterface(o)
    return face.text(QAccessible.Text.Name) if face and face.isValid() else ""


class InterfaceCase(unittest.TestCase):
    """One window for all tests of a class. QML warnings make a test fail."""

    settings_needed = True      # the app itself builds them when they are opened

    @classmethod
    def setUpClass(cls):
        qt_app()
        shorten_sleeps(cls, 20)
        if QQuickStyle.name() != "Basic":  # too late, once a window has been loaded
            QQuickStyle.setStyle("Basic")
        QAccessible.setActive(True)
        cls.warnings = []
        qInstallMessageHandler(lambda mode, ctx, msg: cls.warnings.append(msg))
        cls.service = DemoService()
        cfg = AppConfig(path=None)
        cfg.set("language", "de")
        cfg.set("reduceMotion", True)
        cls.backend = Backend(cls.service, config=cfg, history=demo_history(), latency=LatencyStore(path=None))
        cls.backend.apply_language()
        cls.engine = QQmlApplicationEngine()
        register_image_providers(cls.engine)
        ctx = cls.engine.rootContext()
        ctx.setContextProperty("backend", cls.backend)
        ctx.setContextProperty("trayAvailable", False)
        ctx.setContextProperty("startHidden", False)
        cls.engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        if not cls.engine.rootObjects():
            raise AssertionError("\n".join(cls.warnings))
        cls.win = cls.engine.rootObjects()[0]
        WindowWatcher(cls.win, cls.backend)
        if cls.settings_needed:
            QMetaObject.invokeMethod(cls.win, "needSettings")
        cls.service.start()
        wait_for(lambda: cls.backend.account["phase"] == "ready")
        settle()
        cls.settings = cls.win.findChild(QObject, "settings")
        for popup in cls.win.findChildren(QObject):
            if popup.inherits("QQuickPopup"):
                evaluate(popup, "enter = exit = null")       # no fading in and out
        # without a graphics card the map takes a third of a second for each new picture
        cls.map = cls.win.findChild(QObject, "worldmap")
        cls.map.setVisible(False)
        cls.load_warnings = cls.qml_warnings()

    @classmethod
    def tearDownClass(cls):
        QAccessible.setActive(False)
        cls.service.shutdown()
        cls.engine.deleteLater()           # the interface goes before the backend it reads
        settle()
        qInstallMessageHandler(None)

    @classmethod
    def qml_warnings(cls):
        return [w for w in cls.warnings if ".qml" in w and "image://appicon" not in w]

    def setUp(self):
        self.warnings.clear()

    def tearDown(self):
        self.assertEqual(self.qml_warnings(), [], "QML warnings")

    def draw(self):
        """Everything shows what has changed, and is where it belongs."""
        settle()
        self.win.grabWindow()
        settle()

    # ---- what a user does ----

    def open_settings(self, page):
        self.settings.setProperty("page", page)
        QMetaObject.invokeMethod(self.settings, "open")
        self.assertTrue(wait_for(lambda: self.settings.property("opened")))
        self.draw()

    def close(self, popup):
        QMetaObject.invokeMethod(popup, "close")
        self.assertTrue(wait_for(lambda: not popup.property("visible")))

    def find(self, text, root=None):
        """The shown item with this text, or this name for screen readers."""
        self.draw()
        names = set()
        for o in shown_items(root or self.win.contentItem()):
            if has(o, "focusReason"):
                if text in (o.property("text"), spoken(o)):
                    return o
                names |= {o.property("text"), spoken(o)}
        self.fail(f"{text!r} is not among {names}")

    def press_at(self, point):
        QTest.mousePress(self.win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        settle()
        QTest.mouseRelease(self.win, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        settle()

    @staticmethod
    def center(o):
        p = o.mapToScene(QPointF(o.width() / 2, o.height() / 2))
        return QPoint(round(p.x()), round(p.y()))

    def click(self, o):
        self.press_at(self.center(o))

    def double_click(self, point, reacted=lambda: True):
        """The second press comes when the window has reacted to the first."""
        app = qt_app()
        interval = app.doubleClickInterval()
        app.setDoubleClickInterval(5000)       # however long the window takes in between
        try:
            self.press_at(point)
            self.assertTrue(wait_for(reacted))
            self.draw()
            self.press_at(point)
        finally:
            app.setDoubleClickInterval(interval)

    def look_away(self):
        """Another window is in front for a moment."""
        other = QWindow()
        for window in (other, self.win):
            window.show()
            window.requestActivate()
            self.assertTrue(wait_for(window.isActive))
        other.close()
        settle()

    def key(self, *keys):
        for k in keys:
            QTest.keyClick(self.win, k)
            settle()

    def type(self, text):
        for ch in text:
            QTest.keyClick(self.win, ch)
        settle()

    def focus(self):
        return self.win.activeFocusItem()
