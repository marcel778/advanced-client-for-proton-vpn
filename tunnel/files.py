# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""The JSON files the app keeps. They hold network names, commands and when the
VPN was used, so only the user may read them."""
import json
import os
from pathlib import Path

from .naming import APP_ID


def write_private(path: Path, text: str):
    """Replaces path in one step, so a crash leaves the old or the new file. Raises OSError."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), 0o600)     # a leftover file may have another mode
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())             # else a power cut can leave an empty file behind
        tmp.replace(path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def read_json(path: Path, kind: type):
    """The value in path, None if there is no such file. Raises ValueError if
    it cannot be read or is no `kind` (dict or list)."""
    try:
        text = path.read_bytes()
        _make_private(path)
        value = json.loads(text)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"{path} is damaged: {exc}") from exc
    if not isinstance(value, kind):
        raise ValueError(f"{path} is damaged: no {kind.__name__}")
    return value


def _make_private(path: Path):
    """Earlier versions left some files and the folder readable for others."""
    for p in (path.parent, path) if path.parent.name == APP_ID else (path,):
        try:
            p.chmod(p.stat().st_mode & 0o700)
        except OSError:
            pass


def damaged_name(path: Path) -> Path:
    return path.with_suffix(".damaged.json")


def set_aside(path: Path) -> Path:
    """Keeps a damaged file under another name, as the next save would replace it."""
    kept = damaged_name(path)
    path.replace(kept)
    return kept


def number(value, default=None):
    """value if it is a number the app can calculate with (no NaN, nothing huge)."""
    return value if type(value) in (int, float) and abs(value) < 1e15 else default
