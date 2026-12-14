# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Speed test against Cloudflare's public speed test endpoints
(speed.cloudflare.com, the same ones its web page uses).

Runs only when the user starts it. With VPN, everything goes through the
tunnel, so the result shows the speed of the connection as it is.
"""
import http.client
import ssl
import threading
import time

HOST = "speed.cloudflare.com"
PHASE_SECONDS = 8          # length of the download and of the upload phase
STREAMS = 4                # parallel connections, as most speed tests use
DOWN_CHUNK = 25_000_000    # bytes per download request
UP_CHUNK = 4_000_000       # bytes per upload request
WARMUP = 1.0               # seconds at the start of a phase that do not count
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) speedtest"


class Cancelled(Exception):
    pass


def _connection():
    return http.client.HTTPSConnection(HOST, timeout=15, context=ssl.create_default_context())


class HTTPStatusError(Exception):
    pass


def _checked(resp):
    """Error pages (rate limit, blocked) must not count as measured data."""
    if resp.status != 200:
        resp.read()
        raise HTTPStatusError(f"HTTP {resp.status} {resp.reason}".strip())
    return resp


def _ping(cancel) -> tuple:
    """Median time of an empty request over a warm connection, in ms, and the
    address Cloudflare saw (cf-meta-ip; "" if it sends none)."""
    conn = _connection()
    times = []
    seen_ip = ""
    try:
        for i in range(6):
            if cancel.is_set():
                raise Cancelled()
            t0 = time.perf_counter()
            conn.request("GET", "/__down?bytes=0", headers={"User-Agent": USER_AGENT})
            resp = _checked(conn.getresponse())
            seen_ip = resp.getheader("cf-meta-ip", "") or seen_ip
            resp.read()
            if i:                       # the first one includes the TLS handshake
                times.append((time.perf_counter() - t0) * 1000)
    finally:
        conn.close()
    times.sort()
    return round(times[len(times) // 2], 1), seen_ip.strip()


class _Meter:
    """Counts bytes of all streams; reports the rate after the warm-up."""

    def __init__(self, progress, phase):
        self._lock = threading.Lock()
        self._progress = progress
        self._phase = phase
        self.start = time.perf_counter()
        self.end = self.start + PHASE_SECONDS
        self.total = 0
        self.counted = 0           # bytes after the warm-up
        self._last_report = 0.0

    def add(self, n):
        now = time.perf_counter()
        with self._lock:
            self.total += n
            if now - self.start >= WARMUP:
                self.counted += n
            report = now - self._last_report > 0.25
            if report:
                self._last_report = now
        if report and self._progress:
            self._progress(self._phase, self.rate(), min(1.0, (now - self.start) / PHASE_SECONDS))

    def rate(self) -> float:
        """Mbit/s, over the phase only: a stream that hangs after the end
        must not stretch the time the bytes are divided by."""
        now = min(time.perf_counter(), self.end)
        elapsed = now - self.start - WARMUP
        if elapsed <= 0:
            elapsed = max(now - self.start, 0.001)
            return self.total * 8 / elapsed / 1e6
        return self.counted * 8 / elapsed / 1e6

    def over(self) -> bool:
        return time.perf_counter() >= self.end


def _run_streams(worker, meter, cancel):
    errors = []

    def guarded():
        try:
            worker()
        except Cancelled:
            pass
        except Exception as exc:  # pylint: disable=broad-except
            errors.append(exc)

    threads = [threading.Thread(target=guarded, daemon=True) for _ in range(STREAMS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(PHASE_SECONDS + 20)
    if cancel.is_set():
        raise Cancelled()
    if meter.counted == 0 and errors:
        raise errors[0]
    return round(meter.rate(), 1)


def _download(progress, cancel) -> float:
    meter = _Meter(progress, "download")

    def worker():
        conn = _connection()
        try:
            while not meter.over():
                conn.request("GET", f"/__down?bytes={DOWN_CHUNK}", headers={"User-Agent": USER_AGENT})
                resp = _checked(conn.getresponse())
                while not meter.over():
                    if cancel.is_set():
                        raise Cancelled()
                    data = resp.read(65536)
                    if not data:
                        break
                    meter.add(len(data))
                else:
                    break       # time is up in the middle of a response: drop the connection
        finally:
            conn.close()

    return _run_streams(worker, meter, cancel)


def _upload(progress, cancel) -> float:
    meter = _Meter(progress, "upload")
    block = b"\0" * 65536

    def body():
        sent = 0
        while sent < UP_CHUNK:
            if cancel.is_set():
                raise Cancelled()
            if meter.over():
                raise _TimeUp()
            n = min(len(block), UP_CHUNK - sent)
            yield block[:n]
            sent += n
            meter.add(n)

    def worker():
        conn = _connection()
        try:
            while not meter.over():
                try:
                    conn.request("POST", "/__up", body=body(),
                                 headers={"User-Agent": USER_AGENT, "Content-Length": str(UP_CHUNK),
                                          "Content-Type": "application/octet-stream"})
                    _checked(conn.getresponse()).read()
                except _TimeUp:
                    break
        finally:
            conn.close()

    return _run_streams(worker, meter, cancel)


class _TimeUp(Exception):
    pass


def run(progress=None, cancel: threading.Event = None) -> dict:
    """Returns {"ping": ms, "down": Mbit/s, "up": Mbit/s, "ip": address the
    test server saw}. progress(phase, mbit_per_s, fraction) is called from
    worker threads."""
    cancel = cancel or threading.Event()
    if progress:
        progress("ping", 0.0, 0.0)
    ping, seen_ip = _ping(cancel)
    down = _download(progress, cancel)
    up = _upload(progress, cancel)
    return {"ping": ping, "down": down, "up": up, "ip": seen_ip}
