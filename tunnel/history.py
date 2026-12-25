# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Connection history: one entry per VPN session, kept as JSON in
~/.local/share/advanced-client-for-proton-vpn/history.json (XDG_DATA_HOME is honoured).
"""
import json
import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .files import damaged_name, number, read_json, set_aside, write_private
from .i18n import tr
from .naming import APP_ID, xdg_dir

DATA_DIR = xdg_dir("XDG_DATA_HOME", ".local", "share") / APP_ID
HISTORY_FILE = DATA_DIR / "history.json"
SPEED_FILE = DATA_DIR / "speedtests.json"
MAX_ENTRIES = 1500         # 14 days with a new server every 15 minutes are 1344
MAX_SPEEDTESTS = 100
MAX_TIME = 1e11            # epoch seconds: far in the future, and still a date Python can handle
CHECKPOINT_SECONDS = 600   # how often a running session is written to disk (with all others)

log = logging.getLogger(__name__)


def _uptime() -> float:
    """Seconds since the computer started, standby included. Unlike time.time()
    this clock never jumps when the time of day is corrected."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def booted_at() -> float:
    """When the computer started (epoch s). Moves only when the time of day is corrected."""
    return time.time() - _uptime()


def weekday(day: date) -> str:
    return [tr("Mo"), tr("Di"), tr("Mi"), tr("Do"), tr("Fr"), tr("Sa"), tr("So")][day.weekday()]


def _clean_entry(e):
    """A stored entry with every field summary() relies on, or None if unusable."""
    if not isinstance(e, dict):
        return None
    start, end = number(e.get("start"), -1), number(e.get("end"), -1)
    if not 0 <= start <= end < MAX_TIME:
        return None
    return {"start": start, "end": end,
            "server": str(e.get("server") or ""), "country": str(e.get("country") or ""),
            "countryName": str(e.get("countryName") or ""), "protocol": str(e.get("protocol") or ""),
            "rx": int(number(e.get("rx"), 0)), "tx": int(number(e.get("tx"), 0))}


