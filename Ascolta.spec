# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build for Ascolta.

    python -m PyInstaller Ascolta.spec --noconfirm

Produces dist/Ascolta.exe -- one self-contained file with the Qt runtime, the
PortAudio and libsndfile binaries. No font file is embedded: every readout is
drawn from geometry.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH)
RESOURCES = ROOT / "ascolta" / "resources"

datas = [
    (str(RESOURCES / "ascolta.ico"), "ascolta/resources"),
    (str(RESOURCES / "ascolta.png"), "ascolta/resources"),
]

# No font file is embedded, even if one sits under ascolta/resources/fonts/.
# The Owner dropped the segment font on 2026-12-08; readouts are drawn from geometry.
# tools/check_bundle.py fails any build that holds a font file of ours.

# soundcard ships a cffi header next to its module and reads it at import time.
datas += collect_data_files("soundcard")

binaries = []
# The PortAudio and libsndfile DLLs live in package data folders, not on PATH.
binaries += collect_dynamic_libs("sounddevice")
binaries += collect_dynamic_libs("soundfile")
datas += collect_data_files("sounddevice")
datas += collect_data_files("soundfile")

hiddenimports = [
    "soundcard",
    "soundcard.mediafoundation",
    "sounddevice",
    "soundfile",
    "_cffi_backend",
]

# Qt modules the app never touches. Dropping them roughly halves the payload.
# Only third-party packages and unused Qt modules are excluded: stripping stdlib
# modules such as `email` breaks pkg_resources, which PyInstaller's own runtime hook
# imports before any of our code runs.
excludes = [
    "tkinter",
    "pydoc_data",
    "matplotlib",
    "scipy",
    "pandas",
    "PIL",
    "IPython",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtUiTools",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtSpatialAudio",
    "PySide6.QtTextToSpeech",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtNetworkAuth",
    "PySide6.QtStateMachine",
    "PySide6.QtGraphs",
    "PySide6.QtHttpServer",
    "PySide6.QtSvgWidgets",
    "PySide6.QtXml",
    "PySide6.QtConcurrent",
    "PySide6.QtDBus",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2",
]

a = Analysis(
    ["main.py"],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=1,
)

# `sounddevice` ships PortAudio for every platform, and for Windows it ships TWO
# builds: plain, and one with Steinberg ASIO compiled in. The app loads only the
# plain 64-bit one. **The ASIO SDK has been GPL-3.0 since October 2025**, so
# shipping that build would put a GPL-3.0 component in an MIT executable for no
# benefit at all -- see THIRD_PARTY_NOTICES.md. Keep exactly one PortAudio.
#
# **This filter runs AFTER Analysis, and it has to.** `sounddevice` is a single
# module, not a package, so `collect_dynamic_libs("sounddevice")` above collects
# nothing; the DLLs arrive through pyinstaller-hooks-contrib's own hook, which only
# lands in `a.binaries` / `a.datas`. A filter on the lists above would pass while
# shipping every build -- found 2026-09-22 when the check came back empty on both
# sides.
_PORTAUDIO_KEEP = "libportaudio64bit.dll"


def _keep(entry) -> bool:
    name = Path(entry[0]).name.lower()
    return not name.startswith("libportaudio") or name == _PORTAUDIO_KEEP


a.binaries = [e for e in a.binaries if _keep(e)]
a.datas = [e for e in a.datas if _keep(e)]

pyz = PYZ(a.pure)

splash = Splash(
    str(RESOURCES / "splash.png"),
    binaries=a.binaries,
    datas=a.datas,
    text_pos=None,
    always_on_top=False,
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    splash,
    splash.binaries,
    [],
    name="Ascolta",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(RESOURCES / "ascolta.ico"),
    version="version_info.txt",
)
