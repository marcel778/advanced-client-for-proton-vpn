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
import os
import subprocess
import sys
import time

from . import i18n
from .desktop import DBUS_NAME, RUN_SCRIPT
from .i18n import N_, tr

PATH = "/Client"
IFACE = "io.github.apvc.Client"

NOT_RUNNING = 3

STATE_TEXT = {"connected": N_("Geschützt"), "connecting": N_("Verbinde …"), "disconnecting": N_("Trenne …"),
              "disconnected": N_("Nicht geschützt"), "error": N_("Fehler"), "paused": N_("Pausiert"),
              "reconnecting": N_("Unterbrochen, verbinde neu …")}

HELP = N_("""Befehle:
  status [--json | --short]   Zustand anzeigen (--short: eine Zeile, z. B. für ein Plasma-Widget)
  connect [ZIEL]              verbinden; ZIEL: de, Schweiz, CH#4, profil:NAME, liste:NAME
                              (ohne Ziel: schnellster Server)
  disconnect                  trennen
  toggle                      verbinden oder trennen
  pause [MINUTEN]             trennen und nach MINUTEN (Standard 15) wieder verbinden
  resume                      Pause beenden und wieder verbinden
  rotate                      neue IP: anderer Server im selben Land
  profiles | lists | countries  Profile, eigene Serverlisten, Länder auflisten
  show                        Fenster öffnen
  start                       die App im Hintergrund starten, falls sie nicht läuft
  watch                       Zustandsänderungen fortlaufend ausgeben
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


class NotRunning(Exception):
    pass


class AppError(Exception):
    pass


def _bus():
    """The session bus; without one (e.g. over ssh) the app cannot be running here."""
    from gi.repository import Gio, GLib
    try:
        return Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        raise NotRunning() from None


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
        message = exc.message
        if "GDBus.Error:" in message:
            message = message.split(":", 2)[-1].strip()
        raise AppError(message) from None
    values = reply.unpack() if reply is not None else ()
    return values[0] if values else None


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
    text = tr(STATE_TEXT[state]) if state in STATE_TEXT else state
    where = " · ".join(x for x in (st.get("countryName"), st.get("server")) if x)
    if short:
        if state == "paused":
            return tr("VPN pausiert bis {time}", time=time.strftime('%H:%M', time.localtime(st['pausedUntil'])))
        if state == "connected":
            return f"VPN {where}" + (f" · {st['ip']}" if st.get("ip") else "")
        return tr("VPN {state}", state=text.lower()) + (f" · {where}" if where and state != "disconnected" else "")
    lines = [text + (f" · {where}" if where and state != "disconnected" else "")]
    if not st.get("ready"):
        lines.append(tr("Die App ist noch nicht bereit oder nicht angemeldet."))
    if state == "connected":
        details = [f"IP {st['ip']}" if st.get("ip") else "", st.get("protocol", ""),
                   tr("seit {duration}", duration=_since(st['since'])) if st.get("since") else "",
                   tr("Auslastung {load} %", load=st['load']) if st.get("load", -1) >= 0 else ""]
        lines.append("  ".join(d for d in details if d))
        lines.append(f"↓ {_rate(st.get('rxRate', 0))}  ↑ {_rate(st.get('txRate', 0))}"
                     + ("  " + tr("Port {port}", port=st['forwardedPort']) if st.get("forwardedPort") else ""))
    elif state == "paused":
        lines.append(tr("Verbindet um {time} wieder.", time=time.strftime('%H:%M', time.localtime(st['pausedUntil']))))
    elif st.get("error"):
        lines.append(st["error"])
    return "\n".join(lines)


def start_app(wait=20) -> bool:
    if running():
        return True
    subprocess.Popen([str(RUN_SCRIPT), "--hidden"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    end = time.time() + wait
    while time.time() < end:
        time.sleep(0.5)
        if running():
            return True
    return False


def watch(as_json=False):
    from gi.repository import Gio, GLib
    bus = _bus()
    loop = GLib.MainLoop()

    def on_signal(_conn, _sender, _path, _iface, _signal, params):
        st = json.loads(params.unpack()[0])
        print(json.dumps(st, ensure_ascii=False) if as_json else
              time.strftime("%H:%M:%S ") + format_status(st, short=True), flush=True)

    bus.signal_subscribe(DBUS_NAME, IFACE, "StatusChanged", PATH, None, Gio.DBusSignalFlags.NONE, on_signal)
    try:
        loop.run()
    except KeyboardInterrupt:
        pass


def main(argv=None) -> int:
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
            st = json.loads(call("Status"))
            print(json.dumps(st, ensure_ascii=False, indent=2) if opts.json else format_status(st, opts.short))
        elif cmd == "connect":
            print(call("Connect", "(s)", " ".join(opts.args)))
        elif cmd in ("disconnect", "toggle", "resume", "rotate"):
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
            items = json.loads(call(cmd.capitalize()))
            if opts.json:
                print(json.dumps(items, ensure_ascii=False, indent=2))
            for item in [] if opts.json else items:
                if cmd == "countries":
                    print(f"{item['code']:3} {item['name']}" + (" " + tr("(gesperrt)") if item["locked"] else
                                                                 f"  {item['load']} %" if item["load"] >= 0 else ""))
                elif cmd == "lists":
                    print(f"{item['name']}: {', '.join(item['entries'])}")
                else:
                    print(item["name"])
        elif cmd == "show":
            call("ShowWindow")
        elif cmd == "start":
            if not start_app():
                print(tr("Die App hat sich nicht gemeldet."), file=sys.stderr)
                return 1
            print(tr("Die App läuft."))
        elif cmd == "watch":
            if not running():
                raise NotRunning()
            watch(opts.json)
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
                     script=RUN_SCRIPT), file=sys.stderr)
        return NOT_RUNNING
    except AppError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ImportError:
        print(tr("Für apvc fehlt python3-gi (sudo apt install python3-gi)."), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
