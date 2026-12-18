# -*- mode: python ; coding: utf-8 -*-
r"""PyInstaller build spec (Phase 12): a single-file, windowed executable.

Build with:
    .\.venv\Scripts\python.exe -m PyInstaller --noconfirm ConveyLinxMonitor.spec

Produces dist\ConveyLinxMonitor.exe. No hidden imports are required —
PyInstaller's bundled hooks for PySide6, pymodbus, pyqtgraph, numpy, and
xlsxwriter already discover everything this project actually uses; the
only "missing module" warnings from a build are for unrelated optional
dependencies of pyqtgraph/numpy (scipy, matplotlib, PyQt4/5 bindings,
psutil, etc.) that this project never imports.

The packaged exe reads/writes `config.json` and `data/conveylinx_monitor.db`
relative to its own working directory (see
utilities.configuration.DEFAULT_CONFIG_PATH /
ApplicationConfig.database_path) — on Windows, double-clicking the exe
sets the working directory to the exe's own folder, so running it from a
writable location (the engineer's Desktop, a USB drive, etc.) is enough;
no installer or elevated permissions are required.
"""

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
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
    name='ConveyLinxMonitor',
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

