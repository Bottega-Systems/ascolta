"""Application logging and last-resort crash reporting.

A windowed build has no console, so every diagnostic has to land in a file the user can
actually send us. Logs rotate at 2 MB and keep 5 generations.
"""

from __future__ import annotations

import faulthandler
import logging
import logging.handlers
import sys
import threading
import time
import traceback
from typing import Callable

from . import paths

_LOG_FORMAT = "%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"
_configured = False

#: Called with (title, detail) when an unhandled exception reaches the top level.
crash_handler: Callable[[str, str], None] | None = None

#: Kept open for the life of the process: faulthandler writes to it from the fault.
_fault_file = None


def setup(level: int = logging.INFO, console: bool | None = None) -> logging.Logger:
    """Configure root logging. Safe to call more than once."""
    global _configured
    root = logging.getLogger()
    if _configured:
        return root

    root.setLevel(logging.DEBUG)
    formatter = logging.Formatter(_LOG_FORMAT)

    try:
        file_handler = logging.handlers.RotatingFileHandler(
            paths.log_dir() / "ascolta.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except Exception:  # pragma: no cover - logging must never break startup
        pass

    if console is None:
        console = sys.stderr is not None and not paths.is_frozen()
    if console and sys.stderr is not None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setLevel(level)
        stream.setFormatter(formatter)
        root.addHandler(stream)

    _install_excepthooks()
    _install_faulthandler()
    _configured = True
    root.info("Logging started; data dir = %s", paths.data_dir())
    return root


def _install_excepthooks() -> None:
    log = logging.getLogger("ascolta.crash")

    def hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        detail = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        log.critical("Unhandled exception\n%s", detail)
        if crash_handler is not None:
            try:
                crash_handler(f"{exc_type.__name__}: {exc_value}", detail)
            except Exception:
                pass

    sys.excepthook = hook

    def thread_hook(args):
        if issubclass(args.exc_type, SystemExit):
            return
        detail = "".join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
        )
        log.critical("Unhandled exception in thread %s\n%s", args.thread.name, detail)

    threading.excepthook = thread_hook


def _install_faulthandler() -> None:
    """A native crash (inside Qt, the audio driver, an injected overlay) kills the
    process before any Python hook runs. faulthandler still writes the Python stack
    at the moment of the fault, which is the only clue such a crash leaves us."""
    global _fault_file
    try:
        path = paths.log_dir() / "native_crash.log"
        # Appended, so a relaunch keeps the last crash; restarted once it grows.
        mode = "w" if path.exists() and path.stat().st_size > 256 * 1024 else "a"
        _fault_file = open(path, mode, encoding="utf-8")
        _fault_file.write(f"--- started {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        _fault_file.flush()
        faulthandler.enable(file=_fault_file, all_threads=True)
    except Exception:  # pragma: no cover - logging must never break startup
        pass


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"ascolta.{name}")
