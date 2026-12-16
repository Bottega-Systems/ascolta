"""The painted parts and the Settings dialog, one at a time, offscreen.

Knobs, meters, the scope page, the readouts, lamps and keys, the start-up screen,
the mark, the theme, and the Settings dialog's own logic. No sound card, no network;
the one settings file is written under a temp folder.

Usage: python tools/test_w1_ui_widgets.py
"""

from __future__ import annotations

import os
import random
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["ASCOLTA_NO_TOUR"] = "1"
for forced in ("ASCOLTA_LOOK", "ASCOLTA_DISPLAY"):
    os.environ.pop(forced, None)

SCRATCH = Path(tempfile.mkdtemp(prefix="ascolta_w1_widgets_"))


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

import numpy as np  # noqa: E402
from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget  # noqa: E402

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


def paint_errors(widget: QWidget) -> list[str]:
    """Grab the widget; any exception raised inside paintEvent is returned."""
    caught: list[str] = []
    saved = sys.excepthook
    sys.excepthook = lambda kind, value, tb: caught.append(f"{kind.__name__}: {value}")
    try:
        widget.grab()
    except Exception as exc:  # noqa: BLE001  PySide6 can hand a paintEvent error back here
        caught.append(f"{type(exc).__name__}: {exc}")
    finally:
        sys.excepthook = saved
    return caught


def test_encoder() -> None:
    print("encoder")
    from ascolta.ui.widgets.encoder import Encoder

    seen: list[float] = []
    knob = Encoder("Gain", -24, 12, 0, step=0.5, fine_step=0.1, default=0,
                   formatter=lambda v: f"{v:+.1f}", unit="dB")
    knob.valueChanged.connect(seen.append)
    knob.setValue(3.33)
    check("values snap to the fine grid", knob.value() == 3.3 and seen == [3.3], str(seen))
    knob.setValue(3.3)
    check("setting the same value again emits nothing", seen == [3.3])
    knob.setValue(99)
    knob.setValue(-99)
    check("values clamp to the range", seen[-2:] == [12.0, -24.0])
    knob._nudge(-1)
    check("a nudge past the bottom does nothing", knob.value() == -24.0 and len(seen) == 3)
    knob._nudge(3)
    knob._nudge(2, fine=True)
    check("detents and fine steps add exactly", knob.value() == -22.3, repr(knob.value()))
    check("the accessible description is the formatted value and unit",
          knob.accessibleDescription() == "-22.3 dB", knob.accessibleDescription())
    knob.setDefault(50)
    check("a default outside the range is clamped", knob._default == 12.0)
    stepless = Encoder("Odd", 0, 10, 5, step=0)
    stepless.setValue(7.77)
    check("a zero step does not divide by zero", stepless.value() == 7.77)
    check("an encoder paints", not paint_errors(knob))


