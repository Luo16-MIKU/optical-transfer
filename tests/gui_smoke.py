"""图形界面端到端自检。

真正打开两个窗口，让接收端抓取屏幕上的二维码区域并还原。
运行：python tests/gui_smoke.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from otx.gui.receiver import ReceiverWindow  # noqa: E402
from otx.gui.sender import SenderWindow  # noqa: E402

TEXT = (
    "OTX 图形界面自检\n"
    "发送端窗口生成二维码，接收端框选屏幕区域后自动识别。\n"
    "全程本地：不联网、不调用任何在线接口、不使用摄像头。\n"
    "这一行用来凑长度，确保需要多帧传输，从而验证乱序收集与重组。\n"
) * 6

# 上面那段重复度高，zlib 会压成一帧；再加一段随机中文，保证真的切成多帧
_POOL = (
    "库存 周转 出库 入库 品类 城市 报表 口径 环比 同比 汇总 拆分 口径 校验 "
    "仓库 批次 单据 履约 缺货 在途 调拨 盘点 差异 预警 阈值 明细 汇总 口径"
).split()


def _noisy_text(seed: int = 7, count: int = 160) -> str:
    import random

    rng = random.Random(seed)
    return "".join(rng.choice(_POOL) for _ in range(count))

SHOT_DIR = ROOT / "_shots"


def pump(app: QApplication, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    SHOT_DIR.mkdir(exist_ok=True)

    sender = SenderWindow()
    sender.move(40, 40)
    sender.spin_chunk.setValue(400)   # 强制切成多帧
    sender.spin_interval.setValue(0.55)
    payload = TEXT + _noisy_text()
    sender.editor.setPlainText(payload)
    sender.show()
    pump(app, 0.4)

    sender._toggle_play()
    pump(app, 0.8)
    sender.grab().save(str(SHOT_DIR / "ui_sender.png"))
    frames = len(sender._frames)
    print(f"发送端：{len(TEXT.encode())} 字节 → {frames} 帧，ID {sender._tid}")

    receiver = ReceiverWindow()
    receiver.move(980, 40)
    receiver.show()
    pump(app, 0.3)

    # 精确框住二维码画布，验证坐标映射没有偏移
    from PySide6.QtCore import QRect

    origin = sender.view.mapToGlobal(QPoint(0, 0))
    qr_rect = QRect(origin, sender.view.size())
    print(f"框选区域：{qr_rect}")

    receiver._apply_region(qr_rect)
    pump(app, 0.5)

    deadline = time.time() + 25
    while time.time() < deadline and receiver._transfer is None:
        pump(app, 0.05)

    receiver.grab().save(str(SHOT_DIR / "ui_receiver.png"))

    transfer = receiver._transfer
    if transfer is None:
        got, total = receiver.scanner.receiver.progress_of(receiver.scanner.receiver.last_tid)
        print(f"失败：25 秒内没凑齐（进度 {got}/{total}）")
        if receiver.region is not None:
            from otx.gui.widgets import numpy_to_qimage

            numpy_to_qimage(receiver.grabber.grab(receiver.region)).save(
                str(SHOT_DIR / "ui_raw_capture.png")
            )
            print(f"已保存抓到的画面：{SHOT_DIR / 'ui_raw_capture.png'}")
        return 1

    ok = transfer.data.decode("utf-8") == payload
    print(f"接收端：{transfer.frames} 帧，{len(transfer.data)} 字节，用时 {transfer.elapsed:.1f}s")
    print(f"内容一致：{'是' if ok else '否'}")
    print(f"结果前 40 字：{receiver.result.toPlainText()[:40]!r}")

    sender.close()
    receiver.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
