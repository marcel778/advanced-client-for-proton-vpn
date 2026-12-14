# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Connection history: one entry per VPN session, kept as JSON in
~/.local/share/advanced-client-for-proton-vpn/history.json (XDG_DATA_HOME is honoured).
"""
import json
import logging
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .i18n import tr
from .naming import APP_ID

DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_ID
HISTORY_FILE = DATA_DIR / "history.json"
SPEED_FILE = DATA_DIR / "speedtests.json"
MAX_ENTRIES = 1000
MAX_SPEEDTESTS = 100
CHECKPOINT_SECONDS = 60    # how often a running session is written to disk

log = logging.getLogger(__name__)


def _number(value, default=None):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _clean_entry(e):
    """A stored entry with every field summary() relies on, or None if unusable."""
    if not isinstance(e, dict):
        return None
    start, end = _number(e.get("start")), _number(e.get("end"))
    if start is None or end is None or end < start:
        return None
    return {"start": start, "end": end,
            "server": str(e.get("server") or ""), "country": str(e.get("country") or ""),
            "countryName": str(e.get("countryName") or ""), "protocol": str(e.get("protocol") or ""),
            "rx": int(_number(e.get("rx"), 0)), "tx": int(_number(e.get("tx"), 0))}


class History:
    def __init__(self, path: Path = HISTORY_FILE):
        """path=None keeps the history in memory only (demo mode)."""
        self._path = path
        self._entries = []
        self._open = None      # running session
        self._saved_at = 0.0
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path else []
        except (OSError, ValueError):
            data = []
        if isinstance(data, list):
            self._entries = [c for c in map(_clean_entry, data) if c is not None]
        self._speed_path = path.with_name(SPEED_FILE.name) if path else None
        try:
            speed = json.loads(self._speed_path.read_text(encoding="utf-8")) if self._speed_path else []
        except (OSError, ValueError):
            speed = []
        self._speedtests = [t for t in speed if isinstance(t, dict) and _number(t.get("time")) is not None] \
            if isinstance(speed, list) else []

    # ---------- speed tests ----------
    def add_speedtest(self, result: dict):
        """result: {"time" (epoch s), "down", "up", "ping", "server", "country", "protocol", "vpn"}"""
        self._speedtests = (self._speedtests + [dict(result)])[-MAX_SPEEDTESTS:]
        if self._speed_path is None:
            return
        try:
            self._speed_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._speed_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._speedtests), encoding="utf-8")
            tmp.replace(self._speed_path)
        except OSError as exc:
            log.warning("Could not save the speed test: %s", exc)

    def speedtests(self, count: int = 10) -> list:
        """The latest results, newest first, with time in epoch ms for QML."""
        return [{**t, "time": int(t["time"] * 1000)} for t in reversed(self._speedtests[-count:])]

    # ---------- recording ----------
    def begin(self, server: str, country: str, country_name: str, protocol: str):
        self.end()
        self._open = {"start": time.time(), "end": None, "server": server, "country": country,
                      "countryName": country_name, "protocol": protocol, "rx": 0, "tx": 0}

    def traffic(self, rx: int, tx: int):
        """rx/tx: the interface's byte counters (they may not start at zero)."""
        if self._open is None:
            return
        rx, tx = int(rx), int(tx)
        o = self._open
        if "_base" not in o:
            o["_base"], o["_carry"], o["_last"] = (rx, tx), (0, 0), (rx, tx)
        # Counters that go backwards mean the interface was recreated: keep what
        # we had. Compared with the last sample, not the first one, which is
        # usually so small that a restarted counter is above it again at once.
        if rx < o["_last"][0] or tx < o["_last"][1]:
            o["_carry"], o["_base"] = (o["rx"], o["tx"]), (0, 0)
        o["_last"] = (rx, tx)
        o["rx"] = o["_carry"][0] + rx - o["_base"][0]
        o["tx"] = o["_carry"][1] + tx - o["_base"][1]
        if time.time() - self._saved_at > CHECKPOINT_SECONDS:
            self.save()    # so a crash or a kill does not lose the whole session

    @staticmethod
    def _finished(entry: dict, end: float) -> dict:
        return {**{k: v for k, v in entry.items() if not k.startswith("_")}, "end": end}

    def end(self):
        if self._open is None:
            return
        entry, self._open = self._open, None
        entry = self._finished(entry, time.time())
        if entry["end"] - entry["start"] >= 2:      # else: a connection that never really ran
            self._entries.append(entry)
            self._entries = self._entries[-MAX_ENTRIES:]
        self.save()

    def clear(self):
        """Forgets everything, the running session and the speed tests included."""
        self._entries = []
        self._open = None
        self.save()
        self._speedtests = []
        if self._speed_path is not None:
            try:
                self._speed_path.unlink()
            except OSError:
                pass

    def save(self):
        """Writes the history; a running session is included as if it ended now.
        Never raises: a full disk must not break the connection handling."""
        self._saved_at = time.time()
        if self._path is None:
            return
        entries = list(self._entries)
        if self._open is not None and self._saved_at - self._open["start"] >= 2:
            entries.append(self._finished(self._open, self._saved_at))
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(entries), encoding="utf-8")
            tmp.replace(self._path)
        except OSError as exc:
            log.warning("Could not save the history: %s", exc)

    # ---------- statistics for the UI ----------
    def summary(self, days: int = 14) -> dict:
        now = time.time()
        entries = list(self._entries)
        if self._open is not None:
            entries.append({**self._finished(self._open, now), "running": True})

        today = date.today()
        first = today - timedelta(days=days - 1)
        buckets = {first + timedelta(days=i): {"seconds": 0.0, "bytes": 0} for i in range(days)}
        for e in entries:
            start, end = e["start"], e["end"] or now
            total = max(end - start, 1)
            # split the duration over the days it covers; bytes go with the duration
            t = start
            while t < end:
                day = datetime.fromtimestamp(t).date()
                next_midnight = datetime.combine(day + timedelta(days=1), datetime.min.time()).timestamp()
                part = min(end, next_midnight) - t
                if day in buckets:
                    buckets[day]["seconds"] += part
                    buckets[day]["bytes"] += int((e["rx"] + e["tx"]) * part / total)
                t = next_midnight

        weekdays = [tr("Mo"), tr("Di"), tr("Mi"), tr("Do"), tr("Fr"), tr("Sa"), tr("So")]
        day_list = [{"label": weekdays[d.weekday()], "date": d.isoformat(),
                     "seconds": round(v["seconds"]), "bytes": v["bytes"], "today": d == today}
                    for d, v in sorted(buckets.items())]
        week = day_list[-7:]
        recent = []
        for e in reversed(entries[-12:]):
            recent.append({
                "server": e["server"], "country": e["country"], "countryName": e.get("countryName", ""),
                "protocol": e.get("protocol", ""),
                "start": int(e["start"] * 1000), "seconds": round((e["end"] or now) - e["start"]),
                "bytes": e["rx"] + e["tx"], "running": bool(e.get("running")),
            })
        countries = {}
        for e in entries:
            countries[e["country"]] = countries.get(e["country"], 0) + ((e["end"] or now) - e["start"])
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