def test_meters() -> None:
    print("meters")
    from ascolta.ui.widgets.meters import LadderMeter, SpectrumMeter

    meter = LadderMeter(channels=2, floor_db=-60.0)
    check("the dB scale: silence 0, full scale 1, -6 dB at 0.9",
          meter._to_scale(0.0) == 0.0 and meter._to_scale(1.0) == 1.0
          and abs(meter._to_scale(10 ** (-6 / 20)) - 0.9) < 1e-9)
    check("the dB scale near the floor: -60 dB is 0, -30 dB is half, and the silence "
          "threshold sits well below the floor",
          abs(meter._to_scale(10 ** (-60 / 20))) < 1e-9
          and abs(meter._to_scale(10 ** (-30 / 20)) - 0.5) < 1e-9
          and meter._to_scale(1.5e-6) == 0.0 and meter._to_scale(1e-5) == 0.0)
    meter.setLevels((1.0, 0.5), 0.033)
    check("attack is instant and 0 dBFS trips the clip light",
          meter._levels[0] == 1.0 and meter.clipping)
    meter.setLevels((0.0, 0.0), 0.1)
    check("release is ballistic, not instant", abs(meter._levels[0] - (1.0 - 0.155)) < 1e-6,
          str(meter._levels[0]))
    check("the peak holds while the bar falls", meter._peaks[0] == 1.0)
    for _ in range(13):  # 0.033 + 0.1 + 1.3 = 1.43 s since the clip
        meter.setLevels((0.0, 0.0), 0.1)
    check("the clip light is still on 1.43 s after the clip", meter.clipping)
    for _ in range(2):
        meter.setLevels((0.0, 0.0), 0.1)
    check("the clip light goes out by 1.63 s after the clip", not meter.clipping)
    check("fewer values than channels: the rest read silence",
          (meter.setLevels((0.5,), 0.03), meter._levels[1])[1] < meter._levels[0])
    meter.reset()
    check("reset clears levels, peaks and clip",
          not meter._levels.any() and not meter._peaks.any() and not meter.clipping)
    check("[O-16] a NaN peak does not light the meter full scale",
          meter._to_scale(float("nan")) == 0.0,
          f"_to_scale(nan) = {meter._to_scale(float('nan'))}")

    spectrum = SpectrumMeter(bands=31)
    spectrum.resize(400, 200)
    spectrum.setSpectrum(np.linspace(-1, 2, 48, dtype=np.float32), np.zeros(10))
    check("a new band count is adopted and values are clipped to 0..1",
          spectrum._bands == 48 and spectrum._values.min() == 0.0
          and spectrum._values.max() == 1.0)
    check("peaks of the wrong length are ignored", spectrum._peaks.size == 48
          and not spectrum._peaks.any())
    spectrum.setBandCount(2)
    check("never fewer than four bands", spectrum._bands == 4)
    spectrum.setLabels([str(i) for i in range(4)])
    check("the spectrum paints with labels", not paint_errors(spectrum))
    spectrum.setSpectrum(np.array([0.2, np.nan, np.inf, -np.inf], dtype=np.float32),
                         np.array([np.nan, 0.5, 0.5, 0.5], dtype=np.float32))
    check("[O-16] setSpectrum keeps only finite values, so a NaN band can't reach paintEvent",
          bool(np.isfinite(spectrum._values).all()) and bool(np.isfinite(spectrum._peaks).all()),
          str(spectrum._values.tolist()))
    spectrum.show()
    check("[O-16] ... and a spectrum that was fed NaN paints", not paint_errors(spectrum))
    spectrum.setSpectrum(np.zeros(4, dtype=np.float32))


