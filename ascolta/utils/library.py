"""Recording library index."""

from __future__ import annotations

import math
import threading
import uuid
from dataclasses import MISSING, asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .. import paths
from ..logging_setup import get_logger
from . import jsonstore

log = get_logger("library")

SCHEMA_VERSION = 2


@dataclass
class RecordingEntry:
    id: str
    filename: str
    filepath: str
    created_at: str
    duration: float = 0.0
    sample_rate: int = 48000
    channels: int = 2
    audio_format: str = "wav"
    bit_depth: int = 24
    file_size: int = 0
    peak_level: float = 0.0
    rms_level: float = 0.0
    device: str = ""
    key: str = ""
    bpm: float = 0.0
    #: The gain stage's setting when the take ended, in dB (manual + any guard
    #: reduction still in effect). Informational only -- the audio is already gained.
    preamp_db: float = 0.0
    tags: list[str] = field(default_factory=list)
    notes: str = ""
    favorite: bool = False

    @property
    def path(self) -> Path:
        return Path(self.filepath)

    @property
    def exists(self) -> bool:
        try:
            return self.path.exists()
        except OSError:
            return False

    @property
    def duration_formatted(self) -> str:
        total = int(self.duration)
        hours, remainder = divmod(total, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"

    @property
    def size_formatted(self) -> str:
        return format_size(self.file_size)

    @property
    def created(self) -> datetime | None:
        try:
            return datetime.fromisoformat(self.created_at)
        except (TypeError, ValueError):
            return None

    @property
    def created_formatted(self) -> str:
        created = self.created
        return created.strftime("%d %b %Y  %H:%M") if created else ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RecordingEntry":
        """Tolerant loader: unknown keys are dropped, missing keys use defaults."""
        known = {f.name for f in fields(cls)}
        # v1 called this "format"; keep old indexes readable.
        if "format" in data and "audio_format" not in data:
            data = {**data, "audio_format": data["format"]}
        filtered = {k: v for k, v in data.items() if k in known}
        filtered.setdefault("id", str(uuid.uuid4()))
        filtered.setdefault("created_at", datetime.now().isoformat(timespec="seconds"))
        filepath = filtered.get("filepath", "")
        filtered.setdefault("filename", Path(filepath).name if filepath else "unknown")
        _clean_types(filtered)
        return cls(**filtered)


_TEXT_FIELDS = ("filename", "filepath", "created_at", "audio_format", "device", "key", "notes")
_WHOLE_FIELDS = ("sample_rate", "channels", "bit_depth", "file_size")
_REAL_FIELDS = ("duration", "peak_level", "rms_level", "bpm", "preamp_db")


def _clean_types(values: dict[str, Any]) -> None:
    """Put a safe value in every field the file got the wrong type for.

    The file is the user's to edit and other tools write to it; a null where a number
    goes would otherwise load fine and then break the list, the stats and the search.
    """
    defaults = {f.name: f.default for f in fields(RecordingEntry)
                if f.default is not MISSING}
    if not isinstance(values.get("id"), str) or not values["id"]:
        values["id"] = str(uuid.uuid4())
    for name in _TEXT_FIELDS:
        if name in values and not isinstance(values[name], str):
            values[name] = defaults.get(name, "") if name != "filename" else "unknown"
    for name in _WHOLE_FIELDS + _REAL_FIELDS:
        if name not in values:
            continue
        value = values[name]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value)):
            values[name] = defaults[name]
        elif name in _WHOLE_FIELDS:
            values[name] = int(value)
        else:
            values[name] = float(value)
    tags = values.get("tags")
    values["tags"] = [t for t in tags if isinstance(t, str)] if isinstance(tags, list) else []
    if "favorite" in values and not isinstance(values["favorite"], bool):
        # 0 and 1 are a flag too (as in settings); anything else is not.
        flag = values["favorite"]
        values["favorite"] = (
            bool(flag) if isinstance(flag, (int, float)) and flag in (0, 1) else False
        )


