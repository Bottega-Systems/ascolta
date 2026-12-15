"""Post-install self-test: `Ascolta.exe --selftest`.

Exercises the real capture path on the user's own hardware and writes the results to the
log and to a report next to the data folder. Useful for checking a packaged build, and
for anyone who reports "it doesn't work" -- the report says which stage failed.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from . import __version__, paths
from .logging_setup import get_logger

log = get_logger("selftest")


def _pump(application, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        application.processEvents()
        time.sleep(0.01)


def run_selftest(application, window, quiet: bool = False) -> int:
    results: list[tuple[str, bool, str]] = []

    def check(label: str, ok: bool, detail: str = "") -> bool:
        results.append((label, bool(ok), detail))
        log.info("selftest %-34s %s %s", label, "PASS" if ok else "FAIL", detail)
        return bool(ok)

    log.info("Self-test starting (Ascolta %s)", __version__)
    _pump(application, 2.5)

    devices = window.registry.devices
    loopback = [device for device in devices if device.is_loopback]
    check("capture sources found", bool(devices), f"{len(devices)} sources")
    check("system-audio loopback available", bool(loopback), f"{len(loopback)} endpoints")
    # Readouts are drawn from geometry now (ui/widgets/vfd.py) in every look, so the
    # commercial segment font is no longer needed anywhere. Check what is true: that
    # a readout actually draws lit segments.
    check("readouts draw", _readout_draws(window), "drawn segments (vfd)")
    check("input stream open", window.engine.is_streaming, window.engine.state.value)
    check("analysis thread running", window.analysis.is_alive())

    if window.engine.is_streaming:
        window._start_record()
        _pump(application, 2.5)
        recording = window.engine.is_recording
        path = window.engine.output_path
        check("recording started", recording, str(path.name) if path else "")
        window._stop_record()
        _pump(application, 1.2)

        if path is not None:
            exists = path.exists()
            check("file written", exists, str(path))
            if exists:
                try:
                    import soundfile as sf

                    info = sf.info(str(path))
                    check(
                        "file is valid audio",
                        info.frames > 0,
                        f"{info.duration:.2f}s {info.samplerate} Hz {info.subtype}",
                    )
                except Exception as exc:
                    check("file is valid audio", False, str(exc))
        check("no frames dropped", window.engine.dropped_frames == 0,
              f"{window.engine.dropped_frames} dropped")

    snapshot = window.analysis.latest()
    check("analysis produced frames", snapshot.active,
          f"{snapshot.cpu_ms:.2f} ms/frame")

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    report = _write_report(results, passed, total)
    log.info("Self-test finished: %d/%d passed; report at %s", passed, total, report)

    if not quiet:
        _show_summary(window, results, passed, total, report)
    window.close()
    application.processEvents()
    return 0 if passed == total else 1


def _write_report(results, passed: int, total: int) -> Path:
    path = paths.data_dir() / "selftest.txt"
    lines = [
        f"Ascolta {__version__} self-test",
        time.strftime("%Y-%m-%d %H:%M:%S"),
        f"data folder: {paths.data_dir()}",
        "",
    ]
    for label, ok, detail in results:
        lines.append(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f"  -- {detail}" if detail else ""))
    lines += ["", f"{passed}/{total} checks passed"]
    try:
        path.write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass
    return path


def _show_summary(window, results, passed: int, total: int, report: Path) -> None:
    try:
        from PySide6.QtWidgets import QMessageBox

        failures = [f"• {label}" for label, ok, _ in results if not ok]
        box = QMessageBox(window)
        box.setWindowTitle("Ascolta self-test")
        box.setIcon(QMessageBox.Information if passed == total else QMessageBox.Warning)
        box.setText(f"{passed} of {total} checks passed.")
        if failures:
            box.setInformativeText("Failed:\n" + "\n".join(failures))
        box.setDetailedText(
            "\n".join(
                f"[{'PASS' if ok else 'FAIL'}] {label}" + (f"  -- {detail}" if detail else "")
                for label, ok, detail in results
            )
            + f"\n\nReport: {report}"
        )
        box.exec()
    except Exception:
        pass


def _readout_draws(window) -> bool:
    """Render the key readout offscreen and look for lit pixels."""
    try:
        from PySide6.QtGui import QColor

        display = window.key_display
        display.setText("F#m")
        image = display.grab().toImage()
        lit = display._colours.lit
        for y in range(0, image.height(), 2):
            for x in range(0, image.width(), 2):
                pixel = QColor(image.pixel(x, y))
                if abs(pixel.red() - lit.red()) + abs(pixel.green() - lit.green())                         + abs(pixel.blue() - lit.blue()) < 60:
                    return True
    except Exception:
        return False
    return False
