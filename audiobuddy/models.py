"""UI 与后台线程之间传递的数据模型（纯数据，不含 COM 对象）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .procinfo import ProcessInfo
from .wasapi import PEAK_SILENCE, STATE_ACTIVE

if TYPE_CHECKING:
    from .wasapi import RawSession

# 状态: 正在出声 / 被静音但仍出声 / 有会话但安静 / 已结束
PLAYING = "playing"
MUTED_PLAYING = "muted_playing"
QUIET = "quiet"


@dataclass
class TabInfo:
    """浏览器扩展上报的标签页。"""

    browser: str
    tab_id: int
    window_id: int
    title: str
    url: str
    audible: bool
    muted: bool
    active: bool
    last_seen: float = 0.0
    last_audible: float = 0.0

    @property
    def key(self) -> str:
        return f"tab:{self.browser}:{self.tab_id}"

    @property
    def host(self) -> str:
        try:
            from urllib.parse import urlparse

            return urlparse(self.url).hostname or ""
        except Exception:
            return ""


@dataclass
class SessionItem:
    """一个 WASAPI 音频会话（对应一个进程在某输出设备上的声音流）。"""

    instance_id: str
    device_key: str
    device_name: str
    pid: int
    state: int
    muted: bool
    volume: float
    peak: float
    display_name: str
    last_sound: float = 0.0
    is_system: bool = False
    logical_id: str = ""

    @property
    def key(self) -> str:
        """跨设备稳定的标识，用于选中保持。"""
        return f"sess:{self.logical_id or self.instance_id}"

    @property
    def audible(self) -> bool:
        """程序是否正在产生音频（不受静音影响）。"""
        return self.state == STATE_ACTIVE and self.peak > PEAK_SILENCE

    @property
    def live(self) -> bool:
        """用户此刻是否真的能听到。"""
        return self.audible and not self.muted and self.volume > 0.001

    @property
    def status(self) -> str:
        if self.audible and self.muted:
            return MUTED_PLAYING
        if self.audible:
            return PLAYING
        return QUIET

    @classmethod
    def from_raw(cls, raw: RawSession, last_sound: float, logical_id: str = "") -> "SessionItem":
        return cls(
            instance_id=raw.instance_id,
            device_key=raw.device_key,
            device_name=raw.device_name,
            pid=raw.pid,
            state=raw.state,
            muted=raw.muted,
            volume=raw.volume,
            peak=raw.peak,
            display_name=raw.display_name,
            last_sound=last_sound,
            is_system=raw.is_system_sounds or raw.pid == 0,
            logical_id=logical_id,
        )


@dataclass
class AppItem:
    """父行：一个应用（浏览器按浏览器名聚合，系统声音单列）。"""

    key: str
    kind: str  # "app" | "browser" | "system"
    title: str
    process: ProcessInfo
    sessions: list[SessionItem] = field(default_factory=list)
    tabs: list[TabInfo] = field(default_factory=list)
    peak: float = 0.0
    last_sound: float = 0.0

    @property
    def pids(self) -> list[int]:
        out: list[int] = []
        for s in self.sessions:
            if s.pid and s.pid not in out:
                out.append(s.pid)
        return out

    @property
    def audible(self) -> bool:
        """程序在产生音频（含被静音的情况）。"""
        return any(s.audible for s in self.sessions) or any(t.audible for t in self.tabs)

    @property
    def live(self) -> bool:
        return any(s.live for s in self.sessions) or any(
            t.audible and not t.muted for t in self.tabs
        )

    @property
    def muted(self) -> bool:
        if self.sessions:
            return all(s.muted for s in self.sessions) and not any(
                t.audible and not t.muted for t in self.tabs
            )
        return bool(self.tabs) and all(t.muted for t in self.tabs)

    @property
    def status(self) -> str:
        if self.live:
            return PLAYING
        if self.audible:
            return MUTED_PLAYING
        return QUIET

    @property
    def exe_hint(self) -> str:
        p = self.process
        if p.is_system:
            return "Windows 系统声音"
        if p.denied:
            return f"{p.name or '?'}（需管理员权限）"
        return p.name or "?"


@dataclass
class Snapshot:
    generation: int
    ts: float
    apps: list[AppItem]
    devices: list[tuple[str, str]]
    default_device: str
    bridge_connected: bool
    bridge_browsers: list[str]
    self_elevated: bool
    error: str = ""

    @property
    def playing_count(self) -> int:
        return sum(1 for a in self.apps if a.live)

    @property
    def audible_count(self) -> int:
        return sum(1 for a in self.apps if a.audible)