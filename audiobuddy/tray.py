"""系统托盘图标（pystray + Pillow 动态绘制，无外部图片依赖）。"""

from __future__ import annotations

import queue
import threading

from PIL import Image, ImageDraw

import pystray
from pystray import Menu, MenuItem

from . import theme

SIZE = 64


def make_image(playing: int = 0, muted: bool = False) -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    accent = theme.C["green"] if playing else (
        theme.C["amber"] if muted else theme.C["dim"]
    )
    d.rounded_rectangle([1, 1, SIZE - 2, SIZE - 2], radius=15,
                        fill=theme.C["panel"], outline=accent, width=3)

    # 喇叭
    d.polygon([(14, 25), (21, 25), (31, 16), (31, 48), (21, 39), (14, 39)], fill="#dfe6f2")
    d.rectangle([11, 28, 15, 36], fill="#dfe6f2")

    # 声波 / 静音斜杠
    if playing:
        for r in (8, 14):
            d.arc([31 - r, 32 - r, 31 + r, 32 + r], start=-55, end=55,
                  fill=accent, width=3)
    if muted or not playing:
        d.line([(40, 20), (54, 44)], fill=theme.C["red"] if muted else theme.C["faint"], width=4)
    return img


class Tray:
    def __init__(self, port: int) -> None:
        self.actions: queue.Queue[str] = queue.Queue()
        self._icon: pystray.Icon | None = None
        self._thread: threading.Thread | None = None
        self._state = (-1, None)
        self.port = port

    def start(self) -> None:
        menu = Menu(
            MenuItem("打开面板", lambda: self.actions.put("show"), default=True),
            Menu.SEPARATOR,
            MenuItem("全部静音", lambda: self.actions.put("all_mute")),
            MenuItem("全部取消静音", lambda: self.actions.put("all_unmute")),
            MenuItem("立即刷新", lambda: self.actions.put("refresh")),
            Menu.SEPARATOR,
            MenuItem("退出 AudioBuddy", lambda: self.actions.put("quit")),
        )
        self._icon = pystray.Icon(
            "AudioBuddy",
            icon=make_image(0),
            title="声音哨兵 · AudioBuddy",
            menu=menu,
        )
        self._thread = threading.Thread(target=self._run, name="AudioBuddy-Tray", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            self._icon.run()
        except Exception:
            pass

    def update(self, playing: int, muted: bool = False) -> None:
        if self._icon is None:
            return
        if (playing, muted) == self._state:
            return
        self._state = (playing, muted)
        try:
            self._icon.icon = make_image(playing, muted)
            self._icon.title = (
                f"声音哨兵 · {playing} 个来源正在发声" if playing else "声音哨兵 · 一切安静"
            )
        except Exception:
            pass

    def stop(self) -> None:
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None