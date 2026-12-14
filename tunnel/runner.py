# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Runs an asyncio loop in a background thread so Qt's loop stays free."""
import asyncio
import logging
import threading
from concurrent.futures import Future
from typing import Callable, Optional

log = logging.getLogger(__name__)


class AsyncRunner:
    def __init__(self):
        self._loop = asyncio.new_event_loop()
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