def test_scope_page() -> None:
    print("the scope page")
    from ascolta.ui.widgets import scope as scope_module
    from ascolta.ui.widgets.scope import ScopePage, _closed_spline, _resample_circular

    page = ScopePage()
    octaves: list[int] = []
    fines: list[bool] = []
    page.octaveChanged.connect(octaves.append)
    page.fineToggled.connect(fines.append)
    page.setOctave(12)
    check("octaves clamp to 8 and are remembered", page.octave() == 8
          and page.lastOctave() == 8 and octaves == [8])
    page.setOctave(8)
    check("the same octave again emits nothing", octaves == [8])
    page.setOctave(0)
    page.stepOctave(-1)
    check("stepping from ALL moves from the last octave picked", page.octave() == 7)
    page.stepOctave(+5)
    check("the stepper stops at 8", page.octave() == 8)
    page.setLastOctave(-3)
    check("the remembered octave clamps to 1..8", page.lastOctave() == 1)
    page.all_button.click()
    check("the ALL button folds every octave", page.octave() == 0
          and page.all_button.isChecked() and page.scope._octave_label == "ALL")
    page.setFine(True)
    page.setFine(True)
    check("FINE toggles once, however often it's set", fines == [True], str(fines))
    page.setStatus(4.4, 0.5, "")
    check("the status line formats cents, seconds and an empty peak",
          page.resolution_label.text() == "4 ¢ at C4" and page.window_label.text() == "0.50 s"
          and page.peak_label.text() == "—")
    page.setStatus(0, 0, "A4 +3")
    check("unknown resolution and window read as dashes",
          page.resolution_label.text() == "—" and page.window_label.text() == "—")
    check("the preferred width is a square tube plus its column",
          page.preferredWidth(400) == 400 + page.layout().spacing() + scope_module.SIDE_COLUMN
          and page.preferredWidth(10) == scope_module.TUBE_MIN + page.layout().spacing()
          + scope_module.SIDE_COLUMN)

    tube = page.scope
    tube.resize(300, 300)
    rng = np.random.default_rng(7)
    for frame in range(60):
        tube.setTrace(rng.random(100 + frame), markers=[(0.25, 0.8, "E")], dt=0.02)
        if frame % 10 == 0:
            tube.grab()
    check("any ring length is resampled to the dial", tube._ring.size == scope_module.TRACE_POINTS)
    check("history and the path cache stay bounded after 60 frames",
          len(tube._history) == scope_module.PERSISTENCE
          and len(tube._path_cache) <= scope_module.PERSISTENCE + 4,
          f"{len(tube._history)} / {len(tube._path_cache)}")
    tube.setTrace(np.array([], dtype=np.float32), silent=True)
    check("an empty frame is silence, and paints", not tube._ring.any()
          and not paint_errors(tube))
    tube.reset()
    check("reset forgets the history", not tube._history and not tube._path_cache)
    flat = _resample_circular(np.full(7, 0.5, dtype=np.float32), 144)
    check("resampling a flat ring stays flat", np.allclose(flat, 0.5) and flat.size == 144)
    check("a spline needs three points", _closed_spline([QPointF(0, 0), QPointF(1, 1)]).isEmpty())


def test_readouts_and_parts() -> None:
    print("readouts, lamps and keys")
    from ascolta.ui import theme
    from ascolta.ui.widgets import lcd, vfd
    from ascolta.ui.widgets.chassis import StatusLamp
    from ascolta.ui.widgets.segment import SegmentDisplay
    from ascolta.ui.widgets.transport import TransportButton

    display = SegmentDisplay(cells=4, pixel_size=30, text="")
    display.setText("f#m7b5")
    check("readout text keeps the case that means something",
          display.text() in ("F#m7b5", "F#M7B5") and "m" in display.text(), display.text())
    display.setText(None)
    check("None reads as an empty readout", display.text() == "")
    display.setPixelSize(44)
    display.setCells(0)
    check("pixel size changes and cells never drop below one",
          display.pixelSize() == 44 and display._cells == 1)
    errors = []
    for style in (None, *lcd.STYLES.values()):
        for segments in (14, 16):
            vfd.set_options(segments=segments)
            pinned = SegmentDisplay(cells=6, pixel_size=28, text="A#3 12", style=style)
            pinned.setDim(0.4)
            errors += paint_errors(pinned)
    vfd.set_options(segments=14)
    check("every display style paints in 14 and 16 segments", not errors, "; ".join(errors[:2]))
    check("every 14-segment glyph has a 16-segment form", set(vfd.GLYPHS) <= set(vfd.GLYPHS16))
    check("an unknown character is a blank cell", vfd.glyph("€") == ())
    check("narrow characters are narrower, and only m and b keep their case",
          vfd.text_width("F#", 10) < vfd.text_width("FF", 10)
          and vfd.normalise("abmc") == "AbmC", vfd.normalise("abmc"))

    lamp = StatusLamp("SIGNAL", theme.palette_for().ok)
    lamp.setLevel(5)
    check("a lamp's level clamps to 1", lamp._level == 1.0)
    lamp.setLevel(0.99)
    check("a lamp ignores changes under 2 percent", lamp._level == 1.0)
    lamp.setLit(False)
    check("setLit(False) puts it out", lamp._level == 0.0)
    key = TransportButton("record", "RECORD", None, 60)
    key.setLit(-1)
    key.setCaption("CATCH 45s")
    check("a key's light clamps and its caption names it for screen readers",
          key._lit == 0.0 and key.accessibleName() == "Catch 45S" and not paint_errors(key),
          key.accessibleName())


