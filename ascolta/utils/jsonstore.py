"""Crash-safe JSON persistence.

Writes go to a temporary file in the same directory and are then atomically renamed over
the target, so an interrupted write can never leave a truncated settings or library file.
A single `.bak` generation is kept as a manual escape hatch.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from ..logging_setup import get_logger

log = get_logger("jsonstore")


def load(path: Path, default: Any = None) -> Any:
    for candidate in (path, path.with_suffix(path.suffix + ".bak")):
        if not candidate.exists():
            continue
        try:
            with open(candidate, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if candidate != path:
                log.warning("Recovered %s from backup", path.name)
            return data
        except (OSError, ValueError) as exc:  # ValueError: bad JSON and bad UTF-8 alike
            log.error("Could not read %s: %s", candidate, exc)
    return default


def save(path: Path, data: Any) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(path.parent),
            prefix=path.name + ".",
            suffix=".tmp",
            delete=False,
        )
        try:
            with handle:
                json.dump(data, handle, indent=2, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            if path.exists():
                backup = path.with_suffix(path.suffix + ".bak")
                try:
                    os.replace(path, backup)
                except OSError:
                    pass
            os.replace(handle.name, path)
            return True
        except Exception:
            try:
                os.unlink(handle.name)
            except OSError:
                pass
            raise
    except Exception as exc:
        log.error("Could not write %s: %s", path, exc)
        return False
