"""Screen-size torture test: looks x views x displays x window sizes x Windows scaling.

Runs on the native platform with a real, shown window (no audio: monitoring is off).
The parent process sweeps nothing itself -- it re-invokes this script once per Windows
display-scale factor (QT_SCALE_FACTOR) as a subprocess and collects the results, so a
crash at one scale can't take down the others.

Usage:
  python tools/test_sizes.py            # parent: runs scales 1, 1.25, 1.5, 2
  python tools/test_sizes.py --scale 1.5  # child: one scale factor, prints ALL PASS/FAILED
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LOOKS = ("notte", "giorno", "officina")
VIEWS = ("bars", "scope")
DISPLAYS = ("vfd", "amber_matrix", "blue_matrix")

NAMED_SIZES = [
    ("800x600", 800, 600),
    ("1024x640", 1024, 640),
    ("1280x720", 1280, 720),
    ("1366x768", 1366, 768),
    ("1600x900", 1600, 900),
    ("1920x1080", 1920, 1080),
    ("2560x1440", 2560, 1440),
    ("3440x1440", 3440, 1440),
    ("5120x1440", 5120, 1440),
    ("3840x2160", 3840, 2160),
    ("portrait_1080x1920", 1080, 1920),
]
SILLY_SIZES = [
    ("silly_300x200", 300, 200),
    ("silly_5120x300", 5120, 300),
    ("silly_600x2000", 600, 2000),
]
MUST_PASS_SIZES = {"native", "1920x1080", "5120x1440"}
SLOW_THRESHOLD_S = 1.5


# ------------------------------------------------------------------ child process

def _run_child() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")
    os.environ.setdefault("ASCOLTA_NO_TOUR", "1")
    os.environ.pop("ASCOLTA_LOOK", None)
    os.environ.pop("ASCOLTA_DISPLAY", None)

    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    results: dict = {"failures": [], "info": [], "slowest": None, "unhandled": []}
    unhandled: list[str] = []

    def _collect(exc_type, exc_value, exc_tb) -> None:
        import traceback

        unhandled.append("".join(traceback.format_exception_only(exc_type, exc_value)).strip())
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _collect

    def pump(app, n: int = 10) -> None:
        for _ in range(n):
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def fail(ctx: dict, check: str, detail: str = "") -> None:
        entry = dict(ctx)
        entry["check"] = check
        if detail:
            entry["detail"] = detail
        results["failures"].append(entry)

    def info(ctx: dict, note: str) -> None:
        entry = dict(ctx)
        entry["note"] = note
        results["info"].append(entry)

    app = QApplication(sys.argv[:1])

    from ascolta.ui import theme
    from ascolta.ui.main_window import MainWindow
    from ascolta.utils.settings import SettingsManager

    scratch = Path(tempfile.mkdtemp(prefix="ascolta_sizes_"))
    settings = SettingsManager(path=scratch / "settings.json")
    settings.audio.monitor_on_launch = False
    settings.ui.look = "notte"
    settings.ui.more_displays = True
    settings.ui.display_board = True
    theme.configure(look="notte")

    window = MainWindow(settings)
    window.show()
    pump(app, 30)

    native_w, native_h = settings.ui.window_width, settings.ui.window_height
    all_sizes = [("native", native_w, native_h)] + NAMED_SIZES + SILLY_SIZES

    sheets_dir = Path(os.environ.get("TEMP", tempfile.gettempdir())) / "ascolta_sizes"
    sheets_dir.mkdir(parents=True, exist_ok=True)

    # ---- contact sheets, taken from a freshly-built window before the resize
    # sweep below runs it through hundreds of rebuilds and extreme sizes ----
    def _make_contact_sheets() -> None:
        from PySide6.QtGui import QImage, QPainter

        def make_sheet(path: Path, tiles: list) -> None:
            if not tiles:
                return
            tile_w = 360
            cols = 4
            rows = (len(tiles) + cols - 1) // cols
            tile_h = max((int(img.height() * tile_w / max(img.width(), 1)) for _, img in tiles), default=200)
            label_h = 18
            sheet = QImage(cols * tile_w, rows * (tile_h + label_h), QImage.Format_ARGB32)
            sheet.fill(0xFF202020)
            painter = QPainter(sheet)
            for idx, (label, img) in enumerate(tiles):
                col, row = idx % cols, idx // cols
                scaled = img.scaledToWidth(tile_w)
                x, y = col * tile_w, row * (tile_h + label_h)
                painter.drawImage(x, y, scaled)
                painter.setPen(0xFFFFFFFF)
                painter.drawText(x + 2, y + tile_h + label_h - 4, label)
            painter.end()
            sheet.save(str(path))

        # native-size sheet across looks x displays x views, taken first (before
        # the per-look size sweep below drags the window through silly sizes) --
        # reaching officina + amber/blue_matrix only after that size sweep left
        # the window painting blank on grab(), even though the identical look
        # switch works fine from a window that never visited a silly size.
        tiles = []
        for look in LOOKS:
            for display in DISPLAYS:
                window.resize(native_w, native_h)
                pump(app, 10)
                settings.ui.look = look
                settings.ui.display = display
                window._apply_appearance_settings()
                window._rebuild_ui()
                pump(app, 10)
                for view in VIEWS:
                    window._set_view(view)
                    pump(app, 15)
                    window.repaint()
                    pump(app, 5)
                    img = window.grab().toImage()
                    tiles.append((f"{look}/{display}/{view}", img))
        make_sheet(sheets_dir / "native_matrix.png", tiles)

        for look in LOOKS:
            settings.ui.look = look
            settings.ui.display = "vfd"
            window._apply_appearance_settings()
            window._rebuild_ui()
            window._set_view("scope")
            pump(app, 10)
            tiles = []
            for size_name, w, h in all_sizes:
                window.resize(w, h)
                pump(app, 10)
                window.repaint()
                pump(app, 3)
                img = window.grab().toImage()
                tiles.append((f"{size_name} ({window.width()}x{window.height()})", img))
            make_sheet(sheets_dir / f"sizes_{look}.png", tiles)

    if os.environ.get("QT_SCALE_FACTOR", "1") == "1":
        try:
            _make_contact_sheets()
        except Exception as exc:  # noqa: BLE001
            results["info"].append({"note": f"contact sheet generation failed: {type(exc).__name__}: {exc}"})
        # Back to a known-clean state before the resize sweep starts.
        settings.ui.look = "notte"
        settings.ui.display = "vfd"
        window._apply_appearance_settings()
        window._rebuild_ui()
        window.resize(native_w, native_h)
        pump(app, 10)

    def readout_windows():
        return (window.key_window, window.bpm_window, window.chord_window, window.notes_window)

    def visible_rect_in_window(widget) -> "tuple[int, int, int, int] | None":
        if widget is None or not widget.isVisible():
            return None
        top_left = widget.mapTo(window, widget.rect().topLeft())
        return (top_left.x(), top_left.y(), widget.width(), widget.height())

    def run_checks(ctx: dict, must_pass: bool) -> None:
        # 1: exceptions from the tick/health slots
        unhandled.clear()
        try:
            window._on_fast_tick()
        except Exception as exc:  # noqa: BLE001
            fail(ctx, "exception in _on_fast_tick", f"{type(exc).__name__}: {exc}")
        try:
            window._on_slow_tick()
        except Exception as exc:  # noqa: BLE001
            fail(ctx, "exception in _on_slow_tick", f"{type(exc).__name__}: {exc}")
        try:
            window._update_health(window.analysis.latest())
        except Exception as exc:  # noqa: BLE001
            fail(ctx, "exception in _update_health", f"{type(exc).__name__}: {exc}")
        pump(app, 3)
        if unhandled:
            fail(ctx, "unhandled exception via excepthook", "; ".join(unhandled[:3]))
            unhandled.clear()

        # 2: nothing visible has zero/negative size
        widgets = {
            "key_window": window.key_window,
            "bpm_window": window.bpm_window,
            "chord_window": window.chord_window,
            "notes_window": window.notes_window,
            "scope": window.scope_page.scope,
            "spectrum": window.spectrum,
            "meter": window.meter,
            "record_button": window.record_button,
            "pause_button": window.pause_button,
            "stop_button": window.stop_button,
            "pre_encoder": window.pre_encoder,
        }
        for wname, widget in widgets.items():
            if widget is None:
                continue
            if widget.isVisible() and (widget.width() <= 0 or widget.height() <= 0):
                fail(ctx, f"zero/negative size: {wname}", f"{widget.width()}x{widget.height()}")

        if not must_pass:
            return

        # 3: readout windows don't overlap each other or the analyser widget
        rects = {}
        for wname, widget in (("key_window", window.key_window), ("bpm_window", window.bpm_window),
                               ("chord_window", window.chord_window), ("notes_window", window.notes_window)):
            r = visible_rect_in_window(widget)
            if r:
                rects[wname] = r
        analyser_widget = window.scope_page if window.settings.ui.analyser_view == "scope" else window.spectrum
        analyser_rect = visible_rect_in_window(analyser_widget)
        names = list(rects.keys())
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                a, b = rects[names[i]], rects[names[j]]
                ax0, ay0, aw, ah = a
                bx0, by0, bw, bh = b
                overlap = ax0 < bx0 + bw and bx0 < ax0 + aw and ay0 < by0 + bh and by0 < ay0 + ah
                if overlap:
                    fail(ctx, f"overlap: {names[i]} / {names[j]}", f"{a} vs {b}")
        if analyser_rect:
            for wname, r in rects.items():
                ax0, ay0, aw, ah = r
                bx0, by0, bw, bh = analyser_rect
                overlap = ax0 < bx0 + bw and bx0 < ax0 + aw and ay0 < by0 + bh and by0 < ay0 + ah
                if overlap:
                    fail(ctx, f"overlap: {wname} / analyser", f"{r} vs {analyser_rect}")

        # 4: nothing important spills outside the window (allow a few px slack)
        slack = 4
        win_w, win_h = window.width(), window.height()
        spill_targets = dict(rects)
        spill_targets["record_button"] = visible_rect_in_window(window.record_button)
        spill_targets["pause_button"] = visible_rect_in_window(window.pause_button)
        spill_targets["stop_button"] = visible_rect_in_window(window.stop_button)
        spill_targets["library_list"] = visible_rect_in_window(getattr(window, "library_list", None))
        for wname, r in spill_targets.items():
            if r is None:
                continue
            x0, y0, w, h = r
            if x0 + w > win_w + slack or y0 + h > win_h + slack:
                fail(ctx, f"spills outside window: {wname}", f"{r} in {win_w}x{win_h}")

        # 5: in SCOPE, the tube is square and lies inside the analyser stage
        if window.settings.ui.analyser_view == "scope":
            scope = window.scope_page.scope
            # The circle is drawn at min(width, height), so it is always round; the
            # cell may be a few pixels narrower than tall where the tube gives way to
            # the readouts (Officina's narrow centre). More than that is a layout bug.
            if abs(scope.width() - scope.height()) > 8:
                fail(ctx, "scope tube not square", f"{scope.width()}x{scope.height()}")
            stage_rect = visible_rect_in_window(window.analyser_stage)
            scope_rect = visible_rect_in_window(scope)
            if stage_rect and scope_rect:
                sx0, sy0, sw, sh = stage_rect
                cx0, cy0, cw, ch = scope_rect
                inside = (cx0 >= sx0 - slack and cy0 >= sy0 - slack
                          and cx0 + cw <= sx0 + sw + slack and cy0 + ch <= sy0 + sh + slack)
                if not inside:
                    fail(ctx, "scope tube outside analyser stage", f"tube {scope_rect} stage {stage_rect}")

    ctx_base = {"scale": os.environ.get("QT_SCALE_FACTOR", "1")}

    for look in LOOKS:
        for display in DISPLAYS:
            settings.ui.look = look
            settings.ui.display = display
            window._apply_appearance_settings()
            window._rebuild_ui()
            pump(app, 10)
            for view in VIEWS:
                # Enter each view from a sane, native-sized window rather than
                # whatever silly size the previous view's sweep ended on -- a
                # user can switch views at any size, but we don't want one
                # sweep's leftover state (a stale cached width) to pollute the
                # next sweep's "clean" sizes. The silly sizes get their own
                # dedicated pass at the end of each sweep regardless.
                window.resize(native_w, native_h)
                pump(app, 10)
                window._set_view(view)
                pump(app, 5)
                for size_name, w, h in all_sizes:
                    ctx = dict(ctx_base, look=look, display=display, view=view, size=size_name,
                               requested=f"{w}x{h}")
                    t0 = time.perf_counter()
                    window.resize(w, h)
                    pump(app, 8)
                    # The scope's width follows its height through a feedback loop
                    # (ScopePage.resizeEvent -> widthWanted -> _fit_scope_width sets
                    # the stack's fixed width -> another layout pass), which can take
                    # a few extra event-loop turns to settle after a big resize.
                    for _ in range(6):
                        before = (window.scope_page.scope.width(), window.scope_page.scope.height())
                        pump(app, 4)
                        after = (window.scope_page.scope.width(), window.scope_page.scope.height())
                        if after == before:
                            break
                    elapsed = time.perf_counter() - t0
                    if elapsed > SLOW_THRESHOLD_S:
                        fail(ctx, "slow resize+pump", f"{elapsed:.2f}s")
                    if results["slowest"] is None or elapsed > results["slowest"]["elapsed"]:
                        results["slowest"] = dict(ctx, elapsed=elapsed)
                    actual_w, actual_h = window.width(), window.height()
                    if (actual_w, actual_h) != (w, h):
                        info(ctx, f"clamped to {actual_w}x{actual_h}")
                    must_pass = size_name in MUST_PASS_SIZES
                    run_checks(ctx, must_pass=must_pass)

    window._closing = True
    window.analysis.stop()
    window.engine.close()
    window.close()

    print(json.dumps(results))
    print("ALL PASS" if not results["failures"] else f"FAILED: {len(results['failures'])} check(s)")
    return 0 if not results["failures"] else 1


# ------------------------------------------------------------------ parent process

def _run_parent() -> int:
    scales = ["1", "1.25", "1.5", "2"]
    all_failures = []
    all_info = []
    slowest_overall = None
    any_bad = False

    for scale in scales:
        env = dict(os.environ)
        env["QT_SCALE_FACTOR"] = scale
        env["QT_QPA_PLATFORM"] = "windows"
        env["ASCOLTA_NO_TOUR"] = "1"
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--scale", scale],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=600,
        )
        out = proc.stdout.strip().splitlines()
        payload = None
        for line in out:
            if line.startswith("{"):
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    pass
        if payload is None:
            any_bad = True
            all_failures.append({"scale": scale, "check": "subprocess produced no result",
                                  "detail": (proc.stdout[-2000:] + proc.stderr[-2000:])})
            continue
        all_failures.extend(payload.get("failures", []))
        all_info.extend(payload.get("info", []))
        slow = payload.get("slowest")
        if slow and (slowest_overall is None or slow["elapsed"] > slowest_overall["elapsed"]):
            slowest_overall = slow
        if proc.returncode != 0:
            any_bad = True

    print(f"scales tested: {', '.join(scales)}")
    print(f"total failures: {len(all_failures)}")
    for f in all_failures[:200]:
        print(f"  FAIL  {f}")
    print(f"informational notes: {len(all_info)}")
    for i in all_info[:100]:
        print(f"  INFO  {i}")
    if slowest_overall:
        print(f"slowest step: {slowest_overall}")
    print()
    print("ALL PASS" if not any_bad and not all_failures else "FAILED")
    return 0 if (not any_bad and not all_failures) else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", default=None)
    args = parser.parse_args()
    if args.scale is not None:
        os.environ["QT_SCALE_FACTOR"] = args.scale
        return _run_child()
    return _run_parent()


if __name__ == "__main__":
    sys.exit(main())
