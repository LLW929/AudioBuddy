"""深色主题：颜色令牌 + ttk 样式。"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

C = {
    "bg": "#131519",
    "panel": "#1a1d23",
    "panel2": "#232830",
    "panel3": "#2c333d",
    "border": "#333c48",
    "text": "#e9edf4",
    "dim": "#98a3b4",
    "faint": "#5e6a7b",
    "green": "#3ddc97",
    "green_bg": "#16302a",
    "amber": "#f0b429",
    "amber_bg": "#2c2617",
    "red": "#ff6b6b",
    "red_bg": "#2e1c1f",
    "blue": "#5aa9ff",
    "sel": "#33415a",
}

UI_FONT = "Microsoft YaHei UI"
MONO_FONT = "Consolas"


def pick_family(root: tk.Misc, candidates: list[str], fallback: str) -> str:
    try:
        families = set(tkfont.families(root))
    except Exception:
        families = set()
    for name in candidates:
        if name in families:
            return name
    return fallback


def setup_fonts(root: tk.Misc) -> dict[str, tuple]:
    ui = pick_family(root, [UI_FONT, "微软雅黑", "Microsoft YaHei", "Segoe UI"], "Segoe UI")
    mono = pick_family(root, [MONO_FONT, "Cascadia Mono", "Courier New"], "Courier New")
    return {
        "ui": ui,
        "mono": mono,
        "body": (ui, 9),
        "body_b": (ui, 9, "bold"),
        "small": (ui, 8),
        "small_b": (ui, 8, "bold"),
        "title": (ui, 13, "bold"),
        "big": (ui, 20, "bold"),
    }


def apply_theme(root: tk.Misc, fonts: dict[str, tuple]) -> ttk.Style:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    style.configure(".", background=C["bg"], foreground=C["text"],
                    fieldbackground=C["panel"], borderwidth=0, font=fonts["body"])

    style.configure("TFrame", background=C["bg"])
    style.configure("Panel.TFrame", background=C["panel"])
    style.configure("Card.TFrame", background=C["panel2"])

    style.configure("TLabel", background=C["bg"], foreground=C["text"])
    style.configure("Panel.TLabel", background=C["panel"], foreground=C["text"])
    style.configure("Card.TLabel", background=C["panel2"], foreground=C["text"])
    style.configure("Dim.TLabel", background=C["panel"], foreground=C["dim"], font=fonts["small"])
    style.configure("Title.TLabel", background=C["panel"], foreground=C["text"], font=fonts["title"])
    style.configure("Count.TLabel", background=C["panel"], foreground=C["green"], font=fonts["big"])
    style.configure("CountDim.TLabel", background=C["panel"], foreground=C["dim"], font=fonts["small"])

    # 按钮
    style.configure("TButton", background=C["panel3"], foreground=C["text"],
                    borderwidth=0, focuscolor=C["panel3"], padding=(10, 5),
                    relief="flat", font=fonts["body"])
    style.map("TButton",
              background=[("disabled", C["panel"]), ("pressed", C["sel"]), ("active", C["border"])],
              foreground=[("disabled", C["faint"])])

    style.configure("Accent.TButton", background=C["blue"], foreground="#0b1220",
                    font=fonts["body_b"])
    style.map("Accent.TButton",
              background=[("disabled", C["panel"]), ("active", "#7cbcff")],
              foreground=[("disabled", C["faint"])])

    style.configure("Danger.TButton", background="#3a2026", foreground=C["red"],
                    font=fonts["body_b"])
    style.map("Danger.TButton",
              background=[("disabled", C["panel"]), ("active", C["red_bg"])],
              foreground=[("disabled", C["faint"])])

    style.configure("Ghost.TButton", background=C["panel"], foreground=C["dim"], padding=(6, 3))
    style.map("Ghost.TButton", background=[("active", C["panel3"])],
              foreground=[("active", C["text"])])

    # 复选 / 下拉
    style.configure("TCheckbutton", background=C["panel"], foreground=C["dim"],
                    focuscolor=C["panel"], font=fonts["small"])
    style.map("TCheckbutton", background=[("active", C["panel"])],
              foreground=[("active", C["text"])])

    style.configure("TCombobox", fieldbackground=C["panel2"], background=C["panel2"],
                    foreground=C["text"], arrowcolor=C["dim"], borderwidth=0,
                    selectbackground=C["panel2"], selectforeground=C["text"],
                    font=fonts["small"])
    style.map("TCombobox",
              fieldbackground=[("readonly", C["panel2"])],
              foreground=[("readonly", C["text"])])

    # 表格
    style.configure("Treeview", background=C["panel"], fieldbackground=C["panel"],
                    foreground=C["text"], rowheight=28, borderwidth=0,
                    font=fonts["body"])
    style.configure("Treeview.Heading", background=C["panel2"], foreground=C["dim"],
                    relief="flat", borderwidth=0, font=fonts["small_b"], padding=(6, 6))
    style.map("Treeview.Heading", background=[("active", C["panel3"])])
    style.map("Treeview",
              background=[("selected", C["sel"])],
              foreground=[("selected", C["text"])])

    style.configure("Vertical.TScrollbar", background=C["panel2"], troughcolor=C["panel"],
                    bordercolor=C["panel"], arrowcolor=C["faint"], borderwidth=0,
                    width=11, relief="flat")
    style.map("Vertical.TScrollbar", background=[("active", C["panel3"])])

    style.configure("Horizontal.TSeparator", background=C["border"])
    style.configure("TSeparator", background=C["border"])
    return style


TAGS = {
    #  tag       背景          前景
    "playing": (C["green_bg"], C["text"]),
    "muted": (C["amber_bg"], C["text"]),
    "quiet": (None, C["faint"]),
    "group": (None, C["text"]),
}


def configure_tags(tree: ttk.Treeview, fonts: dict[str, tuple]) -> None:
    tree.tag_configure("group", font=fonts["body_b"], foreground=C["text"])
    tree.tag_configure("group_playing", font=fonts["body_b"],
                       background=C["green_bg"], foreground=C["text"])
    tree.tag_configure("group_muted", font=fonts["body_b"],
                       background=C["amber_bg"], foreground=C["text"])
    tree.tag_configure("playing", background=C["green_bg"], foreground=C["text"])
    tree.tag_configure("muted", background=C["amber_bg"], foreground=C["text"])
    tree.tag_configure("quiet", foreground=C["faint"])
    tree.tag_configure("danger", foreground=C["red"])
    tree.tag_configure("dim", foreground=C["dim"])


def state_icon(status: str, kind: str = "app") -> str:
    if status == "playing":
        return "● 播放中"
    if status == "muted_playing":
        return "◐ 静音中"
    return "○ 静默"


def level_bar(peak: float, width: int = 8) -> str:
    """把线性峰值画成柱状条（等宽字体下像电平表）。"""
    if peak <= 0.0008:
        return "░" * width
    level = min(1.0, (peak ** 0.45) * 1.15)
    filled = max(1, min(width, int(round(level * width))))
    return "█" * filled + "░" * (width - filled)