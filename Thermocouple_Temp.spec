# -*- mode: python ; coding: utf-8 -*-

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules


project_root = Path(SPECPATH)
venv_site_packages = project_root / 'venv' / 'Lib' / 'site-packages'
if venv_site_packages.exists():
    sys.path.insert(0, str(venv_site_packages))

hidden_imports = [
    'serial',
    'serial.tools.list_ports',
    'PyQt5.sip',
] + collect_submodules('pymodbus')


a = Analysis(
    ['Temperature.py'],
    pathex=[str(project_root), str(venv_site_packages)],
    binaries=[],
    datas=[],
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='Thermocouple_Temp',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
