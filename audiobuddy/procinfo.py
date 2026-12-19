"""
进程信息：进程名 / 可执行路径 / 权限 / 窗口标题 / 是否浏览器。

全部用 Win32 原生调用（EnumWindows 取窗口标题、OpenProcessToken 判权限），
psutil 只用来拿 name/exe/cmdline/username。
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes as wt
from dataclasses import dataclass

import psutil

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TokenElevation = 20
GW_OWNER = 4

WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]

GA_ROOTOWNER = 3

# 窗口标题里常见的零宽字符（Edge 会用 U+200B 分隔），显示前清掉
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)


def clean_title(text: str) -> str:
    return (text or "").translate(_ZERO_WIDTH).strip()

# ---------------------------------------------------------------- 浏览器表

BROWSERS: dict[str, str] = {
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
    "brave.exe": "Brave",
    "vivaldi.exe": "Vivaldi",
    "opera.exe": "Opera",
    "opera_gx.exe": "Opera GX",
    "arc.exe": "Arc",
    "chromium.exe": "Chromium",
    "thorium.exe": "Thorium",
    "firefox.exe": "Firefox",
    "waterfox.exe": "Waterfox",
    "360se.exe": "360 安全浏览器",
    "360chrome.exe": "360 极速浏览器",
    "qqbrowser.exe": "QQ 浏览器",
    "sogouexplorer.exe": "搜狗浏览器",
    "liebao.exe": "猎豹浏览器",
    "iexplore.exe": "Internet Explorer",
    "wingerench.exe": "浏览器",
}


@dataclass
class ProcessInfo:
    pid: int
    name: str = ""
    exe: str = ""
    username: str = ""
    elevated: bool | None = None  # None = 查不到（权限不足/进程已退出）
    denied: bool = False  # 读不到路径，通常因为对方是管理员进程
    browser: str = ""  # 浏览器显示名，空 = 不是浏览器
    role: str = ""  # 浏览器子进程角色，如 "renderer"
    window_title: str = ""
    create_time: float = 0.0

    @property
    def title(self) -> str:
        """给人看的名称：浏览器优先用浏览器名，其余用进程名。"""
        if self.browser:
            return self.browser
        return self.name or f"PID {self.pid}"

    @property
    def is_browser(self) -> bool:
        return bool(self.browser)

    @property
    def is_browser_child(self) -> bool:
        return bool(self.browser) and bool(self.role) and self.role != "browser"

    @property
    def is_system(self) -> bool:
        return self.pid == 0


# ---------------------------------------------------------------- 窗口标题

class _WinIndex:
    """EnumWindows 结果缓存：pid -> 最像主窗口的标题。"""

    # 这些是框架/服务窗口，不是用户真正看得见的窗口
    _JUNK = {
        "Program Manager", "Default IME", "MSCTFIME UI", "Task Switching",
        "任务切换", "DesktopWindowXamlSource", "Shell Handwriting Canvas",
        "NvSvc", "UxdService", "GDI+ Hook Window Class",
    }
    _JUNK_PREFIX = (
        "GDI+ Window", "DDE Server Window", "NvContainerWindowClass",
        "主机弹出窗口", "系统托盘溢出窗口", "电池指示器", "WxTrayIconMessageWindow",
    )

    def __init__(self, ttl: float = 1.0) -> None:
        self._ts = 0.0
        self._data: dict[int, str] = {}
        self._by_name: dict[str, str] = {}
        self._names: dict[int, str] = {}
        self._ttl = ttl

    @classmethod
    def _is_junk(cls, title: str) -> bool:
        return title in cls._JUNK or title.startswith(cls._JUNK_PREFIX)

    def get(self) -> dict[int, str]:
        now = time.monotonic()
        if now - self._ts < self._ttl:
            return self._data
        result: dict[int, tuple[tuple, str]] = {}

        def _cb(hwnd, _lparam):
            try:
                # 跳过拥有者窗口（弹出层）
                if user32.GetWindow(hwnd, GW_OWNER):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 2)
                user32.GetWindowTextW(hwnd, buf, length + 2)
                title = clean_title(buf.value)
                if not title or self._is_junk(title):
                    return True
                pid = wt.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                # 打分：可见优先，其次标题更长（更像主窗口）。
                # 注意：某些应用主窗口 IsWindowVisible 会是 False（虚拟桌面/最小化），
                # 所以可见性只作为加分项，不作为过滤条件。
                score = (1 if user32.IsWindowVisible(hwnd) else 0, len(title))
                prev = result.get(pid.value)
                if prev is None or score > prev[0]:
                    result[pid.value] = (score, title)
            except Exception:
                pass
            return True

        try:
            user32.EnumWindows(WNDENUMPROC(_cb), 0)
        except Exception:
            pass
        self._data = {pid: t for pid, (_s, t) in result.items()}

        # 同一 exe 的多进程里，取窗口标题最长的那个作为应用名
        by_name: dict[str, str] = {}
        for pid, title in self._data.items():
            name = self._process_name(pid)
            if not name:
                continue
            if name not in by_name or len(title) > len(by_name[name]):
                by_name[name] = title
        self._by_name = by_name
        self._ts = now
        return self._data

    def _process_name(self, pid: int) -> str:
        cached = self._names.get(pid)
        if cached is not None:
            return cached
        try:
            name = psutil.Process(pid).name().lower()
        except Exception:
            name = ""
        self._names[pid] = name
        return name

    def by_name(self) -> dict[str, str]:
        self.get()
        return self._by_name


_windows = _WinIndex()


def window_title_for(exe_name: str) -> str:
    """按 exe 名查主窗口标题（用于音频会话进程没有窗口的场景）。"""
    if not exe_name:
        return ""
    return _windows.by_name().get(exe_name.lower(), "")


# ---------------------------------------------------------------- 权限


def _process_elevated(pid: int) -> bool | None:
    """返回该进程是否以提升权限运行；None 表示查不到。"""
    if pid <= 0:
        return None
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    token = wt.HANDLE()
    try:
        if not advapi32.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            return None
        buf = ctypes.c_ulong(0)
        size = ctypes.c_ulong(ctypes.sizeof(buf))
        if not advapi32.GetTokenInformation(
            token, TokenElevation, ctypes.byref(buf), size, ctypes.byref(size)
        ):
            return None
        return bool(buf.value)
    finally:
        if token:
            kernel32.CloseHandle(token)
        kernel32.CloseHandle(handle)


def is_self_elevated() -> bool:
    return bool(_process_elevated(os.getpid()))


# ---------------------------------------------------------------- 描述


class ProcessResolver:
    """带缓存的进程描述器，避免每轮轮询都重新 OpenProcess。"""

    def __init__(self) -> None:
        self._cache: dict[int, tuple[float, ProcessInfo]] = {}

    def describe(self, pid: int) -> ProcessInfo:
        if pid <= 0:
            return ProcessInfo(pid=0, name="系统", role="system")

        cached = self._cache.get(pid)
        if cached and time.monotonic() - cached[0] < 5.0:
            info = cached[1]
            # 窗口标题变化频繁，单独刷新
            info.window_title = _windows.get().get(pid, "")
            return info

        info = ProcessInfo(pid=pid)
        try:
            proc = psutil.Process(pid)
            info.create_time = proc.create_time()
            info.name = proc.name()
            try:
                info.username = proc.username()
            except Exception:
                pass
            try:
                info.exe = proc.exe()
            except (psutil.AccessDenied, OSError):
                info.denied = True
            try:
                cmdline = proc.cmdline()
            except Exception:
                cmdline = []
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            info.name = info.name or f"PID {pid}"
            cmdline = []

        low = info.name.lower() if info.name else ""
        if low in BROWSERS:
            info.browser = BROWSERS[low]
            info.role = "browser"
            joined = " ".join(cmdline)
            for token in ("--type=renderer", "--type=utility", "--type=gpu-process",
                          "--type=crashpad-handler", "--type=ppapi"):
                if token in joined:
                    info.role = token.split("=", 1)[1]
                    break

        info.elevated = _process_elevated(pid)
        info.window_title = _windows.get().get(pid, "")

        # 已退出/无权限的进程缓存短一点，方便状态及时纠正
        ttl_key = time.monotonic()
        self._cache[pid] = (ttl_key, info)
        return info

    def forget_missing(self, alive_pids: set[int]) -> None:
        for pid in list(self._cache):
            if pid not in alive_pids:
                self._cache.pop(pid, None)


def open_in_explorer(path: str) -> bool:
    """在资源管理器中选中该文件。"""
    if not path or not os.path.exists(path):
        return False
    try:
        os.spawnl(os.P_NOWAIT, os.environ.get("WINDIR", r"C:\Windows") + r"\explorer.exe",
                  "explorer.exe", "/select,", os.path.normpath(path))
        return True
    except Exception:
        try:
            os.startfile(os.path.dirname(path))  # type: ignore[attr-defined]
            return True
        except Exception:
            return False