"""OTX 帧协议。

每一帧都是一个纯 ASCII 字符串，字符集严格落在二维码的 alphanumeric 模式内
（0-9 A-Z 空格 $ % * + - . / :），这样二维码能用最省空间的编码方式存储。

    OTX1-<flags>-<tid>-<idx>-<total>-<crc>-<payload>

    flags   2 位十六进制，bit0 = 整体数据经过 zlib 压缩
    tid     4 位十六进制，会话 ID，用来区分不同的传输
    idx     4 位十六进制，帧序号，从 0 开始
    total   4 位十六进制，总帧数
    crc     8 位十六进制，本帧原始字节的 CRC32
    payload base32，去掉尾部 '='（'=' 不在 alphanumeric 字符集里）

为什么用 base32 而不是 base64：二维码的 alphanumeric 模式每个字符只占 5.5 bit，
而 byte 模式每个字符占 8 bit。base64 里的小写字母不在 alphanumeric 字符集，
会让整帧退化成 byte 模式；base32 只用 A-Z 和 2-7，能全程享受 5.5 bit，
1000 字节的数据能把二维码从 version 30 压到 version 27。

头部固定 32 个字符，接收端可以完全不依赖顺序、重复地收集。
"""

from __future__ import annotations

import base64
import binascii
import os
import time
import zlib
from dataclasses import dataclass
from typing import Optional

MAGIC = "OTX1"
FLAG_ZLIB = 0x01
MAX_FRAMES = 0xFFFF
DEFAULT_CHUNK = 2000   # 屏幕对屏幕，不需要为摄像头留余量
MAX_CHUNK = 2000

__all__ = [
    "MAGIC",
    "FLAG_ZLIB",
    "MAX_FRAMES",
    "DEFAULT_CHUNK",
    "MAX_CHUNK",
    "Frame",
    "FrameError",
    "Receiver",
    "Transfer",
    "split_payload",
]


class FrameError(ValueError):
    """看起来是 OTX 帧，但内容有问题（CRC 失败、字段非法等）。"""


def _crc32(data: bytes) -> int:
    return binascii.crc32(data) & 0xFFFFFFFF


def _b32e(data: bytes) -> str:
    return base64.b32encode(data).decode("ascii").rstrip("=")


def _b32d(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 8)
    return base64.b32decode(padded.encode("ascii"), casefold=True)


@dataclass(frozen=True)
class Frame:
    tid: str
    index: int
    total: int
    flags: int
    crc: int
    payload: bytes

    def encode(self) -> str:
        return "-".join(
            (
                MAGIC,
                f"{self.flags:02X}",
                self.tid,
                f"{self.index:04X}",
                f"{self.total:04X}",
                f"{self.crc:08X}",
                _b32e(self.payload),
            )
        )

    @property
    def compressed(self) -> bool:
        return bool(self.flags & FLAG_ZLIB)

    @classmethod
    def parse(cls, text: str) -> Optional["Frame"]:
        """解析一帧。

        不是 OTX 帧（比如别人贴的普通二维码）返回 None；
        是 OTX 帧但损坏则抛 FrameError，方便上层统计坏帧率。
        """
        raw = text.strip()
        if not raw.startswith(MAGIC + "-"):
            return None

        parts = raw.split("-", 6)
        if len(parts) != 7:
            raise FrameError("字段数量不对")

        try:
            flags = int(parts[1], 16)
            tid = parts[2].upper()
            index = int(parts[3], 16)
            total = int(parts[4], 16)
            crc = int(parts[5], 16)
        except ValueError:
            raise FrameError("头部字段不是合法十六进制") from None

        if len(tid) != 4:
            raise FrameError("传输 ID 长度不对")
        if total < 1 or index >= total:
            raise FrameError(f"帧序号越界 {index}/{total}")

        try:
            payload = _b32d(parts[6])
        except (binascii.Error, ValueError):
            raise FrameError("载荷不是合法 base32") from None

        if _crc32(payload) != crc:
            raise FrameError("CRC 校验失败")

        return cls(tid=tid, index=index, total=total, flags=flags, crc=crc, payload=payload)


