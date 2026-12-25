# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Advanced Client for Proton VPN: a Qt/QML front end for Proton VPN on Linux."""
import argparse
import logging
import os
import signal
import time
import sys
from collections import deque
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QSurfaceFormat, QAction, QWindow
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickImageProvider
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import i18n, memory, trayicon
from .backend import Backend
from .config import AppConfig
from .desktop import DBUS_NAME, DEMO_DBUS_NAME
from .i18n import tr
from .naming import APP_ID, APP_NAME
from .states import shown_state, state_label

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


def _menu_text(name: str) -> str:
    """A name for a menu entry, shown as it is. Qt turns the first & into the _ that marks the
    shortcut letter in the tray's D-Bus menu, where __ stands for a real _."""
    return name.replace("_", "__").replace("&", "&&", 1)


class Tray:
    """System tray icon with a native menu (shown by Plasma's system tray)."""

    MAX_ENTRIES = 6       # profiles or lists in the menu itself, the others go into a submenu

    def __init__(self, backend: Backend, window=None, missed=()):
        """missed: messages from before there was a tray, as (kind, text)."""
        self._backend = backend
        self._window = window
        self._tray = QSystemTrayIcon()
        self._menu = QMenu()
        # refilled by every refresh: QMenu.clear() does not free submenus
        self._pause_menu = QMenu(self._menu)
        self._more_profiles = QMenu(self._menu)
        self._more_lists = QMenu(self._menu)
        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_activated)
        backend.coverageChanged.connect(self.refresh)      # comes with every change of the status, too
        backend.favoritesChanged.connect(self.refresh)
        backend.appConfigChanged.connect(self.refresh)
        backend.countriesChanged.connect(self.refresh)
        backend.message.connect(self._on_message)
        self.refresh()
        self._tray.show()
        for kind, text in missed:
            self._on_message(kind, text)

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._backend.requestShowWindow()

    def _on_message(self, kind, text):
        # Drops and reconnects matter even when the window is closed to the tray.
        if kind != "info":
            # A minimised or covered window still counts as visible, an active one is in use.
            if self._window is None or not self._window.isActive():
                text = text.replace("<", "‹")     # read as markup: a Wi-Fi name must not become a link
                icon = (QSystemTrayIcon.MessageIcon.Warning if kind != "restored"
                        else QSystemTrayIcon.MessageIcon.Information)
                self._tray.showMessage("Advanced Client for Proton VPN", text, icon, 6000)

    def refresh(self):
        status = self._backend.status
        state, coverage = shown_state(status), self._backend.coverage
        self._tray.setIcon(trayicon.icon("on" if coverage == "full" else "off" if state in ("disconnected", "error")
                                         else "wait"))

        if state == "paused":
            label = tr("Pausiert bis {time}", time=time.strftime("%H:%M", time.localtime(status["pausedUntil"] / 1000)))
        else:
            label = state_label(state, coverage)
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
                pause = self._submenu(self._pause_menu, "media-playback-pause", tr("Pausieren"))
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

        self._add_group(tr("Profile"), self._backend.profiles, "bookmarks",
                        self._backend.connectProfile, self._more_profiles)
        self._add_group(tr("Serverlisten"), self._backend.serverLists, "view-list-details",
                        self._backend.connectList, self._more_lists)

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
                act = QAction(_menu_text(names[code]), m)
                if status.get("countryCode") == code and state == "connected":
                    act.setCheckable(True)
                    act.setChecked(True)
                act.triggered.connect(lambda _=False, c=code: self._backend.connectCountry(c))
                m.addAction(act)

        m.addSeparator()
        m.addAction(QIcon.fromTheme("window"), tr("Fenster öffnen"), self._backend.requestShowWindow)
        m.addAction(QIcon.fromTheme("application-exit"), tr("Beenden"), self._backend.requestQuit)

    def _submenu(self, menu, icon, text):
        menu.clear()
        menu.setIcon(QIcon.fromTheme(icon))
        menu.setTitle(text)
        self._menu.addMenu(menu)
        return menu

    def _add_group(self, title, items, icon, connect, more):
        """Profiles or server lists: the first ones in the menu itself, the others in the submenu `more`."""
        if not items:
            return
        menu = self._menu
        menu.addSeparator()
        menu.addAction(title).setEnabled(False)
        for i, item in enumerate(items):
            if i == self.MAX_ENTRIES:
                menu = self._submenu(more, "view-more-symbolic", tr("Weitere"))
            menu.addAction(QIcon.fromTheme(item.get("icon") or icon), _menu_text(item["name"]),
                           lambda item_id=item["id"]: connect(item_id))


