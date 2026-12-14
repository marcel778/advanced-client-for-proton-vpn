# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""The interface with the demo service, without a screen: network names as plain text,
the "current network" button, the DNS list under quick clicks."""
import unittest

from tests.helpers import qt_app, run_for
from PySide6.QtCore import QMetaObject, QObject, QUrl, qInstallMessageHandler
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuickControls2 import QQuickStyle
from tunnel.app import QML_DIR, register_image_providers
from tunnel.backend import Backend
from tunnel.config import AppConfig
from tunnel.demo_service import DemoService
from tunnel.history import demo_history
from tunnel.latency import LatencyStore

EVIL = '<b>Evil</b><br><img src="http://127.0.0.1:9/x">'    # a Wi-Fi name with markup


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


def evaluate(obj, js):
    expr = QQmlExpression(QQmlEngine.contextForObject(obj), obj, js)
    value = expr.evaluate()[0]
    if expr.hasError():
        raise AssertionError(expr.error().toString())
    return value


def texts_containing(root, needle):
    return [o for o in items(root) if o.metaObject().indexOfProperty("textFormat") >= 0
            and needle in str(o.property("text") or "")]


def plain(o):
    return evaluate(o, "textFormat === Text.PlainText") is True


class QmlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_app()
        QQuickStyle.setStyle("Basic")
        cls.warnings = []
        qInstallMessageHandler(lambda mode, ctx, msg: cls.warnings.append(msg))
        cls.service = DemoService()
        cfg = AppConfig(path=None)
        cfg.set("language", "de")
        cls.backend = Backend(cls.service, config=cfg, history=demo_history(), latency=LatencyStore(path=None))
        cls.backend.apply_language()
        cls.engine = QQmlApplicationEngine()
        register_image_providers(cls.engine)
        ctx = cls.engine.rootContext()
        ctx.setContextProperty("backend", cls.backend)
        ctx.setContextProperty("trayAvailable", False)
        ctx.setContextProperty("startHidden", False)
        cls.engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        cls.win = cls.engine.rootObjects()[0]
        cls.service.start()
        run_for(1500)
        cls.settings = cls.win.findChild(QObject, "settings")

    @classmethod
    def tearDownClass(cls):
        cls.service.shutdown()
        cls.engine.deleteLater()           # the interface goes before the backend it reads
        run_for(200)
        qInstallMessageHandler(None)

    def setUp(self):
        self.warnings.clear()

    def tearDown(self):
        qml = [w for w in self.warnings if ".qml" in w and "image://appicon" not in w]
        self.assertEqual(qml, [], "QML warnings")

    def open_settings(self, page):
        self.settings.setProperty("page", page)
        QMetaObject.invokeMethod(self.settings, "open")
        run_for(800)

    def test_wifi_name_is_shown_as_plain_text(self):
        self.backend.set_fake_wifi(EVIL, "")
        self.open_settings("networks")
        hits = texts_containing(self.win, "<b>Evil")
        self.assertGreaterEqual(len(hits), 2, "banner and settings card")
        self.assertTrue(all(plain(o) for o in hits))
        self.assertTrue(all(int(o.property("lineCount") or 1) == 1 for o in hits), "no <br> line break")

    def test_rule_row_is_plain_text(self):
        self.backend.addNetworkRule("wifi", EVIL, "none", "")
        self.open_settings("networks")
        rows = [o for o in texts_containing(self.win, "<b>Evil") if "→" in str(o.property("text"))]
        self.assertTrue(rows)
        self.assertTrue(all(plain(o) for o in rows))

    def test_current_network_button(self):
        self.open_settings("networks")

        def visible():
            return {bool(o.property("visible")) for o in items(self.win) if str(o.property("text") or "") == "Aktuelles"}

        self.backend._wifi._apply("", "", {"name": "br0", "kind": "other", "device": "br0"})
        run_for(300)
        self.assertEqual(visible(), {False}, "hidden for a kind no rule can have")
        self.backend._wifi._apply("", "", {"name": "Cable 1", "kind": "ethernet", "device": "enp1s0"})
        run_for(300)
        self.assertEqual(visible(), {True}, "shown for Ethernet")

    def test_dns_list_survives_quick_clicks(self):
        self.open_settings("connection")
        page = self.settings.findChild(QObject, "dnsToggle")
        shown = evaluate(page, "dnsRow.send(['9.9.9.9', '1.1.1.1', '8.8.8.8']); "
                               "dnsRow.send(dnsRow.servers.filter(x => x !== '9.9.9.9')); "
                               "dnsRow.send(dnsRow.servers.filter(x => x !== '1.1.1.1')); "
                               "JSON.stringify(dnsRow.servers)")
        self.assertEqual(shown, '["8.8.8.8"]', "the view builds on the pending list")
        run_for(1500)
        self.assertEqual(self.backend.settings["customDns"]["servers"], ["8.8.8.8"])
        self.assertTrue(evaluate(page, "dnsRow.pending === null"), "pending copy cleared once confirmed")

