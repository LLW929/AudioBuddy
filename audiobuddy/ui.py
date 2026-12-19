"""控制面板（tkinter / ttk，深色主题）。"""

from __future__ import annotations

import os
import tkinter as tk
import time
from tkinter import ttk

from . import theme
from .config import Config
from .models import MUTED_PLAYING, PLAYING, AppItem, Snapshot, TabInfo
from .sessions import (
    ALL_KILL,
    ALL_MUTE,
    ALL_SILENCE,
    ALL_UNMUTE,
    KILL,
    MUTE,
    OPEN,
    REFRESH,
    SILENCE,
    TAB,
    UNMUTE,
    AudioService,
    Command,
)

TITLE = "声音哨兵 · AudioBuddy"
INTERVALS = ["0.5 秒", "1 秒", "1.5 秒", "2 秒", "3 秒", "5 秒"]

HELP_TEXT = """【它做什么】
枚举 Windows 全部音频会话（WASAPI / Core Audio），列出正在出声的程序，
并可对单个来源执行：静音、取消静音、关闭声音、结束进程、打开所在位置。
"全部静音 / 全部关闭 / 全部结束"都会二次确认。

【系统级限制 —— 请务必了解】
1) Windows 没有公开 API 可以"销毁某个音频会话"。
   本工具的"关闭声音"= 该会话静音 + 音量归零，程序仍在后台运行。
   要让它彻底停声，请用"结束进程"或浏览器扩展的"关闭标签页"。
2) 原生音频会话只带 PID，不带标签页信息。浏览器在系统层面只能定位到
   浏览器进程（Chromium 每个标签页多为独立渲染进程，可能分成多条会话，
   但拿不到标签页标题）。要精确到标签页，必须安装附带浏览器扩展。
3) 结束"以管理员身份运行"的程序，需要本工具也以管理员身份运行。
4) 出声检测靠轮询峰值，极短的提示音可能漏掉；把刷新间隔调到 0.5 秒可缓解。
5) 同一程序在多个输出设备上可能各有一条会话，界面已按会话合并展示。

【隐私】
本工具不联网，扩展与本地程序之间只走 127.0.0.1 回环地址。
"""


def _ago(ts: float, now: float) -> str:
    if not ts:
        return "—"
    d = now - ts
    if d < 2:
        return "刚刚"
    if d < 60:
        return f"{d:.0f} 秒前"
    if d < 3600:
        return f"{d / 60:.0f} 分钟前"
    return f"{d / 3600:.1f} 小时前"


def _clip(text: str, n: int) -> str:
    text = (text or "").replace("\n", " ").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


