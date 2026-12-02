# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec shared by all platforms (onedir build).
#   pyinstaller installer/thermalcad.spec --noconfirm --distpath dist --workpath build/pyi
# Environment: TCAD_TARGET_ARCH = x86_64 | arm64 (macOS only; must match the
# running interpreter - OCP wheels are single-architecture).
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
APP = "ThermalCADStudio"
target_arch = os.environ.get("TCAD_TARGET_ARCH") or None

import importlib.util

if importlib.util.find_spec("tcad") is None:
    raise SystemExit("The 'tcad' package must be installed in the build environment first: "
                     "python -m pip install --no-deps .")
hidden = collect_submodules("tcad") + collect_submodules("OCP") + ["tcad_bootstrap"]
binaries = collect_dynamic_libs("OCP")
datas = [
    (str(ROOT / "src" / "resources" / "simplification_profiles.yaml"), "tcad/resources"),
    (str(ROOT / "README.md"), "."),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
    (str(ROOT / "USER_MANUAL.md"), "."),
    (str(ROOT / "FORMAT_COMPATIBILITY.md"), "."),
    (str(ROOT / "config"), "config"),
    (str(ROOT / "assets" / "icon.svg"), "assets"),
]
icon = None
if sys.platform == "win32" and (ROOT / "assets" / "icon.ico").exists():
    icon = str(ROOT / "assets" / "icon.ico")
elif sys.platform == "darwin" and (ROOT / "assets" / "icon.icns").exists():
    icon = str(ROOT / "assets" / "icon.icns")

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
              "PySide6.QtMultimedia", "PySide6.QtQuick", "PySide6.QtQml"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name=APP, debug=False, strip=False, upx=False,
    console=False, icon=icon, target_arch=target_arch,
    codesign_identity=os.environ.get("TCAD_MAC_SIGN_IDENTITY") or None,
    entitlements_file=str(ROOT / "installer" / "macos" / "entitlements.plist") if sys.platform == "darwin" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=APP)
if sys.platform == "darwin":
    app = BUNDLE(
        coll, name=f"{APP}.app", icon=icon, bundle_identifier="com.roanyromano.thermalcadstudio",
        info_plist={
            "CFBundleName": "Thermal CAD Studio Professional",
            "CFBundleDisplayName": "Thermal CAD Studio Professional",
            "CFBundleShortVersionString": "0.1.0",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
            "CFBundleDocumentTypes": [{"CFBundleTypeName": "Thermal CAD Project", "CFBundleTypeExtensions": ["tcad"],
                                       "CFBundleTypeRole": "Editor"}],
        },
    )
