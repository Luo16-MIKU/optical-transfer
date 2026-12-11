"""OTX 自测：python -m unittest discover -s tests -v"""

from __future__ import annotations

import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from otx.decoder import QrScanner, engine_name  # noqa: E402
from otx.encoder import export_pngs, render_pil  # noqa: E402
from otx.protocol import Frame, FrameError, Receiver, split_payload  # noqa: E402

SAMPLE = (
    "库存周转报告\n"
    "周转率 = 期间出库成本 / 期间平均库存\n"
    "按城市 × 品类两个维度聚合，共 31 个城市、4 个品类。\n"
)


class ProtocolTest(unittest.TestCase):
    def test_header_is_ascii_alphanumeric(self):
        """帧必须落在 QR 的 alphanumeric 字符集里，否则容量会变差。"""
        allowed = set("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:")
        frames = split_payload(b"payload-bytes-123", chunk_size=64, compress=False)
        for frame in frames:
            text = frame.encode()
            self.assertTrue(set(text) <= allowed, f"出现非法字符: {set(text) - allowed}")

    def test_roundtrip_ordered(self):
        data = SAMPLE.encode("utf-8") * 20
        frames = split_payload(data, chunk_size=200)
        rx = Receiver()
        result = None
        for frame in frames:
            result = rx.feed(frame.encode()) or result
        self.assertIsNotNone(result)
        self.assertEqual(result.data, data)

    def test_roundtrip_shuffled_with_duplicates(self):
        data = bytes(random.getrandbits(8) for _ in range(3000))
        frames = split_payload(data, chunk_size=300, compress=False)
        deck = frames * 2
        random.shuffle(deck)

        rx = Receiver()
        result = None
        for frame in deck:
            result = rx.feed(frame.encode()) or result
        self.assertEqual(result.data, data)
        self.assertGreater(result.duplicates, 0)

    def test_incomplete_does_not_fire(self):
        frames = split_payload(b"x" * 1000, chunk_size=200, compress=False)
        rx = Receiver()
        for frame in frames[:-1]:
            self.assertIsNone(rx.feed(frame.encode()))
        got, total = rx.progress()
        self.assertEqual((got, total), (len(frames) - 1, len(frames)))

    def test_crc_rejects_tampered_frame(self):
        frame = split_payload(b"hello world" * 10, chunk_size=64)[0]
        text = frame.encode()
        tampered = text[:-4] + ("AAAA" if text[-4:] != "AAAA" else "BBBB")
        with self.assertRaises(FrameError):
            Frame.parse(tampered)
        self.assertEqual(rx_bad_feed(tampered), 1)

    def test_foreign_qr_is_ignored(self):
        rx = Receiver()
        self.assertIsNone(rx.feed("https://example.com/some/url"))
        self.assertEqual(rx.foreign, 1)
        self.assertEqual(rx.bad, 0)

    def test_empty_payload(self):
        frames = split_payload(b"", compress=False)
        self.assertEqual(len(frames), 1)
        result = Receiver().feed(frames[0].encode())
        self.assertEqual(result.data, b"")

    def test_concurrent_transfers(self):
        a = split_payload(b"A" * 900, chunk_size=150, compress=False)
        b = split_payload(b"B" * 900, chunk_size=150, compress=False)
        rx = Receiver()
        got = {}
        for fa, fb in zip(a, b):
            for frame in (fa, fb):
                result = rx.feed(frame.encode())
                if result:
                    got[result.tid] = result.data
        self.assertEqual(got, {a[0].tid: b"A" * 900, b[0].tid: b"B" * 900})

    def test_compression_flag(self):
        text = "完全相同的内容重复很多遍。" * 100
        compressed = split_payload(text.encode())
        plain = split_payload(text.encode(), compress=False)
        self.assertTrue(compressed[0].compressed)
        self.assertEqual(len(compressed), 1)
        self.assertGreater(len(plain[0].encode()), len(compressed[0].encode()))


def rx_bad_feed(text: str) -> int:
    rx = Receiver()
    rx.feed(text)
    return rx.bad


class VisualRoundtripTest(unittest.TestCase):
    def test_chinese_text_through_qr_images(self):
        data = (SAMPLE * 8).encode("utf-8")
        frames = split_payload(data, chunk_size=400)
        texts = [f.encode() for f in frames]

        folder = Path(tempfile.mkdtemp())
        try:
            export_pngs(texts, folder, box_size=4, ec="M")
            scanner = QrScanner()
            result = scanner.scan_dir(folder)
            self.assertIsNotNone(result, "图片序列没能还原")
            self.assertEqual(result.data, data)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_order_does_not_matter(self):
        data = bytes(random.getrandbits(8) for _ in range(1500))
        frames = split_payload(data, chunk_size=500, compress=False)
        texts = [f.encode() for f in frames]

        folder = Path(tempfile.mkdtemp())
        try:
            paths = export_pngs(texts, folder, box_size=4, ec="M")
            paths = paths[::-1]  # 倒序
            scanner = QrScanner()
            result = scanner.scan_files(paths)
            self.assertEqual(result.data, data)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_survives_degradation(self):
        """模拟拍摄退化：旋转、模糊、噪声。"""
        import numpy as np
        from PIL import Image, ImageFilter

        frame = split_payload(SAMPLE.encode("utf-8") * 5, chunk_size=400)[0]
        text = frame.encode()
        image = render_pil(text, box_size=6, ec="M").convert("RGB")

        rotated = image.rotate(
            15, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(255, 255, 255)
        )
        blurred = rotated.filter(ImageFilter.GaussianBlur(1.0))
        noisy = np.array(blurred.convert("RGB")).astype(np.int16)
        noisy = np.clip(noisy + np.random.normal(0, 6, noisy.shape), 0, 255).astype(np.uint8)

        texts = QrScanner().read_texts(np.ascontiguousarray(noisy[:, :, ::-1]))
        self.assertTrue(texts, "退化后完全读不出来")
        self.assertEqual(texts[0], text)

    def test_engine_is_zxing(self):
        self.assertEqual(engine_name(), "zxing-cpp")


if __name__ == "__main__":
    unittest.main(verbosity=2)
