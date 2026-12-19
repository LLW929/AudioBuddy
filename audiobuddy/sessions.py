"""
音频会话服务：一个专用工作线程负责全部 COM 调用。

UI 线程只读取 self.latest（不可变快照），所有操作通过 submit() 投递到
工作线程执行 —— 这样既满足 STA 的线程约束，又避免 UI 卡顿。
"""

from __future__ import annotations

import os
import queue
import threading
import time
from dataclasses import dataclass, field

import psutil

from . import wasapi
from .models import AppItem, MUTED_PLAYING, PLAYING, QUIET, SessionItem, Snapshot, TabInfo
from .procinfo import (
    ProcessInfo,
    ProcessResolver,
    is_self_elevated,
    open_in_explorer,
    window_title_for,
)

MUTE = "mute"
UNMUTE = "unmute"
SILENCE = "silence"
KILL = "kill"
OPEN = "open"
TAB = "tab"
ALL_MUTE = "all_mute"
ALL_UNMUTE = "all_unmute"
ALL_SILENCE = "all_silence"
ALL_KILL = "all_kill"
REFRESH = "refresh"


@dataclass
class Command:
    kind: str
    sessions: list[SessionItem] = field(default_factory=list)
    pids: list[int] = field(default_factory=list)
    path: str = ""
    browser: str = ""
    tab_id: int = 0
    action: str = ""


