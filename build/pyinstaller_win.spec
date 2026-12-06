# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification file for building SMOL executable on Windows (x64 & x86)."""

import os
import sys

block_cipher = None

_arch = 'x64' if sys.maxsize > 2**32 else 'x86'
_win_bin_root = os.path.abspath(os.path.join(SPECPATH, '..', 'binaries', 'windows'))
_arch_bin_dir = os.path.join(_win_bin_root, _arch)

_datas = [('../assets', 'assets')]
if os.path.isdir(_arch_bin_dir):
    _datas.append((_arch_bin_dir, f'binaries/windows/{_arch}'))
    for _entry in os.listdir(_win_bin_root):
        _full = os.path.join(_win_bin_root, _entry)
        if os.path.isfile(_full):
            _datas.append((_full, 'binaries/windows'))
else:
    _datas.append(('../binaries/windows', 'binaries/windows'))

a = Analysis(
    ['../src/smol/main.py'],
    pathex=['../src'],
    binaries=[],
    datas=_datas,
    hiddenimports=[
        'pynput.keyboard._win32',
        'pynput.mouse._win32',
        'winreg',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='smol',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='../assets/icons/smol.ico',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='smol',
)
