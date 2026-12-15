# -*- mode: python ; coding: utf-8 -*-
"""
Hairloom 2.0 PyInstaller spec file.

Build on Windows with:
    build.bat
or:
    python -m PyInstaller Hairloom.spec --noconfirm

Output: dist/Hairloom/Hairloom.exe + _internal/ (PyInstaller 6 onedir layout).
"""

import os

block_cipher = None

datas = [
    ('index.html', '.'),
    ('app.js', '.'),
    ('styles.css', '.'),
    ('assets/hairloom.png', 'assets'),
    ('assets/hairloom.ico', 'assets'),
]
datas = [(src, dst) for src, dst in datas if os.path.isfile(src)]
icon_path = 'assets/hairloom.ico' if os.path.isfile('assets/hairloom.ico') else None

a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=[],
    datas=datas,
    hiddenimports=[
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineQuick',
        'PySide6.QtWebChannel',
        'PySide6.QtOpenGL',
        'scan_hairs',
        'render_builtin',
        'hair_sorter.config',
        'hair_sorter.dependencies',
        'hair_sorter.esp_reader',
        'hair_sorter.esp_generator',
        'hair_sorter.bsa_reader',
        'hair_sorter.nif_parser',
        'hair_sorter.nif_renderer',
        'hair_sorter.head_bust',
        'hair_sorter.gl_tex',
        'hair_sorter.mesh_bridge',
        'hair_sorter.main_window',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'unittest',
        'pydoc',
        'test',
    ],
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
    name='Hairloom',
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
    icon=icon_path,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Hairloom',
)
