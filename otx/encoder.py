"""把帧字符串渲染成二维码（PIL 图像 / PNG 序列 / GIF / 终端字符画）。"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

import qrcode
import zxingcpp
from qrcode.constants import (
    ERROR_CORRECT_H,
    ERROR_CORRECT_L,
    ERROR_CORRECT_M,
    ERROR_CORRECT_Q,
)

EC_LEVELS = {
    "L": ERROR_CORRECT_L,
    "M": ERROR_CORRECT_M,
    "Q": ERROR_CORRECT_Q,
    "H": ERROR_CORRECT_H,
}

# zxing-cpp 用 0~8 表示纠错强度，0 最接近 L
EC_STRENGTH = {"L": 0, "M": 1, "Q": 2, "H": 3}

__all__ = [
    "EC_LEVELS",
    "code_bitmap",
    "make_qr",
    "render_pil",
    "render_fit",
    "render_all",
    "qr_version",
    "export_pngs",
    "export_gif",
    "render_terminal",
]


def make_qr(
    text: str, *, ec: str = "M", box_size: int = 8, border: int = 4, version: int | None = None
) -> qrcode.QRCode:
    """生成二维码对象。

    指定 version 可以跳过"从 1 试到 40"的搜索——同一批帧长度相同，
    版本固定后渲染能快一个数量级。
    """
    level = EC_LEVELS.get(ec.upper())
    if level is None:
        raise ValueError(f"未知纠错等级 {ec!r}，可选 L / M / Q / H")
    qr = qrcode.QRCode(
        version=version, error_correction=level, box_size=box_size, border=border
    )
    qr.add_data(text)
    qr.make(fit=version is None)
    return qr


def code_bitmap(text: str, *, ec: str = "L") -> tuple[bytes, int]:
    """用 zxing-cpp 的 C++ 编码器生成 1 像素/模块的黑白位图。

    比纯 Python 的 qrcode 库快三十多倍（大载荷 5ms vs 170ms），
    返回 (像素字节, 边长)，像素按行优先排列，每字节 0 或 255。
    """
    strength = EC_STRENGTH.get(ec.upper(), 0)
    code = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode, ec_level=strength)
    image = zxingcpp.write_barcode_to_image(code)
    side = int(image.shape[0])
    return memoryview(image).tobytes(), side


def render_pil(text: str, *, ec: str = "M", box_size: int = 8, border: int = 4):
    """渲染一张二维码，返回 PIL.Image（黑白、无抗锯齿）。"""
    img = make_qr(text, ec=ec, box_size=box_size, border=border).make_image(
        fill_color="black", back_color="white"
    )
    return img.get_image() if hasattr(img, "get_image") else img


def render_fit(
    text: str, *, ec: str = "L", target: int = 720, border: int = 4, version: int | None = None
):
    """按目标像素渲染：让每个模块接近整数像素，大二维码也不会糊。

    先算模块数再定 box_size，保证一张图的边长正好接近 target，
    避免先渲染成超大河再缩小——那样模块宽度会忽胖忽瘦，很难扫。
    """
    qr = make_qr(text, ec=ec, box_size=1, border=border, version=version)
    modules = qr.modules_count + border * 2
    qr.box_size = max(2, target // max(1, modules))
    img = qr.make_image(fill_color="black", back_color="white")
    return img.get_image() if hasattr(img, "get_image") else img


def render_all(frame_texts: Sequence[str], **kw) -> list:
    return [render_pil(text, **kw) for text in frame_texts]


def qr_version(frame_texts: Sequence[str], ec: str = "M") -> int:
    """这批帧里最"胖"的那个二维码版本号（1~40）。"""
    return max(make_qr(text, ec=ec).version for text in frame_texts)


def export_pngs(
    frame_texts: Sequence[str],
    outdir,
    *,
    prefix: str = "frame",
    **kw,
) -> list[Path]:
    folder = Path(outdir)
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, text in enumerate(frame_texts):
        path = folder / f"{prefix}_{i:04d}.png"
        render_pil(text, **kw).save(path)
        paths.append(path)
    return paths


def export_gif(
    frame_texts: Sequence[str],
    path,
    *,
    duration_ms: int = 600,
    side: int | None = None,
    **kw,
) -> Path:
    images = render_all(frame_texts, **kw)
    if side:
        images = [im.resize((side, side)) for im in images]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    images[0].save(
        path,
        save_all=True,
        append_images=images[1:],
        duration=duration_ms,
        loop=0,
        optimize=False,
    )
    return path


def render_terminal(text: str, *, ec: str = "M", compact: bool = True) -> str:
    """用半角块字符在终端里画出二维码。

    compact=True 时每个字符代表 1 宽 × 2 高的模块。
    深色终端下这是"亮码深底"，多数扫码软件仍可识别；对识别率有要求请用图形窗口。
    """
    qr = qrcode.QRCode(error_correction=EC_LEVELS[ec.upper()], border=2)
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()

    if not compact:
        return "\n".join("".join("██" if cell else "  " for cell in row) for row in matrix)

    lines = []
    for y in range(0, len(matrix), 2):
        top = matrix[y]
        bottom = matrix[y + 1] if y + 1 < len(matrix) else [False] * len(top)
        chars = []
        for a, b in zip(top, bottom):
            if a and b:
                chars.append("█")
            elif a:
                chars.append("▀")
            elif b:
                chars.append("▄")
            else:
                chars.append(" ")
        lines.append("".join(chars))
    return "\n".join(lines)
