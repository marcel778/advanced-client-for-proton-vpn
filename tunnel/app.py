# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Advanced Client for Proton VPN: a Qt/QML front end for Proton VPN on Linux."""
import argparse
import logging
import os
import signal
import time
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QSurfaceFormat, QAction
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickImageProvider
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import trayicon
from .backend import Backend
from .i18n import tr, N_

QML_DIR = Path(__file__).parent / "qml"


def tinted_icon(name: str, color: str, size: int) -> QPixmap:
    pixmap = QIcon.fromTheme(name).pixmap(QSize(size, size))
    if pixmap.isNull() or not color:
        return pixmap
    painter = QPainter(pixmap)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), QColor(color))
    painter.end()
    return pixmap


class IconProvider(QQuickImageProvider):
    """image://icon/<theme-icon-name>?<color>"""

    def __init__(self):
        super().__init__(QQuickImageProvider.ImageType.Pixmap)

    def requestPixmap(self, icon_id, size, requested_size):  # noqa: N802 (Qt API)
        from urllib.parse import unquote
        name, _, color = icon_id.partition("?")
        px = max(requested_size.width(), requested_size.height(), 16) if requested_size.isValid() else 32
        pixmap = tinted_icon(name, unquote(color), px)
        if pixmap.isNull():
            pixmap = QPixmap(px, px)
            pixmap.fill(Qt.transparent)
        return pixmap


class AppIconProvider(QQuickImageProvider):
    """image://appicon/<theme icon name or absolute file path>, untinted."""

    def __init__(self):
        super().__init__(QQuickImageProvider.ImageType.Pixmap)

    def requestPixmap(self, icon_id, size, requested_size):  # noqa: N802 (Qt API)
        from urllib.parse import unquote
        name = unquote(icon_id)
        px = max(requested_size.width(), requested_size.height(), 16) if requested_size.isValid() else 32
        icon = QIcon(name) if name.startswith("/") else QIcon.fromTheme(name)
        pixmap = icon.pixmap(QSize(px, px))
        if pixmap.isNull():
            pixmap = QIcon.fromTheme("application-x-executable").pixmap(QSize(px, px))
        return pixmap


def register_image_providers(engine):
    engine.addImageProvider("icon", IconProvider())
    engine.addImageProvider("appicon", AppIconProvider())


