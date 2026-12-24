# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
apvc: controls the running Advanced Client for Proton VPN from the terminal,
scripts or a Plasma widget (through its D-Bus interface).

Kept free of Qt, so it starts fast.
"""
import argparse
import json
import logging
import shlex
import signal
import subprocess
import sys
import time

from . import i18n
from .desktop import DBUS_NAME, DEMO_DBUS_NAME, RUN_SCRIPT
from .i18n import N_, tr
from .naming import visible
from .routes import DIVERTED_ADVICE
from .states import state_label

PATH = "/Client"
IFACE = "io.github.apvc.Client"

NOT_RUNNING = 3
CONNECT_TIMEOUT = 60      # seconds; longer than one attempt of Proton's library takes

HELP = N_("""Befehle:
  status [--json | --short]   Zustand anzeigen (--short: eine Zeile, z. B. für ein Plasma-Widget)
  connect [ZIEL]              verbinden und warten, bis das VPN steht (höchstens 60 Sekunden)
                              ZIEL: de, Schweiz, CH#4, profil:NAME, liste:NAME
                              (ohne Ziel: schnellster Server)
  disconnect                  trennen
  toggle                      verbinden oder trennen
  pause [MINUTEN]             trennen und nach MINUTEN (Standard 15) wieder verbinden
  resume                      Pause beenden und wieder verbinden
  rotate                      neue IP: anderer Server im selben Land
  profiles | lists | countries  Profile, eigene Serverlisten, Länder auflisten
  show                        Fenster öffnen
  start                       die App im Hintergrund starten, falls sie nicht läuft
  watch                       Zustand und jede Änderung ausgeben, bis die App endet

Rückgabewert: 0 geklappt, 1 fehlgeschlagen oder abgelehnt, 2 falsche Eingabe, 3 App läuft nicht
""")


def set_language():
    """The CLI speaks the app's language, read from its settings file."""
    i18n.log.setLevel(logging.ERROR)   # a missing catalog only means German: no warning in the terminal
    try:
        from .config import AppConfig
        code = AppConfig().get("language")
    except Exception:  # pylint: disable=broad-except
        code = i18n.DEFAULT
    return i18n.set_language(code)


def _run_command() -> list:
    """The demo has a D-Bus name of its own; the real client must not run under it."""
    return [str(RUN_SCRIPT)] + (["--demo"] if DBUS_NAME == DEMO_DBUS_NAME else [])


class NotRunning(Exception):
    pass


class AppError(Exception):
    pass


def _clean(value):
    """value from the app, fit for a terminal: Proton's servers choose names and messages in it."""
    if isinstance(value, str):
        return visible(value.replace("\n", " "))
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    return value


def _loads(text: str):
    return _clean(json.loads(text))


def _end_quietly():
    """Ctrl+C and the end of a reader such as `head` end apvc without a word, also in the middle of a call."""
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:     # else ignored: in the background of a script
        signal.signal(signal.SIGINT, signal.SIG_DFL)


def _bus():
    """The session bus; without one (e.g. over ssh) the app cannot be running here."""
    from gi.repository import Gio, GLib
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        raise NotRunning() from None
    _end_quietly()        # once more: GIO's sockets ignore SIGPIPE
    return bus


def running(bus=None) -> bool:
    from gi.repository import Gio, GLib
    try:
        bus = bus or _bus()
    except NotRunning:
        return False
    try:
        reply = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                              "NameHasOwner", GLib.Variant("(s)", (DBUS_NAME,)), None,
                              Gio.DBusCallFlags.NONE, 2000, None)
    except GLib.Error:
        return False
    return bool(reply.unpack()[0])


def call(method, signature=None, *args, timeout=10000):
    from gi.repository import Gio, GLib
    bus = _bus()
    if not running(bus):
        raise NotRunning()
    try:
        reply = bus.call_sync(DBUS_NAME, PATH, IFACE, method,
                              GLib.Variant(signature, args) if signature else None,
                              None, Gio.DBusCallFlags.NONE, timeout, None)
    except GLib.Error as exc:
        if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
            raise AppError(tr("Die App läuft, antwortet aber nicht.")) from None
        message = exc.message
        if "GDBus.Error:" in message:
            message = message.split(":", 2)[-1].strip()
        raise AppError(_clean(message)) from None
    values = reply.unpack() if reply is not None else ()
    return _clean(values[0]) if values else None


