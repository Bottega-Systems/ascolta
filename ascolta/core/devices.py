"""Unified device registry across all capture backends."""

from __future__ import annotations

from ..logging_setup import get_logger
from .backends import (
    BackendKind,
    BridgeBackend,
    CaptureBackend,
    DeviceInfo,
    LoopbackBackend,
    PortAudioBackend,
    api_rank,
)
from .formats import COMMON_SAMPLE_RATES

log = get_logger("devices")


class DeviceRegistry:
    """Enumerates every capture source the OS exposes, from every backend."""

    def __init__(self, backends: list[CaptureBackend] | None = None) -> None:
        if backends is None:
            backends = [PortAudioBackend(), LoopbackBackend(), BridgeBackend()]
        self._backends = {backend.kind: backend for backend in backends}
        self._devices: list[DeviceInfo] = []
        self._all_devices: list[DeviceInfo] = []
        self._rate_cache: dict[str, list[int]] = {}
        #: When False, the same physical device exposed by several host APIs is shown
        #: once, under the best-quality API.
        self.show_all_apis = False

    @property
    def devices(self) -> list[DeviceInfo]:
        return list(self._all_devices if self.show_all_apis else self._devices)

    @property
    def all_devices(self) -> list[DeviceInfo]:
        return list(self._all_devices)

    def backend_for(self, device: DeviceInfo) -> CaptureBackend:
        backend = self._backends.get(device.backend)
        if backend is None:
            raise KeyError(f"No backend registered for {device.backend}")
        return backend

    def refresh(self, rescan: bool = True) -> list[DeviceInfo]:
        """Re-enumerate. `rescan` also asks backends to re-read the OS device list."""
        collected: list[DeviceInfo] = []
        for kind, backend in self._backends.items():
            if not backend.available():
                continue
            try:
                if rescan:
                    backend.rescan()
                collected.extend(backend.enumerate())
            except Exception:
                log.exception("Enumeration failed for backend %s", kind)

        collected.sort(key=_sort_key)
        self._all_devices = collected
        self._devices = _deduplicate(collected)
        self._rate_cache.clear()
        log.info(
            "Found %d capture sources (%d after API de-duplication, %d loopback)",
            len(collected),
            len(self._devices),
            sum(1 for d in collected if d.is_loopback),
        )
        return self.devices

    def get(self, uid: str) -> DeviceInfo | None:
        for device in self._all_devices:
            if device.uid == uid:
                return device
        return None

    def find_by_name(self, name: str) -> DeviceInfo | None:
        if not name:
            return None
        lowered = name.lower()
        for device in self.devices:
            if device.name.lower() == lowered:
                return device
        for device in self.devices:
            if lowered in device.name.lower():
                return device
        return None

    def recommended(self) -> DeviceInfo | None:
        """Best default: the system default input, else the highest-ranked API."""
        devices = self.devices
        if not devices:
            return None
        for device in devices:
            if device.is_default and not device.is_loopback:
                return device
        return devices[0]

    def supported_sample_rates(self, device: DeviceInfo) -> list[int]:
        cached = self._rate_cache.get(device.uid)
        if cached is not None:
            return cached
        try:
            rates = self.backend_for(device).supported_sample_rates(
                device, COMMON_SAMPLE_RATES
            )
        except Exception:
            log.exception("Sample-rate probe failed for %s", device.name)
            rates = [44100, 48000]
        self._rate_cache[device.uid] = rates
        return rates

    def filter(self, text: str = "", loopback: bool | None = None) -> list[DeviceInfo]:
        results = self.devices
        if loopback is not None:
            results = [d for d in results if d.is_loopback is loopback]
        if text:
            needle = text.lower()
            results = [
                d
                for d in results
                if needle in d.name.lower() or needle in d.host_api.lower()
            ]
        return results


def _dedup_key(device: DeviceInfo) -> str:
    # MME truncates device names to 31 characters, so compare on that prefix to catch
    # "Headset Microphone (Oculus Virt" and its WASAPI twin as the same endpoint.
    return f"{device.is_loopback}:{device.name.strip().lower()[:31]}"


def _deduplicate(devices: list[DeviceInfo]) -> list[DeviceInfo]:
    """Keep one entry per physical endpoint, preferring the best host API."""
    best: dict[str, DeviceInfo] = {}
    for device in devices:
        key = _dedup_key(device)
        incumbent = best.get(key)
        if incumbent is None:
            best[key] = device
            continue
        if _quality(device) < _quality(incumbent):
            best[key] = device
    return sorted(best.values(), key=_sort_key)


def _quality(device: DeviceInfo) -> tuple[int, int]:
    # Lower is better: prefer the API that reports the most channels at the best rank.
    rank = api_rank(device.host_api) if device.backend is BackendKind.PORTAUDIO else -1
    return (rank, -device.channels)


def _sort_key(device: DeviceInfo) -> tuple:
    # Bridge slots first when present, because a plugin only appears in the list at all
    # if the user just put it on a channel, which makes it what they are looking for.
    # Then loopback (the headline feature), then default input, then API quality.
    return (
        0 if device.backend is BackendKind.BRIDGE else 1,
        0 if device.is_loopback else 1,
        0 if device.is_default else 1,
        api_rank(device.host_api) if device.backend is BackendKind.PORTAUDIO else 0,
        device.name.lower(),
    )
