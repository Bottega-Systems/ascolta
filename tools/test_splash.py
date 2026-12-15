"""The start-up screen: the timeline, the inversion's geometry, the tips, skipping,
and that the exe's bootloader frame is exactly frame zero.

Native platform; opens no audio device. Usage: python tools/test_splash.py
"""

from __future__ import annotations

import os
import string
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("ASCOLTA_NO_TOUR", "1")

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

failures: list[str] = []
unhandled: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{('  -- ' + detail) if detail and not ok else ''}")
    if not ok:
        failures.append(name)


def _collect(exc_type, exc_value, exc_tb) -> None:
    import traceback

    unhandled.append("".join(traceback.format_exception_only(exc_type, exc_value)).strip())
    sys.__excepthook__(exc_type, exc_value, exc_tb)


sys.excepthook = _collect


def same(a: QImage, b: QImage) -> bool:
    a = a.convertToFormat(QImage.Format_ARGB32)
    b = b.convertToFormat(QImage.Format_ARGB32)
    return a.size() == b.size() and bytes(a.constBits()) == bytes(b.constBits())


CRASH_EARLY = r"""
import sys
from pathlib import Path
sys.path.insert(0, {root!r})
import ascolta.paths
ascolta.paths._data_dir = Path({scratch!r})   # the log goes to the test's own folder
from PySide6.QtWidgets import QMessageBox
QMessageBox.exec = lambda self: print("CRASH DIALOG SHOWN") or 0
import ascolta.app as app


class Boom(Exception):
    pass


def explode(*args, **kwargs):
    raise Boom("the settings file made no sense")


app.SettingsManager = explode
try:
    app.main([sys.argv[0]])
except Boom:
    sys.excepthook(*sys.exc_info())
"""


