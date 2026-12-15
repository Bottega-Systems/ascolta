"""Output format definitions and libsndfile subtype mapping."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class AudioFormat(Enum):
    WAV = "wav"
    FLAC = "flac"
    OGG = "ogg"

    @property
    def extension(self) -> str:
        return f".{self.value}"

    @property
    def container(self) -> str:
        return {"wav": "WAV", "flac": "FLAC", "ogg": "OGG"}[self.value]

    @property
    def label(self) -> str:
        return {"wav": "WAV", "flac": "FLAC", "ogg": "OGG (Vorbis)"}[self.value]

    @property
    def is_lossless(self) -> bool:
        return self is not AudioFormat.OGG

    def supported_bit_depths(self) -> tuple[int, ...]:
        if self is AudioFormat.WAV:
            return (16, 24, 32)
        if self is AudioFormat.FLAC:
            return (16, 24)
        return ()

    def subtype(self, bit_depth: int = 24) -> str | None:
        """libsndfile subtype for the requested depth, or None to let it choose."""
        if self is AudioFormat.OGG:
            return "VORBIS"
        if self is AudioFormat.FLAC:
            return "PCM_24" if bit_depth >= 24 else "PCM_16"
        return {16: "PCM_16", 24: "PCM_24", 32: "FLOAT"}.get(bit_depth, "PCM_24")

    def bytes_per_frame(self, channels: int, bit_depth: int = 24) -> float:
        """Approximate on-disk size per frame, used for the running size readout."""
        if self is AudioFormat.OGG:
            return channels * 0.5  # ~128 kbps stereo at 44.1k
        if self is AudioFormat.FLAC:
            return channels * (bit_depth / 8) * 0.6  # typical compression ratio
        return channels * (bit_depth / 8)

    @classmethod
    def from_string(cls, value: str) -> "AudioFormat":
        try:
            return cls(value.strip().lower().lstrip("."))
        except ValueError:
            return cls.WAV


@dataclass(frozen=True)
class SampleRateOption:
    rate: int

    @property
    def label(self) -> str:
        return f"{self.rate / 1000:g} kHz"


COMMON_SAMPLE_RATES: tuple[int, ...] = (44100, 48000, 88200, 96000, 176400, 192000)
