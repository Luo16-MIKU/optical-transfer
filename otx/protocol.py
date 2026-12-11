"""OTX 帧协议。

一帧就是一段二进制，直接塞进二维码的 byte 模式——不做 base32/base64。
同样版本的二维码能多装约 10% 数据，也省掉编解码那一步 CPU。

    OTX2 | flags(1) | tid(2) | idx(2) | total(2) | crc32(4) | payload

    flags   bit0 = 整体数据经过 zlib 压缩；bit1 = 整个数据带 SHA-256 校验
    tid     2 字节会话 ID，区分不同传输
    idx     2 字节帧序号，从 0 开始
    total   2 字节总帧数
    crc32   payload 的 CRC32

头部固定 15 字节，接收端可以完全不依赖顺序、重复地收集。
仍然能解析旧版的文本帧（OTX1-...），方便新旧版本混用。
"""

from __future__ import annotations

import binascii
import hashlib
import os
import struct
import time
import zlib
from dataclasses import dataclass
from typing import Optional

MAGIC = b"OTX2"
LEGACY_MAGIC = "OTX1-"
FLAG_ZLIB = 0x01
FLAG_SHA = 0x02
MAX_FRAMES = 0xFFFF
DEFAULT_CHUNK = 2600   # byte 模式：v40-L 能装 2953 字节，减去 15 字节头
MAX_CHUNK = 2800
HEADER = struct.Struct("<4sB2sHHI")   # 15 字节

def format_ranges(indices) -> str:
    """把帧号压成区间文本：{12,13,14,204} → "12-14,204"。"""
    nums = sorted(set(indices))
    if not nums:
        return ""
    parts, start, prev = [], nums[0], nums[0]
    for num in nums[1:]:
        if num == prev + 1:
            prev = num
            continue
        parts.append(f"{start}-{prev}" if prev > start else str(start))
        start = prev = num
    parts.append(f"{start}-{prev}" if prev > start else str(start))
    return ",".join(parts)


def parse_ranges(text: str) -> set[int]:
    """解析 "12-14,204" → {12,13,14,204}。空串返回空集合。"""
    result: set[int] = set()
    for chunk in text.replace("，", ",").split(","):
        piece = chunk.strip()
        if not piece:
            continue
        if "-" in piece:
            left, _, right = piece.partition("-")
            start, end = int(left), int(right)
            if end < start:
                start, end = end, start
            result.update(range(start, end + 1))
        else:
            result.add(int(piece))
    return result


__all__ = [
    "MAGIC",
    "FLAG_SHA",
    "FLAG_ZLIB",
    "MAX_FRAMES",
    "DEFAULT_CHUNK",
    "MAX_CHUNK",
    "Frame",
    "FrameError",
    "Receiver",
    "Transfer",
    "split_payload",
    "format_ranges",
    "parse_ranges",
]


class FrameError(ValueError):
    """看起来是 OTX 帧，但内容有问题（CRC 失败、字段非法等）。"""


def _crc32(data: bytes) -> int:
    return binascii.crc32(data) & 0xFFFFFFFF


@dataclass(frozen=True)
class Frame:
    tid: str          # 4 位十六进制，界面上显示用
    index: int
    total: int
    flags: int
    crc: int
    payload: bytes

    def encode(self) -> bytes:
        """打包成可以直接塞进二维码的二进制（byte 模式）。"""
        return HEADER.pack(MAGIC, self.flags, bytes.fromhex(self.tid), self.index, self.total, self.crc) + self.payload

    @property
    def compressed(self) -> bool:
        return bool(self.flags & FLAG_ZLIB)

    @classmethod
    def parse(cls, blob: bytes) -> Optional["Frame"]:
        """解析一帧。

        不是 OTX 帧（比如别人贴的普通二维码）返回 None；
        是 OTX 帧但损坏则抛 FrameError，方便上层统计坏帧率。
        """
        if not isinstance(blob, (bytes, bytearray)):
            return None
        raw = bytes(blob)
        if raw.startswith(MAGIC):
            return cls._parse_binary(raw)
        if raw[:5] == LEGACY_MAGIC.encode("ascii"):
            return cls._parse_legacy(raw.decode("ascii", "replace"))
        return None

    @classmethod
    def _parse_binary(cls, raw: bytes) -> "Frame":
        if len(raw) < HEADER.size:
            raise FrameError("帧太短，头部不完整")
        magic, flags, tid, index, total, crc = HEADER.unpack_from(raw)
        if magic != MAGIC:
            raise FrameError("魔数不对")
        if total < 1 or index >= total:
            raise FrameError(f"帧序号越界 {index}/{total}")
        payload = raw[HEADER.size:]
        if _crc32(payload) != crc:
            raise FrameError("CRC 校验失败")
        return cls(
            tid=tid.hex().upper(),
            index=index,
            total=total,
            flags=flags,
            crc=crc,
            payload=payload,
        )

    @classmethod
    def _parse_legacy(cls, text: str) -> Optional["Frame"]:
        """兼容旧版文本帧：OTX1-flags-tid-idx-total-crc-base32。"""
        text = text.strip()
        if not text.startswith(LEGACY_MAGIC):
            return None
        parts = text.split("-", 6)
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
        if len(tid) != 4 or total < 1 or index >= total:
            raise FrameError("头部字段不合法")
        import base64

        body = parts[6]
        try:
            payload = base64.b32decode(body + "=" * (-len(body) % 8), casefold=True)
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
    protect: bool = True,
) -> list[Frame]:
    """把一段字节切成若干帧。空数据也会切出一帧（载荷为空）。

    protect=True 会在数据前面附上 SHA-256，接收端还原后校验，防止拼错帧。
    """
    if chunk_size < 32:
        raise ValueError("chunk_size 太小，至少 32 字节")
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("data 必须是 bytes")
    data = bytes(data)

    flags = 0
    body = data
    if protect:
        body = hashlib.sha256(data).digest() + data
        flags |= FLAG_SHA
    if compress and body:
        packed = zlib.compress(body, 9)
        # 只有确实变小才用，短文本压缩后反而会变长
        if len(packed) + 16 < len(body):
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
        if self.flags & FLAG_SHA:
            if len(body) < 32:
                raise FrameError("数据不完整，缺少校验值")
            digest, data = body[:32], body[32:]
            if hashlib.sha256(data).digest() != digest:
                raise FrameError("整体 SHA-256 校验失败，数据已被破坏")
            return data
        return body


class Receiver:
    """乱序、重复、多路并发都能吃下的接收端。"""

    def __init__(self) -> None:
        self.sessions: dict[str, _Session] = {}
        self.done: set[str] = set()
        self.bad = 0       # 是 OTX 帧但损坏
        self.foreign = 0   # 是二维码但不是 OTX 帧
        self.last_tid: Optional[str] = None

    def feed(self, blob: bytes, now: Optional[float] = None) -> Optional[Transfer]:
        """喂入一段二维码原始字节；数据凑齐时返回 Transfer。"""
        now = time.time() if now is None else now

        try:
            frame = Frame.parse(blob)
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

    def missing_of(self, tid: Optional[str]) -> list[int]:
        """这个会话还缺哪些帧号。"""
        if not tid:
            return []
        session = self.sessions.get(tid)
        if session is None:
            return []
        return [i for i in range(session.total) if i not in session.chunks]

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