def split_payload(
    data: bytes,
    chunk_size: int = DEFAULT_CHUNK,
    compress: bool = True,
    tid: Optional[str] = None,
) -> list[Frame]:
    """把一段字节切成若干帧。空数据也会切出一帧（载荷为空）。"""
    if chunk_size < 32:
        raise ValueError("chunk_size 太小，至少 32 字节")
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("data 必须是 bytes")
    data = bytes(data)

    flags = 0
    body = data
    if compress and data:
        packed = zlib.compress(data, 9)
        # 只有确实变小才用，短文本压缩后反而会变长
        if len(packed) + 16 < len(data):
            body, flags = packed, flags | FLAG_ZLIB

    chunks = [body[i : i + chunk_size] for i in range(0, len(body), chunk_size)] or [b""]
    if len(chunks) > MAX_FRAMES:
        raise ValueError(
            f"数据太大，需要 {len(chunks)} 帧，超过上限 {MAX_FRAMES}；请调大 chunk_size"
        )

    tid = (tid or os.urandom(2).hex()).upper()
    if len(tid) != 4:
        raise ValueError("tid 必须是 4 位十六进制（2 字节）")

    return [
        Frame(tid=tid, index=i, total=len(chunks), flags=flags, crc=_crc32(chunk), payload=chunk)
        for i, chunk in enumerate(chunks)
    ]


@dataclass
class Transfer:
    """一次完整传输收齐后的结果。"""

    data: bytes
    tid: str
    frames: int
    duplicates: int
    started: float
    finished: float

    @property
    def elapsed(self) -> float:
        return max(0.0, self.finished - self.started)


class _Session:
    __slots__ = ("tid", "total", "flags", "chunks", "duplicates", "started")

    def __init__(self, frame: Frame, now: float) -> None:
        self.tid = frame.tid
        self.total = frame.total
        self.flags = frame.flags
        self.chunks: dict[int, bytes] = {}
        self.duplicates = 0
        self.started = now

    def add(self, frame: Frame) -> bool:
        if frame.index in self.chunks:
            self.duplicates += 1
            return False
        self.chunks[frame.index] = frame.payload
        return True

    @property
    def received(self) -> int:
        return len(self.chunks)

    @property
    def complete(self) -> bool:
        return len(self.chunks) == self.total

    def assemble(self) -> bytes:
        body = b"".join(self.chunks[i] for i in range(self.total))
        if self.flags & FLAG_ZLIB:
            try:
                body = zlib.decompress(body)
            except zlib.error as exc:
                raise FrameError(f"解压失败：{exc}") from None
        return body


class Receiver:
    """乱序、重复、多路并发都能吃下的接收端。"""

    def __init__(self) -> None:
        self.sessions: dict[str, _Session] = {}
        self.done: set[str] = set()
        self.bad = 0       # 是 OTX 帧但损坏
        self.foreign = 0   # 是二维码但不是 OTX 帧
        self.last_tid: Optional[str] = None

    def feed(self, text: str, now: Optional[float] = None) -> Optional[Transfer]:
        """喂入一段二维码文本；数据凑齐时返回 Transfer。"""
        now = time.time() if now is None else now

        try:
            frame = Frame.parse(text)
        except FrameError:
            self.bad += 1
            return None
        if frame is None:
            self.foreign += 1
            return None
        self.last_tid = frame.tid
        if frame.tid in self.done:
            return None

        session = self.sessions.get(frame.tid)
        if session is None:
            session = _Session(frame, now)
            self.sessions[frame.tid] = session
        elif session.total != frame.total:
            # 同一个 ID 却报了不同的总帧数，冲突，丢弃这一帧
            self.bad += 1
            return None

        session.add(frame)
        if not session.complete:
            return None

        data = session.assemble()
        self.done.add(frame.tid)
        return Transfer(
            data=data,
            tid=session.tid,
            frames=session.total,
            duplicates=session.duplicates,
            started=session.started,
            finished=now,
        )

    def active(self) -> Optional[_Session]:
        """当前收得最全、还没完成的那个会话。"""
        live = [s for tid, s in self.sessions.items() if tid not in self.done]
        if not live:
            return None
        return max(live, key=lambda s: s.received)

    def progress(self) -> tuple[int, int]:
        session = self.active()
        if session is None:
            return (0, 0)
        return (session.received, session.total)

    def progress_of(self, tid: Optional[str]) -> tuple[int, int]:
        """指定会话的进度，界面用它可以只盯住"当前这一轮"传输。"""
        if not tid:
            return (0, 0)
        session = self.sessions.get(tid)
        if session is None:
            return (0, 0)
        return (session.received, session.total)

    def reset(self) -> None:
        self.sessions.clear()
        self.done.clear()
        self.bad = 0
        self.foreign = 0
