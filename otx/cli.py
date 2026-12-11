"""otx 命令行入口。"""

from __future__ import annotations

import argparse
import sys
import zlib
from pathlib import Path

from . import __version__
from .decoder import QrScanner
from .display import present
from .encoder import export_gif, export_pngs, qr_version, render_all
from .protocol import DEFAULT_CHUNK, MAGIC, split_payload


# ---------------------------------------------------------------- 小工具


def _setup_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _human(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.2f} MB"


def _load_payload(args) -> bytes:
    if getattr(args, "file", None):
        path = Path(args.file)
        if not path.is_file():
            raise SystemExit(f"文件不存在：{path}")
        return path.read_bytes()
    if getattr(args, "text", None) is not None:
        return args.text.encode("utf-8")
    if not sys.stdin.isatty():
        return sys.stdin.buffer.read()
    raise SystemExit("没有输入内容：给出文本、用 -f 指定文件，或用管道喂进来")


def _build_frames(args):
    data = _load_payload(args)
    frames = split_payload(data, chunk_size=args.chunk, compress=not args.no_compress)
    return data, frames, [f.encode() for f in frames]


def _emit(data: bytes, out: str | None) -> None:
    if out:
        Path(out).write_bytes(data)
        print(f"已保存 {_human(len(data))} → {out}")
        return
    try:
        print(data.decode("utf-8"))
    except UnicodeDecodeError:
        print("收到的是二进制数据，直接输出会乱码；请加 -o 保存为文件")


# ---------------------------------------------------------------- 子命令


def cmd_info(args) -> None:
    data, frames, texts = _build_frames(args)
    version = qr_version(texts, args.ec)
    modules = 17 + 4 * version

    print(f"原始数据      {_human(len(data))}（{len(data)} 字节）")
    if frames[0].compressed:
        packed = zlib.compress(data, 9)
        print(f"zlib 压缩后   {_human(len(packed))}（省 {100 - len(packed) * 100 // max(len(data), 1)}%）")
    elif args.no_compress:
        print("zlib 压缩     已手动关闭")
    else:
        print("zlib 压缩     跳过（压完反而更大）")
    print(f"分帧          {len(frames)} 帧，每帧 ≤ {args.chunk} 字节")
    print(f"帧字符数      {len(texts[0])} 字符（alphanumeric 模式）")
    print(f"二维码        version {version}，{modules}×{modules} 模块，纠错 {args.ec}")
    print(f"传输 ID       {frames[0].tid}")
    print(f"一遍播放      {len(frames) * 0.7:.1f} 秒（按每帧 0.7 秒估算）")
    print(f"理论码率      约 {len(texts[0]) / 0.7 / 1024:.1f} KB/s（实际取决于扫码成功率）")


def cmd_encode(args) -> None:
    data, frames, texts = _build_frames(args)
    paths = export_pngs(texts, args.out, box_size=args.box, ec=args.ec)
    print(f"{len(texts)} 帧 → {args.out}（{_human(len(data))}，{len(paths)} 个文件）")
    print(f"二维码 version {qr_version(texts, args.ec)}，纠错 {args.ec}")
    if args.gif:
        gif = export_gif(
            texts,
            args.gif,
            duration_ms=int(args.interval * 1000),
            side=args.gif_size,
            box_size=args.box,
            ec=args.ec,
        )
        print(f"动图 → {gif}")


def cmd_show(args) -> None:
    data, frames, texts = _build_frames(args)
    images = render_all(texts, box_size=args.box, ec=args.ec)

    # 窗口状态栏只能画 ASCII（OpenCV 的 putText 不支持中文），所以这里用短英文
    info = f"{MAGIC} {frames[0].tid}  {_human(len(data))}  {len(texts)}f"
    print(f"{len(texts)} 帧 · {_human(len(data))} · {frames[0].tid}")
    if args.terminal:
        print("终端渲染模式，Ctrl+C 结束")
    else:
        print("按 Esc 退出；接收端运行 OTX-Receiver.exe 或用 python -m otx receiver")

    mode = present(
        images,
        texts,
        interval=args.interval,
        fullscreen=args.fullscreen,
        info=info,
        terminal=args.terminal,
        ec=args.ec,
    )
    if mode == "terminal" and not args.terminal:
        print("（这台机器没有可用的图形窗口，已退回终端渲染）")


