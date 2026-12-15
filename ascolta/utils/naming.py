"""Filename template expansion and Windows-safe sanitising."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

#: Characters Windows forbids in a filename, plus control characters.
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

#: Reserved device names; a file called "con.wav" cannot be created.
_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}

TEMPLATE_FIELDS = (
    "date", "time", "name", "year", "month", "day", "hour", "minute", "second",
    "device", "rate", "format",
)

DEFAULT_TEMPLATE = "{date}_{time}_{name}"


def sanitize(value: str, fallback: str = "recording") -> str:
    """Make a string safe to use as a Windows filename component."""
    cleaned = _ILLEGAL.sub("_", value or "").strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"_{3,}", "__", cleaned)
    if not cleaned:
        return fallback
    if cleaned.split(".")[0].lower() in _RESERVED:
        cleaned = f"_{cleaned}"
    return cleaned[:120]


def validate_template(template: str) -> str | None:
    """Return an error message if the template cannot be rendered, else None."""
    if not template or not template.strip():
        return "Template cannot be empty."
    try:
        fields = {field: "x" for field in TEMPLATE_FIELDS}
        rendered = template.format(**fields)
    except KeyError as exc:
        return f"Unknown field {exc}. Available: {', '.join(TEMPLATE_FIELDS)}"
    except Exception as exc:  # IndexError, ValueError, and {date.year} or {name[x]}
        return f"Malformed template: {exc}"
    if not sanitize(rendered, ""):
        return "Template produces an empty filename."
    return None


def render_template(
    template: str,
    name: str = "recording",
    device: str = "",
    sample_rate: int = 48000,
    audio_format: str = "wav",
    now: datetime | None = None,
) -> str:
    """Expand a filename template, falling back to the default if it is broken."""
    now = now or datetime.now()
    fields = {
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H-%M-%S"),
        "name": sanitize(name),
        "year": now.strftime("%Y"),
        "month": now.strftime("%m"),
        "day": now.strftime("%d"),
        "hour": now.strftime("%H"),
        "minute": now.strftime("%M"),
        "second": now.strftime("%S"),
        "device": sanitize(device, ""),
        "rate": str(sample_rate),
        "format": audio_format.lower(),
    }
    try:
        rendered = template.format(**fields)
    except Exception:
        rendered = DEFAULT_TEMPLATE.format(**fields)
    return sanitize(rendered)


def unique_path(directory: Path, stem: str, extension: str, create: bool = True) -> Path:
    """First free path of the form <stem><ext>, <stem>_2<ext>, ...

    `create` makes the folder; pass False to only look at the name that would be used."""
    if not extension.startswith("."):
        extension = f".{extension}"
    if create:
        directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / f"{stem}{extension}"
    counter = 2
    while candidate.exists():
        candidate = directory / f"{stem}_{counter}{extension}"
        counter += 1
        if counter > 9999:  # pathological; give up and use a timestamp
            stamp = datetime.now().strftime("%H%M%S%f")
            return directory / f"{stem}_{stamp}{extension}"
    return candidate
