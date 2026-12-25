# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
The addresses NetShield blocks. The VPN server only tells how many there were, so this listens to the
name lookups of this computer, which systemd-resolved reports to whom the administrator allows it
(the desktop asks for the password). Nothing leaves the computer.

Protocol: Varlink on a Unix socket, JSON messages that end with a zero byte (varlink.org). For each
lookup resolved sends {"state", "rcode", "question": [{"type", "name"}], "answer": [...]}.

NetShield's DNS server answers "no such name" for what it blocks, with a note: a TXT record for
"explanation.invalid" that says "Proton DNSBL/2b". The code is the kind, the same as in netshield_stats.
resolved passes the note on in "answer".
"""
import asyncio
import json
import logging
import re
import time

from .netshield_log import SAME_LOOKUP

SOCKET = "/run/systemd/resolve/io.systemd.Resolve.Monitor"
METHOD = "io.systemd.Resolve.Monitor.SubscribeQueryResults"
TXT = 16
NOTE = re.compile(r"\bDNSBL/(\w+)")
KIND_OF = {"1b": "malware", "2a": "ads", "2b": "trackers"}
MAX_MESSAGE = 1 << 20
MAX_WAITING = 500                # names between two deliveries
DELIVER_SECONDS = 2
REFUSED = ("io.systemd.InteractiveAuthenticationRequired", "org.varlink.service.PermissionDenied",
           "io.systemd.PermissionDenied")
UNKNOWN = ("org.varlink.service.MethodNotFound", "org.varlink.service.InterfaceNotFound",
           "org.varlink.service.InvalidParameter")

log = logging.getLogger(__name__)


class Refused(Exception):
    """Nobody entered the password."""


class Unsupported(Exception):
    """This system has no such reports, or not for ordinary users."""


def blocked_name(message: dict) -> tuple:
    """(name, kind) if NetShield has blocked this lookup, else ("", ""). A kind this app does not know is ""."""
    if message.get("state") != "rcode-failure":      # anyone can write such a note into a TXT record of their own
        return "", ""
    for record in message.get("answer") or ():
        rr = record.get("rr") or {}
        note = NOTE.search(str(rr.get("items"))) if (rr.get("key") or {}).get("type") == TXT else None
        if note:
            for key in message.get("question") or ():
                return str(key.get("name") or "").rstrip(".").lower(), KIND_OF.get(note[1], "")
    return "", ""


class BlockedNames:
    """Runs in the service's event loop."""

    def __init__(self, on_names, on_state, is_filtering, path: str = SOCKET):
        """on_names({name: (how often, when last, kind)}); on_state("off" | "asking" | "running" | "refused" |
        "lost" | "unsupported"); is_filtering(): NetShield answers the lookups at the moment."""
        self._on_names, self._on_state, self._is_filtering, self._path = on_names, on_state, is_filtering, path
        self._task = None
        self._state = ""
        self._waiting = {}
        self._delivery = None

    async def start(self):
        """Asks for the password, unless it is running."""
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self):
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._delivery is not None:
            self._delivery.cancel()
            self._deliver()
        self._on_state("off")

    async def _run(self):
        ask = True
        while True:
            try:
                await self._listen(ask)
            except Refused:
                return self._on_state("refused" if ask else "lost")
            except (Unsupported, FileNotFoundError, PermissionError) as exc:
                log.info("Lookups are not reported: %r", exc)
                return self._on_state("unsupported" if ask else "lost")
            except (OSError, EOFError, ValueError, RuntimeError, asyncio.LimitOverrunError) as exc:
                log.info("Lookups are no longer reported: %r", exc)
                if self._state != "running":
                    return self._on_state("lost")
            # resolved was restarted, by an update for example. The password may still count: only
            # the user can bring up the question again
            ask = False
            await asyncio.sleep(2)

    async def _listen(self, ask: bool):
        self._state = "asking"
        reader, writer = await asyncio.open_unix_connection(self._path, limit=MAX_MESSAGE)
        try:
            writer.write(json.dumps({"method": METHOD, "more": True, "parameters": {
                "allowInteractiveAuthentication": ask}}).encode() + b"\0")
            await writer.drain()
            if ask:
                self._on_state("asking")
            while True:
                raw = await reader.readuntil(b"\0")
                if self._state == "running" and b"DNSBL" not in raw:
                    continue          # most lookups: not worth reading
                message = json.loads(raw[:-1])
                error = message.get("error")
                if error:
                    raise (Refused if error in REFUSED else Unsupported if error in UNKNOWN else RuntimeError)(error)
                if self._state != "running":
                    self._state = "running"
                    self._on_state("running")
                name, kind = blocked_name(message.get("parameters") or {})
                if name and self._is_filtering():
                    self._note(name, kind)
        finally:
            writer.close()

    def _note(self, name: str, kind: str):
        now = time.time()
        count, last, _ = self._waiting.get(name, (0, 0.0, ""))
        if count == 0 and len(self._waiting) >= MAX_WAITING:
            return
        if not 0 <= now - last < SAME_LOOKUP:
            self._waiting[name] = (count + 1, now, kind)
        if self._delivery is None:
            self._delivery = asyncio.get_running_loop().call_later(DELIVER_SECONDS, self._deliver)

    def _deliver(self):
        self._delivery = None
        names, self._waiting = self._waiting, {}
        if names:
            self._on_names(names)
