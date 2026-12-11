"""把发送端和接收端分别打包成 Windows 可执行文件。

用法：
    python build_exe.py             # 两个都打
    python build_exe.py sender      # 只打发送端
    python build_exe.py receiver    # 只打接收端
    python build_exe.py --onedir    # 打成文件夹版（启动更快）

产物在 dist/ 下：OTX-Sender.exe / OTX-Receiver.exe
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"
ASSETS = ROOT / "assets"
ICON = ASSETS / "otx.ico"

# 这些模块用不到，排掉能显著缩小体积
EXCLUDES = [
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuickTest",
    "PySide6.QtDesigner",
    "PySide6.QtUiTools",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtHelp",
    "PySide6.QtXml",
    "PySide6.QtNetworkAuth",
    "PySide6.QtPrintSupport",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "tkinter",
    "matplotlib",
    "scipy",
    "pandas",
    "IPython",
    "pytest",
    # Pillow 的 AVIF 插件 6.2MB，只在我们主动打开 .avif 时才会用到
    "PIL._avif",
]

# 发送端只画二维码，用不到 NumPy（接收端抓屏和解码还需要）
SENDER_EXCLUDES = ["numpy"]

TARGETS = {
    "sender": {
        "script": ROOT / "apps" / "sender_main.py",
        "name": "OTX-Sender",
        "desc": "OTX 发送端",
        "extra_excludes": SENDER_EXCLUDES,
    },
    "receiver": {
        "script": ROOT / "apps" / "receiver_main.py",
        "name": "OTX-Receiver",
        "desc": "OTX 接收端",
        "extra_excludes": [],
    },
}



def make_icon() -> None:
    """画一个二维码风格的图标（暗底 + 三个定位角）。"""
    from PIL import Image, ImageDraw

    ASSETS.mkdir(exist_ok=True)
    size = 256
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=58, fill=(16, 19, 25, 255))

    white = (232, 236, 243, 255)
    accent = (61, 139, 253, 255)

    def finder(x: int, y: int, box: int = 58, ring: int = 12) -> None:
        draw.rounded_rectangle([x, y, x + box, y + box], radius=12, outline=white, width=ring)
        inner = box // 2 - 6
        cx, cy = x + box // 2, y + box // 2
        draw.rounded_rectangle(
            [cx - inner // 2, cy - inner // 2, cx + inner // 2, cy + inner // 2],
            radius=4, fill=white,
        )

    finder(36, 36)
    finder(162, 36)
    finder(36, 162)

    # 右下角用几个小方块暗示数据区
    for i, (x, y, color) in enumerate(
        [(162, 162, accent), (186, 186, white), (162, 210, white), (210, 162, white)]
    ):
        side = 22 if i == 0 else 16
        draw.rounded_rectangle([x, y, x + side, y + side], radius=4, fill=color)

    image.save(ICON, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"图标已生成：{ICON.relative_to(ROOT)}")


# 打包时丢掉这些 Qt 二进制：QWidget 走光栅渲染，用不到软件 OpenGL 实现
DROP_BINARIES = ("opengl32sw.dll",)

SPEC_HEAD = '''# -*- mode: python ; coding: utf-8 -*-
import os as _os
from PySide6 import __file__ as _pyside_init

# zxingcpp.pyd 用到 C++ 运行库，PyInstaller 不一定会放进根目录，
# 缺了就会在 import zxingcpp 时报"DLL load failed"。显式补上。
_msvc = []
for _name in ("MSVCP140.dll", "MSVCP140_1.dll", "MSVCP140_2.dll"):
    _path = _os.path.join(_os.path.dirname(_pyside_init), _name)
    if _os.path.exists(_path):
        _msvc.append((_path, "."))

# zxingcpp.pyd 直接依赖 numpy 自带的改名版 C++ 运行库（msvcp140-<hash>.dll）。
# 它平时躺在 numpy.libs/ 子目录里，而加载器只查根目录，所以必须复制一份过去，
# 否则会出现 "ImportError: DLL load failed while importing zxingcpp"。
_site_packages = _os.path.dirname(_os.path.dirname(_pyside_init))
_numpy_libs = _os.path.join(_site_packages, "numpy.libs")
if _os.path.isdir(_numpy_libs):
    for _file in _os.listdir(_numpy_libs):
        _low = _file.lower()
        if _low.startswith("msvcp140") and _low.endswith(".dll"):
            _msvc.append((_os.path.join(_numpy_libs, _file), "."))

a = Analysis(
    [{script!r}],
    pathex=[{root!r}],
    binaries=_msvc,
    datas=[],
    hiddenimports={hidden!r},
    hookspath=[],
    runtime_hooks=[],
    excludes={excludes!r},
    noarchive=False,
)

# 去掉用不到的 Qt 二进制（体积大头之一）
_drop = {drop!r}
a.binaries = [
    item for item in a.binaries
    if not item[0].replace(chr(92), "/").lower().endswith(_drop)
]

pyz = PYZ(a.pure)
'''

SPEC_ONEFILE = '''
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name={name!r},
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon={icon!r},
)
'''

SPEC_ONEDIR = '''
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name={name!r},
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon={icon!r},
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name={name!r},
)
'''


def write_spec(key: str, onefile: bool, excludes: list[str]) -> Path:
    target = TARGETS[key]
    BUILD.mkdir(parents=True, exist_ok=True)
    head = SPEC_HEAD.format(
        script=str(target["script"]),
        root=str(ROOT),
        hidden=["zxingcpp", "PIL._imaging", "PIL.Image"],
        excludes=excludes,
        drop=DROP_BINARIES,
    )
    tail = (SPEC_ONEFILE if onefile else SPEC_ONEDIR).format(
        name=target["name"], icon=str(ICON)
    )
    path = BUILD / f"{target['name']}.spec"
    path.write_text(head + tail, encoding="utf-8")
    return path


def build(key: str, onefile: bool = True) -> Path | None:
    target = TARGETS[key]
    print(f"\n===== 打包 {target['desc']} =====")
    excludes = list(EXCLUDES) + target.get("extra_excludes", [])
    spec_path = write_spec(key, onefile, excludes)

    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath", str(DIST),
        "--workpath", str(BUILD),
        str(spec_path),
    ]

    started = time.time()
    result = subprocess.run(args, cwd=ROOT)
    if result.returncode != 0:
        print(f"打包失败，退出码 {result.returncode}")
        return None

    elapsed = time.time() - started
    if onefile:
        output = DIST / f"{target['name']}.exe"
    else:
        output = DIST / target["name"] / f"{target['name']}.exe"

    if not output.exists():
        print(f"没找到产物：{output}")
        return None

    size_mb = output.stat().st_size / 1024 / 1024
    print(f"完成：{output.relative_to(ROOT)}   {size_mb:.1f} MB   用时 {elapsed:.0f}s")
    return output


def main(argv: list[str]) -> int:
    onefile = "--onedir" not in argv
    keys = [k for k in ("sender", "receiver") if k in argv] or ["sender", "receiver"]

    if not ICON.exists():
        make_icon()
    else:
        print(f"复用图标：{ICON.relative_to(ROOT)}")

    DIST.mkdir(exist_ok=True)
    built = []
    for key in keys:
        output = build(key, onefile=onefile)
        if output is None:
            return 1
        built.append(output)

    print("\n===== 全部完成 =====")
    for path in built:
        print(f"  {path.relative_to(ROOT)}   {path.stat().st_size / 1024 / 1024:.1f} MB")
    print("\n自检命令（不弹窗，只写报告）：")
    for path in built:
        print(f'  "{path.name}" --selftest 自检.txt')
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
