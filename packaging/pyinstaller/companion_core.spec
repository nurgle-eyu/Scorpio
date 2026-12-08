# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for CompanionCore.exe (default portable directory, optional onefile)."""

from __future__ import annotations

import os
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

SPEC_DIR = Path(SPECPATH).resolve()
REPO_ROOT = SPEC_DIR.parents[1]
ONEFILE = os.getenv("COMPANION_ONEFILE", "0").strip().lower() in ("1", "true", "yes")

datas = [
    (str(REPO_ROOT / "web"), "web"),
    (str(REPO_ROOT / "companions" / "examples"), "companions/examples"),
]
datas += collect_data_files("jieba")
datas += collect_data_files("webview")
datas += collect_data_files("clr_loader", includes=["**/*.dll", "**/*.json"])

binaries = []
binaries += collect_dynamic_libs("webview")

hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan.on",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr",
    "pythonnet",
    "jieba",
]
hiddenimports += collect_submodules("companion_core")

a = Analysis(
    [str(SPEC_DIR / "entry_desktop.py")],
    pathex=[str(REPO_ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "ruff", "IPython", "matplotlib", "tkinter"],
    noarchive=False,
)

pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="CompanionCore",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="CompanionCore",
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
        name="CompanionCore",
    )
