"""WASAPI loopback backend -- records whatever is playing out of an output device.

The PortAudio build that ships with sounddevice has no loopback support (verified: the
`PaWasapi_IsLoopback` symbol is absent from the bundled DLL), so system-audio capture goes
through the `soundcard` package, which talks to WASAPI directly.

soundcard's recorder is a blocking pull API rather than a callback, so each stream owns a
thread that pulls fixed-size blocks and feeds them to the same callback the PortAudio
backend uses. Everything above this file is unaware of the difference.
"""

from __future__ import annotations

import ctypes
import threading
import warnings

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

log = get_logger("backend.loopback")

_COINIT_MULTITHREADED = 0x0
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106


#: WASAPI objects belong to the apartment that created them. Opening a second capture
#: on an endpoint while the previous thread is still inside `record()` crashes deep in
#: the COM layer, so stream setup and teardown are serialised.
_stream_lock = threading.Lock()


class LoopbackStream(CaptureStream):
    def __init__(self, config: StreamConfig, device_key: str, channels: int) -> None:
        self._config = config
        self._device_key = device_key
        self._channels = channels
        self._running = threading.Event()
        self._started = threading.Event()
        self._finished = threading.Event()
        self._error: str | None = None
        self._thread: threading.Thread | None = None

    @property
    def actual_sample_rate(self) -> int:
        return self._config.sample_rate

    @property
    def actual_channels(self) -> int:
        return self._channels

    @property
    def latency(self) -> float:
        return self._config.block_size / max(1, self._config.sample_rate)

    def start(self) -> None:
        self._running.set()
        self._thread = threading.Thread(
            target=self._run, name="loopback-capture", daemon=True
        )
        self._thread.start()
        # Surface open failures synchronously so the UI can show a real message.
        if not self._started.wait(timeout=6.0):
            self._running.clear()
            raise BackendError(
                self._error or "Timed out opening the system-audio capture stream."
            )
        if self._error:
            raise BackendError(self._error)

    def stop(self) -> None:
        self._running.clear()

    def close(self) -> None:
        self._running.clear()
        thread = self._thread
        if thread is not None and thread.is_alive():
            # Wait properly: opening another capture on this endpoint before the old
            # thread has released its WASAPI client is a hard crash, not an error.
            if not self._finished.wait(timeout=6.0):
                log.error(
                    "Loopback capture thread is stuck; leaving it to finish on its own"
                )
            else:
                thread.join(timeout=2.0)
        self._thread = None

    def _run(self) -> None:
        # COM is initialised for the lifetime of this thread and deliberately never
        # uninitialised: soundcard's device objects are created here and released by
        # the garbage collector later, and tearing the apartment down first faults.
        _co_initialize()
        recorder_context = None
        try:
            import soundcard as sc

            with _stream_lock:
                microphone = sc.get_microphone(self._device_key, include_loopback=True)
                if microphone is None:
                    raise BackendError("The system-audio endpoint has disappeared.")
                recorder_context = microphone.recorder(
                    samplerate=self._config.sample_rate,
                    channels=self._channels,
                    blocksize=self._config.block_size,
                )
                recorder = recorder_context.__enter__()

            with warnings.catch_warnings():
                # soundcard warns on buffer discontinuities; route them to the log
                # instead of stderr, which does not exist in a windowed build.
                warnings.simplefilter("ignore")
                self._started.set()
                block_size = self._config.block_size
                while self._running.is_set():
                    data = recorder.record(numframes=block_size)
                    if data is None or data.shape[0] == 0:
                        continue
                    block = np.ascontiguousarray(data, dtype=np.float32)
                    self._config.on_block(block)
        except Exception as exc:
            self._error = _friendly_error(exc, self._config)
            log.exception("Loopback capture failed")
            if self._started.is_set():
                self._config.on_error(self._error)
        finally:
            if recorder_context is not None:
                try:
                    with _stream_lock:
                        recorder_context.__exit__(None, None, None)
                except Exception:
                    log.exception("Error closing the loopback recorder")
            self._started.set()  # unblock start() even on failure
            self._finished.set()


class LoopbackBackend(CaptureBackend):
    kind = BackendKind.LOOPBACK

    def __init__(self) -> None:
        self._sc = None

    def _lib(self):
        if self._sc is None:
            import soundcard

            self._sc = soundcard
        return self._sc

    def available(self) -> bool:
        try:
            self._lib()
            return True
        except Exception as exc:
            log.error("soundcard unavailable: %s", exc)
            return False

    def enumerate(self) -> list[DeviceInfo]:
        try:
            sc = self._lib()
        except Exception:
            return []

        devices: list[DeviceInfo] = []
        try:
            default_id = sc.default_speaker().id
        except Exception:
            default_id = None

        try:
            microphones = sc.all_microphones(include_loopback=True)
        except Exception as exc:
            log.error("Loopback enumeration failed: %s", exc)
            return devices

        for mic in microphones:
            # Physical inputs are already covered by the PortAudio backend, and listing
            # them twice under two APIs is exactly the confusion we are trying to avoid.
            if not getattr(mic, "isloopback", False):
                continue
            devices.append(
                DeviceInfo(
                    backend=BackendKind.LOOPBACK,
                    key=str(mic.id),
                    name=str(mic.name),
                    host_api="WASAPI Loopback",
                    channels=int(mic.channels) if mic.channels else 2,
                    default_sample_rate=48000.0,
                    is_default=(default_id is not None and mic.id == default_id),
                    is_loopback=True,
                )
            )
        return devices

    def supported_sample_rates(
        self, device: DeviceInfo, candidates: tuple[int, ...]
    ) -> list[int]:
        # WASAPI shared mode is opened with AUTOCONVERTPCM, so the mixer resamples to
        # whatever we ask for. Anything above the mixer rate is upsampled, not real
        # resolution, so offering the usual set is honest enough but capped at 96k.
        return [rate for rate in candidates if rate <= 96000] or [48000]

    def open(self, config: StreamConfig) -> CaptureStream:
        self._lib()  # fail early if soundcard is unavailable
        channels = max(1, min(config.channels, config.device.channels or 2))
        # The endpoint itself is resolved on the capture thread: WASAPI objects must be
        # created and used in the same COM apartment.
        return LoopbackStream(config, config.device.key, channels)


def _co_initialize() -> bool:
    """CoInitializeEx for the calling thread. Returns True if we own the uninit."""
    try:
        hr = ctypes.windll.ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
    except Exception:
        return False
    if hr == _RPC_E_CHANGED_MODE:
        return False
    return hr >= 0


def _co_uninitialize() -> None:
    try:
        ctypes.windll.ole32.CoUninitialize()
    except Exception:
        pass


def _friendly_error(exc: Exception, config: StreamConfig) -> str:
    text = str(exc)
    if "0x88890008" in text or "unsupported format" in text.lower():
        return (
            f"{config.device.name} rejected {config.sample_rate / 1000:g} kHz / "
            f"{config.channels} ch. Try 48 kHz stereo."
        )
    if "0x8889000a" in text or "in use" in text.lower():
        return f"{config.device.name} is held in exclusive mode by another application."
    return f"System-audio capture failed on {config.device.name}: {text}"
