# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Keeps the app small: it runs all day, mostly in the system tray."""
import ctypes
import importlib
import importlib.util
import logging
import sys
import types

log = logging.getLogger(__name__)

_M_MMAP_THRESHOLD, _M_ARENA_MAX = -3, -8       # malloc.h


def _libc():
    return ctypes.CDLL(None)


def set_up():
    """glibc gives nearly every thread a pool of its own, and what is freed in one stays there.
    The app has some thirty threads that do little. And large pieces stay apart from the small ones:
    once the text of a server list was freed, glibc would put the next one between them, and the
    gaps grew with every update. Call this before the threads start."""
    try:
        libc = _libc()
        libc.mallopt(_M_ARENA_MAX, 2)
        libc.mallopt(_M_MMAP_THRESHOLD, 1024 * 1024)
    except (OSError, AttributeError):       # another C library
        pass


def give_back():
    """Returns freed memory to the system: of the last server list (26 MB of text), or of the closed window."""
    try:
        _libc().malloc_trim(0)
    except (OSError, AttributeError):
        pass


class _VersionOnly(types.ModuleType):
    """Stands in for a package of which only the version is asked. Anything else loads it after all."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(f"module {self.__name__!r} has no attribute {name!r}")
        if sys.modules.get(self.__name__) is self:
            del sys.modules[self.__name__]
        return getattr(importlib.import_module(self.__name__), name)


def skip_compiler():
    """Proton's client for split tunneling imports bcc, but reads only its version. The package would
    load a whole C compiler (clang and LLVM), nearly 60 MB; only Proton's service needs that. Call this
    before Proton's library is loaded."""
    if "bcc" in sys.modules:
        return
    try:
        package = importlib.util.find_spec("bcc")
        if package is None or not package.submodule_search_locations:
            return
        light = _VersionOnly("bcc")
        light.__spec__, light.__file__ = package, package.origin
        light.__path__ = list(package.submodule_search_locations)
        spec = importlib.util.spec_from_file_location("bcc.version", light.__path__[0] + "/version.py")
        numbers = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(numbers)
        light.__version__ = numbers.__version__
    except Exception as exc:  # pylint: disable=broad-except
        log.info("bcc is loaded as a whole: %r", exc)
        return
    sys.modules["bcc"] = light
