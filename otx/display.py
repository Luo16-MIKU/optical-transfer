"""把二维码铺到屏幕上：tkinter 窗口 → 终端字符画，逐级回退。"""

from __future__ import annotations

import time
from typing import Sequence

__all__ = ["present", "play_tk", "play_terminal"]


# ---------------------------------------------------------------- 选路


def _tk_ready() -> bool:
    try:
        import tkinter  # noqa: F401
    except Exception:
        return False
    return True


def present(
    images: Sequence,
    texts: Sequence[str],
    *,
    interval: float = 0.7,
    fullscreen: bool = False,
    info: str = "",
    terminal: bool = False,
    ec: str = "M",
) -> str:
    """挑一个能用的通道播放，返回实际用的模式名。"""
    if not terminal and _tk_ready():
        play_tk(images, interval=interval, fullscreen=fullscreen, info=info)
        return "tkinter"
    play_terminal(texts, interval=interval, ec=ec)
    return "terminal"


# ---------------------------------------------------------------- tkinter


def play_tk(
    images: Sequence,
    interval: float = 0.7,
    fullscreen: bool = False,
    info: str = "",
    title: str = "OTX",
) -> None:
    """空格暂停、←/→ 手动切换、F 全屏、Esc 退出。"""
    import tkinter as tk

    from PIL import Image, ImageTk

    background = "#0e0f12"
    root = tk.Tk()
    root.title(title)
    root.configure(bg=background)
    root.geometry("860x900")
    root.minsize(360, 400)
    if fullscreen:
        root.attributes("-fullscreen", True)

    canvas = tk.Canvas(root, bg=background, highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    status = tk.Label(root, text="", fg="#7f858f", bg=background, font=("Consolas", 11), pady=8)
    status.pack(side="bottom", fill="x")

    state = {"i": 0, "side": 0, "photos": [], "running": True, "after": None, "item": None}

    def rebuild(side: int) -> None:
        if side <= 0 or side == state["side"]:
            return
        state["side"] = side
        # NEAREST 放大，模块边缘保持锐利，比双线性更容易被扫到
        state["photos"] = [
            ImageTk.PhotoImage(img.resize((side, side), Image.Resampling.NEAREST)) for img in images
        ]

    def draw() -> None:
        width = max(canvas.winfo_width(), 1)
        height = max(canvas.winfo_height(), 1)
        rebuild(max(160, min(width, height) - 12))
        if not state["photos"]:
            return
        photo = state["photos"][state["i"] % len(state["photos"])]
        if state["item"] is None:
            state["item"] = canvas.create_image(width // 2, height // 2, image=photo)
        else:
            canvas.itemconfigure(state["item"], image=photo)
            canvas.coords(state["item"], width // 2, height // 2)
        status.config(
            text=f"{info}   {state['i'] + 1}/{len(images)}"
            f"   ·   空格 暂停   ←/→ 切换   F 全屏   Esc 退出"
        )

    def cancel() -> None:
        if state["after"] is not None:
            root.after_cancel(state["after"])
            state["after"] = None

    def tick() -> None:
        if not state["running"]:
            return
        state["i"] = (state["i"] + 1) % len(images)
        draw()
        state["after"] = root.after(int(interval * 1000), tick)

    def schedule() -> None:
        cancel()
        if interval > 0:
            state["after"] = root.after(int(interval * 1000), tick)

    def toggle(event=None) -> None:
        state["running"] = not state["running"]
        if state["running"]:
            schedule()
        else:
            cancel()

    def step(delta: int) -> None:
        cancel()
        state["running"] = False
        state["i"] = (state["i"] + delta) % len(images)
        draw()

    def toggle_fullscreen(event=None) -> None:
        root.attributes("-fullscreen", not root.attributes("-fullscreen"))

    def close(event=None) -> None:
        cancel()
        root.destroy()

    root.bind("<Escape>", close)
    root.bind("<space>", toggle)
    root.bind("<Left>", lambda e: step(-1))
    root.bind("<Right>", lambda e: step(1))
    root.bind("<f>", toggle_fullscreen)
    root.bind("<F>", toggle_fullscreen)
    root.protocol("WM_DELETE_WINDOW", close)

    root.update_idletasks()
    draw()
    schedule()
    root.mainloop()


# ---------------------------------------------------------------- 终端


def play_terminal(
    texts: Sequence[str],
    interval: float = 0.7,
    ec: str = "M",
) -> None:
    """最朴素的兜底：清屏 + 字符画，Ctrl+C 结束。"""
    from .encoder import render_terminal

    arts = [render_terminal(t, ec=ec) for t in texts]
    width = max(len(line) for art in arts for line in art.splitlines())
    if width > 110:
        print(f"提示：这帧需要 {width} 列宽，终端可能显示不全，建议把窗口拉宽或改用图形窗口")

    try:
        while True:
            for i, art in enumerate(arts):
                print("\x1b[2J\x1b[H", end="")
                print(f"OTX {i + 1}/{len(arts)}   用另一台设备扫描（Ctrl+C 结束）")
                print(art)
                time.sleep(interval)
    except KeyboardInterrupt:
        print()
