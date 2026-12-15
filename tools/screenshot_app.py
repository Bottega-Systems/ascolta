"""Launch the real app on the native platform, screenshot it, and quit.

Usage: python tools/screenshot_app.py out.png [seconds]
"""

from __future__ import annotations

import os

os.environ.setdefault("ASCOLTA_NO_TOUR", "1")

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ascolta import logging_setup
from ascolta.app import use_dark_titlebar
from ascolta.ui.theme import load_fonts, ui_font
from ascolta.utils.settings import SettingsManager


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "shot.png")
    delay = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0

    logging_setup.setup(console=True)
    app = QApplication(sys.argv[:1])
    load_fonts()
    app.setFont(ui_font(12))

    from ascolta.ui.main_window import MainWindow

    settings = SettingsManager()
    window = MainWindow(settings)
    window.show()
    use_dark_titlebar(window)

    print("interface font:", app.font().family())

    def capture() -> None:
        pixmap = window.grab()
        pixmap.save(str(out))
        print(f"wrote {out} ({pixmap.width()}x{pixmap.height()})")
        window.close()
        app.quit()

    QTimer.singleShot(int(delay * 1000), capture)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
