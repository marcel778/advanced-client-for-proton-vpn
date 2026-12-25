# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
What NetShield has blocked, kept over all connections as JSON next to the connection history:
netshield.json holds the numbers of each day, netshield-names.json the addresses (only if wanted).
"""
import json
import logging
import time
from datetime import date, datetime, timedelta
from itertools import islice
from pathlib import Path

from .files import damaged_name, number, read_json, set_aside, write_private
from .history import MAX_TIME, weekday
from .netshield_stats import AVG_BYTES

NUMBERS_FILE = "netshield.json"
NAMES_FILE = "netshield-names.json"
KINDS = ("ads", "trackers", "malware")
MAX_DAYS = 366             # older days live on in the total
MAX_NAMES = 500            # the ones not seen for longest go first
SAVE_SECONDS = 600         # how often changes are written to disk, at most
SAME_LOOKUP = 2            # programs ask for IPv4 and IPv6 at once: that is one attempt

log = logging.getLogger(__name__)


def _counts(value) -> list:
    """Three numbers from a stored list; 0 for what is unusable."""
    value = value if isinstance(value, list) else []
    return [max(0, int(number(n, 0))) for n in (value + [0] * len(KINDS))[:len(KINDS)]]


def _is_day(text) -> bool:
    try:
        return date.fromisoformat(text).isoformat() == text
    except (TypeError, ValueError):
        return False


def _figures(counts) -> dict:
    found = dict(zip(KINDS, counts))
    return {**found, "sum": sum(counts), "savedBytes": sum(found[k] * AVG_BYTES[k] for k in KINDS)}


class NetshieldLog:
    def __init__(self, folder: Path = None):
        """folder=None keeps everything in memory only (demo mode)."""
        self._numbers_path = folder / NUMBERS_FILE if folder else None
        self._names_path = folder / NAMES_FILE if folder else None
        self.damaged = []      # where files that could not be read were kept
        self._saved_at = time.monotonic()
        self._changed = set()  # the files that are behind
        stored = self._load(self._numbers_path)
        days = stored.get("days")
        days = days if isinstance(days, dict) else {}
        self._days = {day: _counts(days[day]) for day in sorted(filter(_is_day, days))[-MAX_DAYS:]}
        self._total = _counts(stored.get("total"))
        self._since = min(max(number(stored.get("since"), 0), 0), MAX_TIME)
        # The server counts from the start of a connection. That is what was added already, and where from:
        # a connection outlives the app.
        last = stored.get("last")
        self._last = ((last["source"], _counts(last.get("counts")))
                      if isinstance(last, dict) and isinstance(last.get("source"), str) else ("", None))
        self._names = {}       # name: [how often, when last (epoch s), kind], the latest at the end
        names = self._load(self._names_path).get("names")
        for entry in names[-MAX_NAMES:] if isinstance(names, list) else ():
            if isinstance(entry, list) and len(entry) == 4 and isinstance(entry[0], str):
                count, last = number(entry[1], 0), number(entry[2], -1)
                if count >= 1 and 0 <= last < MAX_TIME:
                    self._names[entry[0]] = [int(count), last, entry[3] if entry[3] in KINDS else ""]

    def _load(self, path) -> dict:
        if path is None:
            return {}
        try:
            return read_json(path, dict) or {}
        except ValueError as exc:
            log.warning("Starting without the older NetShield figures: %s", exc)
            try:
                self.damaged.append(set_aside(path))
            except OSError as err:
                log.warning("Could not keep the damaged file: %s", err)
            return {}

    # ---------- recording ----------
    def count(self, source: str, numbers: dict) -> bool:
        """numbers: what the VPN server `source` has blocked since the connection to it began.
        Returns whether something was added."""
        now = [max(0, int(numbers.get(k, 0))) for k in KINDS]
        known, before = self._last
        # another connection starts at zero again, also one to the same server
        again = known != source or before is None or any(n < b for n, b in zip(now, before))
        gain = now if again else [n - b for n, b in zip(now, before)]
        if not any(gain) and not again:
            self._save_sometimes()
            return False
        self._last = (source, now)
        if any(gain):
            day = date.today().isoformat()
            self._days[day] = [a + b for a, b in zip(self._days.get(day, [0] * len(KINDS)), gain)]
            while len(self._days) > MAX_DAYS:
                del self._days[min(self._days)]
            self._total = [a + b for a, b in zip(self._total, gain)]
            self._since = self._since or time.time()
        self._changed.add(NUMBERS_FILE)
        self._save_sometimes()
        return any(gain)

    def add_names(self, names: dict):
        """names: {name: (how often, when last, kind)}"""
        for name, (count, last, kind) in names.items():
            before, seen, _ = self._names.pop(name, (0, 0, ""))
            if before and 0 <= last - seen < SAME_LOOKUP:
                count -= 1       # its other half came with the delivery before
            self._names[name] = [before + count, last, kind]
        while len(self._names) > MAX_NAMES:
            del self._names[next(iter(self._names))]
        self._changed.add(NAMES_FILE)
        self._save_sometimes()

    def _save_sometimes(self):
        if self._changed and time.monotonic() - self._saved_at > SAVE_SECONDS:
            self.save()

    def save(self):
        """Writes what has changed. Never raises: a full disk must not break the connection handling."""
        self._saved_at = time.monotonic()
        changed, self._changed = self._changed, set()
        if self._numbers_path is None:
            return
        source, counts = self._last
        for name, path, content in (
                (NUMBERS_FILE, self._numbers_path,
                 lambda: {"days": self._days, "total": self._total, "since": self._since,
                          "last": {"source": source, "counts": counts}}),
                (NAMES_FILE, self._names_path,
                 lambda: {"names": [[n, *entry] for n, entry in self._names.items()]})):
            if name in changed:
                try:
                    write_private(path, json.dumps(content()))
                except OSError as exc:
                    self._changed.add(name)
                    log.warning("Could not save the NetShield figures: %s", exc)

    # ---------- deleting ----------
    # Deletes the files instead of emptying them, which also works on a full disk.
    # Raises OSError; then nothing is forgotten.
    def clear_numbers(self):
        _delete(self._numbers_path)
        self._days, self._total, self._since = {}, [0] * len(KINDS), 0
        self._changed.add(NUMBERS_FILE)     # what the running connection had before must not come back
        self.save()

    def clear_names(self):
        _delete(self._names_path)
        self._names = {}
        self._changed.discard(NAMES_FILE)

    # ---------- for the UI ----------
    def summary(self, days: int = 14) -> dict:
        today = date.today()
        shown = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]
        by_day = [self._days.get(d.isoformat(), [0] * len(KINDS)) for d in shown]
        return {
            "days": [{"label": weekday(d), "date": d.isoformat(), "today": d == today, **_figures(counts)}
                     for d, counts in zip(shown, by_day)],
            "today": _figures(by_day[-1]),
            "week": _figures([sum(kind) for kind in zip(*by_day[-7:])]),
            "total": _figures(self._total),
            "since": int(self._since * 1000),
        }

    @property
    def names_count(self) -> int:
        return len(self._names)

    def names(self, by_count: bool = False, limit: int = MAX_NAMES) -> list:
        """The latest first, or the most frequent, with time in epoch ms for QML."""
        entries = reversed(self._names.items())
        if by_count:
            entries = sorted(entries, key=lambda e: -e[1][0])
        return [{"name": name, "count": count, "time": int(last * 1000), "kind": kind}
                for name, (count, last, kind) in islice(entries, limit)]


def _delete(path):
    if path is not None:
        for p in (path, damaged_name(path), path.with_suffix(".tmp")):
            p.unlink(missing_ok=True)


def demo_log() -> NetshieldLog:
    """In-memory figures with made-up days of the last two weeks."""
    import random
    rnd = random.Random(5)
    made_up = NetshieldLog()
    today = date.today()
    for i in range(13, 0, -1):
        scale = rnd.choice((0, 0.4, 1, 1, 1.6))
        counts = [int(rnd.uniform(300, 900) * scale), int(rnd.uniform(200, 700) * scale), int(rnd.random() * 1.4 * scale)]
        made_up._days[(today - timedelta(days=i)).isoformat()] = counts
        made_up._total = [a + b for a, b in zip(made_up._total, counts)]
    made_up._since = datetime.combine(today - timedelta(days=13), datetime.min.time()).timestamp()
    return made_up
