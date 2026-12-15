# AudioForge 2.0 — Code Review & Analysis

Review date: 2026-07-28
Scope: `audioforge.py`, `audioforge_cli.py`, `src/**` (4,516 lines), `legacy/**`

---

## 1. Verdict

The app is a competent v2 hobby project with a sensible module split (core / gui / utils) and
genuinely nice touches — the device filter, the peak-hold VU meter, the library metadata model.

It is **not** currently distributable, for three reasons:

1. **It does not run as shipped.** The checked-in `.venv` has `numpy`, `sounddevice`, `soundfile`
   only. `customtkinter` and `pillow` are missing, so `python audioforge.py` fails at import on a
   clean checkout of this folder.
2. **The threading model is unsafe.** Every UI update is dispatched from PortAudio's real-time
   audio thread into Tk. Tk is not thread-safe, and `widget.after()` from a foreign thread is a
   documented hazard. This is the single most likely source of the random freezes/crashes you'd
   hit in longer sessions.
3. **Failure paths are silent.** 21 `except: print(...)` sites swallow errors to a console that
   a windowed `.exe` will not even have. A user whose device disappears mid-recording gets an
   empty dialog and a truncated file with no explanation.

Everything below is grouped by severity. Line references are to the current files.

---

## 2. Critical — data loss, crashes, hangs

### C1. UI calls from the audio callback thread
`src/core/audio_engine.py:205-236` runs on PortAudio's real-time thread. It invokes
`_on_level_update` and `_on_waveform_data`, which in `main_window.py:688-744` call `self.after(0, …)`.

Two separate problems:
- `after()` mutates the Tcl interpreter's timer queue from a non-Tcl thread. It works until it
  doesn't; the failure mode is a hard interpreter crash, not an exception.
- `_on_error` (`main_window.py:708`) pops a `messagebox` from that thread, which blocks the
  *audio* thread on a modal dialog. The stream then xruns and the recording is corrupted.

**Fix:** the audio callback writes to a lock-free ring buffer and returns. The UI polls a
snapshot on its own timer. No callback ever touches a widget.

### C2. Unbounded audio queue
`audio_engine.py:99,236` — `queue.Queue()` with no `maxsize`. If the disk stalls (spinning drive,
antivirus scan, network path), the queue grows without limit. At 192 kHz/stereo/float32 that is
1.5 MB/s of unreleased memory, and nothing ever tells the user.

**Fix:** fixed-capacity ring buffer, drop-oldest on overflow, and a visible dropped-frame counter.

### C3. Real-time thread does non-RT-safe work
The callback allocates (`indata.copy()`, `downsampled.copy()`), calls `print()` on status
(`audio_engine.py:208`), and computes stats. `print()` from an RT callback can block on the
console handle. Under a windowed build with no console attached this is worse, not better.

### C4. State machine races
`_state` is read/written from three threads with no synchronisation. `self._lock`
(`audio_engine.py:101`) is created and **never used**. Concretely:

- `stop_recording()` sets `STOPPING`; `_recording_loop` exits its `while` and enters `finally`,
  which sets `IDLE` — but the file is still being closed and `_on_recording_complete` has not
  fired. `start_recording()` at that moment sees `IDLE`, passes its guard, and starts a *second*
  thread writing a *second* file while the first is still flushing.
- `_recording_thread` is never joined. Pressing F9 rapidly is enough to trigger this.

### C5. Close-during-recording truncates the file
`main_window.py:935-954`: `stop_recording()` then `time.sleep(0.5)` then `destroy()`. The 0.5 s is
a guess. On a large FLAC the encoder flush takes longer, the process exits mid-write, and the
file is unreadable. `_on_recording_complete` also fires *after* `destroy()`, throwing
`TclError: invalid command name` into the void.

**Fix:** join the writer thread with a real timeout, close the file, *then* tear down the window.

### C6. Filename template is executed unvalidated
`utils/settings.py:222` calls `.format(**kwargs)` on a user-editable string. A template of
`{foo}` raises `KeyError` and `{0.__class__}` is an attribute-traversal footgun. Either way the
exception propagates out of `_start_recording` and the record button silently does nothing.
Windows-illegal characters (`< > : " / \ | ? *`) in the recording-name box produce an `OSError`
from `sf.SoundFile` with the same result.