class History:
    def __init__(self, path: Path = HISTORY_FILE):
        """path=None keeps the history in memory only (demo mode)."""
        self._path = path
        self._entries = []
        self._open = None      # running session
        self._saved_at = 0.0
        self.damaged = []      # where files that could not be read were kept
        self._speed_path = path.with_name(SPEED_FILE.name) if path else None
        stored = self._load(path)
        self._entries = [c for c in map(_clean_entry, stored) if c is not None][-MAX_ENTRIES:]
        # the session that may go on, see resume(): here one that was running when the last run of the app ended
        self._last = (self._entries[-1] if stored and _clean_entry(stored[-1]) is not None
                      and stored[-1].get("running") is True else None)
        self._speedtests = [t for t in self._load(self._speed_path)
                            if isinstance(t, dict) and 0 <= number(t.get("time"), -1) < MAX_TIME][-MAX_SPEEDTESTS:]

    @property
    def folder(self):
        """Where the app keeps such data; None if in memory only."""
        return self._path.parent if self._path else None

    def _load(self, path: Path) -> list:
        if path is None:
            return []
        try:
            return read_json(path, list) or []
        except ValueError as exc:
            log.warning("Starting without older entries: %s", exc)
            try:
                self.damaged.append(set_aside(path))
            except OSError as err:
                log.warning("Could not keep the damaged file: %s", err)
            return []

    # ---------- speed tests ----------
    def add_speedtest(self, result: dict):
        """result: {"time" (epoch s), "down", "up", "ping", "server", "country", "protocol", "vpn"}"""
        self._speedtests = (self._speedtests + [dict(result)])[-MAX_SPEEDTESTS:]
        if self._speed_path is None:
            return
        try:
            write_private(self._speed_path, json.dumps(self._speedtests))
        except OSError as exc:
            log.warning("Could not save the speed test: %s", exc)

    def speedtests(self, count: int = 10) -> list:
        """The latest results, newest first, with time in epoch ms for QML."""
        return [{**t, "time": int(t["time"] * 1000)} for t in reversed(self._speedtests[-count:])]

    # ---------- recording ----------
    def begin(self, server: str, country: str, country_name: str, protocol: str):
        self.end()
        self._last = None
        self._open = {"start": time.time(), "_since": _uptime(), "end": None, "server": server,
                      "country": country, "countryName": country_name, "protocol": protocol, "rx": 0, "tx": 0}

    def resume(self, server: str) -> float:
        """The VPN is still connected to server: the app was started again, or a change of server
        came to nothing. If this is the session recorded last, goes on with it and returns its
        start (epoch s), else 0."""
        last = self._last
        if last is None or last["server"] != server:
            return 0.0
        age = time.time() - last["start"]
        if not 0 <= age < _uptime():        # from before the computer was started
            return 0.0
        if self._entries and self._entries[-1] is last:
            self._entries.pop()
        self._last, self._open = None, {**last, "_since": _uptime() - age}
        return last["start"]

    def traffic(self, rx: int, tx: int):
        """rx/tx: the interface's byte counters (they may not start at zero)."""
        if self._open is None:
            return
        rx, tx = int(rx), int(tx)
        o = self._open
        if "_base" not in o:
            o["_base"], o["_carry"], o["_last"] = (rx, tx), (o["rx"], o["tx"]), (rx, tx)
        # Counters that go backwards mean the interface was recreated: keep what
        # we had. Compared with the last sample, not the first one, which is
        # usually so small that a restarted counter is above it again at once.
        if rx < o["_last"][0] or tx < o["_last"][1]:
            o["_carry"], o["_base"] = (o["rx"], o["tx"]), (0, 0)
        o["_last"] = (rx, tx)
        o["rx"] = o["_carry"][0] + rx - o["_base"][0]
        o["tx"] = o["_carry"][1] + tx - o["_base"][1]
        if _uptime() - self._saved_at > CHECKPOINT_SECONDS:
            self.save()    # so a crash or a kill does not lose the whole session

    def _finished(self) -> dict:
        """The running session as if it ended now. The start is counted back from
        now, because the time of day may have been corrected since."""
        entry = {k: v for k, v in self._open.items() if not k.startswith("_")}
        now = time.time()
        return {**entry, "start": now - (_uptime() - self._open["_since"]), "end": now}

    def end(self):
        if self._open is None:
            return
        entry, self._open = self._finished(), None
        if entry["end"] - entry["start"] >= 2:      # else: a connection that never really ran
            self._entries.append(entry)
            self._entries = self._entries[-MAX_ENTRIES:]
        self._last = entry
        self.save()

    def close(self):
        """The app quits. The VPN stays, so a session that is running stays open: see resume()."""
        if self._open is not None or self._last is not None:
            self.save()

    def clear(self):
        """Forgets everything, the running session and the speed tests included.
        Deletes the files instead of emptying them, which also works on a full
        disk. Raises OSError; then nothing is forgotten."""
        for path in (self._path, self._speed_path):
            if path is not None:
                for p in (path, damaged_name(path), path.with_suffix(".tmp")):
                    p.unlink(missing_ok=True)
        self._entries, self._open, self._speedtests, self._last = [], None, [], None

    def save(self):
        """Writes the history; a running session is included as if it ended now.
        Never raises: a full disk must not break the connection handling."""
        self._saved_at = _uptime()
        if self._path is None:
            return
        entries = list(self._entries)
        if self._open is not None and self._saved_at - self._open["_since"] >= 2:
            entries.append({**self._finished(), "running": True})
        try:
            write_private(self._path, json.dumps(entries))
        except OSError as exc:
            log.warning("Could not save the history: %s", exc)

    # ---------- statistics for the UI ----------
    def summary(self, days: int = 14) -> dict:
        entries = list(self._entries)
        if self._open is not None:
            entries.append({**self._finished(), "running": True})

        today = date.today()
        first = today - timedelta(days=days - 1)
        buckets = {first + timedelta(days=i): {"seconds": 0.0, "bytes": 0} for i in range(days)}
        window_start, window_end = (datetime.combine(d, datetime.min.time()).timestamp()
                                    for d in (first, today + timedelta(days=1)))
        for e in entries:
            start, end = e["start"], e["end"]
            total = max(end - start, 1)
            # split the duration over the days it covers; bytes go with the duration
            t = max(start, window_start)
            while t < min(end, window_end):
                day = datetime.fromtimestamp(t).date()
                next_midnight = datetime.combine(day + timedelta(days=1), datetime.min.time()).timestamp()
                part = min(end, next_midnight) - t
                if day in buckets:
                    buckets[day]["seconds"] += part
                    buckets[day]["bytes"] += int((e["rx"] + e["tx"]) * part / total)
                t = next_midnight

        day_list = [{"label": weekday(d), "date": d.isoformat(),
                     "seconds": round(v["seconds"]), "bytes": v["bytes"], "today": d == today}
                    for d, v in sorted(buckets.items())]
        week = day_list[-7:]
        recent = []
        for e in reversed(entries[-12:]):
            recent.append({
                "server": e["server"], "country": e["country"], "countryName": e.get("countryName", ""),
                "protocol": e.get("protocol", ""),
                "start": int(e["start"] * 1000), "seconds": round(e["end"] - e["start"]),
                "bytes": e["rx"] + e["tx"], "running": bool(e.get("running")),
            })
        countries = {}
        for e in entries:
            countries[e["country"]] = countries.get(e["country"], 0) + e["end"] - e["start"]
        top = max(countries, key=countries.get) if countries else ""
        return {
            "days": day_list,
            "weekSeconds": sum(d["seconds"] for d in week),
            "weekBytes": sum(d["bytes"] for d in week),
            "sessions": len(entries),
            "topCountry": top,
            "recent": recent,
        }


def demo_history() -> "History":
    """In-memory history with made-up sessions of the last two weeks."""
    import random
    rnd = random.Random(3)
    h = History(path=None)
    now = time.time()
    servers = [("CH#4", "CH", "Schweiz"), ("DE#12", "DE", "Deutschland"), ("US#8", "US", "USA"),
               ("NL#3", "NL", "Niederlande"), ("JP#5", "JP", "Japan")]
    for day in range(13, 0, -1):
        for _ in range(rnd.choice((0, 1, 1, 2, 3))):
            start = now - day * 86400 + rnd.uniform(-20000, 20000)
            length = rnd.uniform(600, 4 * 3600)
            server, code, name = rnd.choice(servers[:3] if rnd.random() < 0.7 else servers)
            volume = int(length * rnd.uniform(20_000, 400_000))
            h._entries.append({"start": start, "end": start + length, "server": server, "country": code,
                               "countryName": name, "protocol": "WireGuard",
                               "rx": int(volume * 0.9), "tx": int(volume * 0.1)})
    h._entries.sort(key=lambda e: e["start"])
    for i, (server, code, down, up, ping) in enumerate((("DE#12", "DE", 412.6, 38.2, 14.1),
                                                         ("CH#4", "CH", 356.0, 35.9, 22.8),
                                                         ("", "", 498.3, 41.0, 9.6))):
        h._speedtests.append({"time": now - (3 - i) * 86400 * 2.5, "down": down, "up": up, "ping": ping,
                              "server": server, "country": code, "protocol": "WireGuard" if server else "",
                              "vpn": bool(server)})
    return h
