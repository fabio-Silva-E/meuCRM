# -*- mode: python ; coding: utf-8 -*-
# Executável único (onefile) do atualizador da base CNPJ.
#   .venv\Scripts\pyinstaller.exe AtualizadorRFB.spec
a = Analysis(
    ['atualizador_banco/atualizar_base.py'],
    pathex=['atualizador_banco'],
    binaries=[],
    datas=[],
    hiddenimports=['PyQt5.QtWidgets', 'PyQt5.QtCore'],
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
    name='AtualizadorRFB',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
