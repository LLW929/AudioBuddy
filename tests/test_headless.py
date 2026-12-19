"""无界面冒烟测试：只跑后台服务，验证会话枚举 + 聚合 + 操作。

    python tests\test_headless.py [运行秒数]
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from audiobuddy.bridge import Bridge          # noqa: E402
from audiobuddy.sessions import (             # noqa: E402
    MUTE,
    SILENCE,
    UNMUTE,
    AudioService,
    Command,
)


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 6.0
    bridge = Bridge(port=8766, token="test")
    bridge.start()

    svc = AudioService(bridge=bridge, interval=1.0)
    svc.start()

    deadline = time.time() + seconds
    printed = -1
    while time.time() < deadline:
        snap = svc.latest
        if snap is not None and snap.generation != printed:
            printed = snap.generation
            print(f"\n===== gen {snap.generation} =====")
            print(f"设备 {len(snap.devices)} 个，默认 {snap.default_device[-8:] if snap.default_device else '-'}")
            print(f"扩展连接: {snap.bridge_connected}  {snap.bridge_browsers}")
            print(f"权限: {'管理员' if snap.self_elevated else '普通用户'}")
            for app in snap.apps:
                print(f"  [{app.kind}] {app.title}  <{app.exe_hint}>  pid={app.pids} "
                      f"状态={app.status} 峰值={app.peak:.4f}"
                      f" 标签={len(app.tabs)} 会话={len(app.sessions)}")
                for s in app.sessions:
                    print(f"      sess pid={s.pid} vol={s.volume:.2f} mute={s.muted} "
                          f"peak={s.peak:.4f} dev={s.device_name} last={s.last_sound:.1f}")
                for t in app.tabs:
                    print(f"      tab {t.title[:40]!r} audible={t.audible} muted={t.muted}")
        time.sleep(0.2)

    # 动作验证默认关闭（会真的改变系统声音状态）；需要时加 --act
    snap = svc.latest
    target = None
    if "--act" in sys.argv and snap:
        for app in snap.apps:
            for s in app.sessions:
                if s.pid and s.pid != os.getpid() and not s.is_system:
                    target = s
                    break
            if target:
                break
    if target:
        print(f"\n[动作] 静音 PID {target.pid} -> {target.device_name}")
        svc.submit(Command(kind=MUTE, sessions=[target]))
        time.sleep(1.6)
        print(f"[动作] 关闭声音 PID {target.pid}")
        svc.submit(Command(kind=SILENCE, sessions=[target]))
        time.sleep(1.6)
        print(f"[动作] 恢复 PID {target.pid}")
        svc.submit(Command(kind=UNMUTE, sessions=[target]))
        time.sleep(1.6)
        snap = svc.latest
        for app in snap.apps if snap else []:
            for s in app.sessions:
                if s.pid == target.pid:
                    print(f"      结果 muted={s.muted} vol={s.volume:.2f}")
        print(f"[提示] {svc.message}")

    svc.stop()
    svc.join(timeout=3)
    bridge.stop()
    print("\nOK - 服务已正常退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())