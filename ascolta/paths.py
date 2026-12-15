"""Filesystem locations, portable-mode aware.

When frozen by PyInstaller the executable may be run from a USB stick. We prefer to keep
all user data next to the executable so the whole thing stays portable; if that location
is not writable (Program Files, read-only media) we fall back to %LOCALAPPDATA%.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

APP_NAME = "Ascolta"
PORTABLE_DIRNAME = "Ascolta Data"

_data_dir: Path | None = None


def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def resource_path(*parts: str) -> Path:
    """Path to a bundled read-only resource (fonts, icons).

    PyInstaller unpacks one-file builds into sys._MEIPASS.
    """
    base = getattr(sys, "_MEIPASS", None)
    if base is None:
        base = Path(__file__).resolve().parent
    return Path(base).joinpath(*parts)


def app_dir() -> Path:
    """Directory containing the executable (frozen) or the package (source)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write-test-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False


def data_dir() -> Path:
    """Root directory for settings, logs and the library index."""
    global _data_dir
    if _data_dir is not None:
        return _data_dir

    candidates = [app_dir() / PORTABLE_DIRNAME]

    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / APP_NAME)
    candidates.append(Path.home() / f".{APP_NAME.lower()}")
    candidates.append(Path(tempfile.gettempdir()) / APP_NAME)

    for candidate in candidates:
        if _writable(candidate):
            _data_dir = candidate
            return _data_dir

    # Last resort: cwd. _writable() has already failed everywhere sensible.
    _data_dir = Path.cwd()
    return _data_dir


def log_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def settings_file() -> Path:
    return data_dir() / "settings.json"


def library_file() -> Path:
    return data_dir() / "library.json"


def default_recordings_dir() -> Path:
    """Default output folder: Music\\Ascolta, or beside the data dir if unavailable."""
    userprofile = os.environ.get("USERPROFILE")
    if userprofile:
        music = Path(userprofile) / "Music" / APP_NAME
        if _writable(music.parent):
            return music
    return data_dir() / "Recordings"