class Panel:
    def __init__(self, root: tk.Tk, service: AudioService, bridge, config: Config,
                 on_exit, on_hide) -> None:
        self.root = root
        self.service = service
        self.bridge = bridge
        self.config = config
        self.on_exit = on_exit
        self.on_hide = on_hide

        self.fonts = theme.setup_fonts(root)
        self.style = theme.apply_theme(root, self.fonts)

        # 高分屏：窗口/列宽/行高按 DPI 缩放（字体由 Tk 自动按 DPI 缩放）
        try:
            self.s = max(1.0, min(3.0, root.winfo_fpixels("1i") / 96.0))
        except Exception:
            self.s = 1.0
        self.style.configure("Treeview", rowheight=int(28 * self.s))

        self._snap: Snapshot | None = None
        self._gen = -1
        self._rows: list[tuple[str, str | None, str, tuple, tuple]] = []
        self._targets: dict[str, dict] = {}
        self._manual = False
        self._msg_shown = ""
        self._msg_until = 0.0
        self._last_auto_state = config.auto_refresh

        self._build()

    # ------------------------------------------------------------ 布局

    def _build(self) -> None:
        root = self.root
        root.title(TITLE)
        root.configure(bg=theme.C["bg"])
        root.update_idletasks()
        try:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            w = min(int(1120 * self.s), int(sw * 0.92))
            h = min(int(660 * self.s), int(sh * 0.88))
        except Exception:
            w, h = 1120, 660
        root.geometry(f"{w}x{h}")
        root.minsize(int(920 * self.s), int(440 * self.s))
        try:
            root.geometry(f"+{max(0, (root.winfo_screenwidth() - w) // 2)}"
                          f"+{max(0, (root.winfo_screenheight() - h) // 3)}")
        except Exception:
            pass

        header = tk.Frame(root, bg=theme.C["panel"], padx=16, pady=12)
        header.pack(fill="x")
        header.columnconfigure(1, weight=1)

        tk.Label(header, text="声音哨兵", bg=theme.C["panel"], fg=theme.C["text"],
                 font=self.fonts["title"]).grid(row=0, column=0, sticky="w")
        tk.Label(header, text="AudioBuddy", bg=theme.C["panel"], fg=theme.C["faint"],
                 font=self.fonts["small"]).grid(row=0, column=1, sticky="w", padx=(10, 0))

        right = tk.Frame(header, bg=theme.C["panel"])
        right.grid(row=0, column=2, rowspan=2, sticky="e")

        self.var_auto = tk.BooleanVar(value=self.config.auto_refresh)
        chk = ttk.Checkbutton(right, text="自动刷新", variable=self.var_auto,
                              command=self._on_auto_toggle)
        chk.pack(side="left", padx=(0, 8))

        self.var_interval = tk.StringVar(
            value=self._interval_label(self.config.interval)
        )
        combo = ttk.Combobox(right, textvariable=self.var_interval, values=INTERVALS,
                             width=7, state="readonly")
        combo.pack(side="left", padx=(0, 8))
        combo.bind("<<ComboboxSelected>>", self._on_interval_change)

        ttk.Button(right, text="立即刷新", style="Ghost.TButton",
                   command=self.manual_refresh).pack(side="left", padx=(0, 6))
        ttk.Button(right, text="说明", style="Ghost.TButton",
                   command=self.show_help).pack(side="left")

        # 第二行：计数 + 状态徽标
        info = tk.Frame(header, bg=theme.C["panel"])
        info.grid(row=1, column=0, columnspan=2, sticky="w", pady=(10, 0))

        self.lbl_count = tk.Label(info, text="0", bg=theme.C["panel"],
                                  fg=theme.C["green"], font=self.fonts["big"])
        self.lbl_count.pack(side="left")
        self.lbl_count_tail = tk.Label(info, text="个来源正在发声", bg=theme.C["panel"],
                                       fg=theme.C["dim"], font=self.fonts["small"])
        self.lbl_count_tail.pack(side="left", padx=(6, 14), pady=(6, 0))

        self.lbl_badges = tk.Label(info, text="", bg=theme.C["panel"],
                                   fg=theme.C["dim"], font=self.fonts["small"],
                                   justify="left")
        self.lbl_badges.pack(side="left", pady=(6, 0))

        # ---------------------------------------------------- 操作条
        bar = tk.Frame(root, bg=theme.C["bg"], padx=12, pady=8)
        bar.pack(fill="x")
        bar.columnconfigure(0, weight=1)

        left = tk.Frame(bar, bg=theme.C["bg"])
        left.grid(row=0, column=0, sticky="w")
        self.btn_mute = ttk.Button(left, text="静音", command=lambda: self.act_mute(False))
        self.btn_mute.pack(side="left", padx=(0, 6))
        self.btn_unmute = ttk.Button(left, text="取消静音", command=lambda: self.act_mute(True))
        self.btn_unmute.pack(side="left", padx=(0, 6))
        self.btn_silence = ttk.Button(left, text="关闭声音", command=self.act_silence)
        self.btn_silence.pack(side="left", padx=(0, 6))
        self.btn_kill = ttk.Button(left, text="结束进程", style="Danger.TButton",
                                   command=self.act_kill)
        self.btn_kill.pack(side="left", padx=(0, 6))
        self.btn_open = ttk.Button(left, text="打开位置", command=self.act_open)
        self.btn_open.pack(side="left")

        rightbar = tk.Frame(bar, bg=theme.C["bg"])
        rightbar.grid(row=0, column=1, sticky="e")
        ttk.Button(rightbar, text="全部静音", style="Ghost.TButton",
                   command=self.act_all_mute).pack(side="left", padx=(0, 6))
        ttk.Button(rightbar, text="全部关闭声音", style="Ghost.TButton",
                   command=self.act_all_silence).pack(side="left", padx=(0, 6))
        ttk.Button(rightbar, text="全部结束", style="Danger.TButton",
                   command=self.act_all_kill).pack(side="left")

        # ---------------------------------------------------- 表格
        body = tk.Frame(root, bg=theme.C["bg"], padx=12)
        body.pack(fill="both", expand=True)

        cols = ("state", "proc", "pid", "vol", "peak", "last", "note")
        self.tree = ttk.Treeview(body, columns=cols, show="tree headings",
                                 selectmode="extended")
        self.tree.heading("#0", text="来源 / 应用")
        self.tree.column("#0", width=int(320 * self.s), minwidth=int(200 * self.s),
                         anchor="w", stretch=True)
        spec = [
            ("state", "状态", 92, "w", False),
            ("proc", "进程", 128, "w", False),
            ("pid", "PID", 62, "e", False),
            ("vol", "音量", 60, "e", False),
            ("peak", "电平", 92, "w", False),
            ("last", "最近发声", 82, "w", False),
            ("note", "设备 / 备注", 230, "w", True),
        ]
        for col, text, width, anchor, stretch in spec:
            self.tree.heading(col, text=text, anchor=anchor)
            self.tree.column(col, width=int(width * self.s), minwidth=int(40 * self.s),
                             anchor=anchor, stretch=stretch)

        theme.configure_tags(self.tree, self.fonts)

        vsb = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

        self.tree.bind("<<TreeviewSelect>>", lambda e: self._update_buttons())
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Return>", lambda e: self.act_mute(False))
        self.tree.bind("<Button-3>", self._popup)
        self.tree.bind("<Control-c>", self._copy_row)

        self.menu = tk.Menu(root, tearoff=0, bg=theme.C["panel2"], fg=theme.C["text"],
                            activebackground=theme.C["sel"], activeforeground=theme.C["text"],
                            bd=0, font=self.fonts["body"])
        self.menu.add_command(label="静音", command=lambda: self.act_mute(False))
        self.menu.add_command(label="取消静音", command=lambda: self.act_mute(True))
        self.menu.add_command(label="关闭声音", command=self.act_silence)
        self.menu.add_command(label="结束进程", command=self.act_kill)
        self.menu.add_command(label="打开所在位置", command=self.act_open)
        self.menu.add_separator()
        self.menu.add_command(label="复制详情", command=self._copy_row)
        self.menu_tab = self.menu.add_command(label="关闭标签页", state="disabled",
                                              command=self._close_selected_tabs)

        # ---------------------------------------------------- 状态栏
        foot = tk.Frame(root, bg=theme.C["panel"], padx=14, pady=7)
        foot.pack(fill="x", side="bottom")
        self.lbl_status = tk.Label(foot, text="启动中…", bg=theme.C["panel"],
                                   fg=theme.C["dim"], font=self.fonts["small"], anchor="w")
        self.lbl_status.pack(side="left")
        self.lbl_clock = tk.Label(foot, text="", bg=theme.C["panel"],
                                  fg=theme.C["faint"], font=self.fonts["small"], anchor="e")
        self.lbl_clock.pack(side="right")

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.bind("<F5>", lambda e: self.manual_refresh())
        root.bind("<Control-r>", lambda e: self.manual_refresh())
        root.bind("<Escape>", lambda e: self._on_close())

        self._update_buttons()

    # ------------------------------------------------------------ 工具

    @staticmethod
    def _interval_label(seconds: float) -> str:
        best = INTERVALS[0]
        best_d = 99.0
        for label in INTERVALS:
            value = float(label.split()[0])
            d = abs(value - seconds)
            if d < best_d:
                best, best_d = label, d
        return best

    def _on_auto_toggle(self) -> None:
        self.config.auto_refresh = bool(self.var_auto.get())
        self.service.interval = self.config.interval if self.config.auto_refresh else 5.0
        self.config.save()
        if self.config.auto_refresh:
            self.manual_refresh()

    def _on_interval_change(self, _event=None) -> None:
        try:
            self.config.interval = float(self.var_interval.get().split()[0])
        except Exception:
            self.config.interval = 1.5
        if self.config.auto_refresh:
            self.service.interval = self.config.interval
        self.config.save()

    def manual_refresh(self) -> None:
        self._manual = True
        self.service.submit(Command(kind=REFRESH))

    def _on_close(self) -> None:
        if self.config.minimize_to_tray and self.on_hide is not None:
            self.on_hide()
        else:
            self.on_exit()

    # ------------------------------------------------------------ 定时刷新

    def tick(self) -> None:
        """由 app 每 200ms 调用一次。"""
        try:
            snap = self.service.latest
            msg = self.service.message
            if msg and msg != self._msg_shown:
                self._msg_shown = msg
                self._msg_until = time.monotonic() + 8.0
            if snap is not None and snap.generation != self._gen:
                if self.config.auto_refresh or self._manual or self._snap is None:
                    self._gen = snap.generation
                    self._manual = False
                    self._snap = snap
                    if self.root.state() != "withdrawn":
                        self.render(snap)
            self._update_status()
        except Exception:
            pass
        self.root.after(200, self.tick)

    def _update_status(self) -> None:
        now = time.monotonic()
        snap = self._snap
        parts: list[str] = []
        if snap is not None:
            parts.append(f"刷新于 {_ago(snap.ts, now)}")
            if snap.devices:
                parts.append(f"输出设备 {len(snap.devices)} 个")
            parts.append("扩展已连接" if snap.bridge_connected else "未检测到浏览器扩展")
            parts.append("管理员权限" if snap.self_elevated else "普通权限")
        text = "  ·  ".join(parts) if parts else "启动中…"
        if snap is not None and snap.error:
            text = "⚠ " + snap.error
            self.lbl_status.configure(fg=theme.C["red"])
        elif now < self._msg_until and self._msg_shown:
            text = self._msg_shown
            self.lbl_status.configure(fg=theme.C["blue"])
        else:
            self.lbl_status.configure(fg=theme.C["dim"])
        self.lbl_status.configure(text=text)
        self.lbl_clock.configure(text=time.strftime("%H:%M:%S"))

    # ------------------------------------------------------------ 渲染

    def render(self, snap: Snapshot) -> None:
        now = snap.ts or time.monotonic()
        rows: list[tuple[str, str | None, str, tuple, tuple]] = []
        targets: dict[str, dict] = {}

        apps = [a for a in snap.apps if self._visible(a)]
        for app in apps:
            gid = f"app::{app.key}"
            gtag = ("group_playing",) if app.status == PLAYING else (
                ("group_muted",) if app.status == MUTED_PLAYING else ("group",)
            )
            rows.append((gid, None, self._group_text(app), self._group_values(app, now), gtag))
            targets[gid] = {
                "app": app,
                "sessions": list(app.sessions),
                "tabs": list(app.tabs),
                "pids": app.pids,
                "path": app.process.exe,
            }

            need_children = len(app.tabs) > 0 or len(app.sessions) > 1
            if not need_children:
                continue
            for idx, s in enumerate(app.sessions):
                sid = f"sess::{s.key}"
                tag = "playing" if s.status == PLAYING else (
                    "muted" if s.status == MUTED_PLAYING else "quiet"
                )
                note = s.device_name or ""
                extra = []
                if app.process.elevated and not snap.self_elevated:
                    extra.append("管理员进程")
                if extra:
                    note = (note + "  ·  " if note else "") + " ".join(extra)
                rows.append((
                    sid, gid, f"音频会话 {idx + 1}" if len(app.sessions) > 1 else "音频会话",
                    (theme.state_icon(s.status), app.exe_hint, str(s.pid),
                     f"{int(round(s.volume * 100))}%",
                     theme.level_bar(s.peak), _ago(s.last_sound, now), _clip(note, 42)),
                    (tag,),
                ))
                targets[sid] = {
                    "app": app, "sessions": [s], "tabs": [], "pids": [s.pid] if s.pid else [],
                    "path": app.process.exe,
                }

            for t in app.tabs:
                tid = f"tab::{t.browser}::{t.tab_id}"
                if t.audible and t.muted:
                    tag = "muted"
                elif t.audible:
                    tag = "playing"
                else:
                    tag = "quiet"
                rows.append((
                    tid, gid, _clip(t.title, 46),
                    (theme.state_icon("playing" if t.audible and not t.muted else
                                      ("muted_playing" if t.audible else "quiet")),
                     "标签页", "", "", "", _ago(t.last_audible, now),
                     _clip(t.host or "chrome-extension", 42)),
                    (tag,),
                ))
                targets[tid] = {"app": app, "sessions": [], "tabs": [t], "pids": [], "path": ""}

        self._targets = targets
        self._apply_rows(rows, now)

        self.lbl_count.configure(text=str(snap.playing_count))
        self.lbl_count.configure(fg=theme.C["green"] if snap.playing_count else theme.C["faint"])

        badges = []
        if snap.bridge_connected:
            badges.append(f"扩展已连接：{'、'.join(snap.bridge_browsers)}")
        else:
            badges.append("浏览器标签页：未连接扩展（见\"说明\"）")
        if not snap.self_elevated:
            badges.append("普通权限：无法结束管理员进程")
        if len(snap.devices) > 1:
            badges.append(f"{len(snap.devices)} 个输出设备")
        self.lbl_badges.configure(text="   |   ".join(badges))

    def _visible(self, app: AppItem) -> bool:
        if app.kind == "system" and not self.config.show_system:
            return False
        if not self.config.show_quiet and not app.audible:
            return False
        return True

    def _group_text(self, app: AppItem) -> str:
        suffix = ""
        if app.tabs:
            audible = sum(1 for t in app.tabs if t.audible)
            suffix = f"   ({len(app.tabs)} 标签页" + (f" / {audible} 发声)" if audible else ")")
        return app.title + suffix

    def _group_values(self, app: AppItem, now: float) -> tuple:
        state = theme.state_icon(app.status)
        proc = app.exe_hint
        pid = ""
        if app.pids:
            pid = str(app.pids[0]) if len(app.pids) == 1 else f"{len(app.pids)} 个"
        vol = ""
        if app.sessions:
            vols = {round(s.volume * 100) for s in app.sessions}
            vol = f"{vols.pop()}%" if len(vols) == 1 else "—"
        peak = theme.level_bar(app.peak if app.peak > 0 else 0.0)
        if app.kind == "browser" and app.tabs:
            note = "扩展上报"
        elif app.process.window_title:
            note = _clip(app.process.window_title, 42)
        elif app.sessions:
            note = _clip(app.sessions[0].device_name, 42)
        else:
            note = ""
        if app.process.elevated and not (self._snap and self._snap.self_elevated):
            note = (note + "  ·  管理员进程") if note else "管理员进程"
        return (state, proc, pid, vol, peak, _ago(app.last_sound, now), note)

    def _apply_rows(self, rows, now: float) -> None:
        """尽量原地更新，避免整表重建导致选中丢失/闪烁。"""
        tree = self.tree
        same = [r[0] for r in rows] == [r[0] for r in self._rows]

        if same:
            for iid, parent, text, values, tags in rows:
                try:
                    tree.item(iid, text=text, values=values, tags=tags)
                except tk.TclError:
                    same = False
                    break

        if not same:
            selected = set(tree.selection())
            view = tree.yview()[0]
            tree.delete(*tree.get_children(""))
            for iid, parent, text, values, tags in rows:
                try:
                    tree.insert(parent or "", "end", iid=iid, text=text, values=values,
                                tags=tags, open=True)
                except tk.TclError:
                    pass
            for iid in selected & set(self._targets):
                if tree.exists(iid):
                    tree.selection_add(iid)
            if view:
                tree.yview_moveto(view)

        self._rows = rows
        self._update_buttons()

    # ------------------------------------------------------------ 选择

    def _selection_targets(self) -> tuple[list, list, list[int], list[str]]:
        sessions, tabs, pids, paths = [], [], [], []
        for iid in self.tree.selection():
            t = self._targets.get(iid)
            if not t:
                continue
            for s in t["sessions"]:
                if s.key not in {x.key for x in sessions}:
                    sessions.append(s)
            for tb in t["tabs"]:
                if tb.key not in {x.key for x in tabs}:
                    tabs.append(tb)
            for pid in t["pids"]:
                if pid and pid not in pids:
                    pids.append(pid)
            if t["path"] and t["path"] not in paths:
                paths.append(t["path"])
        return sessions, tabs, pids, paths

    def _update_buttons(self) -> None:
        sessions, tabs, pids, paths = self._selection_targets()
        has_src = bool(sessions or tabs)
        self.btn_mute.state(["!disabled"] if has_src else ["disabled"])
        self.btn_unmute.state(["!disabled"] if has_src else ["disabled"])
        self.btn_silence.state(["!disabled"] if has_src else ["disabled"])
        self.btn_kill.state(["!disabled"] if pids else ["disabled"])
        self.btn_open.state(["!disabled"] if paths else ["disabled"])

    # ------------------------------------------------------------ 动作

    def act_mute(self, unmute: bool) -> None:
        sessions, tabs, _pids, _paths = self._selection_targets()
        if not sessions and not tabs:
            return
        if sessions:
            self.service.submit(Command(kind=UNMUTE if unmute else MUTE, sessions=sessions))
        for t in tabs:
            self.service.submit(Command(kind=TAB, browser=t.browser, tab_id=t.tab_id,
                                        action="unmute" if unmute else "mute"))

    def act_silence(self) -> None:
        sessions, tabs, _pids, _paths = self._selection_targets()
        if not sessions and not tabs:
            return
        if sessions:
            self.service.submit(Command(kind=SILENCE, sessions=sessions))
        for t in tabs:
            self.service.submit(Command(kind=TAB, browser=t.browser, tab_id=t.tab_id,
                                        action="mute"))

    def act_kill(self) -> None:
        sessions, tabs, pids, _paths = self._selection_targets()
        if not pids:
            if tabs:
                self._confirm_close_tabs(tabs)
            return
        names: dict[str, AppItem] = {}
        for iid in self.tree.selection():
            t = self._targets.get(iid)
            if t:
                names[t["app"].key] = t["app"]
        apps = list(names.values())
        desc = "、".join(a.title for a in apps[:6])
        body = f"即将强制结束 {len(pids)} 个进程：\n\n{desc}\n\n"
        if any(a.kind == "browser" for a in apps):
            body += ("注意：包含浏览器 —— 将关闭它的全部窗口。"
                     "只想关单个标签页请右键该标签页行选\"关闭标签页\"。\n\n")
        body += "未保存的数据会丢失。确定继续？"
        if self._confirm("结束进程", body, danger=True):
            self.service.submit(Command(kind=KILL, pids=pids))

    def act_open(self) -> None:
        _s, _t, _p, paths = self._selection_targets()
        if paths:
            self.service.submit(Command(kind=OPEN, path=paths[0]))

    def act_all_mute(self) -> None:
        snap = self._snap
        if snap is None:
            return
        n_s = sum(1 for a in snap.apps for s in a.sessions if s.audible and not s.muted)
        n_t = sum(1 for a in snap.apps for t in a.tabs if t.audible and not t.muted)
        if not n_s and not n_t:
            self.service.note("当前没有正在发声的来源")
            return
        body = (f"将对 {n_s} 个音频会话" + (f"和 {n_t} 个浏览器标签页" if n_t else "") +
                "执行静音。\n\n静音只影响这些程序的声音，不会影响其它软件。确定继续？")
        if self._confirm("全部静音", body):
            self.service.submit(Command(kind=ALL_MUTE))

    def act_all_silence(self) -> None:
        snap = self._snap
        if snap is None:
            return
        targets = [a.title for a in snap.apps if a.audible]
        if not targets:
            self.service.note("当前没有正在发声的来源")
            return
        body = ("将把以下来源的声音全部关掉（静音 + 音量归零）：\n\n"
                + "、".join(targets[:12]) + "\n\n确定继续？")
        if self._confirm("全部关闭声音", body, danger=True):
            self.service.submit(Command(kind=ALL_SILENCE))

    def act_all_kill(self) -> None:
        snap = self._snap
        if snap is None:
            return
        apps = [a for a in snap.apps if a.audible]
        if not apps:
            self.service.note("当前没有正在发声的来源")
            return
        pids = [p for a in apps for p in a.pids]
        names = "、".join(a.title for a in apps[:10])
        body = (f"将强制结束 {len(pids)} 个进程（{len(apps)} 个程序）：\n\n{names}\n\n"
                "这会直接关闭这些程序，未保存的数据会丢失。\n"
                "通常建议优先使用\"全部静音\"。确定要结束吗？")
        if self._confirm("全部结束进程", body, danger=True):
            self.service.submit(Command(kind=ALL_KILL))

    def _confirm_close_tabs(self, tabs: list[TabInfo]) -> None:
        body = (f"将关闭 {len(tabs)} 个浏览器标签页：\n\n"
                + "、".join(_clip(t.title, 40) for t in tabs[:8]) + "\n\n确定继续？")
        if self._confirm("关闭标签页", body, danger=True):
            for t in tabs:
                self.service.submit(Command(kind=TAB, browser=t.browser,
                                            tab_id=t.tab_id, action="close"))

    def _on_double(self, _event=None) -> None:
        _s, _t, _p, _paths = self._selection_targets()
        self.act_mute(False)

    def _popup(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        self._update_buttons()
        _s, tabs, pids, _paths = self._selection_targets()
        try:
            self.menu.entryconfigure(
                self.menu_tab,
                label=f"关闭标签页（{len(tabs)}）" if tabs else "关闭标签页",
                state="normal" if tabs else "disabled",
            )
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def _close_selected_tabs(self) -> None:
        _s, tabs, _p, _paths = self._selection_targets()
        if tabs:
            self._confirm_close_tabs(tabs)

    def _copy_row(self, _event=None) -> None:
        iid = (self.tree.selection() or [""])[0]
        target = self._targets.get(iid)
        if not target:
            return
        app = target["app"]
        lines = [f"{app.title}  ({app.exe_hint})"]
        for s in app.sessions:
            lines.append(f"  PID {s.pid}  音量 {int(s.volume * 100)}%  "
                         f"静音 {s.muted}  峰值 {s.peak:.4f}  设备 {s.device_name}")
        for t in app.tabs:
            lines.append(f"  标签页 {t.title}  {t.url}")
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(lines))
            self.service.note("已复制到剪贴板")
        except Exception:
            pass

    def show_help(self) -> None:
        top = tk.Toplevel(self.root)
        top.title("说明 / 已知限制")
        top.configure(bg=theme.C["panel"])
        top.geometry(f"{int(640 * self.s)}x{int(520 * self.s)}")
        top.transient(self.root)
        text = tk.Text(top, bg=theme.C["panel"], fg=theme.C["text"], bd=0,
                       wrap="word", font=self.fonts["body"], padx=16, pady=12,
                       insertbackground=theme.C["text"])
        text.insert("1.0", HELP_TEXT)
        text.configure(state="disabled")
        sb = ttk.Scrollbar(top, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=sb.set)
        text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    def _confirm(self, title: str, body: str, danger: bool = False) -> bool:
        top = tk.Toplevel(self.root)
        top.title(title)
        top.configure(bg=theme.C["panel"])
        top.transient(self.root)
        top.resizable(False, False)
        top.grab_set()

        wrap = tk.Frame(top, bg=theme.C["panel"], padx=22, pady=18)
        wrap.pack(fill="both", expand=True)

        tk.Label(wrap, text=title, bg=theme.C["panel"],
                 fg=theme.C["red"] if danger else theme.C["text"],
                 font=self.fonts["title"], anchor="w").pack(fill="x")
        tk.Label(wrap, text=body, bg=theme.C["panel"], fg=theme.C["dim"],
                 font=self.fonts["body"], justify="left", anchor="w",
                 wraplength=int(460 * self.s)).pack(fill="x", pady=(10, 18))

        btns = tk.Frame(wrap, bg=theme.C["panel"])
        btns.pack(fill="x")
        result = {"ok": False}

        def ok() -> None:
            result["ok"] = True
            top.destroy()

        ttk.Button(btns, text="取消", command=top.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(btns, text="确定", style="Danger.TButton" if danger else "Accent.TButton",
                   command=ok).pack(side="right")
        top.bind("<Escape>", lambda e: top.destroy())
        top.bind("<Return>", lambda e: ok())

        top.update_idletasks()
        try:
            x = self.root.winfo_rootx() + (self.root.winfo_width() - top.winfo_width()) // 2
            y = self.root.winfo_rooty() + (self.root.winfo_height() - top.winfo_height()) // 3
            top.geometry(f"+{max(0, x)}+{max(0, y)}")
        except Exception:
            pass
        top.wait_window()
        return bool(result["ok"])

    # ------------------------------------------------------------ 托盘联动

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.attributes("-topmost", True)
            self.root.after(200, lambda: self.root.attributes("-topmost", False))
        except Exception:
            pass
        if self._snap is not None:
            self.render(self._snap)

    def hide(self) -> None:
        self.root.withdraw()