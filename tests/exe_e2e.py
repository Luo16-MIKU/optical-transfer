"""端到端验证两个 exe：发送端播码，接收端抓屏还原，比对字节。

前提：已经执行过 python build_exe.py
运行：python tests/exe_e2e.py
"""

from __future__ import annotations

import os
import random
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SENDER = ROOT / "dist" / "OTX-Sender.exe"
RECEIVER = ROOT / "dist" / "OTX-Receiver.exe"

WORDS = (
    "库存 周转 出库 入库 品类 城市 报表 口径 环比 同比 汇总 拆分 校验 "
    "仓库 批次 单据 履约 缺货 在途 调拨 盘点 差异 预警 阈值 明细"
).split()


def make_payload(binary: bool = False) -> bytes:
    if binary:
        # 不可压缩的随机字节，验证"不解析内容、按原始字节还原"
        return os.urandom(6000)
    rng = random.Random(2026)
    lines = [f"OTX 打包验证 {index:03d}：{''.join(rng.choice(WORDS) for _ in range(8))}" for index in range(28)]
    text = "端到端验证：发送端 exe 播码，接收端 exe 抓屏还原。\n" + "\n".join(lines)
    return text.encode("utf-8")


def find_region() -> tuple[int, int, int, int] | None:
    """截图里找到二维码，返回它所在的屏幕矩形（带一点余量）。"""
    from PIL import ImageGrab

    from otx.decoder import QrScanner

    scanner = QrScanner()
    shot = ImageGrab.grab()
    # 在几张候选区域里试，避免依赖窗口的精确位置
    candidates = [
        (560, 340, 800, 620),
        (520, 300, 880, 700),
        (480, 260, 960, 780),
        (400, 200, 1120, 900),
    ]
    for box in candidates:
        crop = shot.crop((box[0], box[1], box[0] + box[2], box[1] + box[3]))
        frame = __import__("numpy").array(crop)[:, :, ::-1]
        if scanner.read_frames(frame):
            return box
    return None


def main() -> int:
    binary = "--binary" in sys.argv
    for path in (SENDER, RECEIVER):
        if not path.exists():
            print(f"缺少 {path}，先运行 python build_exe.py")
            return 1

    work = ROOT / "_e2e"
    work.mkdir(exist_ok=True)
    suffix = ".bin" if binary else ".txt"
    source = work / f"source{suffix}"
    received = work / f"received{suffix}"
    payload = make_payload(binary)
    source.write_bytes(payload)
    if received.exists():
        received.unlink()

    kind = "二进制" if binary else "文本"
    print(f"原始数据 {len(payload)} 字节（{kind}）→ {source.name}")

    sender = subprocess.Popen([str(SENDER), str(source), "--autoplay"])
    print("发送端已启动，等待窗口…")

    region = None
    deadline = time.time() + 40
    while time.time() < deadline:
        time.sleep(2)
        region = find_region()
        if region:
            break
        print("  还没看到二维码，继续等…")

    if region is None:
        print("没能在屏幕上找到二维码，发送端可能没起来")
        sender.terminate()
        return 1

    print(f"二维码出现在区域 {region}，启动接收端…")
    spec = ",".join(str(value) for value in region)
    receiver = subprocess.Popen([str(RECEIVER), "--region", spec, "--out", str(received)])

    ok = False
    deadline = time.time() + 45
    while time.time() < deadline:
        time.sleep(1)
        if received.exists() and received.stat().st_size > 0:
            ok = True
            break

    receiver.terminate()
    sender.terminate()
    time.sleep(0.5)

    if not ok:
        print("接收端没有产出结果")
        return 1

    got = received.read_bytes()
    same = got == payload
    print(f"收到 {len(got)} 字节，逐字节一致：{'是' if same else '否'}")
    if not same:
        print("前 200 字节：", got[:200])
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