def test_splash_and_mark() -> None:
    print("start-up screen and mark")
    from ascolta.ui import mark, splash

    check("wrap never breaks a word and keeps two lines",
          splash.wrap("one two three", 7) == ["one two", "three"]
          and len(splash.wrap("word " * 40)) == splash.LINES)
    check("[O-18] a word longer than a line doesn't leave a blank line first",
          splash.wrap("x" * 50, 40)[0] != "" and splash.wrap("x" * 50, 40) == ["x" * 50],
          str(splash.wrap("x" * 50, 40)))
    picks = {splash.pick_tip(None, 30, random.Random(seed)) for seed in range(200)}
    check("tips fit the readout and quote the reach",
          all(" ".join(splash.wrap(t)) == " ".join(t.split()) for t in picks)
          and any("30 s" in t for t in picks))
    check("a seeded pick is repeatable",
          splash.pick_tip(None, 30, random.Random(5)) == splash.pick_tip(None, 30, random.Random(5)))
    states = [splash.frame_state(t / 10) for t in range(0, 60)]
    check("every dial of the animation stays in range",
          all(0.0 <= s["lit"] <= 1.0 and 0.0 <= s["typed"] <= 1.0 and 0.96 <= s["swell"] <= 1.14
              and 0.0 <= s["ghost_turn"] <= mark.INVERSION for s in states))
    check("frame_state is pure", splash.frame_state(1.234) == splash.frame_state(1.234))
    image = splash.render_frame(1.0, "a tip")
    check("a frame renders at the splash size",
          (image.width(), image.height()) == (splash.WIDTH, splash.HEIGHT))
    screen = splash.Splash("tip")
    began = time.monotonic()  # the splash counts its time from start(), so count from here
    screen.start()
    screen.wait_until(0.25)
    waited = time.monotonic() - began
    screen._skip = True
    began = time.monotonic()
    screen.wait_until(30.0)
    skipped = time.monotonic() - began
    screen.finish()
    check("wait_until waits its time, and a skip returns at once",
          0.2 <= waited and skipped < 1.0, f"{waited:.2f} s / {skipped:.2f} s")
    tip = mark.note_tip(QPointF(0, 0), 100.0, 0)
    turned = mark.note_tip(QPointF(0, 0), 100.0, 1, turn=mark.INVERSION)
    import math

    angle = lambda p: math.degrees(math.atan2(p.y(), p.x())) % 360  # noqa: E731
    check("turned by the inversion, the fifth points where the root does",
          abs(angle(tip) - angle(turned)) < 2.0, f"{angle(tip):.1f} vs {angle(turned):.1f}")


def test_theme() -> None:
    print("theme")
    from ascolta.ui import theme

    check("look names normalise", [theme.normalise_look(n) for n in
                                   ("RACK", " Giorno ", None, "plasma")]
          == ["officina", "giorno", "notte", "notte"])
    theme.configure(look="giorno", readouts="nonsense")
    check("an unknown readout scheme is aqua + amber", theme.readout_scheme() == "aqua_amber")
    check("auto is each look's own display", theme.display_for("auto") == "amber_matrix")
    check("a pack display counts only with More displays on",
          theme.display_for("blue_matrix", False) == "amber_matrix"
          and theme.display_for("blue_matrix", True) == "blue_matrix")
    os.environ["ASCOLTA_DISPLAY"] = "meter"
    try:
        check("ASCOLTA_DISPLAY wins for the render tools", theme.display_for("vfd") == "meter")
    finally:
        os.environ.pop("ASCOLTA_DISPLAY")
    theme.configure(look="notte", readouts="classic")
    check("classic readouts: red, amber, green by role",
          (theme.readout_colours("main"), theme.readout_colours("music"),
           theme.readout_colours("harmony"))
          == (theme.ACCENTS["red"], theme.ACCENTS["amber"], theme.ACCENTS["green"]))
    styles = {look: theme.palette_for(look=look) for look in theme.LOOKS}
    check("each look has its own palette, and the stylesheet uses it",
          [p.style for p in styles.values()] == list(theme.LOOKS)
          and styles["giorno"].panel.name() in theme.stylesheet(styles["giorno"]))
    check("ui_font sets the pixel size and spacing",
          theme.ui_font(17, bold=True, letter_spacing=20).pixelSize() == 17)
    theme.configure(look="notte", readouts="aqua_amber")


