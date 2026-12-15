"""The device registry and the parts of the three backends that need no hardware.

PortAudio is replaced by a small fake module, so enumeration, the stream callback and
the error messages are exercised without a sound card. The bridge is exercised for
real, through shared memory, under a slot name of its own so it cannot meet a running
Ascolta or plugin.

No sound card needed. Usage: python tools/test_w1_core_devices.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

import logging
import os
import struct
import time
from multiprocessing import shared_memory

from ascolta.core import bridge_shm
from ascolta.core.backends import (
    BackendError,
    BackendKind,
    BridgeBackend,
    CaptureBackend,
    DeviceInfo,
    LoopbackBackend,
    PortAudioBackend,
    StreamConfig,
    api_rank,
)
from ascolta.core.backends import loopback as loopback_module
from ascolta.core.backends import portaudio as portaudio_module
from ascolta.core.bridge_shm import BridgeReader, BridgeWriter
from ascolta.core.devices import DeviceRegistry

logging.disable(logging.CRITICAL)  # the failures below are provoked on purpose

failures: list[str] = []
known: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail else ''}")
    if not ok:
        failures.append(name)


def check_known(name: str, ok: bool, finding: str, detail: str = "") -> None:
    """Asserts the correct behaviour for a reported finding; not in the exit code."""
    print(f"  {'KNOWN-PASS' if ok else 'KNOWN-FAIL'}  [{finding}] {name}"
          f"{('  -- ' + detail) if detail else ''}")
    if not ok:
        known.append(f"{finding}: {name}")


def finish() -> int:
    print()
    if known:
        print(f"{len(known)} known finding(s) still open: {', '.join(known)}")
    if failures:
        print(f"{len(failures)} FAILED: {', '.join(failures)}")
        return 1
    print("all checks passed")
    return 0


def device(key: str, name: str, api: str = "Windows WASAPI", channels: int = 2,
           default: bool = False, loopback: bool = False,
           backend: BackendKind = BackendKind.PORTAUDIO) -> DeviceInfo:
    return DeviceInfo(backend, key, name, api, channels, 48000.0, default, loopback)


class ListBackend(CaptureBackend):
    def __init__(self, kind: BackendKind, devices: list[DeviceInfo]) -> None:
        self.kind = kind
        self.devices = devices
        self.is_available = True
        self.rescans = 0
        self.raise_on_enumerate = False
        self.rate_probes = 0
        self.raise_on_rates = False

    def available(self) -> bool:
        return self.is_available

    def rescan(self) -> None:
        self.rescans += 1

    def enumerate(self) -> list[DeviceInfo]:
        if self.raise_on_enumerate:
            raise RuntimeError("driver exploded")
        return list(self.devices)

    def open(self, config: StreamConfig):
        raise BackendError("not in this test")

    def supported_sample_rates(self, dev, candidates):
        self.rate_probes += 1
        if self.raise_on_rates:
            raise RuntimeError("probe failed")
        return [44100, 48000, 96000]


def test_device_info() -> None:
    print("DeviceInfo")
    mic = device("7", "Studio Mic", default=True)
    speakers = device("{0.0.0}", "Speakers", "WASAPI Loopback", loopback=True,
                      backend=BackendKind.LOOPBACK)
    bridge = device("0", "DAW bridge 1", "Ascolta Bridge", backend=BackendKind.BRIDGE)
    check("uid is backend:key",
          (mic.uid, speakers.uid, bridge.uid) == ("portaudio:7", "loopback:{0.0.0}", "bridge:0"))
    check("display names say what kind of source it is",
          mic.display_name == "Studio Mic  [Windows WASAPI]"
          and speakers.display_name == "Speakers  [system audio]"
          and bridge.display_name == "DAW bridge 1  [plugin]")
    check("the detail text lists API, channels and native rate, and what is special",
          mic.detail.splitlines()[:3] == ["API: Windows WASAPI", "Channels: 2", "Native rate: 48 kHz"]
          and "System default input." in mic.detail
          and "Captures everything playing on this output." in speakers.detail
          and "plugin" in bridge.detail)
    check("a DeviceInfo is immutable and usable as a dictionary key",
          {mic: 1}[device("7", "Studio Mic", default=True)] == 1)
    ranks = [api_rank(n) for n in ("Windows WASAPI", "ASIO", "Windows WDM-KS",
                                   "Windows DirectSound", "MME", "Something Else")]
    check("api_rank orders WASAPI, ASIO, WDM-KS, DirectSound, MME, then anything else",
          ranks == [0, 1, 2, 3, 4, 5] and api_rank("windows wasapi") == 0)


def test_registry() -> None:
    print("DeviceRegistry")
    long_name = "Headset Microphone (Some Virtual Audio Device)"
    inputs = ListBackend(BackendKind.PORTAUDIO, [
        device("1", long_name[:31], "MME"),
        device("2", long_name, "Windows DirectSound"),
        device("3", long_name, "Windows WASAPI"),
        device("4", "Line In", "Windows WDM-KS", channels=2),
        device("5", "Line In", "Windows WDM-KS", channels=8),
        device("6", "Zebra Mic", "Windows WASAPI", default=True),
        device("7", "Speakers", "Windows WASAPI"),
    ])
    outputs = ListBackend(BackendKind.LOOPBACK, [
        device("a", "Speakers", "WASAPI Loopback", loopback=True, backend=BackendKind.LOOPBACK),
        device("b", "Headphones", "WASAPI Loopback", default=True, loopback=True,
               backend=BackendKind.LOOPBACK),
    ])
    plugin = ListBackend(BackendKind.BRIDGE, [
        device("0", "DAW bridge 1", "Ascolta Bridge", backend=BackendKind.BRIDGE),
    ])
    registry = DeviceRegistry([inputs, outputs, plugin])
    check("before the first refresh the list is empty and nothing is recommended",
          registry.devices == [] and registry.recommended() is None
          and registry.get("portaudio:1") is None)

    shown = registry.refresh()
    keys = [d.key for d in shown]
    check("refresh asks every backend to rescan, once",
          (inputs.rescans, outputs.rescans, plugin.rescans) == (1, 1, 1))
    check("the same device under MME, DirectSound and WASAPI is listed once, as WASAPI",
          "3" in keys and "1" not in keys and "2" not in keys)
    check("between two entries on the same API the one with more channels is kept",
          "5" in keys and "4" not in keys)
    check("an output's loopback and an input of the same name are never merged",
          "7" in keys and "a" in keys)
    check("the list runs: plugin, system audio (default first), default input, the rest by name",
          keys == ["0", "b", "a", "6", "3", "7", "5"], str(keys))
    check("all_devices keeps every entry, and get() finds one that de-duplication hid",
          len(registry.all_devices) == 10 and registry.get("portaudio:1").host_api == "MME")
    registry.show_all_apis = True
    check("show_all_apis lists every host API separately", len(registry.devices) == 10)
    registry.show_all_apis = False
    listing = registry.devices
    listing.clear()
    check("the list handed out is a copy", len(registry.devices) == 7)

    check("recommended() is the default input, not the default output",
          registry.recommended().key == "6")
    check("find_by_name prefers an exact match over a partial one, ignoring case",
          registry.find_by_name("speakers").key == "a" and registry.find_by_name("zebra").key == "6"
          and registry.find_by_name("") is None and registry.find_by_name("nothing like it") is None)
    check("filter narrows by text in the name or the API, and by loopback",
          [d.key for d in registry.filter("line")] == ["5"]
          and [d.key for d in registry.filter("wdm")] == ["5"]
          and [d.key for d in registry.filter(loopback=True)] == ["b", "a"]
          and len(registry.filter(loopback=False)) == 5
          and registry.filter("speakers", loopback=False)[0].key == "7")

    mic = registry.get("portaudio:6")
    first = registry.supported_sample_rates(mic)
    registry.supported_sample_rates(mic)
    check("sample rates are probed once per device and then remembered",
          first == [44100, 48000, 96000] and inputs.rate_probes == 1)
    registry.refresh(rescan=False)
    registry.supported_sample_rates(mic)
    check("a refresh forgets the remembered rates, and rescan=False skips the rescan",
          inputs.rate_probes == 2 and inputs.rescans == 1)
    inputs.raise_on_rates = True
    registry.refresh(rescan=False)
    check("a probe that fails falls back to 44.1 and 48 kHz",
          registry.supported_sample_rates(mic) == [44100, 48000])

    check("backend_for returns the backend that owns the device",
          registry.backend_for(mic) is inputs and registry.backend_for(registry.get("bridge:0")) is plugin)
    lone = DeviceRegistry([inputs])
    try:
        lone.backend_for(registry.get("loopback:a"))
        raised = False
    except KeyError:
        raised = True
    check("backend_for a device whose backend is not registered raises KeyError", raised)

    inputs.raise_on_enumerate = True
    outputs.is_available = False
    survivors = [d.key for d in registry.refresh()]
    check("a backend that raises or is unavailable is skipped; the others still list",
          survivors == ["0"])
    inputs.raise_on_enumerate = False
    inputs.devices = [device("9", "Only Mic", "MME")]
    check("with no default input, recommended() is the first in the list",
          [d.key for d in registry.refresh()] == ["0", "9"] and registry.recommended().key == "0")


class FakeInputStream:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.active = False
        self.latency = 0.012
        self.calls: list[str] = []

    def start(self) -> None:
        self.active = True
        self.calls.append("start")

    def stop(self) -> None:
        self.active = False
        self.calls.append("stop")

    def close(self, ignore_errors: bool = False) -> None:
        self.calls.append("close")


class FakeSoundDevice:
    """The handful of sounddevice names the backend uses."""

    class default:
        device = (2, 5)

    def __init__(self) -> None:
        self.devices = [
            {"name": "Microsoft Sound Mapper - Input", "max_input_channels": 2,
             "default_samplerate": 44100.0, "hostapi": 0},
            {"name": "Speakers (output only)", "max_input_channels": 0,
             "default_samplerate": 48000.0, "hostapi": 1},
            {"name": "  Studio Mic  ", "max_input_channels": 1,
             "default_samplerate": 48000.0, "hostapi": 1},
            {"name": "Interface", "max_input_channels": 8,
             "default_samplerate": 96000.0, "hostapi": 9},
        ]
        self.calls: list[str] = []
        self.open_error: Exception | None = None
        self.streams: list[FakeInputStream] = []
        self.good_rates = {44100, 48000}

    def query_devices(self):
        return self.devices

    def query_hostapis(self, index):
        if index == 9:
            raise RuntimeError("no such host api")
        return {"name": ["MME", "Windows WASAPI"][index]}

    def _terminate(self) -> None:
        self.calls.append("terminate")

    def _initialize(self) -> None:
        self.calls.append("initialize")

    def check_input_settings(self, device, samplerate, channels, dtype) -> None:
        if samplerate not in self.good_rates:
            raise ValueError("Invalid sample rate")

    def WasapiSettings(self, exclusive: bool = False):
        return ("wasapi-settings", exclusive)

    def InputStream(self, **kwargs):
        if self.open_error is not None:
            raise self.open_error
        stream = FakeInputStream(**kwargs)
        self.streams.append(stream)
        return stream


def test_portaudio() -> None:
    print("PortAudio backend (fake sounddevice)")
    backend = PortAudioBackend()
    sd = FakeSoundDevice()
    backend._sd = sd
    check("the backend reports itself available once its library is loaded", backend.available())
    devices = backend.enumerate()
    check("output-only devices and the Sound Mapper are left out",
          [d.name for d in devices] == ["Studio Mic", "Interface"])
    check("names are stripped; key, API, channels, rate and the default flag are filled in",
          devices[0] == DeviceInfo(BackendKind.PORTAUDIO, "2", "Studio Mic", "Windows WASAPI", 1,
                                   48000.0, True, False))
    check("a host API that cannot be queried is named Unknown",
          devices[1].host_api == "Unknown" and not devices[1].is_default)
    backend.rescan()
    check("rescan() re-initialises PortAudio so hot-plugged devices appear",
          sd.calls == ["terminate", "initialize"])
    check("supported_sample_rates keeps the rates the device accepts",
          backend.supported_sample_rates(devices[0], (44100, 48000, 96000)) == [44100, 48000])
    sd.good_rates = set()
    check("... and falls back to the device's own rate when none is accepted",
          backend.supported_sample_rates(devices[1], (44100, 48000)) == [96000])
    sd.good_rates = {44100, 48000}

    blocks: list[np.ndarray] = []
    xruns: list[str] = []
    config = StreamConfig(devices[0], 48000, 2, 256, exclusive=True,
                          on_block=blocks.append, on_xrun=xruns.append)
    stream = backend.open(config)
    opened = sd.streams[-1].kwargs
    check("the stream is opened on the right device, as float32, at the asked size",
          opened["device"] == 2 and opened["dtype"] == "float32" and opened["blocksize"] == 256
          and opened["samplerate"] == 48000)
    check("channels are limited to what the device has",
          opened["channels"] == 1 and stream.actual_channels == 1 and stream.actual_sample_rate == 48000)
    check("exclusive mode is passed to a WASAPI device",
          opened["extra_settings"] == ("wasapi-settings", True))
    other = backend.open(StreamConfig(devices[1], 48000, 2, 256, exclusive=True))
    check("... and not to a device on any other API",
          sd.streams[-1].kwargs["extra_settings"] is None and other.actual_channels == 2)

    indata = np.full((256, 1), 0.25, dtype=np.float32)
    opened["callback"](indata, 256, None, None)
    indata[:] = 9.0  # PortAudio reuses its buffer after the callback returns
    check("the callback hands on a copy, so PortAudio reusing its buffer cannot change it",
          len(blocks) == 1 and float(blocks[0].max()) == 0.25 and blocks[0].shape == (256, 1))
    opened["callback"](indata, 256, None, "input overflow")
    check("a status flag is reported as an xrun, and the block is still delivered",
          xruns == ["input overflow"] and len(blocks) == 2)

    stream.start()
    stream.stop()
    stream.stop()
    stream.close()
    check("start, stop and close reach the stream; stopping twice stops once",
          sd.streams[0].calls == ["start", "stop", "close"] and stream.latency == 0.012)

    messages = []
    for text in ("Invalid sample rate [PaErrorCode -9997]", "Device unavailable",
                 "Invalid number of channels", "Invalid device", "Unanticipated host error"):
        sd.open_error = RuntimeError(text)
        try:
            backend.open(config)
            messages.append("")
        except BackendError as exc:
            messages.append(str(exc))
    check("PortAudio's errors are turned into sentences about the device",
          messages == [
              "Studio Mic does not support 48 kHz. Try 44.1 or 48 kHz.",
              "Studio Mic is in use by another application, or its exclusive mode is held. "
              "Close the other app and try again.",
              "Studio Mic does not support 2 channels.",
              "That device is no longer connected. Refresh the device list.",
              "Could not open Studio Mic: Unanticipated host error",
          ], str(messages))


def test_loopback() -> None:
    print("loopback backend (no endpoint opened)")
    backend = LoopbackBackend()
    speakers = device("{id}", "Speakers", "WASAPI Loopback", loopback=True,
                      backend=BackendKind.LOOPBACK)
    check("loopback offers the common rates up to 96 kHz",
          backend.supported_sample_rates(speakers, (44100, 48000, 96000, 192000))
          == [44100, 48000, 96000])
    check("... and 48 kHz if every candidate is above that",
          backend.supported_sample_rates(speakers, (176400, 192000)) == [48000])
    config = StreamConfig(speakers, 96000, 2)
    messages = [
        loopback_module._friendly_error(RuntimeError("Error 0x88890008"), config),
        loopback_module._friendly_error(RuntimeError("Error 0x8889000a"), config),
        loopback_module._friendly_error(RuntimeError("odd"), config),
    ]
    check("WASAPI error codes are put in plain words",
          messages == ["Speakers rejected 96 kHz / 2 ch. Try 48 kHz stereo.",
                       "Speakers is held in exclusive mode by another application.",
                       "System-audio capture failed on Speakers: odd"], str(messages))
    stream = loopback_module.LoopbackStream(config, "{id}", 2)
    check("a loopback stream reports the rate and channels it was asked for, and one block of latency",
          stream.actual_sample_rate == 96000 and stream.actual_channels == 2
          and abs(stream.latency - 1024 / 96000) < 1e-12)
    stream.stop()
    stream.close()
    check("stopping and closing a stream that was never started is harmless",
          stream._thread is None)
    check("portaudio's friendly error handles every branch without the device being real",
          "no longer connected" in portaudio_module._friendly_error(RuntimeError("Invalid device"), config))


def header(magic=bridge_shm.MAGIC, version=1, size=48, capacity=1024, channels=2, rate=48000,
           written=0, beat=0) -> bytes:
    return struct.pack("<IIIIIIQQII", magic, version, size, capacity, channels, rate,
                       written, beat, 1, 0)


def test_bridge() -> None:
    print("bridge shared memory")
    # A private slot name: this test must not see, or be seen by, a real plugin.
    original_name, original_slots = bridge_shm.SLOT_NAME, bridge_shm.MAX_SLOTS
    bridge_shm.SLOT_NAME = f"AscoltaW1Test{os.getpid()}_{{}}"
    bridge_shm.MAX_SLOTS = 3
    writer = None
    try:
        check("with no producer, a reader does not open and discover() finds nothing",
              not BridgeReader(0).open() and bridge_shm.discover() == [])

        good = bridge_shm.BridgeReader._parse(header())
        check("a well-formed header parses to (channels, rate, capacity, header size)",
              good == (2, 48000, 1024, 48))
        rejected = []
        for label, raw in (("magic", header(magic=0)), ("version", header(version=2)),
                           ("header size", header(size=44)), ("unaligned header", header(size=50)),
                           ("huge header", header(size=8192)), ("channels", header(channels=0)),
                           ("too many channels", header(channels=9)), ("rate", header(rate=1000)),
                           ("capacity", header(capacity=64)), ("huge capacity", header(capacity=1 << 23))):
            try:
                bridge_shm.BridgeReader._parse(raw)
            except ValueError:
                rejected.append(label)
        check("a header with a bad magic, version, size, channel count, rate or capacity is refused",
              len(rejected) == 10, str(rejected))
        check("a larger, 4-byte-aligned header is accepted (a newer producer may grow it)",
              bridge_shm.BridgeReader._parse(header(size=64)) == (2, 48000, 1024, 64))

        writer = BridgeWriter(1, channels=2, sample_rate=44100, capacity=1024)
        reader = BridgeReader(1)
        check("a reader opens a published slot and learns its format",
              reader.open() and reader.is_open and reader.channels == 2
              and reader.sample_rate == 44100 and reader.open())
        info = reader.info()
        check("info() describes the slot, and a fresh producer is live",
              info.slot == 1 and info.capacity == 1024 and info.frames_written == 0
              and info.live and info.age < 1.0)
        check("nothing new yet: read_new() is None", reader.read_new() is None)

        def block(start: int, frames: int) -> np.ndarray:
            left = np.arange(start, start + frames, dtype=np.float32)
            return np.stack([left, -left], axis=1)

        writer.write(block(0, 300))
        got = reader.read_new()
        check("a block comes back exactly, shaped (frames, channels)",
              got is not None and np.array_equal(got, block(0, 300)))
        check("a second read returns nothing: each frame is delivered once", reader.read_new() is None)
        writer.write(block(300, 600))
        writer.write(block(900, 400))  # wraps the 1024-frame ring
        got = reader.read_new()
        check("a read across the wrap point is contiguous",
              got is not None and np.array_equal(got, block(300, 1000)))
        writer.write(block(1300, 500))
        part = reader.read_new(limit=200)
        rest = reader.read_new()
        check("limit splits a read without losing or repeating frames",
              np.array_equal(part, block(1300, 200)) and np.array_equal(rest, block(1500, 300)))
        writer.write(block(1800, 800))
        writer.write(block(2600, 800))  # 1600 unread frames in a 1024-frame ring
        got = reader.read_new()
        check("after an overrun the reader resumes at the oldest frame that survives",
              got is not None and got.shape[0] == 1024 and np.array_equal(got, block(2376, 1024)))
        check("frames_written follows the producer's counter",
              reader.frames_written == writer._written)

        late = BridgeReader(1)
        late.open()
        check("a reader that joins late starts from now, not from the ring's old contents",
              late.read_new() is None)
        late.close()

        found = bridge_shm.discover()
        check("discover() lists the live slot and only that",
              [(i.slot, i.channels, i.sample_rate) for i in found] == [(1, 2, 44100)])

        backend = BridgeBackend()
        backend.rescan()
        devices = backend.enumerate()
        check("the backend lists the slot as 'DAW bridge 2' with its channels and rate",
              len(devices) == 1 and devices[0].name == "DAW bridge 2" and devices[0].key == "1"
              and devices[0].backend is BackendKind.BRIDGE and devices[0].channels == 2
              and devices[0].default_sample_rate == 44100.0 and backend.available())
        check("the only rate on offer is the one the DAW publishes",
              backend.supported_sample_rates(devices[0], (44100, 48000, 96000)) == [44100])

        received: list[np.ndarray] = []
        errors: list[str] = []
        stream = backend.open(StreamConfig(devices[0], 48000, 1, on_block=received.append,
                                           on_error=errors.append))
        check("the stream reports the producer's format, not the one asked for",
              stream.actual_sample_rate == 44100 and stream.actual_channels == 2
              and stream.latency == 0.002)
        stream.start()
        stream.start()  # a second start must not spawn a second thread
        writer.write(block(5000, 256))
        deadline = time.monotonic() + 3.0
        while not received and time.monotonic() < deadline:
            time.sleep(0.005)
        check("its polling thread delivers what the producer writes",
              len(received) >= 1 and np.array_equal(np.concatenate(received), block(5000, 256)))

        # The producer goes quiet: a stale heartbeat is the only sign the plugin left.
        real_stale = bridge_shm.STALE_SECONDS
        bridge_shm.STALE_SECONDS = 0.1
        try:
            deadline = time.monotonic() + 4.0
            while not errors and time.monotonic() < deadline:
                time.sleep(0.02)
        finally:
            bridge_shm.STALE_SECONDS = real_stale
        check("a producer that stops beating is reported lost after about a second",
              len(errors) == 1 and "stopped publishing" in errors[0])
        stream.close()
        stream.close()
        check("closing the stream twice is harmless and releases the reader",
              not stream._reader.is_open)

        bridge_shm.STALE_SECONDS = 0.05
        time.sleep(0.12)
        try:
            backend.open(StreamConfig(devices[0]))
            refused = ""
        except BackendError as exc:
            refused = str(exc)
        stale_listing = bridge_shm.discover()
        bridge_shm.STALE_SECONDS = real_stale
        check("a slot whose producer has gone quiet cannot be opened, and is no longer listed",
              refused == "The bridge plugin is not sending audio." and stale_listing == [])
        writer.heartbeat()
        check("a heartbeat alone makes the slot live again", reader.info().live)

        for bad_key, expect in (("x", "Bad bridge slot"), ("2", "no longer publishing")):
            try:
                backend.open(StreamConfig(device(bad_key, "DAW bridge", backend=BackendKind.BRIDGE)))
                message = ""
            except BackendError as exc:
                message = str(exc)
            if expect not in message:
                check("a bad or empty slot is refused with a BackendError", False, message)
                break
        else:
            check("a bad or empty slot is refused with a BackendError", True)

        reader.close()
        reader.close()
        check("a closed reader reads nothing and reports no heartbeat",
              reader.read_new() is None and reader.info() is None
              and reader.frames_written == 0 and reader.heartbeat_age == float("inf"))
        writer.close()
        writer = None

        # A block that exists but is not (yet) a valid slot.
        name = bridge_shm.SLOT_NAME.format(2)
        raw = shared_memory.SharedMemory(name=name, create=True, size=48 + 1024 * 2 * 4)
        try:
            check("a block whose magic is still zero (producer starting up) is declined",
                  not BridgeReader(2).open())
            raw.buf[:48] = header(capacity=1 << 20)
            check("a header that describes more audio than the block holds is declined",
                  not BridgeReader(2).open())
            raw.buf[:48] = header(beat=0)
            quiet = BridgeReader(2)
            check("a valid slot that has never beaten opens but is not live",
                  quiet.open() and quiet.heartbeat_age == float("inf") and not quiet.info().live)
            quiet.close()
        finally:
            raw.close()
            raw.unlink()
    finally:
        if writer is not None:
            writer.close()
        bridge_shm.SLOT_NAME, bridge_shm.MAX_SLOTS = original_name, original_slots


def main() -> int:
    test_device_info()
    test_registry()
    test_portaudio()
    test_loopback()
    test_bridge()
    return finish()


if __name__ == "__main__":
    sys.exit(main())