def format_size(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        # Round first, then decide: 1023.7 B is "1.0 KB", not "1024 B".
        if round(size, 0 if unit == "B" else 1) < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


class RecordingLibrary:
    """Thread-safe index of recordings.

    Reads return the stored entries themselves, not copies. A caller that changes one
    must hand it back through update() so the change is saved.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.library_file()
        self._entries: dict[str, RecordingEntry] = {}
        self._lock = threading.RLock()
        self._dirty = False
        self.load()

    def load(self) -> bool:
        data = jsonstore.load(self.path, default={})
        if not isinstance(data, dict):
            return False
        entries: dict[str, RecordingEntry] = {}
        raw_entries = data.get("entries", [])
        if not isinstance(raw_entries, list):
            raw_entries = []
        for raw in raw_entries:
            try:
                entry = RecordingEntry.from_dict(raw)
                entries[entry.id] = entry
            except Exception as exc:
                log.warning("Skipping unreadable library entry: %s", exc)
        with self._lock:
            self._entries = entries
        log.info("Loaded %d library entries", len(entries))
        return True

    def save(self) -> bool:
        with self._lock:
            payload = {
                "version": SCHEMA_VERSION,
                "entries": [entry.to_dict() for entry in self._entries.values()],
            }
            self._dirty = False
        return jsonstore.save(self.path, payload)

    def save_if_dirty(self) -> None:
        if self._dirty:
            self.save()

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._entries)

    def all(self) -> list[RecordingEntry]:
        with self._lock:
            entries = list(self._entries.values())
        entries.sort(key=lambda e: e.created_at, reverse=True)
        return entries

    def get(self, entry_id: str) -> RecordingEntry | None:
        with self._lock:
            return self._entries.get(entry_id)

    def add(self, entry: RecordingEntry, save: bool = True) -> RecordingEntry:
        with self._lock:
            self._entries[entry.id] = entry
            self._dirty = True
        if save:
            self.save()
        return entry

    def add_recording(
        self,
        filepath: Path,
        duration: float,
        sample_rate: int,
        channels: int,
        audio_format: str,
        bit_depth: int = 24,
        peak_level: float = 0.0,
        rms_level: float = 0.0,
        device: str = "",
        key: str = "",
        bpm: float = 0.0,
        preamp_db: float = 0.0,
    ) -> RecordingEntry:
        try:
            size = filepath.stat().st_size
        except OSError:
            size = 0
        entry = RecordingEntry(
            id=str(uuid.uuid4()),
            filename=filepath.name,
            filepath=str(filepath),
            created_at=datetime.now().isoformat(timespec="seconds"),
            duration=duration,
            sample_rate=sample_rate,
            channels=channels,
            audio_format=audio_format,
            bit_depth=bit_depth,
            file_size=size,
            peak_level=peak_level,
            rms_level=rms_level,
            device=device,
            key=key,
            bpm=bpm,
            preamp_db=preamp_db,
        )
        return self.add(entry)

    def update(self, entry: RecordingEntry, save: bool = True) -> None:
        with self._lock:
            if entry.id in self._entries:
                self._entries[entry.id] = entry
                self._dirty = True
        if save:
            self.save()

    def remove(self, entry_id: str, delete_file: bool = False) -> bool:
        with self._lock:
            entry = self._entries.pop(entry_id, None)
            if entry is not None:
                self._dirty = True
        if entry is None:
            return False
        if delete_file:
            try:
                if entry.path.exists():
                    entry.path.unlink()
            except OSError as exc:
                log.error("Could not delete %s: %s", entry.filepath, exc)
        self.save()
        return True

    def search(
        self,
        query: str = "",
        favorites_only: bool = False,
        missing: bool | None = None,
    ) -> list[RecordingEntry]:
        needle = query.strip().lower()
        results: list[RecordingEntry] = []
        for entry in self.all():
            if favorites_only and not entry.favorite:
                continue
            if missing is not None and entry.exists is missing:
                continue
            if needle:
                haystack = " ".join(
                    (entry.filename, entry.notes, entry.key, entry.device, *entry.tags)
                ).lower()
                if needle not in haystack:
                    continue
            results.append(entry)
        return results

    def prune_missing(self) -> int:
        removed = [entry.id for entry in self.all() if not entry.exists]
        with self._lock:
            for entry_id in removed:
                self._entries.pop(entry_id, None)
            if removed:
                self._dirty = True
        if removed:
            self.save()
        return len(removed)

    def import_folder(self, directory: Path, extensions: Iterable[str] = ()) -> int:
        """Index audio files found on disk that are not in the library yet."""
        exts = {e.lower() for e in (extensions or (".wav", ".flac", ".ogg", ".mp3"))}
        with self._lock:
            known = {entry.filepath for entry in self._entries.values()}

        added = 0
        for candidate in sorted(directory.rglob("*")):
            if not candidate.is_file() or candidate.suffix.lower() not in exts:
                continue
            if str(candidate) in known:
                continue
            duration, rate, channels = _probe(candidate)
            entry = RecordingEntry(
                id=str(uuid.uuid4()),
                filename=candidate.name,
                filepath=str(candidate),
                created_at=datetime.fromtimestamp(
                    candidate.stat().st_mtime
                ).isoformat(timespec="seconds"),
                duration=duration,
                sample_rate=rate,
                channels=channels,
                audio_format=candidate.suffix.lstrip(".").lower(),
                file_size=candidate.stat().st_size,
            )
            self.add(entry, save=False)
            added += 1

        if added:
            self.save()
            log.info("Imported %d files from %s", added, directory)
        return added

    def stats(self) -> dict[str, Any]:
        entries = self.all()
        total_duration = sum(entry.duration for entry in entries)
        total_size = sum(entry.file_size for entry in entries)
        hours, remainder = divmod(int(total_duration), 3600)
        minutes, _ = divmod(remainder, 60)
        return {
            "count": len(entries),
            "duration": total_duration,
            "duration_formatted": f"{hours}h {minutes:02d}m",
            "size": total_size,
            "size_formatted": format_size(total_size),
            "favorites": sum(1 for entry in entries if entry.favorite),
            "missing": sum(1 for entry in entries if not entry.exists),
        }


def _probe(path: Path) -> tuple[float, int, int]:
    try:
        import soundfile as sf

        info = sf.info(str(path))
        return float(info.duration), int(info.samplerate), int(info.channels)
    except Exception:
        return 0.0, 0, 0