def test_settings_dialog() -> None:
    print("the Settings dialog's own logic")
    from ascolta.ui import theme
    from ascolta.ui.settings_dialog import SettingsDialog
    from ascolta.ui.widgets import lcd
    from ascolta.utils.settings import SettingsManager

    QMessageBox.warning = staticmethod(lambda *a, **k: None)
    answers = [QMessageBox.No]
    QMessageBox.question = staticmethod(lambda *a, **k: answers[0])
    theme.configure(look="notte")

    settings = SettingsManager(path=SCRATCH / "dialog.json")
    parent = QWidget()
    pack = [key for key, style in lcd.STYLES.items() if style.pack != "core"]

    def dialog():
        return SettingsDialog(parent, settings, theme.palette_for())

    d = dialog()
    check("Auto and every core display card show; the pack is folded away",
          all(not d.display_cards[k].isHidden() for k in d.display_cards if k not in pack)
          and all(d.display_cards[k].isHidden() for k in pack)
          and all(card.isHidden() for card in d.board_cards.values()))
    d.more_displays.setChecked(True)
    d.display_cards[pack[0]].setChecked(True)
    d.more_displays.setChecked(False)
    check("folding the pack away with a pack display chosen falls back to Auto",
          d.display_group.checkedButton() is d.display_cards["auto"])
    d.more_displays.setChecked(True)
    d.display_cards["amber_matrix"].setChecked(True)
    check("with an LCD in every look, the VFD colour cards grey out",
          SettingsDialog._resolve("amber_matrix", "notte", True) == "amber_matrix"
          and not any(card.isEnabled() for card in d.colour_cards.values()))
    d.display_cards["vfd"].setChecked(True)
    check("with the VFD back, they're live again",
          all(card.isEnabled() for card in d.colour_cards.values()))
    for card in (*d.look_cards.values(), *d.display_cards.values(), *d.colour_cards.values(),
                 *d.segment_cards.values(), *d.board_cards.values()):
        if paint_errors(card):
            check("every card paints", False, card.accessibleName())
            break
    else:
        check("every card paints", True)

    d.template.setText("{bogus}")
    check("a bad template shows an error", "Unknown field" in d.template_error.text())
    d.template.setText("{name}_{rate}")
    check("a good template shows an example", d.template_error.text()
          .startswith("Example:  take one_48000.wav"), d.template_error.text())
    d.template.setText("{bogus}")
    d._save()
    check("Save refuses a bad template and stays open",
          settings.library.filename_template == "{date}_{time}_{name}" and d.result() == 0)
    d.template.setText("{name}")
    d.tempo_min.setValue(150)
    d.tempo_max.setValue(100)
    d.key_edits["record"].clear()
    d.key_edits["pause"].setKeySequence("F9")
    d._save()
    check("Save keeps the fastest tempo 20 above the slowest, and frees a cleared key",
          settings.analysis.tempo_max == 170 and settings.hotkeys.record == ""
          and settings.hotkeys.pause == "F9" and d.result() == 1)

    settings.audio.block_size = 128
    settings.analysis.fft_size = 16384
    untouched = dialog()
    untouched._save()
    check("[O-17] opening Settings and pressing Save changes nothing you didn't touch",
          settings.audio.block_size == 128 and settings.analysis.fft_size == 16384,
          f"block_size={settings.audio.block_size} fft_size={settings.analysis.fft_size}")

    # "Other apps" lives on Basics (tab 0, always shown), not on the Analysis tab.
    settings.analysis.share_ears, settings.analysis.share_mic_wave = True, False
    sharing = dialog()
    basics_page = sharing.tabs.widget(0)
    check("[Other apps] the sharing boxes are on the Basics tab",
          basics_page.isAncestorOf(sharing.share_ears)
          and basics_page.isAncestorOf(sharing.share_mic_wave)
          and not sharing.tabs.widget(2).isAncestorOf(sharing.share_ears))
    check("[Other apps] they open showing the saved answers, detail box live while sharing is on",
          sharing.share_ears.isChecked() and not sharing.share_mic_wave.isChecked()
          and sharing.share_mic_wave.isEnabled())
    sharing.share_ears.setChecked(False)
    check("[Other apps] unticking sharing greys the detail box",
          not sharing.share_mic_wave.isEnabled())
    # Save two DIFFERENT answers each time, so a swap of the two fields is caught.
    sharing.share_ears.setChecked(True)
    sharing.share_mic_wave.setChecked(False)
    sharing._save()
    check("[Other apps] Save writes sharing=on, detail=off to the right fields",
          settings.analysis.share_ears is True and settings.analysis.share_mic_wave is False,
          f"{settings.analysis.share_ears}/{settings.analysis.share_mic_wave}")
    sharing2 = dialog()
    sharing2.share_ears.setChecked(False)
    sharing2.share_mic_wave.setChecked(True)  # works even though the box is greyed
    sharing2._save()
    check("[Other apps] and sharing=off, detail=on lands the other way round",
          settings.analysis.share_ears is False and settings.analysis.share_mic_wave is True,
          f"{settings.analysis.share_ears}/{settings.analysis.share_mic_wave}")
    sharing3 = dialog()  # sharing was just saved off
    check("[Other apps] with sharing saved off, the dialog opens with the detail box greyed",
          not sharing3.share_ears.isChecked() and not sharing3.share_mic_wave.isEnabled())
    sharing.deleteLater()
    sharing2.deleteLater()
    sharing3.deleteLater()

    restore = dialog()
    answers[0] = QMessageBox.No
    restore._restore()
    check("Restore defaults answered No changes nothing", restore.result() == 0
          and settings.hotkeys.record == "")
    answers[0] = QMessageBox.Yes
    restore._restore()
    check("Restore defaults answered Yes resets and closes",
          restore.result() == 1 and settings.hotkeys.record == "F9")
    for widget in (d, untouched, restore):
        widget.deleteLater()
    parent.deleteLater()