def main() -> int:
    app = QApplication(sys.argv[:1])
    from ascolta.ui import mark, splash
    from ascolta.ui.theme import load_fonts
    from ascolta.ui.widgets import lcd
    from ascolta.utils.settings import SettingsManager

    load_fonts()

    print("the timeline")
    check("a frame is a pure function of time",
          same(splash.render_frame(0.9, "x"), splash.render_frame(0.9, "x")))
    frames = [splash.render_frame(t / 10, "tip") for t in range(0, 20)]
    still = [i for i in range(1, len(frames)) if same(frames[i - 1], frames[i])]
    check("the mark moves through the whole animation", not still, str(still))
    start, end = splash.frame_state(0.0), splash.frame_state(splash.ANIMATION)
    check("it starts cold: phosphor unlit, no ghost", start["lit"] == 0 and start["ghost"] == 0)
    check("it ends lit, the ghost gone, the tip typed",
          end["lit"] == 1 and end["ghost"] == 0 and end["typed"] == 1)
    check("the filament glows before the phosphor catches",
          splash.frame_state(0.15)["filament"] > 0.5 and splash.frame_state(0.15)["lit"] == 0)
    check("the ghost has turned the full inversion by the bloom",
          abs(splash.frame_state(1.38)["ghost_turn"] - mark.INVERSION) < 0.01)

    print("the inversion is real: turned 150 degrees, the fifth lands on the root")
    c = QPointF(0, 0)
    root = mark.note_tip(c, 100.0, 0)
    fifth_turned = mark.note_tip(c, 100.0, 1, turn=mark.INVERSION)
    # Same angle; the fifth is shorter, so compare directions.
    import math
    angle = lambda p: math.degrees(math.atan2(p.y(), p.x())) % 360  # noqa: E731
    check("same angle", abs(angle(root) - angle(fifth_turned)) < 1e-6,
          f"{angle(root):.4f} vs {angle(fifth_turned):.4f}")

    # The committed images were rendered natively on Windows; another platform's
    # rasteriser (CI's offscreen, a Linux container) differs by a few pixels, so the
    # pixel-exact comparisons only mean something there.
    resources = Path(__file__).resolve().parent.parent / "ascolta" / "resources"
    if app.platformName() == "windows":
        print("frame zero is the exe's bootloader splash (a seamless hand-over)")
        boot = QImage(str(resources / "splash.png"))
        check("splash.png matches frame zero", same(boot, splash.render_frame(0.0, "")))

        print("the icon is the mark's resting frame, unchanged")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import make_assets
        icon = QImage(str(resources / "ascolta.png"))
        check("ascolta.png matches draw_icon(256)", same(icon, make_assets.draw_icon(256)))
    else:
        print(f"  SKIP  pixel-exact image checks (platform {app.platformName()}, not windows)")

    print("the tips fit the readout, in its own characters")
    allowed = set(lcd.FONT) | set("#:. ")
    for pool_name, pool in (("tip", splash.TIPS), ("quip", splash.QUIPS)):
        for template in pool:
            for keys in ({}, {"catch": "Ctrl+Shift+F12", "record": "F9", "pause": "F10",
                              "stop": "F11"}):
                text = template.format(reach="120", **{"catch": "F8", "record": "F9",
                                                       "pause": "F10", "stop": "F11", **keys})
                lines = splash.wrap(text)
                if " ".join(lines) != " ".join(text.split()):
                    check(f"{pool_name} fits two lines: {text!r}", False, str(lines))
                bad = set(text) - allowed
                if bad:
                    check(f"{pool_name} has no missing characters: {text!r}", False,
                          "".join(sorted(bad)))
    check("every tip and quip fits and draws", not [f for f in failures if "fits" in f
                                                   or "missing" in f])

    class Keys:
        catch, record, pause, stop = "F7", "F9", "F10", "F11"

    import random
    rng = random.Random(3)
    seen = [splash.pick_tip(Keys(), 45, rng) for _ in range(400)]
    catch_tips = [t for t in seen if "Catch" in t and "F" in t]
    check("a rebound Catch key shows in the tips", catch_tips and all(
        "F8" not in t for t in catch_tips), str(catch_tips[:2]))
    check("the reach shows too", any("45 s" in t for t in seen))
    check("mostly tips, sometimes a quip",
          0.08 < sum(t in {q.format(catch="F7") for q in splash.QUIPS} for t in seen) / 400 < 0.35)

    print("the window: waits, and skips")
    window = splash.Splash("Tubo says ciao!")
    window.start()
    began = time.perf_counter()
    window.wait_until(0.3)
    waited = time.perf_counter() - began
    # Headroom above: a busy CI runner can stall the event loop for a moment.
    check("waits as long as asked", 0.25 < waited < 2.0, f"{waited:.2f}s")
    QTest.keyClick(window, Qt.Key_Space)
    began = time.perf_counter()
    window.wait_until(10.0)
    check("a key skips at once", time.perf_counter() - began < 1.0)
    window.finish()

    print("the setting")
    scratch = Path(tempfile.mkdtemp(prefix="ascolta_splash_"))
    settings = SettingsManager(path=scratch / "s.json")
    check("on by default", settings.ui.splash is True)
    settings.ui.splash = False
    settings.save()
    check("off persists", SettingsManager(path=scratch / "s.json").ui.splash is False)

    print("the crash dialog covers start-up too")
    # main.py hands an uncaught exception to sys.excepthook; the settings file is
    # read before the window exists, and a failure there must still show a dialog
    # (a windowed exe has no console: without one it just vanishes).
    root = str(Path(__file__).resolve().parent.parent)
    child = subprocess.run(
        [sys.executable, "-c", CRASH_EARLY.format(root=root, scratch=str(scratch))],
        capture_output=True,
        text=True, timeout=120,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "ASCOLTA_NO_SPLASH": "1"},
    )
    check("an exception while reading settings still shows the dialog",
          "CRASH DIALOG SHOWN" in child.stdout, (child.stdout + child.stderr)[-300:])

    check("no unhandled exceptions", not unhandled, "; ".join(unhandled[:3]))
    print()
    print("ALL PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
