# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for BetterClip on Windows."""

from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()
ROOT_DIR = SPEC_DIR.parent.parent
ICON_PATH = ROOT_DIR / "packaging" / "assets" / "betterclip.ico"

a = Analysis(
    [str(ROOT_DIR / "run_betterclip.pyw")],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=[],
    hiddenimports=[
        "betterclip.platform.windows",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "betterclip.platform.macos",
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
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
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
