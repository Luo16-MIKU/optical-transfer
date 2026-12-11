"""二维码识别：屏幕截图、图片文件、GIF。

只用 zxing-cpp + NumPy + Pillow，不依赖 OpenCV，也不含任何摄像头相关代码。
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional, Sequence

import numpy as np
import zxingcpp
from PIL import Image

from .protocol import Receiver, Transfer

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}

__all__ = ["QrScanner", "engine_name", "to_gray"]


def engine_name() -> str:
    return "zxing-cpp"


def to_gray(image: np.ndarray) -> np.ndarray:
    """BGR/灰度 → 灰度。"""
    if image.ndim == 2:
        return image
    blue = image[:, :, 0].astype(np.uint16)
    green = image[:, :, 1].astype(np.uint16)
    red = image[:, :, 2].astype(np.uint16)
    return ((blue * 29 + green * 150 + red * 77) >> 8).astype(np.uint8)


class QrScanner:
    """从图像里读二维码，并拼装成完整传输。"""

    def __init__(self) -> None:
        self.receiver = Receiver()

    # ---------- 单张图 ----------

    @staticmethod
    def read_frames(image: np.ndarray) -> list[bytes]:
        """读出图里所有二维码的**原始字节**（byte 模式，不做文本解码）。"""
        gray = to_gray(image)
        try:
            results = zxingcpp.read_barcodes(
                gray,
                formats=zxingcpp.BarcodeFormat.QRCode,
                try_rotate=True,
                try_downscale=True,
                try_invert=True,
            )
        except Exception:  # noqa: BLE001
            return []
        blobs = []
        for item in results:
            raw = item.bytes
            if raw:
                blobs.append(bytes(raw))
        return blobs

    # ---------- 帧喂入 ----------

    def feed_frames(self, blobs: Sequence[bytes]) -> Optional[Transfer]:
        for blob in blobs:
            transfer = self.receiver.feed(blob)
            if transfer is not None:
                return transfer
        return None

    # ---------- 批量 ----------

    @staticmethod
    def _load(path) -> np.ndarray:
        with Image.open(str(path)) as handle:
            rgb = np.array(handle.convert("RGB"))
        return np.ascontiguousarray(rgb[:, :, ::-1])

    def scan_files(self, paths: Iterable) -> Optional[Transfer]:
        for path in paths:
            try:
                image = self._load(path)
            except (OSError, ValueError):
                continue
            transfer = self.feed_frames(self.read_frames(image))
            if transfer is not None:
                return transfer
        return None

    def scan_dir(self, folder) -> Optional[Transfer]:
        base = Path(folder)
        files = sorted(p for p in base.iterdir() if p.suffix.lower() in _IMAGE_SUFFIXES)
        return self.scan_files(files)

    def scan_gif(self, path) -> Optional[Transfer]:
        """逐帧读 GIF 动图。"""
        from PIL import ImageSequence

        with Image.open(str(path)) as handle:
            for frame in ImageSequence.Iterator(handle):
                gray = np.array(frame.convert("L"))
                transfer = self.feed_frames(self.read_frames(gray))
                if transfer is not None:
                    return transfer
        return None