class WindowWatcher(QObject):
    """Tells the interface whether its window can be seen. On Wayland a window that was minimised, or
    is on another desktop, still has the visibility "windowed": it is only no longer exposed."""

    def __init__(self, window, backend):
        super().__init__(window)
        self._window, self._backend = window, backend
        self._tidy = QTimer(self)       # once the closed window has let go of its pictures
        self._tidy.setSingleShot(True)
        self._tidy.setInterval(3000)
        self._tidy.timeout.connect(memory.give_back)
        window.installEventFilter(self)
        window.visibilityChanged.connect(self._look)
        self._look()

    def _look(self, *_):
        w = self._window
        shown = w.isExposed() and w.visibility() not in (QWindow.Visibility.Hidden, QWindow.Visibility.Minimized)
        self._backend.set_window_shown(shown)
        if shown:
            self._tidy.stop()
        else:
            self._tidy.start()

    def eventFilter(self, _window, event):
        if event.type() == QEvent.Type.Expose:
            self._look()
        return False


class LateTray(QObject):
    """At login the panel may come up after the app: looks for it for a while and
    keeps the messages of that time."""
    found = Signal()
    given_up = Signal()

    def __init__(self, backend, parent=None, interval_ms=1000, looks=30):
        super().__init__(parent)
        self.missed = deque(maxlen=10)
        self._backend = backend
        self._backend.message.connect(self._keep)
        self._looks = looks
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._look)
        self._timer.start()

    def _keep(self, kind, text):
        self.missed.append((kind, text))

    def _look(self):
        self._looks -= 1
        available = QSystemTrayIcon.isSystemTrayAvailable()
        if available or self._looks <= 0:
            self._timer.stop()
            self._backend.message.disconnect(self._keep)
            (self.found if available else self.given_up).emit()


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

    memory.set_up()

    fmt = QSurfaceFormat.defaultFormat()
    fmt.setSamples(4)   # smooth map edges and arcs
    QSurfaceFormat.setDefaultFormat(fmt)

    if args.demo:
        # `APVC_DBUS_NAME=io.github.apvc.Demo apvc status` talks to the demo
        os.environ.setdefault("APVC_DBUS_NAME", DEMO_DBUS_NAME)
    # one instance only (the demo counts separately): a second start shows the
    # running one's window and ends, before it touches settings or the VPN
    from . import single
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
            i18n.set_language(AppConfig().get("language"))
            single.notify(APP_NAME, tr("Die App läuft schon, antwortet aber nicht. Beende sie und starte sie neu."))
            return 1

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

    history = config = latency = netshield_log = None
    if args.demo:
        from .demo_service import DemoService
        from .history import demo_history
        service = DemoService()
        history = demo_history()         # demo sessions never touch your real history
        config = AppConfig(path=None)    # ... nor your real settings and recents
        from .latency import LatencyStore
        latency = LatencyStore(path=None)
        from .netshield_log import demo_log
        netshield_log = demo_log()
    else:
        from .proton_service import ProtonService
        service = ProtonService()

    backend = Backend(service, config=config, history=history, latency=latency, netshield_log=netshield_log)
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
    ctx.setContextProperty("startHidden", args.hidden)
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    if not engine.rootObjects():
        return 1

    window = engine.rootObjects()[0]
    # in the tray, the window keeps nothing on the graphics card and no copy of the map
    window.setPersistentSceneGraph(False)
    window.setPersistentGraphics(False)
    WindowWatcher(window, backend)
    trays = []      # kept alive

    def show_tray(missed=()):
        trays.append(Tray(backend, window, missed))
        ctx.setContextProperty("trayAvailable", True)

    if tray_ok:
        show_tray()
    else:
        late_tray = LateTray(backend, app)
        late_tray.found.connect(lambda: show_tray(late_tray.missed))
        if args.hidden:
            late_tray.given_up.connect(window.show)     # no tray on this desktop: don't run unseen

    # SIGTERM (logout, shutdown, kill) and SIGHUP end the app as cleanly as Ctrl+C,
    # so the running session reaches the history and the service is stopped. Queued, because
    # Qt ignores a quit() from before its event loop runs.
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: QTimer.singleShot(0, app.quit))
    # Python runs signal handlers only when the interpreter gets control, which
    # Qt's event loop does not give it by itself: wake it up once a second.
    wake = QTimer()
    wake.timeout.connect(lambda: None)
    wake.start(1000)
    backend.quitRequested.connect(app.quit)
    app.aboutToQuit.connect(backend.shutdown)
    service.start()
    backend.start_system_integration(shortcut=True)
    code = app.exec()
    # the QML engine goes first, while `backend` still exists for its bindings
    del engine
    return code


if __name__ == "__main__":
    sys.exit(main())
