# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Latency ranking: pings a few lightly loaded servers per country and ranks
servers by measured ping plus load.

The measurement only makes sense without VPN: inside the tunnel every ping
would also pass through the connected server. Results are kept in
~/.local/share/advanced-client-for-proton-vpn/latency.json, together with the
network they were measured in.
"""
import json
import logging
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from .history import DATA_DIR

log = logging.getLogger(__name__)

LATENCY_FILE = DATA_DIR / "latency.json"
PER_COUNTRY = 3            # servers measured per country
MAX_AGE = 24 * 3600        # older results are not used for ranking
LOAD_WEIGHT = 1.0          # ranking: 1 % load counts like 1 ms ping
WORKERS = 32

_RTT = re.compile(r"= [\d.]+/([\d.]+)/")


def ping(ip: str, count: int = 2, timeout: int = 1):
    """Average round trip to ip in ms, or None if it does not answer."""
    try:
        res = subprocess.run(["ping", "-n", "-q", "-c", str(count), "-i", "0.2", "-W", str(timeout), ip],
                             capture_output=True, text=True, timeout=count * timeout + 3,
                             env={"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _RTT.search(res.stdout)
    return round(float(match.group(1)), 1) if match else None


def measure(targets, ping_fn=ping, progress=None, cancelled=lambda: False) -> dict:
    """targets: [{"name", "ip", ...}]. Returns {name: ms or None}."""
    results, done = {}, 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(ping_fn, t["ip"]): t["name"] for t in targets if t.get("ip")}
        for future in as_completed(futures):
            if cancelled():
                for f in futures:
                    f.cancel()
                break
            try:
                results[futures[future]] = future.result()
            except Exception:  # pylint: disable=broad-except
                results[futures[future]] = None
            done += 1
            if progress is not None:
                progress(done / max(1, len(futures)))
    return results


def rank(ms: float, load: int) -> float:
    """Lower is better."""
    return ms + LOAD_WEIGHT * max(0, load or 0)


class LatencyStore:
    def __init__(self, path=LATENCY_FILE):
        """path=None keeps the results in memory only (demo mode)."""
        self._path = path
        self.time = 0.0
        self.network = ""
        self.servers = {}       # name -> ms (None: no answer)
        self.countries = {}     # code -> best ms of the country
        if path is None:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("servers"), dict):
                self.time = float(data.get("time") or 0)
                self.network = str(data.get("network") or "")
                self.servers = {str(k): (float(v) if isinstance(v, (int, float)) else None)
                                for k, v in data["servers"].items()}
                self.countries = {str(k): float(v) for k, v in (data.get("countries") or {}).items()
                                  if isinstance(v, (int, float))}
        except (OSError, ValueError, TypeError):
            pass

    @property
    def fresh(self) -> bool:
        return bool(self.servers) and time.time() - self.time < MAX_AGE

    def update(self, results: dict, targets: list, network: str):
        country_of = {t["name"]: t.get("country", "") for t in targets}
        countries = {}
        for name, ms in results.items():
            code = country_of.get(name, "")
            if ms is not None and code and (code not in countries or ms < countries[code]):
                countries[code] = ms
        self.time, self.network = time.time(), network
        self.servers, self.countries = dict(results), countries
        self.save()

    def clear(self):
        self.time, self.network, self.servers, self.countries = 0.0, "", {}, {}
        self.save()

    def save(self):
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"time": self.time, "network": self.network,
                                       "servers": self.servers, "countries": self.countries}),
                           encoding="utf-8")
            tmp.replace(self._path)
        except OSError as exc:
            log.warning("Could not save the latency results: %s", exc)

    def best(self, candidates: list):
        """The candidate ({"name", "load", ...}) with the best ping plus load
        among those measured, or None."""
        if not self.fresh:
            return None
        measured = [c for c in candidates if self.servers.get(c["name"]) is not None]
        if not measured:
            return None
        return min(measured, key=lambda c: rank(self.servers[c["name"]], c.get("load", 0)))
