# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

LAUNCHER = Path(SPECPATH).resolve()
ROOT = LAUNCHER.parents[1]

a = Analysis(
    [str(LAUNCHER / 'launcher.py')],
    pathex=[str(LAUNCHER)],
    binaries=[],
    datas=[(str(ROOT / 'launcher_ui'), 'launcher_ui'), (str(ROOT / 'app-icon.ico'), '.')],
    hiddenimports=['yaml', 'dotenv', 'zipfile'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['host'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='DaFeiYu-Live',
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
    icon=[str(ROOT / 'app-icon.ico')],
)
