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
from otx.encoder import export_pngs  # noqa: E402
from otx.protocol import MAX_CHUNK, Frame, FrameError, Receiver, split_payload  # noqa: E402

SAMPLE = (
    "库存周转报告\n"
    "周转率 = 期间出库成本 / 期间平均库存\n"
    "按城市 × 品类两个维度聚合，共 31 个城市、4 个品类。\n"
)


class ProtocolTest(unittest.TestCase):
    def test_frames_are_binary(self):
        """帧是原始字节（QR byte 模式），不再做 base32 编码。"""
        frames = split_payload(b"payload-bytes-123", chunk_size=64, compress=False)
        for frame in frames:
            blob = frame.encode()
            self.assertIsInstance(blob, bytes)
            self.assertTrue(blob.startswith(b"OTX2"))
            self.assertEqual(len(blob), 15 + len(frame.payload))

    def test_byte_mode_holds_more_than_base32(self):
        """同样一帧能装下的原始字节：byte 模式比 base32 多约一成。"""
        raw = bytes(range(256)) * 20
        frames = split_payload(raw, chunk_size=MAX_CHUNK, compress=False)
        blob = frames[0].encode()
        self.assertLessEqual(len(blob), 2953)  # v40-L 的 byte 容量上限
        self.assertGreater(len(frames[0].payload), 1500)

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
        blob = frame.encode()
        tampered = blob[:-1] + bytes([blob[-1] ^ 0xFF])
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

        from otx.encoder import code_bitmap

        frame = split_payload(SAMPLE.encode("utf-8") * 5, chunk_size=400)[0]
        blob = frame.encode()
        pixels, side = code_bitmap(blob)
        image = Image.frombytes("L", (side, side), pixels)
        image = image.resize((side * 6, side * 6), Image.Resampling.NEAREST).convert("RGB")

        rotated = image.rotate(
            15, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(255, 255, 255)
        )
        blurred = rotated.filter(ImageFilter.GaussianBlur(1.0))
        noisy = np.array(blurred.convert("RGB")).astype(np.int16)
        noisy = np.clip(noisy + np.random.normal(0, 6, noisy.shape), 0, 255).astype(np.uint8)

        blobs = QrScanner().read_frames(np.ascontiguousarray(noisy[:, :, ::-1]))
        self.assertTrue(blobs, "退化后完全读不出来")
        self.assertIn(blob, blobs)

    def test_engine_is_zxing(self):
        self.assertEqual(engine_name(), "zxing-cpp")


if __name__ == "__main__":
    unittest.main(verbosity=2)