def call_and_wait(method, signature=None, *args) -> int:
    """connect, resume and rotate: the app answers at once, but until the VPN is up the next
    command of a script would go out without it. Returns the exit code, 0 when it is up."""
    from gi.repository import Gio, GLib
    bus = _bus()
    loop = GLib.MainLoop()
    target = None       # the server the app connects to, once it has begun
    state = reason = ""
    up = False

    def on_signal(_conn, _sender, _path, _iface, name, params):
        nonlocal target, state, reason, up
        value = params.unpack()[0]
        if name == "ErrorMessage":
            reason = _clean(value)
            if state not in ("connecting", "reconnecting"):
                loop.quit()
        elif name == "StatusChanged":
            st = _loads(value)
            if st["state"] == "connecting":
                target = st["server"]
            if target is None:
                return              # still about the connection before
            state = st["state"]
            if state == "connected" and st["server"] == target:
                up = True
                loop.quit()
            elif state in ("error", "disconnected"):
                reason = st.get("error") or reason
                # without a reason yet, its message follows right behind
                GLib.timeout_add(0 if reason else 500, loop.quit)
            elif state == "paused":     # by the user, meanwhile
                reason = ""
                loop.quit()

    bus.signal_subscribe(DBUS_NAME, IFACE, None, PATH, None, Gio.DBusSignalFlags.NONE, on_signal)
    print(call(method, signature, *args), flush=True)
    Gio.bus_watch_name_on_connection(bus, DBUS_NAME, Gio.BusNameWatcherFlags.NONE, None, lambda *_: loop.quit())
    GLib.timeout_add_seconds(CONNECT_TIMEOUT, loop.quit)
    # nothing begins when the app is already connected to this server
    GLib.timeout_add_seconds(10, lambda: loop.quit() if target is None else None)
    loop.run()
    st = _loads(call("Status"))
    up = up or (target is None and not reason and st["state"] == "connected")
    print(format_status(st, short=True) + (f": {reason}" if reason and not up else ""),
          file=sys.stdout if up else sys.stderr)
    return 0 if up else 1


def _since(seconds: int) -> str:
    s = max(0, int(time.time()) - seconds)
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def _rate(bps: float) -> str:
    if bps >= 1048576:
        text = f"{bps / 1048576:.1f} MB/s"
        return text if i18n.language() == "en" else text.replace(".", ",")
    return f"{bps / 1024:.0f} KB/s"


def format_status(st: dict, short=False) -> str:
    state = st["state"]
    # an app started before an update does not send "coverage" yet
    coverage = st.get("coverage", "full" if state == "connected" else "")
    text = state_label(state, coverage)
    where = " · ".join(x for x in (st.get("countryName"), st.get("server")) if x)
    if short:
        if state == "paused":
            return tr("VPN pausiert bis {time}", time=time.strftime('%H:%M', time.localtime(st['pausedUntil'])))
        if coverage == "full":
            return f"VPN {where}" + (f" · {st['ip']}" if st.get("ip") else "")
        return tr("VPN: {state}", state=text) + (f" · {where}" if where and state != "disconnected" else "")
    lines = [text + (f" · {where}" if where and state != "disconnected" else "")]
    if not st.get("ready"):
        lines.append(tr("Die App ist noch nicht bereit oder nicht angemeldet."))
    if state == "connected":
        ip = st.get("ip", "")
        details = [ip and (tr("IP laut Server") if st.get("ipFromServer") else "IP") + f" {ip}", st.get("protocol", ""),
                   tr("seit {duration}", duration=_since(st['since'])) if st.get("since") else "",
                   tr("Auslastung {load} %", load=st['load']) if st.get("load", -1) >= 0 else ""]
        lines.append("  ".join(d for d in details if d))
        lines.append(f"↓ {_rate(st.get('rxRate', 0))}  ↑ {_rate(st.get('txRate', 0))}"
                     + ("  " + tr("Port {port}", port=st['forwardedPort']) if st.get("forwardedPort") else ""))
        if coverage == "diverted":
            lines.append(tr(DIVERTED_ADVICE))
    elif state == "paused":
        lines.append(tr("Verbindet um {time} wieder.", time=time.strftime('%H:%M', time.localtime(st['pausedUntil']))))
    elif st.get("error"):
        lines.append(st["error"])
    return "\n".join(lines)


def _phase() -> str:
    """How far the app is: "" (not running), "ready", "login", "loading", ..."""
    try:
        st = _loads(call("Status"))
    except NotRunning:
        return ""
    return "ready" if st["ready"] else st.get("phase") or "starting"


