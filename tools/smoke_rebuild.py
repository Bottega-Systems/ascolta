"""Change the look in the middle of a real take: the recording must not notice.

Opens the real window on the default output's loopback, records, rebuilds the face
into each look while recording, stops, and checks the file is as long as the wall
clock says, with no dropped frames. Needs a sound card; silence is fine.
Usage: python tools/smoke_rebuild.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("ASCOLTA_NO_TOUR", "1")
os.environ.pop("ASCOLTA_LOOK", None)

import soundfile as sf
from PySide6.QtWidgets import QApplication


def pump(app, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    app = QApplication(sys.argv[:1])
    from ascolta.ui.main_window import MainWindow
    from ascolta.utils.settings import SettingsManager

    scratch = Path(tempfile.mkdtemp(prefix="ascolta_rebuild_"))
    settings = SettingsManager(path=scratch / "settings.json")
    settings.library.output_directory = str(scratch)
    settings.library.organize_by_date = False
    settings.audio.monitor_on_launch = True
    window = MainWindow(settings)
    window.show()
    pump(app, 3.0)
    if not window.engine.is_streaming:
        print("no stream opened (no default loopback?)")
        return 2
    print("listening:", window.engine.session.device.name)

    window._start_record()
    started = time.monotonic()
    pump(app, 1.5)
    for look in ("giorno", "officina", "notte"):
        settings.ui.look = look
        settings.ui.segments = 16 if look == "officina" else 14
        window._rebuild_ui()
        pump(app, 1.0)
        print(f"  rebuilt into {look} while recording: engine recording = {window.engine.is_recording}")
    window._stop_record()
    wall = time.monotonic() - started
    pump(app, 0.5)

    takes = sorted(scratch.glob("*.wav"))
    dropped = window.engine.dropped_frames
    window._closing = True
    window.analysis.stop()
    window.engine.close()
    window.close()
    if not takes:
        print("FAIL: no file written")
        return 1
    info = sf.info(str(takes[-1]))
    print(f"file {info.duration:.2f} s, wall {wall:.2f} s, dropped frames {dropped}")
    ok = abs(info.duration - wall) < 0.35 and dropped == 0
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