class Tray:
    """System tray icon with a native menu (shown by Plasma's system tray)."""

    STATE_LABEL = {
        "connected": N_("Geschützt"), "connecting": N_("Verbinde …"), "disconnecting": N_("Trenne …"),
        "error": N_("Fehler"), "disconnected": N_("Nicht geschützt"),
        "reconnecting": N_("Unterbrochen, verbinde neu …"), "paused": N_("Pausiert"),
    }

    def __init__(self, backend: Backend, app: QApplication, window=None):
        self._backend = backend
        self._app = app
        self._window = window
        self._tray = QSystemTrayIcon()
        self._menu = QMenu()
        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_activated)
        backend.statusChanged.connect(self.refresh)
        backend.favoritesChanged.connect(self.refresh)
        backend.appConfigChanged.connect(self.refresh)
        backend.countriesChanged.connect(self.refresh)
        backend.wifiChanged.connect(self.refresh)
        backend.message.connect(self._on_message)
        self.refresh()
        self._tray.show()

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._backend.requestShowWindow()

    def _on_message(self, kind, text):
        # Drops and reconnects matter even when the window is closed to the tray.
        if kind in ("warning", "error", "wifi") or text == tr("Verbindung wiederhergestellt."):
            if self._window is None or not self._window.isVisible():
                icon = (QSystemTrayIcon.MessageIcon.Warning if kind != "info"
                        else QSystemTrayIcon.MessageIcon.Information)
                self._tray.showMessage("Advanced Client for Proton VPN", text, icon, 6000)

    def refresh(self):
        status = self._backend.status
        state = status["state"]
        retrying = state == "error" and status.get("reconnectAt", 0) > 0
        paused_until = status.get("pausedUntil", 0)
        if retrying:
            state = "reconnecting"
        elif paused_until and state == "disconnected":
            state = "paused"
        kind = {"connected": "on", "connecting": "wait", "reconnecting": "wait",
                "disconnecting": "wait", "paused": "wait"}.get(state, "off")
        self._tray.setIcon(trayicon.icon(kind))

        if state == "paused":
            label = tr("Pausiert bis {time}", time=time.strftime("%H:%M", time.localtime(paused_until / 1000)))
        else:
            label = tr(self.STATE_LABEL[state]) if state in self.STATE_LABEL else state
        if state in ("connected", "connecting", "reconnecting") and status.get("server"):
            label += f" · {status['server']}"
        self._tray.setToolTip(f"Advanced Client for Proton VPN – {label}")

        m = self._menu
        m.clear()
        head = m.addAction(label)
        head.setEnabled(False)
        m.addSeparator()

        if state == "reconnecting":
            m.addAction(QIcon.fromTheme("view-refresh"), tr("Jetzt erneut versuchen"), self._backend.retryNow)
            m.addAction(QIcon.fromTheme("network-disconnect"), tr("Abbrechen"), self._backend.disconnect)
        elif state == "paused":
            m.addAction(QIcon.fromTheme("media-playback-start"), tr("Jetzt fortsetzen"), self._backend.resume)
            m.addAction(QIcon.fromTheme("network-disconnect"), tr("Pause beenden, getrennt bleiben"),
                        self._backend.endPause)
        elif state in ("connected", "connecting"):
            m.addAction(QIcon.fromTheme("network-disconnect"), tr("Trennen"), self._backend.disconnect)
            if state == "connected":
                pause = m.addMenu(QIcon.fromTheme("media-playback-pause"), tr("Pausieren"))
                for minutes in (5, 15, 60):
                    pause.addAction(tr("{n} Minuten", n=minutes) if minutes < 60 else tr("1 Stunde"),
                                    lambda m_=minutes: self._backend.pause(m_))
                m.addAction(QIcon.fromTheme("view-refresh"), tr("Neue IP-Adresse"), self._backend.rotateNow)
        else:
            m.addAction(QIcon.fromTheme("network-connect"), tr("Schnell verbinden"), self._backend.quickConnect)
            if state == "error":
                # Proton keeps the kill switch up after a failed connection;
                # disconnecting is the way to lift it.
                m.addAction(QIcon.fromTheme("network-disconnect"), tr("Trennen"), self._backend.disconnect)

        profiles = self._backend.profiles
        if profiles:
            m.addSeparator()
            title = m.addAction(tr("Profile"))
            title.setEnabled(False)
            for profile in profiles[:6]:
                act = QAction(QIcon.fromTheme(profile.get("icon") or "bookmarks"), profile["name"], m)
                act.triggered.connect(lambda _=False, pid=profile["id"]: self._backend.connectProfile(pid))
                m.addAction(act)

        lists = self._backend.serverLists
        if lists:
            m.addSeparator()
            title = m.addAction(tr("Serverlisten"))
            title.setEnabled(False)
            for item in lists[:6]:
                act = QAction(QIcon.fromTheme(item.get("icon") or "view-list-details"), item["name"], m)
                act.triggered.connect(lambda _=False, lid=item["id"]: self._backend.connectList(lid))
                m.addAction(act)

        names = {c["code"]: c["name"] for c in self._backend.countries}
        codes = []
        for code in list(self._backend.favorites) + list(self._backend.appConfig.get("recents") or []):
            if code in names and code not in codes:
                codes.append(code)
        if codes:
            m.addSeparator()
            title = m.addAction(tr("Favoriten und zuletzt genutzt"))
            title.setEnabled(False)
            for code in codes[:8]:
                act = QAction(f"{names[code]}", m)
                if status.get("countryCode") == code and state == "connected":
                    act.setCheckable(True)
                    act.setChecked(True)
                act.triggered.connect(lambda _=False, c=code: self._backend.connectCountry(c))
                m.addAction(act)

        m.addSeparator()
        m.addAction(QIcon.fromTheme("window"), tr("Fenster öffnen"), self._backend.requestShowWindow)
        m.addAction(QIcon.fromTheme("application-exit"), tr("Beenden"), self._app.quit)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="advanced-client-for-proton-vpn", description="Unofficial Qt/QML desktop client for Proton VPN")
    parser.add_argument("--demo", action="store_true", help="made-up servers, connects nothing")
    parser.add_argument("--hidden", action="store_true", help="start in the system tray only")
    parser.add_argument("--debug", action="store_true", help="verbose log on the terminal")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.WARNING,
                        format="%(asctime)s %(name)s %(levelname)s: %(message)s")
    from . import diagnostics
    diagnostics.install(args.debug)   # keeps recent log lines for the Diagnose page

    fmt = QSurfaceFormat.defaultFormat()
    fmt.setSamples(4)   # smooth map edges and arcs
    QSurfaceFormat.setDefaultFormat(fmt)

    if args.demo:
        # `APVC_DBUS_NAME=io.github.apvc.Demo apvc status` talks to the demo
        os.environ.setdefault("APVC_DBUS_NAME", "io.github.apvc.Demo")
    # one instance only (the demo counts separately): a second start shows the
    # running one's window and ends, before it touches settings or the VPN
    from . import single
    from .desktop import DBUS_NAME
    bus_name = os.environ.get("APVC_DBUS_NAME", DBUS_NAME)
    instance_lock = single.acquire(bus_name)  # held until the process ends
    if instance_lock is None or single.name_taken(bus_name):
        # --hidden (e.g. autostart) only waits in case the other one is quitting
        outcome, instance_lock = single.hand_over(bus_name, show=not args.hidden, lock=instance_lock)
        if outcome == "shown":
            print("Already running: showed its window.", file=sys.stderr)
            return 0
        if outcome == "running":
            return 0
        if outcome == "failed":
            print("Already running, but it does not answer on D-Bus.", file=sys.stderr)
            return 1

    from .naming import APP_ID, APP_NAME
    QApplication.setApplicationName(APP_ID)
    QApplication.setApplicationDisplayName(APP_NAME)
    QApplication.setOrganizationName(APP_ID)
    QApplication.setDesktopFileName(APP_ID)
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    QQuickStyle.setStyle("Basic")

    if QIcon.themeName() in ("", "hicolor"):
        QIcon.setThemeSearchPaths(QIcon.themeSearchPaths() + ["/usr/share/icons"])
        QIcon.setThemeName("breeze-dark")
    QIcon.setFallbackThemeName("breeze")
    app.setWindowIcon(QIcon.fromTheme("network-vpn"))

    history = config = latency = None
    if args.demo:
        from .config import AppConfig
        from .demo_service import DemoService
        from .history import demo_history
        service = DemoService()
        history = demo_history()         # demo sessions never touch your real history
        config = AppConfig(path=None)    # ... nor your real settings and recents
        from .latency import LatencyStore
        latency = LatencyStore(path=None)
    else:
        from .proton_service import ProtonService
        service = ProtonService()

    backend = Backend(service, config=config, history=history, latency=latency)
    from . import i18n
    backend.apply_language()
    translator = i18n.qt_translator()
    app.installTranslator(translator)
    tray_ok = QSystemTrayIcon.isSystemTrayAvailable()

    engine = QQmlApplicationEngine()
    engine.setUiLanguage(i18n.locale_name())   # Qt.locale(Qt.uiLanguage) in QML follows it

    def retranslate():
        engine.setUiLanguage(i18n.locale_name())
        engine.retranslate()
    backend.languageChanged.connect(retranslate)
    register_image_providers(engine)
    ctx = engine.rootContext()
    ctx.setContextProperty("backend", backend)
    ctx.setContextProperty("trayAvailable", tray_ok)
    ctx.setContextProperty("startHidden", bool(args.hidden and tray_ok))
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    if not engine.rootObjects():
        return 1

    tray = Tray(backend, app, engine.rootObjects()[0]) if tray_ok else None  # noqa: F841 (kept alive)

    # SIGTERM (logout, shutdown, kill) and SIGHUP end the app as cleanly as Ctrl+C,
    # so the running session reaches the history and the service is stopped.
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: app.quit())
    # Python runs signal handlers only when the interpreter gets control, which
    # Qt's event loop does not give it by itself: wake it up once a second.
    wake = QTimer()
    wake.timeout.connect(lambda: None)
    wake.start(1000)
    app.aboutToQuit.connect(backend.shutdown)
    service.start()
    backend.start_system_integration(shortcut=True)
    code = app.exec()
    # the QML engine goes first, while `backend` still exists for its bindings
    del engine
    return code


if __name__ == "__main__":
    sys.exit(main())
