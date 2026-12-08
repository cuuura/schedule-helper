r"""Qt-free half of the single-instance socket: the profile's name and a plain named-pipe client.

QLocalServer on Windows listens on the pipe ``\\.\pipe\<name>``, so the MCP server process can tell a running app to
refresh without importing Qt. Every failure is swallowed: no running app means nothing to refresh.
"""
from __future__ import annotations

import sys
import threading
from hashlib import sha1
from pathlib import Path

_PIPE_PREFIX = "\\\\.\\pipe\\"


def instance_name(explicit: Path | None, default: Path) -> str:
    target = Path(explicit) if explicit is not None else Path(default)
    try:
        target = target.expanduser().resolve()
    except OSError:
        target = target.expanduser().absolute()
    return "ScheduleHelper-" + sha1(str(target).casefold().encode("utf-8")).hexdigest()[:20]


def send_message(name: str, message: bytes, *, timeout: float = 1.5) -> bool:
    """True when the running instance of this profile acknowledged ``message`` (b'show\\n', b'refresh\\n')."""
    if sys.platform != "win32":
        return False
    result: list[bool] = []

    def talk():
        try:
            with open(_PIPE_PREFIX + name, "r+b", buffering=0) as pipe:
                pipe.write(message)
                result.append(pipe.read(3).startswith(b"ok"))
        except (OSError, ValueError):
            pass

    worker = threading.Thread(target=talk, daemon=True)
    worker.start()
    worker.join(timeout)
    return bool(result and result[0])


def notify_refresh(name: str, *, timeout: float = 1.5) -> bool:
    return send_message(name, b"refresh\n", timeout=timeout)