### C7. Whole-file reads at float64
`core/audio_processor.py:75,106,148,202,270,341` — every operation does `sf.read(path)`, which
defaults to **float64**. A 20-minute 96 kHz stereo WAV is 1.4 GB in RAM; an hour is 4.2 GB.
`normalize()` and `trim_silence()` also write back to the path they just read, so an interruption
destroys the original.

**Fix:** block-wise streaming with `dtype='float32'`, write to a temp file, `os.replace()` on
success.

---

## 3. High — correctness and robustness

| # | Location | Issue |
|---|---|---|
| H1 | `main_window.py:931-1157` | **The settings dialog does nothing.** Every control binds to a local `StringVar`/`BooleanVar` that goes out of scope when `_create_*_settings` returns. There is no save path, no OK button, no write-back. Four tabs of pure decoration. |
| H2 | `settings.py:130-141`, `library.py:142-157` | Non-atomic JSON writes. A crash mid-`json.dump` leaves a truncated file; next launch silently resets to defaults and the library index (all metadata) is gone. |
| H3 | `library.py:74` | `RecordingEntry(**data)` — any key added to the schema in a future version makes every entry fail to load. No version tolerance despite writing `"version": 1`. |
| H4 | `library.py:225-271` | `search()` and `entries` iterate `_entries` while `add_entry` can mutate it from the completion callback → `RuntimeError: dictionary changed size during iteration`. The lock is applied inconsistently. |
| H5 | `device_manager.py:101-140` | `refresh()` never re-initialises PortAudio, so it cannot see devices plugged in after launch. PortAudio caches its device list at init; the "↻ Refresh Devices" button is a no-op for hot-plug. Requires `sd._terminate()` / `sd._initialize()`. |
| H6 | `audio_engine.py` (absent) | No handling for a device vanishing mid-recording (USB unplug, driver reset). PortAudio raises on the callback thread; the recording is lost with no partial-save. |
| H7 | `main_window.py:746-756` | `_update_loop` re-arms `after(100)` forever and is never cancelled on close → `TclError` spew during shutdown. |
| H8 | `main_window.py:688-691` | Stereo VU meter is fake: `peak` is used for **both** channels, so L and R always read identical. Per-channel levels are never computed (`audio_engine.py:215` takes a global max). |
| H9 | `main_window.py:752` | `set_file_size(samples_recorded * 4)` — `samples_recorded` counts *frames*, and 24-bit stereo is 6 bytes/frame. Displayed size is wrong by ~33%. |
| H10 | `main_window.py:91-95` | DPI awareness is set *after* `super().__init__()` has already created the Tk root. Too late — Tk has cached the scaling. Blurry text on scaled displays. |
| H11 | `settings.py:205-214` | Window geometry is restored with no check that the saved coordinates land on a currently-connected monitor. Unplug a second display, reopen, window is off-screen. |
| H12 | `audio_engine.py:302-359` | `get_input_level` / `test_device` call `sd.rec(blocking=True)`. If ever wired to a button they freeze the GUI for the full duration. |
| H13 | `audio_engine.py:249-257` | `bit_depth` in `RecordingConfig` is ignored; subtype is hardcoded `PCM_24`. OGG passes `subtype=None`, so quality is unsettable. No validation that the device supports the requested rate before opening — the user gets a raw PortAudio error string. |
| H14 | everywhere | No logging. 21 sites `print()` diagnostics that a windowed exe discards. No crash log, no way for a friend to send you anything useful. |

---

## 4. Medium — performance and UX

- **M1** `widgets.py:65-130` — the VU meter does `canvas.delete("all")` and re-creates up to 20
  rectangles on *every* level update (43 Hz at 1024-frame blocks), for two meters. Canvas item
  churn is the most expensive thing you can do in Tk. Item reuse via `coords()`/`itemconfig()`
  is ~20× cheaper.
- **M2** `widgets.py:269-274,362-406` — `WaveformDisplay` stores a fixed `display_width` but is
  packed `fill="both", expand=True`. After any window resize the drawing math uses the stale
  width, so the waveform stops filling the canvas. No `<Configure>` binding.
- **M3** `widgets.py:60-63,295-297` — both widgets **override CustomTkinter's private `_draw()`**
  to suppress its internals. This will break on any CTk update; it's the sort of thing that makes
  a dependency bump a rewrite.
- **M4** `main_window.py:758-783` — every keystroke in the library search destroys and rebuilds
  every entry widget. With 50 entries that's ~350 widget creations per character typed.
- **M5** `main_window.py:735` — a modal `showinfo` after *every* recording. For a tool you use
  repeatedly this is friction; a status-bar toast is enough.
