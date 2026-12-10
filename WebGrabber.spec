# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（macOS + Windows 通用）。

与原版打包的差异：
1. 正确设置 bundle identifier（原版是中文，不合规）。
2. 版本号从 version.py 读取，与代码保持一致（原版为 0.0.0）。
3. 显式排除 numpy / setuptools / pkg_resources 等未使用的重依赖，
   原版把 numpy 整个打进去白占约 10 MB。
"""

import sys
from pathlib import Path

# SPECPATH 已指向 spec 文件所在目录，不要再取一次 parent
ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT / "src"))
from webgrabber.version import (  # noqa: E402
    __app_name_zh__,
    __bundle_id__,
    __version__,
)

APP_NAME = __app_name_zh__
EXE_NAME = "WebGrabber"

# 项目里没用到的重量级包，全部排除
EXCLUDES = [
    "numpy", "setuptools", "pkg_resources", "pip", "wheel",
    "pytest", "unittest", "pydoc", "doctest", "pdb",
    "matplotlib", "scipy", "pandas", "PyQt5", "PySide2",
    "IPython", "jedi", "lib2to3", "distutils",
]

a = Analysis(
    ["main.py"],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[],
    hiddenimports=["bs4", "soupsieve", "PIL._tkinter_finder"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=1,
)

pyz = PYZ(a.pure)

IS_MAC = sys.platform == "darwin"

if IS_MAC:
    # macOS：onedir + BUNDLE，产出 .app（便于签名与 DMG 打包）
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=EXE_NAME,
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
    )

    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name=EXE_NAME,
    )

    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=str(ROOT / "resources" / "app.icns") if (ROOT / "resources" / "app.icns").exists() else None,
        bundle_identifier=__bundle_id__,
        version=__version__,
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "NSHighResolutionCapable": True,
            "NSRequiresAquaSystemAppearance": False,
            "LSMinimumSystemVersion": "11.0",
            "LSApplicationCategoryType": "public.app-category.utilities",
            "NSHumanReadableCopyright": "Copyright © 2026 JohnJHZhang",
        },
    )
else:
    # Windows：单文件 exe，产出 dist/WebGrabber.exe
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=EXE_NAME,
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
        icon=str(ROOT / "resources" / "app.ico") if (ROOT / "resources" / "app.ico").exists() else None,
    )
