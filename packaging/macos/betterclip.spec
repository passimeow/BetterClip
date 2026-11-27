# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for BetterClip.app on macOS."""

from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()
ROOT_DIR = SPEC_DIR.parent.parent
ICON_PATH = ROOT_DIR / "packaging" / "assets" / "betterclip.icns"

a = Analysis(
    [str(ROOT_DIR / "run_betterclip.py")],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=[],
    hiddenimports=[
        "betterclip.platform.macos",
        "AppKit",
        "Foundation",
        "Quartz",
        "ApplicationServices",
        "objc",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "betterclip.platform.windows",
        "pytest",
        "numpy",
        "PIL",
        "matplotlib",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BetterClip",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="BetterClip",
)

app = BUNDLE(
    coll,
    name="BetterClip.app",
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
    bundle_identifier="com.betterclip.app",
    version="1.0.0",
    info_plist={
        "CFBundleName": "BetterClip",
        "CFBundleDisplayName": "BetterClip",
        "CFBundleShortVersionString": "1.0.0",
        "CFBundleVersion": "1.0.0",
        "NSHighResolutionCapable": True,
        "LSUIElement": True,
        "LSMinimumSystemVersion": "12.0",
        "NSAccessibilityUsageDescription": (
            "BetterClip needs Accessibility permission to listen for global paste "
            "hotkeys and expand your programmable text shortcuts."
        ),
    },
)
