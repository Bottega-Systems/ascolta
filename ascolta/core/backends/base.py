"""Capture backend interface.

A backend turns "some OS audio endpoint" into a stream of float32 blocks delivered to a
callback. Everything above this layer is backend-agnostic, which is what lets PortAudio
inputs and WASAPI loopback endpoints appear side by side in one device list.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

import numpy as np


class BackendKind(str, Enum):
    PORTAUDIO = "portaudio"
    LOOPBACK = "loopback"
    #: Audio pushed in from the DAW plugin rather than pulled from an OS endpoint.
    BRIDGE = "bridge"


@dataclass(frozen=True)
class DeviceInfo:
    """A capture source, uniquely identified by (backend, key)."""

    backend: BackendKind
    key: str  # backend-specific identifier (PortAudio index, WASAPI endpoint id)
    name: str
    host_api: str
    channels: int
    default_sample_rate: float
    is_default: bool = False
    is_loopback: bool = False

    @property
    def uid(self) -> str:
        return f"{self.backend.value}:{self.key}"

    @property
    def display_name(self) -> str:
        if self.backend is BackendKind.BRIDGE:
            return f"{self.name}  [plugin]"
        if self.is_loopback:
            return f"{self.name}  [system audio]"
        return f"{self.name}  [{self.host_api}]"

    @property
    def detail(self) -> str:
        bits = [
            f"API: {self.host_api}",
            f"Channels: {self.channels}",
            f"Native rate: {self.default_sample_rate / 1000:g} kHz",
        ]
        if self.backend is BackendKind.BRIDGE:
            bits.append("Audio sent from the Ascolta plugin in your DAW.")
            bits.append("Analyses that one channel, wherever the plugin sits.")
        if self.is_loopback:
            bits.append("Captures everything playing on this output.")
        if self.is_default:
            bits.append("System default input.")
        return "\n".join(bits)


@dataclass
class StreamConfig:
    device: DeviceInfo
    sample_rate: int = 48000
    channels: int = 2
    block_size: int = 1024
    exclusive: bool = False
    #: Called from the capture thread with a float32 array shaped (frames, channels).
    on_block: Callable[[np.ndarray], None] = field(default=lambda block: None)
    #: Called from the capture thread when the stream fails irrecoverably.
    on_error: Callable[[str], None] = field(default=lambda message: None)
    #: Called from the capture thread when PortAudio reports over/underflow.
    on_xrun: Callable[[str], None] = field(default=lambda message: None)


class CaptureStream(abc.ABC):
    """An open capture stream."""

    @abc.abstractmethod
    def start(self) -> None: ...

    @abc.abstractmethod
    def stop(self) -> None: ...

    @abc.abstractmethod
    def close(self) -> None: ...

    @property
    @abc.abstractmethod
    def actual_sample_rate(self) -> int: ...

    @property
    @abc.abstractmethod
    def actual_channels(self) -> int: ...

    @property
    def latency(self) -> float:
        return 0.0


class CaptureBackend(abc.ABC):
    """Enumerates devices and opens streams for one audio API."""

    kind: BackendKind

    @abc.abstractmethod
    def available(self) -> bool: ...

    @abc.abstractmethod
    def enumerate(self) -> list[DeviceInfo]: ...

    @abc.abstractmethod
    def open(self, config: StreamConfig) -> CaptureStream: ...

    def rescan(self) -> None:
        """Re-read the OS device list (hot-plug support)."""

    def supported_sample_rates(
        self, device: DeviceInfo, candidates: tuple[int, ...]
    ) -> list[int]:
        return list(candidates)


class BackendError(RuntimeError):
    """Raised when a stream cannot be opened or fails while running."""
