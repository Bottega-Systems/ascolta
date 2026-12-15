"""Capture backend for audio arriving from the DAW bridge plugin.

Unlike the other two backends there is no OS device to open: a slot exists only while
some plugin instance is publishing to it. Enumeration is therefore a scan of the shared
memory names rather than a query to an audio API, and a "device" appears and disappears
as the plugin is added to or removed from a channel.

The stream runs its own polling thread. That is the one structural difference from
PortAudio and WASAPI, which both call us from a thread they own — here nobody calls, so
we have to go and look. The poll interval is well under the block sizes a DAW uses, and
the shared ring is large enough that a scheduling hiccup costs nothing.
"""

from __future__ import annotations

import threading
import time

import numpy as np

from ...logging_setup import get_logger
from .. import bridge_shm
from .base import (
    BackendError,
    BackendKind,
    CaptureBackend,
    CaptureStream,
    DeviceInfo,
    StreamConfig,
)

log = get_logger("backend.bridge")

#: Fast enough that a 256-frame block at 48 kHz (5.3 ms) is never late by more than a
#: block, cheap enough to be invisible: the thread is asleep the rest of the time.
POLL_SECONDS = 0.002


class BridgeStream(CaptureStream):
    def __init__(self, config: StreamConfig, reader: bridge_shm.BridgeReader) -> None:
        self._config = config
        self._reader = reader
        self._thread: threading.Thread | None = None
        self._running = threading.Event()
        self._rate = reader.sample_rate
        self._channels = reader.channels

    def start(self) -> None:
        if self._thread is not None:
            return
        self._running.set()
        self._thread = threading.Thread(
            target=self._pump, name="bridge-capture", daemon=True
        )
        self._thread.start()

    def _pump(self) -> None:
        missing_since = 0.0
        while self._running.is_set():
            try:
                block = self._reader.read_new()
            except Exception as exc:
                log.exception("Bridge read failed")
                self._config.on_error(f"Bridge read failed: {exc}")
                return

            if block is not None and block.size:
                self._config.on_block(block)

            # The DAW can unload the plugin without telling anyone. A stale heartbeat
            # is the only signal we get, so treat it as the device going away rather
            # than sitting forever on a stream that will never produce another sample.
            age = self._reader.heartbeat_age
            if age > bridge_shm.STALE_SECONDS:
                now = time.monotonic()
                if missing_since == 0.0:
                    missing_since = now
                elif now - missing_since > 1.0:
                    self._config.on_error(
                        "The bridge plugin stopped publishing (removed from the "
                        "channel, or the project was closed)."
                    )
                    return
            else:
                missing_since = 0.0

            time.sleep(POLL_SECONDS)

    def stop(self) -> None:
        self._running.clear()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def close(self) -> None:
        self.stop()
        self._reader.close()

    @property
    def actual_sample_rate(self) -> int:
        return int(self._rate)

    @property
    def actual_channels(self) -> int:
        return int(self._channels)

    @property
    def latency(self) -> float:
        return POLL_SECONDS


class BridgeBackend(CaptureBackend):
    kind = BackendKind.BRIDGE

    def __init__(self) -> None:
        self._slots: list[bridge_shm.BridgeInfo] = []

    def available(self) -> bool:
        return True

    def rescan(self) -> None:
        try:
            self._slots = bridge_shm.discover()
        except Exception:
            log.exception("Bridge scan failed")
            self._slots = []

    def enumerate(self) -> list[DeviceInfo]:
        if not self._slots:
            self.rescan()
        devices: list[DeviceInfo] = []
        for info in self._slots:
            devices.append(
                DeviceInfo(
                    backend=BackendKind.BRIDGE,
                    key=str(info.slot),
                    name=f"DAW bridge {info.slot + 1}",
                    host_api="Ascolta Bridge",
                    channels=info.channels,
                    default_sample_rate=float(info.sample_rate),
                    is_default=False,
                )
            )
        return devices

    def supported_sample_rates(
        self, device: DeviceInfo, candidates: tuple[int, ...]
    ) -> list[int]:
        # The DAW decides; we take what it publishes.
        return [int(device.default_sample_rate)]

    def open(self, config: StreamConfig) -> CaptureStream:
        try:
            slot = int(config.device.key)
        except ValueError as exc:
            raise BackendError(f"Bad bridge slot {config.device.key!r}") from exc

        reader = bridge_shm.BridgeReader(slot)
        if not reader.open():
            raise BackendError(
                "That bridge slot is no longer publishing. Check the plugin is still "
                "on a channel and the DAW is running."
            )
        if reader.heartbeat_age > bridge_shm.STALE_SECONDS:
            reader.close()
            raise BackendError("The bridge plugin is not sending audio.")
        return BridgeStream(config, reader)
