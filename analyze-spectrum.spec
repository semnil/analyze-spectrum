# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for analyze-spectrum GUI application."""

import os
import re
import sys

ROOT = os.path.abspath(".")

def _read_version():
    init = os.path.join(ROOT, "src", "analyze_spectrum", "__init__.py")
    with open(init) as f:
        match = re.search(r'__version__\s*=\s*"([^"]+)"', f.read())
    return match.group(1)

_VERSION = _read_version()
IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

_EXE = ".exe" if IS_WINDOWS else ""
_BINARIES = [
    (os.path.join(ROOT, f"build_assets/bin/ffmpeg{_EXE}"), "bin"),
    (os.path.join(ROOT, f"build_assets/bin/ffprobe{_EXE}"), "bin"),
    (os.path.join(ROOT, f"build_assets/bin/deno{_EXE}"), "bin"),
]

a = Analysis(
    ["src/analyze_spectrum/gui.py"],
    pathex=[
        os.path.join(ROOT, "src"),
        os.path.join(ROOT, "vendor/py-analyze-common/src"),
    ],
    binaries=_BINARIES,
    datas=[
        (os.path.join(ROOT, "frontend"), "frontend"),
        (os.path.join(ROOT, "vendor/py-analyze-common/src/analyze_common/web/common.css"), "analyze_common/web"),
        (os.path.join(ROOT, "vendor/py-analyze-common/src/analyze_common/web/update.js"), "analyze_common/web"),
        (os.path.join(ROOT, "vendor/py-analyze-common/src/analyze_common/web/settings.js"), "analyze_common/web"),
        (os.path.join(ROOT, "vendor/py-analyze-common/src/analyze_common/web/i18n.js"), "analyze_common/web"),
        (os.path.join(ROOT, "vendor/py-analyze-common/src/analyze_common/web/boot.js"), "analyze_common/web"),
        (os.path.join(ROOT, "vendor/py-analyze-common/src/analyze_common/web/ui.js"), "analyze_common/web"),
        (os.path.join(ROOT, "THIRD_PARTY_LICENSES.txt"), "."),
        (os.path.join(ROOT, "licenses"), "licenses"),
        (os.path.join(ROOT, "build_assets/ffmpeg.json"), "."),
        *([(os.path.join(ROOT, "build_assets/bin/ffmpeg-NOTICES.txt"), ".")] if IS_MAC and os.path.exists(os.path.join(ROOT, "build_assets/bin/ffmpeg-NOTICES.txt")) else []),
        (os.path.join(ROOT, "build_assets/icon.ico"), "build_assets"),
    ],
    hiddenimports=[
        "analyze_spectrum",
        "analyze_spectrum.analysis",
        "analyze_spectrum.download",
        "analyze_spectrum.pcm",
        "analyze_spectrum.gui",
        "analyze_spectrum.update",
        "analyze_common",
        "analyze_common.platform",
        "analyze_common.theme",
        "analyze_common.ffmpeg",
        "analyze_common.download",
        "analyze_common.json_util",
        "analyze_common.ed25519",
        "analyze_common.server",
        "analyze_common.settings",
        "analyze_common.tempdirs",
        "analyze_common.ui_settings",
        "analyze_common.update",
        "analyze_common.web",
        "analyze_common.window",
        "certifi",
        "webview",
        "scipy.signal._signaltools",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "matplotlib",
        "tkinter",
        "static_ffmpeg",
        "aws_sam_cli",
        "awscli",
        "botocore",
        "pytest",
        "cryptography",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

_ICON = None
if IS_WINDOWS and os.path.exists(os.path.join(ROOT, "build_assets/icon.ico")):
    _ICON = os.path.join(ROOT, "build_assets/icon.ico")
elif IS_MAC and os.path.exists(os.path.join(ROOT, "build_assets/icon.icns")):
    _ICON = os.path.join(ROOT, "build_assets/icon.icns")

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="analyze-spectrum",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=not IS_MAC,
    console=False,
    icon=_ICON,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=not IS_MAC,
    upx_exclude=[],
    name="analyze-spectrum",
)

if IS_MAC:
    app = BUNDLE(
        coll,
        name="Spectrum Analyzer.app",
        icon=_ICON,
        bundle_identifier="com.semnil.spectrum-analyzer",
        version=_VERSION,
        info_plist={
            "CFBundleName": "Spectrum Analyzer",
            "CFBundleDisplayName": "Spectrum Analyzer",
            "CFBundleShortVersionString": _VERSION,
            "CFBundleVersion": _VERSION,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "LSEnvironment": {"PYTHONIOENCODING": "utf-8"},
        },
    )
