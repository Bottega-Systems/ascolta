"""The recording library index: entries, search, missing files, import, old files.

No Qt, no audio. Everything is written under one temp folder.
Usage: python tools/test_w1_utils_library.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SCRATCH = Path(tempfile.mkdtemp(prefix="ascolta_w1_library_"))


def _remove_scratch() -> None:
    import logging
    import shutil

    import faulthandler

    faulthandler.disable()  # it holds native_crash.log open inside the scratch folder
    logging.shutdown()  # close any log file kept inside the scratch folder first
    shutil.rmtree(SCRATCH, ignore_errors=True)


import atexit  # noqa: E402

atexit.register(_remove_scratch)
os.environ["USERPROFILE"] = str(SCRATCH / "profile")

from ascolta import paths  # noqa: E402

paths._data_dir = SCRATCH / "data"

from ascolta.utils.library import (  # noqa: E402
    SCHEMA_VERSION,
    RecordingEntry,
    RecordingLibrary,
    format_size,
)

failures: list[str] = []
known: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail and not ok else ''}")
    if not ok:
        failures.append(name)


def check_known(name: str, ok: bool, finding: str, detail: str = "") -> None:
    print(f"  {'KNOWN-PASS' if ok else 'KNOWN-FAIL'}  [{finding}] {name}"
          f"{('  -- ' + detail) if detail and not ok else ''}")
    if not ok:
        known.append(f"{finding}: {name}")


_counter = [0]


def fresh_path() -> Path:
    _counter[0] += 1
    folder = SCRATCH / f"lib {_counter[0]} ☃"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "library.json"


def library_from(payload=None, raw: bytes | None = None):
    path = fresh_path()
    if raw is not None:
        path.write_bytes(raw)
    elif payload is not None:
        path.write_text(json.dumps(payload), encoding="utf-8")
    try:
        return RecordingLibrary(path=path), ""
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def write_wav(path: Path, seconds: float, rate: int, channels: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * channels * frames)


def entry(name: str, folder: Path, created: str, **extra) -> RecordingEntry:
    return RecordingEntry(id=name, filename=f"{name}.wav", filepath=str(folder / f"{name}.wav"),
                          created_at=created, **extra)


def test_entry() -> None:
    print("entries")
    e = RecordingEntry(id="1", filename="a.wav", filepath="x/a.wav", created_at="", duration=59.9)
    check("under a minute: m:ss", e.duration_formatted == "0:59")
    e.duration = 3 * 3600 + 7 * 60 + 5
    check("over an hour: h:mm:ss", e.duration_formatted == "3:07:05")
    check("a bad date gives no date, not an error",
          e.created is None and e.created_formatted == "")
    e.created_at = "2026-12-01T09:05:00"
    check("a good date formats", e.created_formatted == "01 Dec 2026  09:05")
    check("path and exists for a file that isn't there",
          e.path == Path("x/a.wav") and e.exists is False)
    check("format_size units",
          [format_size(v) for v in (0, 1023, 1024, 5 * 1024**2, 3 * 1024**3, 2 * 1024**4)]
          == ["0 B", "1023 B", "1.0 KB", "5.0 MB", "3.0 GB", "2.0 TB"])
    check("[O-09] format_size never shows 1024 of a unit",
          format_size(1024**2 - 1) == "1.0 MB" and format_size(1023.7) == "1.0 KB"
          and format_size(1024**3 - 1) == "1.0 GB",
          f"{format_size(1024**2 - 1)!r} {format_size(1023.7)!r}")

    old = RecordingEntry.from_dict({"filepath": "C:/x/take.flac", "format": "flac", "junk": 1})
    check("an old entry: 'format' becomes audio_format, the name comes from the path, "
          "and it gets an id and a date",
          old.audio_format == "flac" and old.filename == "take.flac" and old.id
          and old.created is not None)
    raws = [1, 0, 1.0, 0.0, 2, -1, "yes", None, True, False]
    flags = [RecordingEntry.from_dict({"filepath": "C:/x/a.wav", "favorite": raw}).favorite
             for raw in raws]
    check("a favourite stored as 0 or 1 is a flag, as in settings; anything else is not",
          flags == [True, False, True, False, False, False, False, False, True, False],
          str(list(zip(raws, flags))))
    try:
        RecordingEntry.from_dict({})
        refused = False
    except TypeError:
        refused = True
    check("an entry with no file path is refused (load() skips it)", refused)
    check("to_dict / from_dict round-trip",
          RecordingEntry.from_dict(old.to_dict()) == old)


def test_add_save_load(folder: Path) -> None:
    print("add, update, save, load")
    path = fresh_path()
    lib = RecordingLibrary(path=path)
    check("a missing index is an empty library", lib.count == 0)
    take = folder / "take one ☃.wav"
    write_wav(take, 0.5, 48000, 2)
    added = lib.add_recording(take, duration=0.5, sample_rate=48000, channels=2,
                              audio_format="wav", key="F#m", bpm=128.0, preamp_db=-3.0)
    check("add_recording records the file's real size",
          added.file_size == take.stat().st_size and added.filename == take.name)
    ghost = lib.add_recording(folder / "never written.wav", 1.0, 44100, 1, "wav")
    check("add_recording of a file that isn't there: size 0, no error", ghost.file_size == 0)
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    check("add saves straight away, with the schema version",
          on_disk["version"] == SCHEMA_VERSION and len(on_disk["entries"]) == 2)
    reloaded = RecordingLibrary(path=path)
    check("a reload gives the same entries", reloaded.get(added.id) == added
          and reloaded.get(ghost.id) == ghost)

    copy = lib.get(added.id)
    copy.favorite = True
    lib.update(copy)
    check("update persists", RecordingLibrary(path=path).get(added.id).favorite is True)
    stranger = RecordingEntry(id="stranger", filename="s.wav", filepath="s.wav", created_at="")
    lib.update(stranger)
    check("update of an unknown entry adds nothing", lib.get("stranger") is None
          and lib.count == 2)

    lib.add(entry("quiet", folder, "2026-01-01T00:00:00"), save=False)
    check("add(save=False) marks the library dirty and saves on save_if_dirty",
          lib._dirty and RecordingLibrary(path=path).count == 2)
    lib.save_if_dirty()
    check("save_if_dirty writes it", RecordingLibrary(path=path).count == 3 and not lib._dirty)


def test_order_search_stats(folder: Path) -> None:
    print("order, search, stats")
    lib = RecordingLibrary(path=fresh_path())
    write_wav(folder / "b.wav", 0.1, 44100, 1)
    lib.add(entry("a", folder, "2026-01-01T10:00:00", key="Am", device="Line In",
                  notes="first idea", duration=60.0, file_size=1024), save=False)
    lib.add(entry("b", folder, "2026-03-01T10:00:00", key="C", tags=["Drums"],
                  favorite=True, duration=3600.0, file_size=2048), save=False)
    lib.add(entry("c", folder, "2026-02-01T10:00:00", key="F#m", bpm=128.0,
                  duration=30.0), save=False)
    check("all() is newest first", [e.id for e in lib.all()] == ["b", "c", "a"])
    check("search by key, case-insensitive", [e.id for e in lib.search("am")] == ["a"])
    check("search matches device, notes and tags",
          [e.id for e in lib.search("line in")] == ["a"]
          and [e.id for e in lib.search("IDEA")] == ["a"]
          and [e.id for e in lib.search("drums")] == ["b"])
    check("a blank search is everything", len(lib.search("   ")) == 3)
    check("favourites only", [e.id for e in lib.search(favorites_only=True)] == ["b"])
    check("missing=True / False split by what's on disk",
          {e.id for e in lib.search(missing=True)} == {"a", "c"}
          and [e.id for e in lib.search(missing=False)] == ["b"])
    stats = lib.stats()
    check("stats add up",
          (stats["count"], stats["duration"], stats["duration_formatted"], stats["size"],
           stats["favorites"], stats["missing"]) == (3, 3690.0, "1h 01m", 3072, 1, 2), str(stats))
    copy = lib.all()[0]
    copy.notes = "changed outside"
    check("[O-11] the class docstring says what reads return: the stored entries, to be "
          "handed back through update()",
          "copies" not in (RecordingLibrary.__doc__ or "").replace("not copies", "")
          and lib.get(copy.id) is copy)
    lib.update(copy)
    check("... and update() is what saves an edit",
          RecordingLibrary(path=lib.path).get(copy.id).notes == "changed outside")
    copy.notes = ""
    lib.update(copy)

    removed = lib.prune_missing()
    check("prune_missing drops the two missing takes", removed == 2 and lib.count == 1
          and RecordingLibrary(path=lib.path).count == 1)
    check("prune again finds nothing", lib.prune_missing() == 0)


def test_remove(folder: Path) -> None:
    print("remove")
    lib = RecordingLibrary(path=fresh_path())
    keep_file = folder / "keep me.wav"
    write_wav(keep_file, 0.05, 48000, 1)
    lose_file = folder / "lose me.wav"
    write_wav(lose_file, 0.05, 48000, 1)
    keep = lib.add_recording(keep_file, 0.05, 48000, 1, "wav")
    lose = lib.add_recording(lose_file, 0.05, 48000, 1, "wav")
    check("remove from the library keeps the file",
          lib.remove(keep.id) and keep_file.exists() and lib.get(keep.id) is None)
    check("delete removes the file too", lib.remove(lose.id, delete_file=True)
          and not lose_file.exists())
    check("removing an unknown id says no", lib.remove("nope") is False)
    gone = lib.add(entry("gone", folder, "2026-01-01T00:00:00"))
    check("deleting an entry whose file is already gone is fine",
          lib.remove(gone.id, delete_file=True) and lib.count == 0)


def test_import(folder: Path) -> None:
    print("import a folder")
    root = folder / "import ☃ here"
    for rate, channels in ((44100, 1), (48000, 2), (88200, 2), (96000, 1), (192000, 2)):
        write_wav(root / f"{rate // 100}" / f"take {rate}.wav", 0.25, rate, channels)
    (root / "notes.txt").write_text("not audio", encoding="utf-8")
    (root / "LOUD.WAV").write_bytes(b"not a real wav")
    lib = RecordingLibrary(path=fresh_path())
    added = lib.import_folder(root)
    check("every audio file is indexed, upper-case extensions too, text is not",
          added == 6 and lib.count == 6, str(added))
    probed = {e.filename: (e.sample_rate, e.channels, round(e.duration, 2)) for e in lib.all()}
    check("rates, channels and lengths are read from the files at 44.1-192 kHz",
          all(probed[f"take {rate}.wav"] == (rate, ch, 0.25)
              for rate, ch in ((44100, 1), (48000, 2), (88200, 2), (96000, 1), (192000, 2))),
          str(probed))
    check("an unreadable file is indexed with zeros", probed["LOUD.WAV"] == (0, 0, 0.0))
    check("importing again adds nothing", lib.import_folder(root) == 0)
    check("a folder that isn't there imports nothing",
          lib.import_folder(folder / "nowhere") == 0)
    check("a narrower extension list is honoured",
          RecordingLibrary(path=fresh_path()).import_folder(root, (".txt",)) == 1)


def test_hostile_files() -> None:
    print("hostile and old index files")
    lib, detail = library_from({"version": 1, "entries": [
        {"filepath": "x.wav", "format": "wav"}, "not an entry", 5, {"duration": "x", "id": "z"}]})
    check("bad entries are skipped, good ones kept: exactly the one with a file path",
          lib is not None and lib.count == 1 and [e.filename for e in lib.all()] == ["x.wav"],
          detail)
    lib, detail = library_from(None, raw=b"{ half a fi")
    check("a corrupt index is an empty library", lib is not None and lib.count == 0, detail)
    lib, detail = library_from([1, 2])
    check("a top-level list is an empty library", lib is not None and lib.count == 0, detail)
    for name, entries in (("null", None), ("a number", 5)):
        lib, detail = library_from({"version": 2, "entries": entries})
        check(f"[O-10] 'entries' set to {name} is an empty library, not a launch crash",
              lib is not None and lib.count == 0, detail)
    lib, detail = library_from(None, raw=b"\x80\x81\x82")
    check("[O-01] an index of invalid UTF-8 is an empty library, not a launch crash",
          lib is not None and lib.count == 0, detail)

    lib, _ = library_from({"version": 2, "entries": [
        {"id": "n", "filepath": "n.wav", "duration": None, "file_size": None}]})
    try:
        stats, detail = lib.stats(), ""
        label = lib.get("n").duration_formatted
    except Exception as exc:  # noqa: BLE001
        stats, detail = None, f"{type(exc).__name__}: {exc}"
    check("[O-10] an entry with null duration and size doesn't break stats or its label",
          stats is not None and label == "0:00" and lib.get("n").size_formatted == "0 B", detail)
    lib, _ = library_from({"version": 2, "entries": [
        {"id": "a", "filepath": "a.wav", "created_at": 5},
        {"id": "b", "filepath": "b.wav", "created_at": "2026-01-01T00:00:00"}]})
    try:
        ordered, detail = lib.all(), ""
    except Exception as exc:  # noqa: BLE001
        ordered, detail = None, f"{type(exc).__name__}: {exc}"
    check("[O-10] a numeric created_at doesn't break the list", ordered is not None, detail)

    lib, _ = library_from({"version": 2, "entries": [
        {"id": "a", "filepath": "x.wav", "tags": 5, "notes": None, "key": 3, "device": None},
        {"id": None, "filepath": "y.wav"}]})
    try:
        found, detail = lib.search("x"), ""
    except Exception as exc:  # noqa: BLE001
        found, detail = None, f"{type(exc).__name__}: {exc}"
    check("[OX-05] an entry with a number for tags and nulls for text still searches",
          found is not None and [e.id for e in found] == ["a"], detail)
    check("[OX-05] an entry whose id is null gets a real one",
          all(isinstance(e.id, str) and e.id for e in lib.all()) and lib.count == 2)


def test_threads(folder: Path) -> None:
    print("threads")
    lib = RecordingLibrary(path=fresh_path())
    errors: list[str] = []

    def writer(prefix: str) -> None:
        try:
            for index in range(40):
                lib.add(entry(f"{prefix}{index}", folder, f"2026-01-01T00:00:{index % 60:02d}"),
                        save=False)
                lib.search(prefix)
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    workers = [threading.Thread(target=writer, args=(p,)) for p in "wxyz"]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    lib.save()
    check("four threads adding and searching at once raise nothing and lose nothing",
          not errors and lib.count == 160 and RecordingLibrary(path=lib.path).count == 160,
          f"{errors[:1]} count={lib.count}")


def test_dirty_flag(folder: Path) -> None:
    print("the dirty flag")
    lib = RecordingLibrary(path=fresh_path())
    (folder / "keep.wav").write_bytes(b"x")
    lib.add(entry("keep", folder, "2026-01-01T00:00:00"), save=False)
    lib.remove("no such id")
    lib.save_if_dirty()
    check("[OX-06] removing an unknown id does not lose unsaved changes",
          RecordingLibrary(path=lib.path).count == 1)
    lib.add(entry("keep2", folder, "2026-01-02T00:00:00"), save=False)
    (folder / "keep2.wav").write_bytes(b"x")
    nothing = lib.prune_missing()
    lib.save_if_dirty()
    check("... nor does pruning with nothing to prune",
          nothing == 0 and RecordingLibrary(path=lib.path).count == 2)


def test_iteration_under_writes(folder: Path) -> None:
    print("readers against writers")
    lib = RecordingLibrary(path=fresh_path())
    errors: list[str] = []
    stop = threading.Event()

    def reader() -> None:
        try:
            while not stop.is_set():
                lib.all()
                lib.stats()
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    def adder() -> None:
        for index in range(300):
            lib.add(entry(f"r{index}", folder, "2026-01-01T00:00:00"), save=False)
            lib.remove(f"r{index - 5}")

    readers = [threading.Thread(target=reader) for _ in range(2)]
    for thread in readers:
        thread.start()
    adder()
    stop.set()
    for thread in readers:
        thread.join()
    check("while one thread adds and removes, others list and total without an error",
          not errors, str(errors[:1]))


def main() -> int:
    folder = SCRATCH / "takes ☃"
    folder.mkdir(parents=True, exist_ok=True)
    test_entry()
    test_add_save_load(folder)
    test_order_search_stats(folder)
    test_remove(folder)
    test_import(folder)
    test_hostile_files()
    test_threads(folder)
    test_dirty_flag(folder)
    test_iteration_under_writes(folder)
    print()
    if known:
        print(f"KNOWN-FAIL ({len(known)}): " + "; ".join(known))
    print("ALL PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
