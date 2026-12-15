# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata


shared_datas = [
    ('web', 'web'),
    ('assets/app.ico', 'assets'),
]
shared_datas += collect_data_files('colab_cli')
shared_datas += collect_data_files('certifi')
shared_datas += copy_metadata('google-colab-cli')
shared_datas += copy_metadata('keyring')

shared_hiddenimports = [
    'colab_cli',
    'colab_cli.cli',
    'colab_cli.auth',
    'colab_cli.common',
    'keyring.backends.Windows',
    'win32ctypes.pywin32',
    'win32ctypes.pywin32.win32cred',
    'win32ctypes.core.ctypes._authentication',
]
shared_hiddenimports += collect_submodules('colab_cli')
shared_hiddenimports += collect_submodules('keyring.backends')

shared_excludes = [
    'matplotlib',
    'numpy',
    'scipy',
    'PIL',
    'tkinter',
    'pytest',
    'unittest',
    'jedi',
    'parso',
]

a_gui = Analysis(
    ['share_main.py'],
    pathex=[],
    binaries=[],
    datas=shared_datas,
    hiddenimports=shared_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=shared_excludes,
    noarchive=False,
    optimize=0,
)
pyz_gui = PYZ(a_gui.pure)

exe_gui = EXE(
    pyz_gui,
    a_gui.scripts,
    [],
    exclude_binaries=True,
    name='AutoDL-Monitor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon='assets/app.ico',
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

a_cli = Analysis(
    ['colab_cli_entry.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=shared_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=shared_excludes,
    noarchive=False,
    optimize=0,
)
pyz_cli = PYZ(a_cli.pure)

exe_cli = EXE(
    pyz_cli,
    a_cli.scripts,
    [],
    exclude_binaries=True,
    name='colab-cli',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon='assets/app.ico',
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe_gui,
    a_gui.binaries,
    a_gui.datas,
    exe_cli,
    a_cli.binaries,
    a_cli.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='AutoDL-Monitor',
)
