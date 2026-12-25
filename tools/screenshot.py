# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Takes screenshots of Advanced Client for Proton VPN in demo mode for visual checks.

Usage: QT_QPA_PLATFORM=offscreen .venv/bin/python tools/screenshot.py <out_dir>
"""
import os
import sys
from pathlib import Path

from PySide6.QtCore import Q_ARG, QMetaObject, QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QIcon, QSurfaceFormat
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tunnel.app import QML_DIR, register_image_providers  # noqa: E402
from tunnel.backend import Backend  # noqa: E402
from tunnel.config import AppConfig  # noqa: E402
from tunnel.demo_service import DemoService  # noqa: E402
from tunnel.history import demo_history  # noqa: E402
from tunnel.latency import LatencyStore  # noqa: E402
from tunnel.netshield_log import demo_log  # noqa: E402


def main(out_dir: str):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    fmt = QSurfaceFormat.defaultFormat()
    fmt.setSamples(int(os.environ.get("SHOT_SAMPLES", "4")))
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication(sys.argv[:1])
    QQuickStyle.setStyle("Basic")
    QIcon.setThemeSearchPaths(QIcon.themeSearchPaths() + ["/usr/share/icons"])
    QIcon.setThemeName("breeze-dark")

    service = DemoService()
    # in-memory settings: the steps below must not change the real config.json
    backend = Backend(service, config=AppConfig(path=None), history=demo_history(), latency=LatencyStore(path=None),
                      netshield_log=demo_log())
    # SHOT_LANG=en|de|fr|es picks the language (default German; the pictures in the README use en)
    from tunnel import i18n
    backend._config.set("language", os.environ.get("SHOT_LANG", "de"))
    backend.apply_language()
    translator = i18n.qt_translator()
    app.installTranslator(translator)
    engine = QQmlApplicationEngine()
    engine.setUiLanguage(i18n.locale_name())

    def retranslate():
        engine.setUiLanguage(i18n.locale_name())
        engine.retranslate()
    backend.languageChanged.connect(retranslate)
    register_image_providers(engine)
    ctx = engine.rootContext()
    ctx.setContextProperty("backend", backend)
    ctx.setContextProperty("trayAvailable", False)
    ctx.setContextProperty("startHidden", False)
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    win = engine.rootObjects()[0]
    QMetaObject.invokeMethod(win, "needSettings")
    service.start()
    import time as _t; _t0 = _t.time()
    if len(sys.argv) > 3:
        backend.statusChanged.connect(lambda: print(f"{_t.time()-_t0:5.2f}", backend.status["state"], backend.status["reconnectAttempt"], backend.status["reconnectAt"] > 0, flush=True))

    def shot(name):
        win.grabWindow().save(str(out / f"{name}.png"))
        print(f"saved {name}", flush=True)

    reconnect_steps = [
        (1200, lambda: backend.connectCountry("CH")),
        (2400, lambda: backend.simulateDrop()),
        (400, lambda: shot("r1-dropped-waiting")),
        (1300, lambda: shot("r2-reconnecting")),
        (1700, lambda: shot("r3-retry-2")),
        (3400, lambda: shot("r4-restored")),
        (300, lambda: QMetaObject.invokeMethod(win.findChild(QObject, "settings"), "open")),
        (900, lambda: shot("r5-settings")),
        (100, app.quit),
    ]
    steps = [
        (1500, lambda: shot("1-disconnected")),
        (200, lambda: backend.connectCountry("CH")),
        (700, lambda: shot("2-connecting")),
        (2600, lambda: shot("3-connected")),
        (200, lambda: backend.connectCountry("JP")),
        (2900, lambda: shot("4-switched-japan")),
        (200, lambda: win.findChild(QObject, "sidebar").setProperty("openCode", "US")),
        (1600, lambda: shot("5-country-page")),
        (100, lambda: QMetaObject.invokeMethod(win.findChild(QObject, "settings"), "open")),
        (900, lambda: shot("6-settings")),
        (100, lambda: win.findChild(QObject, "settings").setProperty("page", "app")),
        (400, lambda: shot("6b-settings-app")),
        (100, lambda: QMetaObject.invokeMethod(win.findChild(QObject, "settings"), "close")),
        (600, lambda: backend.update_account(phase="login")),
        (900, lambda: shot("7-login")),
        (100, lambda: backend.update_account(phase="twofa")),
        (600, lambda: shot("8-twofa")),
        (100, app.quit),
    ]
    settings = lambda: win.findChild(QObject, "settings")  # noqa: E731
    sidebar = lambda: win.findChild(QObject, "sidebar")    # noqa: E731

    def page(key):
        settings().setProperty("page", key)
        QMetaObject.invokeMethod(settings(), "open")

    features_steps = [
        (1500, lambda: shot("f1-wifi-warning")),
        (100, lambda: backend.setAppConfig("netshieldStats", True)),
        (100, lambda: sidebar().setProperty("feature", "p2p")),
        (600, lambda: shot("f2-filter-p2p")),
        (100, lambda: sidebar().setProperty("openCode", "US")),
        (700, lambda: shot("f2b-filter-p2p-servers")),
        (100, lambda: sidebar().setProperty("openCode", "")),
        (100, lambda: sidebar().setProperty("feature", "")),
        (100, lambda: sidebar().setProperty("tab", 3)),
        (600, lambda: shot("f3-profiles")),
        (100, lambda: backend.connectProfile("p2p")),
        (2600, lambda: shot("f4-profile-connected")),
        (100, lambda: page("netshield")),
        (2500, lambda: shot("f5-netshield")),
        (100, lambda: backend.setNetshieldNames(True)),
        (100, lambda: settings().findChild(QObject, "shieldPage").setProperty("period", "week")),
        (5500, lambda: settings().findChild(QObject, "shieldPage").setProperty("contentY", 330)),
        (400, lambda: shot("f5b-netshield-names")),
        (100, lambda: page("split")),
        (100, lambda: backend.setSplitTunneling({"enabled": True, "apps": [a["path"] for a in backend.installedApps()[:2]]})),
        (1500, lambda: shot("f6-split")),
        (100, lambda: page("networks")),
        (500, lambda: shot("f7-wifi")),
        (100, lambda: backend.runLeakTest()),
        (100, lambda: page("leak")),
        (1800, lambda: shot("f8-leaktest")),
        (100, lambda: backend.disconnect()),
        (1200, lambda: page("history")),
        (600, lambda: shot("f9-history")),
        (100, lambda: page("app")),
        (500, lambda: shot("f10-app")),
        (100, lambda: QMetaObject.invokeMethod(settings(), "close")),
        (400, lambda: win.findChild(QObject, "profileDialog").edit(backend.profiles[0])),
        (700, lambda: shot("f11-profile-dialog")),
        (100, app.quit),
    ]
    map_steps = [
        (100, lambda: backend.toggleFavorite("DE")),
        (100, lambda: backend.toggleFavorite("CH")),
        (600, lambda: shot("m1-stars")),
        (100, lambda: backend.connectBest("DE", "", True)),
        (4200, lambda: shot("m2-secure-core-de")),
        (100, lambda: sidebar().setProperty("openCode", "JP")),
        (1600, lambda: shot("m2b-country-page-jp")),
        (100, lambda: backend.connectServer("JP#3")),
        (3200, lambda: shot("m2c-server-from-country-page")),
        (100, lambda: QMetaObject.invokeMethod(win.findChild(QObject, "worldmap"), "zoomAt",
                                               Q_ARG("QVariant", 0.5), Q_ARG("QVariant", 700.0),
                                               Q_ARG("QVariant", 400.0), Q_ARG("QVariant", False))),
        (600, lambda: shot("m2d-zoomed-out")),
        (100, lambda: sidebar().setProperty("openCode", "")),
        (100, lambda: backend.connectCountry("AU")),
        (3200, lambda: shot("m3-australia")),
        (100, lambda: backend.connectCountry("BR")),
        (3200, lambda: shot("m4-brazil")),
        (100, lambda: backend.disconnect()),
        (1200, lambda: sidebar().setProperty("tab", 3)),
        (600, lambda: shot("m5-profiles")),
        (100, app.quit),
    ]
    def close_settings():
        QMetaObject.invokeMethod(settings(), "close")

    new_steps = [
        (1200, lambda: backend.measureLatency()),
        (100, lambda: page("servers")),
        (1500, lambda: shot("n1-latency-running")),
        (6000, lambda: backend.setAppConfig("fastestBy", "latency")),
        (300, lambda: backend.saveServerList({"name": "Close and fast", "icon": "go-home", "entries": ["DE", "NL", "CH", "AT"]})),
        (100, lambda: backend.saveServerList({"name": "Streaming", "icon": "media-playback-start", "entries": ["US", "UK", "JP#5"]})),
        (600, lambda: shot("n2-servers")),
        (100, lambda: page("automation")),
        (100, lambda: backend.setScript("drop", 'notify-send "VPN dropped" "$APVC_SERVER"')),
        (100, lambda: backend.setSetting("portForwarding", True)),
        (500, lambda: shot("n3-automation")),
        (100, lambda: backend.addNetworkRule("wifi", "Home", "none", "")),
        (100, lambda: backend.addNetworkRule("mobile", "", "list", backend.serverLists[0]["id"])),
        (100, lambda: backend.addNetworkRule("ethernet", "", "disconnect", "")),
        (100, lambda: page("networks")),
        (600, lambda: shot("n4-networks")),
        (100, lambda: page("diagnostics")),
        (600, lambda: shot("n5-diagnostics")),
        (100, close_settings),
        (300, lambda: sidebar().setProperty("tab", 3)),
        (600, lambda: shot("n6-profiles-lists")),
        (100, lambda: backend.connectList(backend.serverLists[0]["id"])),
        (3000, lambda: sidebar().setProperty("tab", 0)),
        (100, lambda: sidebar().setProperty("openCode", "DE")),
        (1500, lambda: shot("n7-connected-list-ping")),
        (100, lambda: sidebar().setProperty("openCode", "")),
        (100, lambda: win.findChild(QObject, "detailsDialog").open()),
        (4000, lambda: shot("n8-details")),
        (100, lambda: QMetaObject.invokeMethod(win.findChild(QObject, "detailsDialog"), "close")),
        (300, lambda: backend.runSpeedTest()),
        (100, lambda: page("speed")),
        (2500, lambda: shot("n9-speed-running")),
        (5000, lambda: shot("n10-speed-done")),
        (100, lambda: backend.runLeakTest()),
        (100, lambda: page("leak")),
        (1800, lambda: shot("n11-leaktest")),
        (100, close_settings),
        (300, lambda: backend.pause(15)),
        (1800, lambda: shot("n12-paused")),
        (100, lambda: backend.endPause()),
        (300, lambda: win.findChild(QObject, "listDialog").edit(backend.serverLists[1])),
        (300, lambda: print("list dialog", [win.findChild(QObject, "listDialog").property(k) for k in ("opened", "opacity", "height", "width")])),
        (700, lambda: shot("n13-list-dialog")),
        (100, app.quit),
    ]
    lang_steps = [
        (1500, lambda: backend.connectCountry("CH")),
        (2500, lambda: shot("l1-start")),
        (100, lambda: backend.setLanguage("fr")),
        (600, lambda: shot("l2-fr-live")),
        (100, lambda: page("app")),
        (700, lambda: shot("l3-fr-app")),
        (100, lambda: backend.setLanguage("es")),
        (100, lambda: page("leak")),
        (100, lambda: backend.runLeakTest()),
        (2500, lambda: shot("l4-es-leak")),
        (100, lambda: backend.setLanguage("en")),
        (100, lambda: page("history")),
        (700, lambda: shot("l5-en-history")),
        (100, lambda: page("automation")),
        (700, lambda: shot("l6-en-automation")),
        (100, lambda: close_settings()),
        (100, lambda: backend.pause(15)),
        (1500, lambda: shot("l7-en-paused")),
        (100, app.quit),
    ]
    def combo_popup(action):
        from PySide6.QtQml import QQmlEngine, QQmlExpression
        combo = settings().findChild(QObject, "protocolCombo")
        QQmlExpression(QQmlEngine.contextForObject(combo), combo, f"popup.{action}()").evaluate()

    def scroll_connection(y):
        settings().findChild(QObject, "connectionPage").setProperty("contentY", y)

    proto_steps = [
        (1200, lambda: page("connection")),
        (600, lambda: shot("p1-connection")),
        (100, lambda: combo_popup("open")),
        (500, lambda: shot("p2-protocols")),
        (100, lambda: combo_popup("close")),
        (100, lambda: backend.setSetting("protocol", "protun-tls")),
        (500, lambda: shot("p3-stealth")),
        (100, lambda: scroll_connection(400)),
        (400, lambda: shot("p4-dns-empty")),
        (100, lambda: backend.setSetting("customDnsServers", [])),
        (100, lambda: scroll_connection(400)),
        (400, lambda: shot("p4b-dns-none")),
        (100, lambda: backend.setSetting("customDnsServers", ["9.9.9.9", "2620:fe::fe"])),
        (100, lambda: backend.setSetting("customDnsEnabled", True)),
        (100, lambda: scroll_connection(400)),
        (600, lambda: shot("p5-dns-on")),
        (100, lambda: page("netshield")),
        (500, lambda: shot("p6-netshield-note")),
        (100, lambda: backend.setSetting("netShield", 1)),
        (100, lambda: page("connection")),
        (100, lambda: scroll_connection(400)),
        (600, lambda: shot("p7-dns-off-by-netshield")),
        (100, close_settings),
        (100, lambda: service.connect_profile({"protocol": "protun-tls", "country": "CH"})),
        (3000, lambda: win.findChild(QObject, "detailsDialog").open()),
        (1500, lambda: shot("p8-details")),
        (100, lambda: QMetaObject.invokeMethod(win.findChild(QObject, "detailsDialog"), "close")),
        (100, lambda: backend.setLanguage("fr")),
        (100, lambda: page("connection")),
        (100, lambda: combo_popup("open")),
        (600, lambda: shot("p9-fr-protocols")),
        (100, app.quit),
    ]
    webrtc_steps = [
        (1200, lambda: backend.connectCountry("CH")),
        (2600, lambda: backend.runLeakTest()),
        (100, lambda: page("leak")),
        (1800, lambda: shot("w1-leak-ok")),
        (100, lambda: backend.setSplitTunneling({"enabled": True, "mode": "exclude", "apps": ["/snap/firefox/"]})),
        (100, lambda: backend.runLeakTest()),
        (2500, lambda: settings().findChild(QObject, "leakPage").setProperty("contentY", 400)),
        (300, lambda: shot("w2-leak-browser-bypass")),
        (100, app.quit),
    ]
    # ---------- the pictures in README.md (run with SHOT_LANG=en) ----------
    def tray_icons():
        from PySide6.QtGui import QColor, QFont, QImage, QPainter
        from tunnel import trayicon
        labels = [("on", "Connected"), ("wait", "Connecting"), ("off", "Disconnected")]
        img = QImage(540, 150, QImage.Format.Format_ARGB32)
        img.fill(QColor(0, 0, 0, 0))
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont()
        font.setPixelSize(14)
        p.setFont(font)
        for row, (bg, fg) in enumerate((("#31363b", "#fcfcfc"), ("#eff0f1", "#232629"))):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(0, row * 75, 540, 66, 10, 10)
            for i, (kind, text) in enumerate(labels):
                x = 24 + i * 176
                p.drawPixmap(x, row * 75 + 17, trayicon.render(kind, 32))
                p.setPen(QColor(fg))
                p.drawText(x + 44, row * 75 + 39, text)
                p.setPen(Qt.PenStyle.NoPen)
        p.end()
        img.save(str(out / "tray-icons.png"))
        print("saved tray-icons", flush=True)

    def record_route(frames=42):
        """The map animation as GIF frames: one loop of the packets, set frame by frame."""
        worldmap = win.findChild(QObject, "worldmap")
        worldmap.setProperty("freezePackets", True)
        frame_dir = out / "_frames"
        frame_dir.mkdir(exist_ok=True)
        for i in range(frames):
            # three packets each way, evenly spaced: a third of the trip repeats seamlessly
            worldmap.setProperty("packetPhase", i / frames / 3)
            win.grabWindow().save(str(frame_dir / f"{i:03d}.png"))
        worldmap.setProperty("freezePackets", False)
        print(f"saved {frames} frames", flush=True)

    readme_steps = [
        (300, tray_icons),
        (1200, lambda: shot("disconnected")),
        (100, lambda: backend.connectBest("DE", "", True)),
        (4800, lambda: shot("main-window")),
        (100, record_route),
        (300, lambda: sidebar().setProperty("openCode", "US")),
        (1600, lambda: shot("country-servers")),
        (100, lambda: sidebar().setProperty("openCode", "")),
        (300, lambda: win.findChild(QObject, "detailsDialog").open()),
        (4000, lambda: shot("connection-details")),
        (100, lambda: QMetaObject.invokeMethod(win.findChild(QObject, "detailsDialog"), "close")),
        (300, lambda: page("connection")),
        (500, lambda: combo_popup("open")),
        (600, lambda: shot("protocols")),
        (100, lambda: combo_popup("close")),
        (100, lambda: backend.runLeakTest()),
        (100, lambda: page("leak")),
        (2000, lambda: settings().findChild(QObject, "leakPage").setProperty("contentY", 150)),
        (300, lambda: shot("leak-test")),
        (100, lambda: backend.runSpeedTest()),
        (100, lambda: page("speed")),
        (8500, lambda: shot("speed-test")),
        (100, lambda: backend.setSetting("netShield", 2)),
        (100, lambda: backend.setAppConfig("netshieldStats", True)),
        (100, lambda: backend.setNetshieldNames(True)),
        (100, lambda: page("netshield")),
        (100, lambda: settings().findChild(QObject, "shieldPage").setProperty("period", "week")),
        (5000, lambda: shot("netshield")),
        (100, lambda: settings().findChild(QObject, "shieldPage").setProperty("contentY", 440)),
        (400, lambda: shot("blocked-addresses")),
        (100, lambda: page("history")),
        (700, lambda: shot("history")),
        (100, lambda: backend.setScript("drop", 'notify-send "VPN dropped" "$APVC_SERVER"')),
        (100, lambda: backend.setSetting("portForwarding", True)),
        (100, lambda: page("automation")),
        (600, lambda: shot("automation")),
        (100, lambda: backend.saveServerList({"name": "Close and fast", "icon": "go-home", "entries": ["DE", "NL", "CH", "AT"]})),
        (100, lambda: backend.saveServerList({"name": "Streaming", "icon": "media-playback-start", "entries": ["US", "UK", "JP#5"]})),
        (100, lambda: backend.addNetworkRule("wifi", "Home", "none", "")),
        (100, lambda: backend.addNetworkRule("mobile", "", "list", backend.serverLists[0]["id"])),
        (100, lambda: backend.addNetworkRule("ethernet", "", "disconnect", "")),
        (100, lambda: page("networks")),
        (600, lambda: shot("networks")),
        (100, lambda: backend.setSplitTunneling({"enabled": True, "apps": ["/usr/bin/ktorrent", "/usr/bin/thunderbird"]})),
        (100, lambda: page("split")),
        (800, lambda: shot("split-tunneling")),
        (100, close_settings),
        (300, lambda: sidebar().setProperty("tab", 3)),
        (700, lambda: shot("profiles")),
        (100, app.quit),
    ]
    if len(sys.argv) > 2 and sys.argv[2] == "readme":
        steps = readme_steps
    if len(sys.argv) > 2 and sys.argv[2] == "webrtc":
        steps = webrtc_steps
    if len(sys.argv) > 2 and sys.argv[2] == "proto":
        steps = proto_steps
    if len(sys.argv) > 2 and sys.argv[2] == "lang":
        steps = lang_steps
    if len(sys.argv) > 2 and sys.argv[2] == "new":
        steps = new_steps
    if len(sys.argv) > 2 and sys.argv[2] == "map":
        steps = map_steps
    if len(sys.argv) > 2 and sys.argv[2] == "reconnect":
        steps = reconnect_steps
    if len(sys.argv) > 2 and sys.argv[2] == "features":
        steps = features_steps
    # each step waits for the one before it, so a slow step (the GIF frames) shifts the rest
    def run_step(i=0):
        if i < len(steps):
            delay, fn = steps[i]
            QTimer.singleShot(delay, lambda: (fn(), run_step(i + 1)))
    run_step()
    app.aboutToQuit.connect(backend.shutdown)
    code = app.exec()
    # the QML engine goes first, while `backend` still exists for its bindings
    del engine
    if (out / "_frames").is_dir():
        build_gif(out / "_frames", out / "route.gif")
    return code


def build_gif(frame_dir: Path, target: Path, width=960, frame_ms=55):
    """Turns the recorded frames into a looping GIF with one shared palette (no flicker)."""
    import shutil
    from PIL import Image
    files = sorted(frame_dir.glob("*.png"))
    frames = []
    for f in files:
        im = Image.open(f).convert("RGB")
        frames.append(im.resize((width, round(im.height * width / im.width)), Image.LANCZOS))
    palette = frames[0].quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    gif = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    gif[0].save(target, save_all=True, append_images=gif[1:], duration=frame_ms, loop=0, optimize=False)
    shutil.rmtree(frame_dir)
    print(f"saved {target.name} ({target.stat().st_size // 1024} KB)", flush=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))  # optional 2nd argument: "reconnect"