def start_app(wait=20) -> str:
    """Starts the app if it is not running and waits until it is ready, needs a sign-in
    or has failed. Returns the phase it has reached, see _phase()."""
    app = None
    phase = _phase()
    if not phase:
        app = subprocess.Popen([*_run_command(), "--hidden"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    end = time.monotonic() + wait
    while phase not in ("ready", "login", "twofa", "error") and time.monotonic() < end:
        if app is not None and app.poll():      # it ended with an error
            break
        time.sleep(0.3)
        phase = _phase()
    return phase


def watch(as_json=False) -> int:
    """Prints the state and every change of it. Ends with the app, or when nobody reads
    the output any more. Returns the exit code."""
    from gi.repository import Gio, GLib
    bus = _bus()
    loop = GLib.MainLoop()

    def show(st, text):
        print(json.dumps(st, ensure_ascii=False) if as_json else time.strftime("%H:%M:%S ") + text, flush=True)

    def on_signal(_conn, _sender, _path, _iface, _signal, params):
        st = _loads(params.unpack()[0])
        show(st, format_status(st, short=True))

    def vanished(*_args):
        show({"state": "notRunning"}, tr("VPN-App läuft nicht"))
        loop.quit()

    bus.signal_subscribe(DBUS_NAME, IFACE, "StatusChanged", PATH, None, Gio.DBusSignalFlags.NONE, on_signal)
    st = _loads(call("Status"))
    show(st, format_status(st, short=True))
    Gio.bus_watch_name_on_connection(bus, DBUS_NAME, Gio.BusNameWatcherFlags.NONE, None, vanished)
    GLib.io_add_watch(sys.stdout.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.ERR | GLib.IOCondition.HUP,
                      lambda *_: loop.quit())
    loop.run()
    return NOT_RUNNING


def main(argv=None) -> int:
    _end_quietly()
    set_language()
    parser = argparse.ArgumentParser(prog="apvc", description=tr("Steuert Advanced Client for Proton VPN."),
                                     epilog=tr(HELP), formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="status")
    parser.add_argument("args", nargs="*")
    parser.add_argument("--json", action="store_true", help=tr("Ausgabe als JSON"))
    parser.add_argument("--short", action="store_true", help=tr("eine Zeile"))
    opts = parser.parse_args(argv)
    cmd = opts.command.lower()
    aliases = {"verbinden": "connect", "c": "connect", "trennen": "disconnect", "d": "disconnect",
               "fortsetzen": "resume", "pausieren": "pause", "neu": "rotate", "profile": "profiles",
               "listen": "lists", "laender": "countries", "länder": "countries", "s": "status"}
    cmd = aliases.get(cmd, cmd)
    try:
        if cmd == "status":
            st = _loads(call("Status"))
            print(json.dumps(st, ensure_ascii=False, indent=2) if opts.json else format_status(st, opts.short))
        elif cmd == "connect":
            return call_and_wait("Connect", "(s)", " ".join(opts.args))
        elif cmd in ("resume", "rotate"):
            return call_and_wait(cmd.capitalize())
        elif cmd in ("disconnect", "toggle"):
            print(call(cmd.capitalize()))
        elif cmd == "pause":
            try:
                minutes = int(opts.args[0]) if opts.args else 15
            except ValueError:
                minutes = 0     # "15m", "zehn": the message below says what is meant
            if not 1 <= minutes <= 1440:
                print(tr("Minuten: 1 bis 1440."), file=sys.stderr)
                return 2
            print(call("Pause", "(u)", minutes))
        elif cmd in ("profiles", "lists", "countries"):
            items = _loads(call(cmd.capitalize()))
            if opts.json:
                print(json.dumps(items, ensure_ascii=False, indent=2))
            for item in [] if opts.json else items:
                if cmd == "countries":
                    # an app started before an update does not send "maintenance" yet
                    state = (f" ({tr('In Wartung')})" if item.get("maintenance") else " " + tr("(gesperrt)") if item["locked"]
                             else f"  {item['load']} %" if item["load"] >= 0 else "")
                    print(f"{item['code']:3} {item['name']}{state}")
                elif cmd == "lists":
                    print(f"{item['name']}: {', '.join(item['entries'])}")
                else:
                    print(item["name"])
        elif cmd == "show":
            call("ShowWindow")
        elif cmd == "start":
            phase = start_app()
            if phase != "ready":
                print(tr("Nicht angemeldet. Melde dich im Fenster an.") if phase in ("login", "twofa") else
                      tr("Die App konnte nicht starten. Öffne das Fenster und versuch es erneut.")
                      if phase == "error" else
                      tr("Die App ist noch nicht bereit.") if phase else
                      tr("Die App hat sich nicht gemeldet. Den Grund zeigt {script} --debug.",
                         script=shlex.join(_run_command())),
                      file=sys.stderr)
                return 1
            print(tr("Die App läuft."))
        elif cmd == "watch":
            return watch(opts.json)
        elif cmd in ("help", "hilfe"):
            parser.print_help()
        else:
            print(tr("Unbekannter Befehl „{command}“.", command=opts.command) + "\n\n" + tr(HELP), file=sys.stderr)
            return 2
    except NotRunning:
        if opts.short and cmd == "status":
            print(tr("VPN-App läuft nicht"))
        else:
            print(tr("Advanced Client for Proton VPN läuft nicht. Starte es mit „apvc start“ oder {script}.",
                     script=shlex.join(_run_command())), file=sys.stderr)
        return NOT_RUNNING
    except AppError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ImportError:
        print(tr("Für apvc fehlt PyGObject. Das Paket heißt python3-gi (Debian, Ubuntu), "
                 "python3-gobject (Fedora) oder python-gobject (Arch)."), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