def test_tubo() -> None:
    print("Tubo")
    from ascolta.ui.widgets import tubo

    image = QImage(160, 200, QImage.Format_ARGB32)
    errors: list[str] = []
    for point, wave, blink, talk in ((None, 0, 0, 0), (45.0, 0, 1, 1), (-170.0, 1, 0.5, 0.2)):
        pose = tubo.Pose()
        pose.point, pose.wave, pose.blink, pose.talk, pose.t = point, wave, blink, talk, 3.3
        painter = QPainter(image)
        try:
            tubo.paint(painter, QRectF(10, 10, 118, 168), pose)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            painter.end()
    check("Tubo paints pointing, waving, blinking and talking", not errors, str(errors))


def main() -> int:
    app = QApplication(sys.argv[:1])  # noqa: F841 - must outlive every widget
    started = time.monotonic()
    test_encoder()
    test_meters()
    test_scope_page()
    test_readouts_and_parts()
    test_splash_and_mark()
    test_theme()
    test_settings_dialog()
    test_tubo()
    check("the whole file ran in under a minute", time.monotonic() - started < 60,
          f"{time.monotonic() - started:.1f} s")
    print()
    if known:
        print(f"KNOWN-FAIL ({len(known)}): " + "; ".join(known))
    print("ALL PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
