"""Application bootstrap."""

from __future__ import annotations

import ctypes
import os
import sys
import traceback

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from . import __app_name__, __version__, logging_setup, paths
from .logging_setup import get_logger
from .utils.settings import SettingsManager

log = get_logger("app")


def _set_app_user_model_id() -> None:
    """Give Windows a stable identity so the taskbar icon and grouping work."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            f"Ascolta.Recorder.{__version__}"
        )
    except Exception:
        pass


def use_dark_titlebar(window, dark: bool = True) -> None:
    """Ask DWM for a dark (or, for Giorno, light) window frame to match the face."""
    try:
        handle = int(window.winId())
        for attribute in (20, 19):  # 20 on Win10 2004+, 19 on earlier builds
            value = ctypes.c_int(1 if dark else 0)
            result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(handle),
                ctypes.c_int(attribute),
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
            if result == 0:
                break
    except Exception:
        pass


def _close_splash() -> None:
    """Dismiss the PyInstaller splash screen, if this is a frozen build."""
    try:
        import pyi_splash  # type: ignore[import-not-found]

        pyi_splash.close()
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)

    logging_setup.setup()
    log.info("%s %s starting", __app_name__, __version__)
    _set_app_user_model_id()

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    application = QApplication(argv)
    application.setApplicationName(__app_name__)
    application.setApplicationVersion(__version__)
    application.setOrganizationName("Ascolta")

    # The crash dialog, wired the moment a dialog can exist. The settings file and
    # the icon are read next, and a failure there must reach the same
    # dialog as any later one: a windowed build has no console to fall back to.
    # (A failure before this point, inside Qt's own start-up, can only be logged.)
    def crash(title: str, detail: str) -> None:
        try:
            box = QMessageBox()
            box.setIcon(QMessageBox.Critical)
            box.setWindowTitle("Ascolta stopped")
            box.setText("Something went wrong.")
            box.setInformativeText(
                f"{title}\n\nA full report was written to:\n"
                f"{paths.log_dir() / 'ascolta.log'}"
            )
            box.setDetailedText(detail)
            box.exec()
        except Exception:
            pass

    logging_setup.crash_handler = crash

    # Pin the UI face explicitly, so a label never falls to some other installed
    # family by Qt's own default.
    from .ui import theme
    from .ui.theme import load_fonts, ui_font

    # The look decides the interface face (Officina keeps Segoe UI), so read it first.
    settings = SettingsManager()
    theme.configure(look=settings.ui.look)
    load_fonts()
    application.setFont(ui_font(12))

    icon_path = paths.resource_path("ascolta", "resources", "ascolta.ico")
    if not icon_path.exists():
        icon_path = paths.resource_path("resources", "ascolta.ico")
    if icon_path.exists():
        application.setWindowIcon(QIcon(str(icon_path)))

    # The start-up screen: the mark warms up while the window is built behind it.
    splash = None
    if (settings.ui.splash and "--selftest" not in argv
            and os.environ.get("ASCOLTA_NO_SPLASH") != "1"):
        from .ui.splash import BUILD_AT, MINIMUM, Splash, pick_tip

        splash = Splash(pick_tip(settings.hotkeys, settings.audio.catch_seconds))
        splash.start()
        _close_splash()  # the bootloader's frame zero; this window carries on from it
        splash.wait_until(BUILD_AT)

    try:
        from .ui.main_window import MainWindow

        window = MainWindow(settings)
        if splash is not None:
            splash.wait_until(MINIMUM)
        window.show()
        use_dark_titlebar(window, window.palette_.style != "giorno")
        _close_splash()
        if splash is not None:
            splash.finish()

        if "--selftest" in argv:
            from .selftest import run_selftest

            return run_selftest(application, window, quiet="--quiet" in argv)
    except Exception as exc:
        _close_splash()
        if splash is not None:
            splash.finish()
        log.critical("Startup failed", exc_info=True)
        crash(f"{type(exc).__name__}: {exc}", traceback.format_exc())
        return 1

    return application.exec()


if __name__ == "__main__":
    sys.exit(main())