class AudioService(threading.Thread):
    def __init__(self, bridge=None, interval: float = 1.5,
                 restore_on_exit: bool = False) -> None:
        super().__init__(daemon=True, name="AudioBuddy-Worker")
        self.bridge = bridge
        self.interval = interval
        self.restore_on_exit = restore_on_exit

        self.latest: Snapshot | None = None
        self.message: str = ""
        self.message_ts: float = 0.0
        self.error: str = ""

        self._q: queue.Queue[Command] = queue.Queue()
        self._signal = threading.Event()
        self._stopping = False

        self._last_sound: dict[str, float] = {}
        self._muted_by_us: set[tuple[str, str]] = set()
        self._resolver = ProcessResolver()
        self._ca: wasapi.CoreAudio | None = None
        self._gen = 0
        self.self_elevated = is_self_elevated()

    # ------------------------------------------------ 对外接口

    def stop(self) -> None:
        self._stopping = True
        self._signal.set()

    def submit(self, cmd: Command) -> None:
        self._q.put(cmd)
        self._signal.set()

    def note(self, text: str) -> None:
        self.message = text
        self.message_ts = time.monotonic()

    # ------------------------------------------------ 主循环

    def run(self) -> None:
        owned = wasapi.com_initialize()
        try:
            self._ca = wasapi.CoreAudio()
            while not self._stopping:
                self._drain()
                if self._stopping:
                    break
                self._refresh()
                self._signal.wait(self.interval)
                self._signal.clear()
        except Exception as exc:  # 任何异常都别让进程静默死掉
            self.error = f"工作线程异常：{exc}"
        finally:
            if self.restore_on_exit:
                try:
                    self._restore_mutes()
                except Exception:
                    pass
            self._ca = None
            if owned:
                wasapi.com_uninitialize()

    def _restore_mutes(self) -> None:
        if not self._muted_by_us or self._ca is None:
            return
        for instance_id, device_key in list(self._muted_by_us):
            try:
                self._ca.set_mute(instance_id, False, device_key)
            except Exception:
                pass
        self._muted_by_us.clear()

    # ------------------------------------------------ 命令执行

    def _drain(self) -> None:
        while True:
            try:
                cmd = self._q.get_nowait()
            except queue.Empty:
                return
            try:
                self._execute(cmd)
            except Exception as exc:
                self.note(f"操作失败：{exc}")

    def _execute(self, cmd: Command) -> None:
        ca = self._ca
        if ca is None:
            return
        kind = cmd.kind

        if kind in (MUTE, UNMUTE, SILENCE):
            done = 0
            for s in cmd.sessions:
                if s.pid and s.pid == os.getpid():
                    continue
                try:
                    if kind == MUTE:
                        ok = ca.set_mute(s.instance_id, True, s.device_key)
                        if ok:
                            self._muted_by_us.add((s.instance_id, s.device_key))
                    elif kind == UNMUTE:
                        ok = ca.set_mute(s.instance_id, False, s.device_key)
                        if ok:
                            self._muted_by_us.discard((s.instance_id, s.device_key))
                    else:
                        ok = ca.mute_volume(s.instance_id, 0.0, s.device_key)
                        if ok:
                            self._muted_by_us.add((s.instance_id, s.device_key))
                    done += 1 if ok else 0
                except Exception:
                    continue
            label = {MUTE: "静音", UNMUTE: "取消静音", SILENCE: "关闭声音"}[kind]
            self.note(f"已{label} {done} 个会话" if done else "会话已结束")

        elif kind == KILL:
            done = 0
            for pid in self._expand_browser_roots(cmd.pids):
                if not pid or pid == os.getpid():
                    continue
                try:
                    proc = psutil.Process(pid)
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.5)
                    except psutil.TimeoutExpired:
                        proc.kill()
                    done += 1
                except psutil.AccessDenied:
                    self.note("结束进程失败：权限不足，请以管理员身份运行")
                except (psutil.NoSuchProcess, OSError):
                    pass
            if done:
                self.note(f"已结束 {done} 个进程")

        elif kind == OPEN:
            if not open_in_explorer(cmd.path):
                self.note("找不到该程序所在位置")

        elif kind == TAB:
            if self.bridge and self.bridge.send_tab_command(cmd.browser, cmd.tab_id, cmd.action):
                pass  # 结果由扩展回报
            else:
                self.note("浏览器扩展未连接，无法操作标签页")

        elif kind == ALL_MUTE or kind == ALL_UNMUTE or kind == ALL_SILENCE:
            snap = self.latest
            if snap is None:
                return
            target_kind = {ALL_MUTE: MUTE, ALL_UNMUTE: UNMUTE, ALL_SILENCE: SILENCE}[kind]
            for app in snap.apps:
                self._execute(Command(kind=target_kind, sessions=app.sessions))
            if self.bridge and target_kind in (MUTE, SILENCE):
                for app in snap.apps:
                    for t in app.tabs:
                        if t.audible and not t.muted:
                            self.bridge.send_tab_command(t.browser, t.tab_id, "mute")
            self.note(
                {"all_mute": "已全部静音", "all_unmute": "已全部取消静音",
                 "all_silence": "已关闭全部声音"}.get(kind, "完成")
            )

        elif kind == ALL_KILL:
            snap = self.latest
            if snap is None:
                return
            pids: list[int] = []
            for app in snap.apps:
                if app.audible:
                    pids.extend(app.pids)
            self._execute(Command(kind=KILL, pids=pids))

        elif kind == REFRESH:
            pass

    # ------------------------------------------------ 快照

    def _refresh(self) -> None:
        ca = self._ca
        if ca is None:
            return
        try:
            raw = ca.sessions()
        except Exception as exc:
            self.error = f"枚举音频会话失败：{exc}"
            try:
                ca = self._ca = wasapi.CoreAudio()
            except Exception:
                self._ca = None
            return

        self.error = ""
        now = time.monotonic()

        # 1. 记录"最近发声时间"。键用逻辑会话 ID，这样在任一设备出声都算
        for r in raw:
            if r.state == wasapi.STATE_ACTIVE and r.peak > wasapi.PEAK_SILENCE:
                self._last_sound[self._logical_id(r.instance_id)] = now

        # 2. 同一会话可能出现在多个输出设备上，挑一条最能代表当前状态的
        best: dict[str, wasapi.RawSession] = {}
        for r in raw:
            lkey = self._logical_id(r.instance_id)
            cur = best.get(lkey)
            if cur is None or self._rank(r) > self._rank(cur):
                best[lkey] = r

        # 3. 组装会话项并按应用聚合
        sessions: list[SessionItem] = []
        for lkey, r in best.items():
            item = SessionItem.from_raw(
                r, self._last_sound.get(lkey, 0.0), logical_id=lkey
            )
            if r.device_name:
                item.device_name = r.device_name
            sessions.append(item)

        apps: dict[str, AppItem] = {}
        for item in sessions:
            proc = self._resolver.describe(item.pid)
            if proc.is_system:
                key, kind, title = "system", "system", "系统声音"
            elif proc.browser:
                key = f"browser:{proc.browser}"
                kind, title = "browser", proc.browser
            else:
                base = (proc.exe or proc.name or f"pid{item.pid}").lower()
                key = f"app:{base}"
                kind, title = "app", proc.title
            app = apps.get(key)
            if app is None:
                app = AppItem(key=key, kind=kind, title=title, process=proc)
                apps[key] = app
            elif self._better_process(proc, app.process):
                # 用"最有代表性"的进程（有窗口标题的、浏览器主进程）做展示
                app.process = proc
            app.sessions.append(item)

        # 4. 并入浏览器扩展上报的标签页
        if self.bridge is not None:
            for browser, tabs in self.bridge.tabs_snapshot().items():
                key = f"browser:{browser}"
                if not any(t.audible or t.muted for t in tabs):
                    continue
                app = apps.get(key)
                if app is None:
                    app = AppItem(
                        key=key, kind="browser", title=browser,
                        process=ProcessInfo(pid=0, name=browser, browser=browser),
                    )
                    apps[key] = app
                app.tabs.extend(t for t in tabs if t.audible or t.muted)

        # 5. 排序：正在出声 > 被静音但仍出声 > 安静
        order = {PLAYING: 0, MUTED_PLAYING: 1, QUIET: 2}
        app_list = []
        for app in apps.values():
            app.peak = max((s.peak for s in app.sessions), default=0.0)
            app.last_sound = max(
                [s.last_sound for s in app.sessions] + [t.last_audible for t in app.tabs],
                default=0.0,
            )
            # 音频会话常在子进程（渲染进程/音频服务进程）上，本身没有窗口；
            # 这里按 exe 名回退到该应用的主窗口标题。
            if not app.process.window_title and app.process.name:
                title = window_title_for(app.process.name)
                if title:
                    app.process.window_title = title
            app_list.append(app)
        app_list.sort(key=lambda a: (order.get(a.status, 3), -a.last_sound, a.title.lower()))

        self._resolver.forget_missing({s.pid for s in sessions if s.pid})

        self._gen += 1
        self.latest = Snapshot(
            generation=self._gen,
            ts=now,
            apps=app_list,
            devices=ca.device_names(),
            default_device=ca.default_device_key(),
            bridge_connected=bool(self.bridge and self.bridge.connected),
            bridge_browsers=self.bridge.browsers() if self.bridge else [],
            self_elevated=self.self_elevated,
            error=self.error,
        )

    @staticmethod
    def _expand_browser_roots(pids: list[int]) -> list[int]:
        """浏览器的音频会话挂在子进程（音频服务/渲染进程）上。

        直接杀子进程会被浏览器立刻重启，所以向上找到同名主进程再结束。
        """
        out: list[int] = []
        for pid in pids:
            try:
                proc = psutil.Process(pid)
                name = (proc.name() or "").lower()
                cur = proc
                for _ in range(6):
                    parent = cur.parent()
                    if parent is None or (parent.name() or "").lower() != name:
                        break
                    cur = parent
                pid = cur.pid
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                pass
            if pid and pid not in out:
                out.append(pid)
        return out

    @staticmethod
    def _logical_id(instance_id: str) -> str:
        """会话实例 ID 形如 {设备GUID}|{exe路径}|{分组}|{pid}。

        去掉设备前缀即"逻辑会话"，用于跨输出设备合并同一条会话。
        """
        parts = instance_id.split("|", 1)
        return parts[1] if len(parts) == 2 else instance_id

    @staticmethod
    def _better_process(new: ProcessInfo, cur: ProcessInfo) -> bool:
        """挑最能代表这个应用的进程：优先有窗口标题的、浏览器主进程。"""
        if cur is None:
            return True
        if bool(new.window_title) != bool(cur.window_title):
            return bool(new.window_title)
        if len(new.window_title) != len(cur.window_title):
            return len(new.window_title) > len(cur.window_title)
        if (new.role == "browser") != (cur.role == "browser"):
            return new.role == "browser"
        return cur.pid == 0 and new.pid != 0

    @staticmethod
    def _rank(r: wasapi.RawSession) -> tuple[int, int, float]:
        """同一会话在多设备出现时，挑最"活跃"的一条：出声 > 未静音 > 峰值高。"""
        return (
            1 if r.state == wasapi.STATE_ACTIVE else 0,
            0 if r.muted else 1,
            r.peak,
        )