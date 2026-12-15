"""Render every settings tab for one look. Usage: python tools/render_settings.py LOOK OUTDIR"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "windows")

from PySide6.QtWidgets import QApplication


def main() -> None:
    look = sys.argv[1] if len(sys.argv) > 1 else "notte"
    out = Path(sys.argv[2] if len(sys.argv) > 2 else ".")
    app = QApplication(sys.argv[:1])
    from ascolta.ui import theme
    from ascolta.ui.settings_dialog import SettingsDialog
    from ascolta.utils.settings import SettingsManager

    settings = SettingsManager(path=out / "_scratch_settings.json")
    settings.ui.look = look
    theme.configure(look=look)
    app.setFont(theme.ui_font(12))
    palette = theme.palette_for()
    app.setStyleSheet(theme.stylesheet(palette))
    dialog = SettingsDialog(None, settings, palette)
    dialog.advanced.setChecked(True)
    dialog.resize(760, 640)
    dialog.show()
    for index in range(dialog.tabs.count()):
        dialog.tabs.setCurrentIndex(index)
        for _ in range(5):
            app.processEvents()
        name = dialog.tabs.tabText(index).lower()
        dialog.grab().save(str(out / f"settings_{look}_{name}.png"))
    print("saved", look)


if __name__ == "__main__":
    main()
