# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
The addresses NetShield blocks. The VPN server only tells how many there were, so this listens to the
name lookups of this computer, which systemd-resolved reports to whom the administrator allows it
(the desktop asks for the password). Nothing leaves the computer.

Protocol: Varlink on a Unix socket, JSON messages that end with a zero byte (varlink.org). For each
lookup resolved sends {"state", "rcode", "question": [{"type", "name"}], "answer": [...]}.

NetShield's DNS server answers "no such name" (NXDOMAIN) for what it blocks. For a name that really
does not exist, the answer carries the record of the zone that says so (SOA, RFC 2308); NetShield's
comes without one, and resolved leaves "answer" out.
"""
import asyncio
import json
import logging
import time

from .netshield_log import SAME_LOOKUP

SOCKET = "/run/systemd/resolve/io.systemd.Resolve.Monitor"
METHOD = "io.systemd.Resolve.Monitor.SubscribeQueryResults"
NXDOMAIN = 3
ADDRESS_TYPES = (1, 28, 65)      # A, AAAA, HTTPS: what programs ask for before they connect
MAX_MESSAGE = 1 << 20
MAX_WAITING = 500                # names between two deliveries
DELIVER_SECONDS = 2
# names of the home network never get as far as NetShield
LOCAL = (".local", ".lan", ".home", ".internal", ".intranet", ".localdomain", ".localhost", ".arpa", ".test",
         ".invalid", ".onion", ".fritz.box")
REFUSED = ("io.systemd.InteractiveAuthenticationRequired", "org.varlink.service.PermissionDenied",
           "io.systemd.PermissionDenied")
UNKNOWN = ("org.varlink.service.MethodNotFound", "org.varlink.service.InterfaceNotFound",
           "org.varlink.service.InvalidParameter")

log = logging.getLogger(__name__)


class Refused(Exception):
    """Nobody entered the password."""


class Unsupported(Exception):
    """This system has no such reports, or not for ordinary users."""


def blocked_name(message: dict) -> str:
    """The name that NetShield has blocked in this lookup, "" if it has not."""
    if message.get("rcode") != NXDOMAIN or message.get("answer"):
        return ""
    for key in message.get("question") or ():
        name = str(key.get("name") or "").rstrip(".").lower()
        if key.get("type") in ADDRESS_TYPES and "." in name and not name.endswith(LOCAL):
            return name
    return ""


class BlockedNames:
    """Runs in the service's event loop."""

    def __init__(self, on_names, on_state, is_filtering, path: str = SOCKET):
        """on_names({name: (how often, when last)}); on_state("off" | "asking" | "running" | "refused" |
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
                if self._state == "running" and b"rcode-failure" not in raw:
                    continue          # most lookups: not worth reading
                message = json.loads(raw[:-1])
                error = message.get("error")
                if error:
                    raise (Refused if error in REFUSED else Unsupported if error in UNKNOWN else RuntimeError)(error)
                if self._state != "running":
                    self._state = "running"
                    self._on_state("running")
                name = blocked_name(message.get("parameters") or {})
                if name and self._is_filtering():
                    self._note(name)
        finally:
            writer.close()

    def _note(self, name: str):
        now = time.time()
        count, last = self._waiting.get(name, (0, 0.0))
        if count == 0 and len(self._waiting) >= MAX_WAITING:
            return
        if not 0 <= now - last < SAME_LOOKUP:
            self._waiting[name] = (count + 1, now)
        if self._delivery is None:
            self._delivery = asyncio.get_running_loop().call_later(DELIVER_SECONDS, self._deliver)

    def _deliver(self):
        self._delivery = None
        names, self._waiting = self._waiting, {}
        if names:
            self._on_names(names)
