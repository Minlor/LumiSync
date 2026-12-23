# -*- mode: python ; coding: utf-8 -*-

import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)


ROOT = Path(SPECPATH).resolve().parents[1]


def _version_file():
    """Generate Windows file-version metadata from the package version."""
    text = (ROOT / "lumisync" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise ValueError("Cannot read the LumiSync version for Windows file metadata")
    version = match.group(1)
    parts = [int(part) for part in re.findall(r"\d+", version)[:4]]
    while len(parts) < 4:
        parts.append(0)
    numeric = tuple(parts[:4])
    content = f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={numeric},
    prodvers={numeric},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', 'Minlor'),
        StringStruct('FileDescription', 'LumiSync'),
        StringStruct('FileVersion', '{version}'),
        StringStruct('InternalName', 'LumiSync'),
        StringStruct('LegalCopyright', 'Copyright (C) 2026 Minlor'),
        StringStruct('OriginalFilename', 'LumiSync.exe'),
        StringStruct('ProductName', 'LumiSync'),
        StringStruct('ProductVersion', '{version}')
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    path = ROOT / "build" / "pyinstaller" / "version_info.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return str(path)


def safe_collect_submodules(package_name):
    try:
        return collect_submodules(package_name, on_error="ignore")
    except Exception:
        return []


def safe_collect_dynamic_libs(package_name):
    try:
        return collect_dynamic_libs(package_name)
    except Exception:
        return []


def safe_collect_all(package_name):
    """Return (datas, binaries, hiddenimports) for a package, or empty lists.

    ``on_error="ignore"`` keeps platform-specific submodules (e.g. bleak's
    macOS backend on a Windows build) from emitting collection warnings.
    """
    try:
        return (
            collect_data_files(package_name),
            collect_dynamic_libs(package_name),
            collect_submodules(package_name, on_error="ignore"),
        )
    except Exception:
        return [], [], []


datas = [
    (
        str(ROOT / "lumisync" / "gui" / "resources" / "icons"),
        "lumisync/gui/resources/icons",
    ),
    (str(ROOT / "lumisync" / "gui" / "theme" / "dark.qss"), "lumisync/gui/theme"),
    (str(ROOT / "lumisync" / "config" / "presets.toml"), "lumisync/config"),
    (str(ROOT / "LICENSE"), "."),
]

binaries = []
binaries += safe_collect_dynamic_libs("dxcam")
binaries += safe_collect_dynamic_libs("soundcard")

hiddenimports = []
hiddenimports += safe_collect_submodules("lumisync")
hiddenimports += safe_collect_submodules("dxcam")
hiddenimports += [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtNetwork",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtWidgets",
    "pythoncom",
    "pywintypes",
    "soundcard",
    # Windows Firewall check (lumisync/gui/utils/firewall.py) imports these
    # inside a function; listing them keeps the COM client in the bundle.
    "win32com",
    "win32com.client",
    "win32com.client.dynamic",
    "win32timezone",
]

# Device transports are bundled so the frozen app controls every supported
# device family. bleak's Windows backend lives in the separate winrt.* packages,
# and tinytuya pulls its own crypto deps — collect_all grabs their submodules,
# data files, and dynamic libs so nothing is missing at runtime. soundcard's
# Linux backend reads pulseaudio.py.h from its package directory at import
# time, so its data files must ship or music sync fails on Linux AppImages.
for _pkg in ("bleak", "winrt", "tinytuya", "requests", "certifi", "cryptography",
             "keyring", "qrcode", "tuya_sharing", "paho.mqtt", "soundcard"):
    _d, _b, _h = safe_collect_all(_pkg)
    datas += _d
    binaries += _b
    hiddenimports += _h

# Wayland Monitor sync: the portal handshake uses jeepney (pure Python), and
# wayland_capture imports it by name at runtime, which PyInstaller cannot see.
# The screen stream is read by the host's GStreamer (gst-launch-1.0 or
# PyGObject), so no Qt Multimedia or FFmpeg libraries are bundled.
if sys.platform.startswith("linux"):
    _d, _b, _h = safe_collect_all("jeepney")
    datas += _d
    binaries += _b
    hiddenimports += _h + ["jeepney", "jeepney.io.blocking"]

# Pillow's PyInstaller hook drags in tkinter (and the tcl/tk runtime) via
# PIL.ImageTk even though the GUI is pure Qt, and its AVIF codec is an 8 MB
# binary — the app only builds PIL images from in-memory capture arrays.
excludes = [
    "tkinter",
    "_tkinter",
    "PIL.ImageTk",
    "PIL.AvifImagePlugin",
    "PIL._avif",
    # macOS-only BLE backend; importing it on Windows raises (missing objc).
    "bleak.backends.corebluetooth",
]

a = Analysis(
    [str(ROOT / "lumisync" / "lumisync.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    # Strip docstrings from the frozen bytecode (equivalent to python -OO).
    optimize=2,
)


# Bundled files the app never loads at runtime. Windows-only names are kept
# separate: the same trims are unverified against Linux's Qt platform plugins,
# so the AppImage stays conservative.
_BLOAT_MARKERS = (
    "_avif.",  # PIL AVIF codec (belt and braces with the module exclude)
)
_WINDOWS_BLOAT_MARKERS = (
    # Qt uses Windows' ICU C API. A third-party ICU found on the build PATH
    # has versioned exports and shadows the system DLL, breaking Qt imports.
    "icu.dll",
    "icuuc.dll",
    "icuin.dll",
    "icudt.dll",
    # Software-OpenGL fallback; the widgets UI renders with Qt's raster
    # engine and never requests OpenGL.
    "opengl32sw.dll",
    # Qt Quick/QML stack, pulled in only by the virtual-keyboard input
    # plugin — a desktop widgets app uses neither.
    "qt6qml",
    "qt6quick",
    "qt6opengl.dll",
    "qt6virtualkeyboard",
    "qtvirtualkeyboardplugin",
    # Qt6Pdf exists only to back the PDF imageformat plugin.
    "qt6pdf.dll",
    "qpdf.dll",
    # Alternative platform plugin; Qt uses qwindows unless direct2d is
    # explicitly requested.
    "qdirect2d.dll",
)
if sys.platform == "win32":
    _BLOAT_MARKERS += _WINDOWS_BLOAT_MARKERS


def _is_bundle_bloat(entry):
    dest = entry[0].replace("\\", "/").lower()
    if "/translations/" in dest and dest.startswith("pyside6/"):
        return True  # Qt translations: the UI is English-only
    basename = dest.rsplit("/", 1)[-1]
    return any(marker in basename for marker in _BLOAT_MARKERS)


a.binaries = [entry for entry in a.binaries if not _is_bundle_bloat(entry)]
a.datas = [entry for entry in a.datas if not _is_bundle_bloat(entry)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LumiSync",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon=str(ROOT / "lumisync" / "gui" / "resources" / "icons" / "app.ico"),
    version=_version_file(),
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="LumiSync",
)
