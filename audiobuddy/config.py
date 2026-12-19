"""配置读写：%APPDATA%\\AudioBuddy\\config.json。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields

APP_DIR_NAME = "AudioBuddy"


def config_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def config_path() -> str:
    return os.path.join(config_dir(), "config.json")


@dataclass
class Config:
    interval: float = 1.5  # 自动刷新间隔（秒）
    auto_refresh: bool = True
    show_quiet: bool = True  # 显示"有音频会话但当前没发声"的程序
    show_system: bool = True  # 是否显示"系统声音"条目
    minimize_to_tray: bool = True  # 点关闭按钮时隐藏到托盘
    restore_mutes_on_exit: bool = False  # 退出时把本工具静音的会话恢复
    start_minimized: bool = False
    bridge_port: int = 8765
    bridge_token: str = "audiobuddy-local"
    notify_on_new_sound: bool = False  # 有新来源开始发声时托盘气泡提示

    _path: str = field(default="", repr=False)

    @classmethod
    def load(cls) -> "Config":
        path = config_path()
        cfg = cls()
        cfg._path = path
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                valid = {f.name for f in fields(cls) if not f.name.startswith("_")}
                for key, value in data.items():
                    if key in valid and value is not None:
                        setattr(cfg, key, value)
            except Exception:
                pass
        # 类型兜底
        try:
            cfg.interval = max(0.5, min(10.0, float(cfg.interval)))
            cfg.bridge_port = int(cfg.bridge_port)
        except Exception:
            cfg.interval, cfg.bridge_port = 1.5, 8765
        return cfg

    def save(self) -> None:
        data = {k: v for k, v in asdict(self).items() if not k.startswith("_")}
        try:
            with open(self._path or config_path(), "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass