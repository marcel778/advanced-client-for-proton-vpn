# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Runs an asyncio loop in a background thread so Qt's loop stays free."""
import asyncio
import logging
import socket
import threading
from concurrent.futures import Future
from typing import Callable, Optional

log = logging.getLogger(__name__)


class _Loop(asyncio.SelectorEventLoop):
    async def getaddrinfo(self, host, port, *, family=0, type=0, proto=0, flags=0):  # pylint: disable=redefined-builtin
        """In a dead tunnel a name lookup hangs for 20 seconds and cannot be cancelled."""
        return await daemon_job(socket.getaddrinfo, host, port, family, type, proto, flags)


class AsyncRunner:
    def __init__(self):
        self._loop = _Loop()
        self._thread: Optional[threading.Thread] = None

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._loop

    def start(self):
        self._thread = threading.Thread(target=self._run, name="tunnel-asyncio", daemon=True)
        self._thread.start()

    def _run(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def stop(self, timeout: float = 3.0):
        if self._thread:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout)
            self._thread = None
        if not self._loop.is_running():
            self._loop.close()

    def submit(self, coro_fn, *args, on_error: Optional[Callable[[BaseException], None]] = None,
               **kwargs) -> Future:
        future = asyncio.run_coroutine_threadsafe(coro_fn(*args, **kwargs), self._loop)

        def _done(f: Future):
            if f.cancelled():
                return
            exc = f.exception()
            if exc is not None:
                log.error("Background task failed", exc_info=exc)
                if on_error:
                    on_error(exc)

        future.add_done_callback(_done)
        return future


def daemon_job(fn, *args) -> asyncio.Future:
    """Awaits a function that may block for long. Unlike the loop's executor,
    Python does not wait for such a thread when the app quits."""
    future = Future()

    def work():
        if not future.set_running_or_notify_cancel():
            return
        try:
            result = fn(*args)
        except BaseException as exc:  # pylint: disable=broad-except
            future.set_exception(exc)
        else:
            future.set_result(result)
    threading.Thread(target=work, daemon=True).start()
    return asyncio.wrap_future(future)