def cmd_decode(args) -> None:
    target = Path(args.target)
    scanner = QrScanner()

    if target.is_dir():
        transfer = scanner.scan_dir(target)
    elif target.is_file() and target.suffix.lower() == ".gif":
        transfer = scanner.scan_gif(target)
    elif target.is_file():
        transfer = scanner.scan_files([target])
    else:
        raise SystemExit(f"路径不存在：{target}")

    if transfer is None:
        print("没有还原出完整数据（可能缺帧，或者不是 OTX 生成的码）")
        return
    print(f"收齐：{transfer.frames} 帧，{_human(len(transfer.data))}")
    _emit(transfer.data, args.out)


def _launch_gui(role: str) -> None:
    try:
        from . import gui

        code = gui.run_sender() if role == "sender" else gui.run_receiver()
    except ModuleNotFoundError as exc:
        missing = exc.name or ""
        if missing.startswith("PySide6"):
            raise SystemExit("图形界面需要 PySide6：\n  pip install PySide6-Essentials") from None
        raise
    sys.exit(code)


def cmd_sender(args) -> None:
    _launch_gui("sender")


def cmd_receiver(args) -> None:
    _launch_gui("receiver")


# ---------------------------------------------------------------- 解析器


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="otx",
        description="OTX —— 用二维码把文本从一块屏幕传到另一台设备",
    )
    parser.add_argument("-v", "--version", action="version", version=f"otx {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_source(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("text", nargs="?", help="要传输的文本")
        sp.add_argument("-f", "--file", help="从文件读取（可以是任意二进制）")

    def add_proto(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "-c", "--chunk", type=int, default=DEFAULT_CHUNK,
            help=f"每帧承载的原始字节数（默认 {DEFAULT_CHUNK}）",
        )
        sp.add_argument(
            "-e", "--ec", default="M", choices=["L", "M", "Q", "H"],
            help="二维码纠错等级，越高越扛糊但容量越小（默认 M）",
        )
        sp.add_argument("--no-compress", action="store_true", help="关闭 zlib 压缩")

    p_info = sub.add_parser("info", help="看看会切成几帧、二维码多大")
    add_source(p_info)
    add_proto(p_info)
    p_info.set_defaults(func=cmd_info)

    p_enc = sub.add_parser("encode", help="导出二维码图片序列")
    add_source(p_enc)
    add_proto(p_enc)
    p_enc.add_argument("-o", "--out", default="frames", help="输出目录（默认 frames/）")
    p_enc.add_argument("-b", "--box", type=int, default=8, help="二维码每个模块的像素（默认 8）")
    p_enc.add_argument("--gif", help="额外导出一个 GIF 动图")
    p_enc.add_argument("-i", "--interval", type=float, default=0.7, help="GIF 每帧秒数（默认 0.7）")
    p_enc.add_argument("--gif-size", type=int, default=600, help="GIF 边长像素（默认 600）")
    p_enc.set_defaults(func=cmd_encode)

    p_show = sub.add_parser("show", help="开窗口循环播放二维码")
    add_source(p_show)
    add_proto(p_show)
    p_show.add_argument("-i", "--interval", type=float, default=0.7, help="每帧停留秒数（默认 0.7）")
    p_show.add_argument("-b", "--box", type=int, default=10, help="二维码每个模块的像素（默认 10）")
    p_show.add_argument("--fullscreen", action="store_true", help="全屏播放")
    p_show.add_argument("--terminal", action="store_true", help="不弹窗，直接在终端里画")
    p_show.set_defaults(func=cmd_show)

    p_dec = sub.add_parser("decode", help="从图片目录、单张图片或 GIF 还原")
    p_dec.add_argument("target", help="图片目录、单张图片或 GIF")
    p_dec.add_argument("-o", "--out", help="把结果写到文件")
    p_dec.set_defaults(func=cmd_decode)

    sub.add_parser("sender", help="打开发送端窗口（生成并循环播放二维码）").set_defaults(
        func=cmd_sender
    )
    sub.add_parser("receiver", help="打开接收端窗口（框选屏幕区域自动识别）").set_defaults(
        func=cmd_receiver
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_stdout()
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except ValueError as exc:
        print(f"出错了：{exc}", file=sys.stderr)
        return 2
    return 0
