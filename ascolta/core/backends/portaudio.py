"""PortAudio capture backend (physical inputs: mics, line-in, Stereo Mix)."""

from __future__ import annotations

import numpy as np

from ...logging_setup import get_logger
from .base import (
    BackendError,
    BackendKind,
    CaptureBackend,
    CaptureStream,
    DeviceInfo,
    StreamConfig,
)

log = get_logger("backend.portaudio")

#: Host APIs in descending order of preference when auto-picking a device.
API_PRIORITY = (
    "Windows WASAPI",
    "ASIO",
    "Windows WDM-KS",
    "Windows DirectSound",
    "MME",
)

#: PortAudio exposes these aggregate endpoints; they are confusing and rarely what
#: anyone wants, so they are hidden from the device list.
_HIDDEN_NAMES = ("Microsoft Sound Mapper", "Primary Sound Capture Driver")


def api_rank(host_api: str) -> int:
    for index, name in enumerate(API_PRIORITY):
        if name.lower() in host_api.lower():
            return index
    return len(API_PRIORITY)


class PortAudioStream(CaptureStream):
    def __init__(self, config: StreamConfig, stream, sample_rate: int, channels: int):
        self._config = config
        self._stream = stream
        self._sample_rate = sample_rate
        self._channels = channels

    @property
    def actual_sample_rate(self) -> int:
        return self._sample_rate

    @property
    def actual_channels(self) -> int:
        return self._channels

    @property
    def latency(self) -> float:
        try:
            return float(self._stream.latency)
        except Exception:
            return 0.0

    def start(self) -> None:
        self._stream.start()

    def stop(self) -> None:
        try:
            if self._stream.active:
                self._stream.stop()
        except Exception as exc:  # device yanked mid-stream
            log.warning("Error stopping stream: %s", exc)

    def close(self) -> None:
        try:
            self._stream.close(ignore_errors=True)
        except Exception as exc:
            log.warning("Error closing stream: %s", exc)


class PortAudioBackend(CaptureBackend):
    kind = BackendKind.PORTAUDIO

    def __init__(self) -> None:
        self._sd = None

    def _lib(self):
        if self._sd is None:
            import sounddevice as sd

            self._sd = sd
        return self._sd

    def available(self) -> bool:
        try:
            self._lib()
            return True
        except Exception as exc:
            log.error("sounddevice unavailable: %s", exc)
            return False

    def rescan(self) -> None:
        """Re-initialise PortAudio so newly plugged devices appear.

        PortAudio snapshots the device list at init; without this the refresh button is
        a no-op for anything hot-plugged after launch.
        """
        sd = self._lib()
        try:
            sd._terminate()
            sd._initialize()
        except Exception as exc:
            log.warning("PortAudio re-init failed: %s", exc)

    def enumerate(self) -> list[DeviceInfo]:
        sd = self._lib()
        devices: list[DeviceInfo] = []
        try:
            default_input = sd.default.device
            default_index = (
                default_input[0]
                if isinstance(default_input, (list, tuple))
                else default_input
            )
        except Exception:
            default_index = -1

        try:
            raw = sd.query_devices()
        except Exception as exc:
            log.error("query_devices failed: %s", exc)
            return devices

        for index, info in enumerate(raw):
            if info["max_input_channels"] < 1:
                continue
            name = str(info["name"]).strip()
            if any(hidden.lower() in name.lower() for hidden in _HIDDEN_NAMES):
                continue
            try:
                host_api = sd.query_hostapis(info["hostapi"])["name"]
            except Exception:
                host_api = "Unknown"

            devices.append(
                DeviceInfo(
                    backend=BackendKind.PORTAUDIO,
                    key=str(index),
                    name=name,
                    host_api=host_api,
                    channels=int(info["max_input_channels"]),
                    default_sample_rate=float(info["default_samplerate"]),
                    is_default=(index == default_index),
                )
            )
        return devices

    def supported_sample_rates(
        self, device: DeviceInfo, candidates: tuple[int, ...]
    ) -> list[int]:
        sd = self._lib()
        supported: list[int] = []
        for rate in candidates:
            try:
                sd.check_input_settings(
                    device=int(device.key),
                    samplerate=rate,
                    channels=min(2, device.channels),
                    dtype="float32",
                )
                supported.append(rate)
            except Exception:
                continue
        if not supported:
            supported = [int(device.default_sample_rate) or 44100]
        return supported

    def open(self, config: StreamConfig) -> CaptureStream:
        sd = self._lib()
        device_index = int(config.device.key)
        channels = max(1, min(config.channels, config.device.channels))

        extra = None
        if config.exclusive and "wasapi" in config.device.host_api.lower():
            try:
                extra = sd.WasapiSettings(exclusive=True)
            except Exception:
                extra = None

        on_block = config.on_block
        on_xrun = config.on_xrun

        def callback(indata, frames, time_info, status):
            # Real-time thread: copy out and return. No allocation beyond the copy, no
            # locks, no I/O, and above all no UI calls.
            if status:
                on_xrun(str(status))
            on_block(indata.copy())

        try:
            stream = sd.InputStream(
                samplerate=config.sample_rate,
                device=device_index,
                channels=channels,
                dtype="float32",
                blocksize=config.block_size,
                latency="low",
                callback=callback,
                finished_callback=None,
                extra_settings=extra,
            )
        except Exception as exc:
            raise BackendError(_friendly_error(exc, config)) from exc

        return PortAudioStream(config, stream, config.sample_rate, channels)


def _friendly_error(exc: Exception, config: StreamConfig) -> str:
    text = str(exc)
    lowered = text.lower()
    if "invalid sample rate" in lowered or "sample rate" in lowered:
        return (
            f"{config.device.name} does not support "
            f"{config.sample_rate / 1000:g} kHz. Try 44.1 or 48 kHz."
        )
    if "device unavailable" in lowered or "in use" in lowered:
        return (
            f"{config.device.name} is in use by another application, or its exclusive "
            "mode is held. Close the other app and try again."
        )
    if "invalid number of channels" in lowered:
        return f"{config.device.name} does not support {config.channels} channels."
    if "invalid device" in lowered:
        return "That device is no longer connected. Refresh the device list."
    return f"Could not open {config.device.name}: {text}"
