"""应用装配：单实例、DPI、托盘、异常日志、Tk 主循环。"""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
import traceback

from . import theme
from .bridge import Bridge
from .config import Config, config_dir
from .sessions import ALL_MUTE, ALL_UNMUTE, REFRESH, AudioService, Command
from .tray import Tray
from .ui import Panel

MUTEX_NAME = "Local\\AudioBuddy_SingleInstance_Mutex_v1"
SHOW_EVENT = "Local\\AudioBuddy_ShowPanel_Event_v1"
ERROR_ALREADY_EXISTS = 183

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateMutexW.restype = ctypes.c_void_p
_k32.CreateEventW.restype = ctypes.c_void_p
_k32.OpenEventW.restype = ctypes.c_void_p
_k32.WaitForSingleObject.restype = ctypes.c_ulong
EVENT_MODIFY_STATE = 0x0002
INFINITE = 0xFFFFFFFF

_mutex = None
_event = None


def _log_path() -> str:
    return os.path.join(config_dir(), "error.log")


def log_error(text: str) -> None:
    try:
        with open(_log_path(), "a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except Exception:
        pass


def set_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor v2
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def claim_single_instance() -> bool:
    """True = 本进程是唯一实例；False = 已有实例在运行。"""
    global _mutex
    _mutex = _k32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return False
    return True


def wake_existing_instance() -> bool:
    handle = _k32.OpenEventW(EVENT_MODIFY_STATE, False, SHOW_EVENT)
    if not handle:
        return False
    try:
        _k32.SetEvent(handle)
    finally:
        _k32.CloseHandle(handle)
    return True


class App:
    def __init__(self) -> None:
        global _event
        self.config = Config.load()
        if not os.path.exists(self.config._path or ""):
            self.config.save()  # 首次运行落盘，方便用户改端口/token

        self.bridge = Bridge(port=self.config.bridge_port,
                             token=self.config.bridge_token)
        self.service = AudioService(bridge=self.bridge,
                                    interval=self.config.interval,
                                    restore_on_exit=self.config.restore_mutes_on_exit)
        self.tray = Tray(self.config.bridge_port)
        self._show_requested = False
        self._quitting = False

        set_dpi_awareness()
        self.root = tk.Tk()
        self.root.withdraw()  # 先隐藏，构建完成再显示，避免白屏闪烁
        try:
            self.root.tk.call("tk", "scaling", self.root.winfo_fpixels("1i") / 72.0)
        except Exception:
            pass

        icon = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "icon.ico")
        if os.path.exists(icon):
            try:
                self.root.iconbitmap(default=icon)
            except Exception:
                pass

        self.panel = Panel(self.root, self.service, self.bridge, self.config,
                           on_exit=self.quit, on_hide=self._hide)

        # 单实例唤醒事件
        _event = _k32.CreateEventW(None, False, False, SHOW_EVENT)
        threading.Thread(target=self._wait_show_event, daemon=True,
                         name="AudioBuddy-Wake").start()

    # ------------------------------------------------------------ 生命周期

    def _wait_show_event(self) -> None:
        while True:
            result = _k32.WaitForSingleObject(_event, INFINITE)
            if result == 0:
                self._show_requested = True

    def run(self) -> None:
        self.bridge.start()
        self.service.start()
        self.tray.start()
        self.root.protocol("WM_DELETE_WINDOW", self.panel._on_close)

        if self.config.start_minimized:
            self.root.deiconify()
            self._hide()
        else:
            self.root.deiconify()
            self.root.lift()

        self.root.after(200, self.panel.tick)
        self.root.after(150, self._poll_tray)
        self.root.after(300, self._poll_wake)

        try:
            self.root.mainloop()
        finally:
            self._shutdown()

    def _poll_wake(self) -> None:
        if self._show_requested:
            self._show_requested = False
            self._show()
        self.root.after(300, self._poll_wake)

    def _poll_tray(self) -> None:
        while True:
            try:
                action = self.tray.actions.get_nowait()
            except queue.Empty:
                break
            except Exception:
                break
            try:
                if action == "show":
                    self._show()
                elif action == "quit":
                    self.quit()
                elif action == "all_mute":
                    self._show()
                    self.root.after(120, self.panel.act_all_mute)
                elif action == "all_unmute":
                    self.service.submit(Command(kind=ALL_UNMUTE))
                elif action == "refresh":
                    self.panel.manual_refresh()
            except Exception:
                log_error(traceback.format_exc())
        # 同步托盘图标
        snap = self.service.latest
        if snap is not None:
            self.tray.update(snap.playing_count, muted=False)
        self.root.after(700, self._poll_tray)

    def _show(self) -> None:
        if self._quitting:
            return
        self.panel.show()

    def _hide(self) -> None:
        self.panel.hide()

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        try:
            self.tray.stop()
        except Exception:
            pass
        try:
            self.service.stop()
            self.service.join(timeout=2.0)
        except Exception:
            pass
        try:
            self.bridge.stop()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def _shutdown(self) -> None:
        self._quitting = True
        try:
            self.service.stop()
            self.service.join(timeout=2.0)
        except Exception:
            pass
        try:
            self.bridge.stop()
        except Exception:
            pass
        try:
            self.tray.stop()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    sys.excepthook = lambda *exc: log_error("".join(traceback.format_exception(*exc)))

    if not claim_single_instance():
        if not wake_existing_instance():
            try:
                from tkinter import messagebox

                root = tk.Tk()
                root.withdraw()
                messagebox.showinfo("声音哨兵", "AudioBuddy 已在运行（见系统托盘）。")
                root.destroy()
            except Exception:
                pass
        return 0

    app = App()
    try:
        app.run()
    except Exception:
        log_error(traceback.format_exc())
        return 1
    return 0