- **M6** `main_window.py:870-929` — theme toggle only re-colours the widgets it explicitly lists.
  Every label created with a palette colour in `_create_*_panel` keeps its old colour, so
  switching themes leaves the UI half-converted.
- **M7** `widgets.py:523-530` + `main_window.py:753` — `blink()` is called from a 100 ms loop, so
  the REC dot flashes at 5 Hz. Reads as a fault indicator rather than a recording indicator.
- **M8** No input monitoring before recording. `_monitor_enabled` (`audio_engine.py:111`) is set
  and never read. You cannot check your levels until you're already recording.
- **M9** No disk-space check, no max-duration guard, no auto-split. A forgotten 192 kHz session
  fills the drive and dies at `sf.write`.
- **M10** `audio_processor.py:220-231` — `trim_silence` scans sample-by-sample in a Python `for`
  loop. On a 5-minute file that's 13 M iterations (~8 s) where `np.argmax` is instant.
- **M11** `audio_processor.py:344-366` — resampling by `np.interp` with no anti-aliasing filter.
  Downsampling 96k→44.1k this way folds everything above 22 kHz back into the audible band.

---

## 5. Low — hygiene

- **L1 Dead code.** `AudioProcessor` is never imported by any live path — auto-normalize and
  auto-trim settings exist but are never applied. `IconButton`, `VUMeter(orientation="vertical")`,
  `WaveformDisplay.set_waveform`, `get_spectrum_data`, `AudioEngine._waveform_buffer`,
  `_monitor_enabled`, `HostAPI`, `get_host_api_description`, `RecordingLibrary.scan_directory`
  and `cleanup_missing` (no UI), and the entire `tags`/`favorite`/`notes` model (no UI).
- **L2 Duplicated engine.** `audioforge_cli.py:44-130` reimplements the record loop with the same
  bugs, plus emoji in `print()` which raises `UnicodeEncodeError` on a cp1252 console.
- **L3** Bare `except:` at `main_window.py:94`, `library.py:55,63,264`, `audioforge_cli.py:28`.
- **L4** `README.md:99-112` documents `python gui_recorder.py` — those files are in `legacy/`.
  Project-structure section claims `Recordings/` at the repo root; the code actually writes to
  `~/.audioforge/Recordings` (a hidden folder — poor default for a recording tool).
- **L5** Zero tests. Zero packaging config. No icon, no version resource.
- **L6** `theme.py:178-257` — `get_ctk_theme_colors()` builds a complete CTk theme dict that is
  never called.

---

## 6. What this means for Phase 2

The new features are not bolt-ons. A spectrum analyzer, key detector, BPM tracker and chord
recognizer all need **the same continuous stream of analysis frames**, at a stable rate, without
disturbing capture or disk writes. The current design has no place to put that: the only audio
tap is an RT callback that already does too much, and the only consumer is a Tk widget on the
wrong thread.

So Phase 1 is not cosmetic cleanup — the correct fix for C1–C4 *is* the architecture Phase 2
needs:

```
PortAudio / WASAPI-loopback callback   (RT thread — copy in, return)
        │
        ├─► capture ring buffer ──► writer thread ──► SoundFile  (disk)
        │
        └─► analysis ring buffer ─► DSP thread ────► AnalysisSnapshot
                                                          │
                                     UI timer @60 Hz ─────┘  (Qt main thread)
```

One producer, two independent consumers, no shared mutable state beyond two ring buffers and an
atomically-swapped snapshot. Disk stalls cannot drop analysis frames; a slow analyzer cannot
corrupt a recording; the UI can lag arbitrarily without either noticing.

### Carried forward from the old code
- The device-filter UX and host-API preference ordering (`device_manager.py:74`) — good ideas.
- The `RecordingEntry` metadata model, with schema versioning added.
- The peak-hold VU behaviour and the dB readout.
- Format/subtype handling, extended to honour `bit_depth`.

### Rewritten
- `AudioEngine` → `CaptureEngine` + `RingBuffer` + `WriterThread` + backend interface.
- `AudioProcessor` → streaming, block-wise, temp-file-and-replace.
- Entire GUI → PySide6 (see the toolkit rationale in `docs/ARCHITECTURE.md`).
- `SettingsManager` / `RecordingLibrary` → atomic writes, schema versions, migration.

### Retired
- `legacy/` (kept on disk, dropped from docs and packaging).
- `audioforge_cli.py` → thin wrapper over the same core, no duplicated loop.
