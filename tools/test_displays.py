"""The LCD display styles: font coverage, layout stability, ink, and live switching.

Runs on the native platform with a real window; opens no audio device (monitoring
is off). Usage: python tools/test_displays.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("ASCOLTA_NO_TOUR", "1")
os.environ.pop("ASCOLTA_LOOK", None)
os.environ.pop("ASCOLTA_DISPLAY", None)

from PySide6.QtWidgets import QApplication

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


def pump(app, n: int = 10) -> None:
    from PySide6.QtCore import QCoreApplication, QEvent

    for _ in range(n):
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def main() -> int:
    app = QApplication(sys.argv[:1])
    from ascolta.dsp.chords import CHORD_TEMPLATES
    from ascolta.ui import theme
    from ascolta.ui.widgets import lcd, vfd
    from ascolta.ui.widgets.segment import SegmentDisplay, SegmentWindow
    from ascolta.utils.settings import SettingsManager

    print("the dot-matrix font covers everything the app can print")
    notes = ["C", "C#", "D", "D#", "Eb", "E", "F", "F#", "G", "G#", "Ab", "A", "A#", "Bb", "B"]
    samples = [f"{n}{suffix}" for n in notes for suffix, _i, _p in CHORD_TEMPLATES]
    samples += [f"{n}m" for n in notes] + ["00:04:17.3", "128.4", "+12", "-3", "---", "ALL",
                                           "C4", "C#3 E4 G#4", "ASCOLTA", "+0.0", "-24.0"]
    missing = set()
    for text in samples:
        for index, ch in enumerate(lcd.matrix_text(text)):
            if ch == " " or ch in "#:." or lcd.is_flat(text, index):
                continue
            if ch not in lcd.FONT and ch.upper() not in lcd.FONT:
                missing.add(ch)
    check("no character falls back to blank", not missing, "".join(sorted(missing)))

    print("a matrix readout is exactly as wide as the segment one (layout never moves)")
    width, _height = vfd.cell_metrics(40)
    moved = [t for t in samples if abs(lcd.matrix_width(lcd.matrix_text(t), width)
                                       - vfd.text_width(vfd.normalise(t), width)) > 0.01]
    check("same width for every sample", not moved, ", ".join(moved[:5]))

    print("every style draws ink on its panel")
    for key, style in lcd.STYLES.items():
        lcd.set_style(key, board=False)
        display = SegmentDisplay(cells=8, pixel_size=40, text="C#m7/G#")
        window = SegmentWindow(display, "chord")
        window.resize(360, 80)
        window.show()
        pump(app, 3)
        image = window.grab().toImage()
        ink = lcd.ink(style)[0]
        close = 0
        for y in range(0, image.height(), 2):
            for x in range(0, image.width(), 2):
                c = image.pixelColor(x, y)
                if abs(c.red() - ink.red()) + abs(c.green() - ink.green()) + abs(c.blue() - ink.blue()) < 60:
                    close += 1
        check(f"{key}: ink pixels present", close > 40, str(close))
        window.close()
    lcd.set_style(None)

    print("live switching through every display, in every look")
    scratch = Path(tempfile.mkdtemp(prefix="ascolta_displays_"))
    settings = SettingsManager(path=scratch / "settings.json")
    settings.audio.monitor_on_launch = False
    settings.ui.look = "giorno"
    theme.configure(look="giorno")
    from ascolta.ui.main_window import MainWindow

    window = MainWindow(settings)
    window.resize(1380, 902)
    window.show()
    pump(app, 30)
    check("Giorno's own display is an LCD", lcd.active() is not None
          and lcd.active().key == theme.LOOK_DISPLAYS["giorno"])
    settings.ui.more_displays = True
    for look in ("giorno", "notte", "officina"):
        for display in ("auto", "vfd", *lcd.STYLES):
            for board in (False, True) if display == "blue_matrix" else (False,):
                settings.ui.look = look
                settings.ui.display = display
                settings.ui.display_board = board
                window._apply_appearance_settings()
                window._rebuild_ui()
                for view in ("bars", "scope"):
                    window._set_view(view)
                    pump(app, 4)
                    window._on_fast_tick()
                    window._on_slow_tick()
                want = theme.display_for(display, True)
                got = lcd.active().key if lcd.active() is not None else "vfd"
                if got != want:
                    check(f"{look} / {display}: style applied", False, f"{got} != {want}")
    check("every combination applied its style", not [f for f in failures if "style applied" in f])
    print("the LCD pack stays folded away until More displays is on")
    settings.ui.look = "giorno"
    settings.ui.display = "blue_matrix"
    settings.ui.display_board = True
    settings.ui.more_displays = False
    window._apply_appearance_settings()
    check("a pack style falls back to the look's own", lcd.active() is not None
          and lcd.active().key == "amber_matrix", str(lcd.active()))
    check("and the board stays off", not lcd.options.board)
    from ascolta.ui.settings_dialog import SettingsDialog

    dialog = SettingsDialog(window, settings, window.palette_)
    offered = [k for k, card in dialog.display_cards.items() if not card.isHidden()]
    check("Settings offers only the core displays", offered == ["auto", "vfd", "amber_matrix"],
          str(offered))
    check("the board choice is folded away too",
          all(card.isHidden() for card in dialog.board_cards.values()))
    dialog.more_displays.setChecked(True)
    offered = [k for k, card in dialog.display_cards.items() if not card.isHidden()]
    check("More displays unfolds the pack", len(offered) == 2 + len(lcd.STYLES), str(offered))
    dialog.display_cards["meter"].setChecked(True)
    check("an all-LCD mix greys out the VFD colours",
          not any(card.isEnabled() for card in dialog.colour_cards.values()))
    dialog.display_cards["green_matrix"].setChecked(True)
    check("an all-matrix mix greys out the segment choice",
          not any(card.isEnabled() for card in dialog.segment_cards.values()))
    dialog.board_cards[1].setChecked(True)
    dialog._save()
    check("the mix saves", settings.ui.display == "green_matrix" and settings.ui.display_board
          and settings.ui.more_displays, f"{settings.ui.display} {settings.ui.display_board}")
    dialog.close()
    settings.ui.display = "auto"
    settings.ui.look = "notte"
    window._apply_appearance_settings()
    check("Notte's own display is the VFD", lcd.active() is None)

    window._closing = True
    window.analysis.stop()
    window.engine.close()
    window.close()
    check("no unhandled exceptions", not unhandled, "; ".join(unhandled[:3]))
    print()
    print("ALL PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
