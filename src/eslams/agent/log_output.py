"""Uvicorn output for a CLI process with independently redirected streams."""

from __future__ import annotations

import logging
import os
import sys
from copy import deepcopy
from typing import Any


def use_colors() -> bool:
    """Explicit suppression wins over forced ANSI output."""
    if os.getenv("NO_COLOR") or os.getenv("TERM", "").strip().lower() == "dumb":
        return False
    forced = os.getenv("FORCE_COLOR")
    if forced is not None:
        return forced.strip().lower() not in {"", "0", "false", "no", "off"}
    try:
        return bool(sys.stderr is not None and sys.stderr.isatty())
    except (OSError, ValueError):
        return False


class ServerLog(logging.Handler):
    """A failed diagnostic sink must not raise during requests or shutdown."""

    def __init__(self) -> None:
        super().__init__()
        self._unavailable = False

    def emit(self, record: logging.LogRecord) -> None:
        stream = sys.stderr
        if stream is None or self._unavailable:
            return
        try:
            line = self.format(record) + "\n"
            if sys.platform != "win32" and stream is sys.__stderr__ and not stream.isatty():
                # Direct writes avoid another failed flush on interpreter exit.
                encoded = memoryview(line.encode(stream.encoding or "utf-8", "backslashreplace"))
                while encoded:
                    size = os.write(stream.fileno(), encoded)
                    if size <= 0:
                        raise OSError("incomplete server log write")
                    encoded = encoded[size:]
            else:
                stream.write(line)
                stream.flush()
        except (OSError, ValueError):
            self._unavailable = True


def log_config() -> dict[str, Any]:
    """Keep Uvicorn formatting but send both access and server logs to stderr."""
    from uvicorn.config import LOGGING_CONFIG

    config = deepcopy(LOGGING_CONFIG)
    for name in ("default", "access"):
        config["handlers"][name] = {"()": ServerLog, "formatter": name}
    return config
