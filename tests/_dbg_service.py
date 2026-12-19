import time
from audiobuddy.sessions import AudioService

svc = AudioService(bridge=None, interval=1.0)
svc.start()
time.sleep(3)
print("alive:", svc.is_alive(), "error:", repr(svc.error))
if svc.latest:
    for app in svc.latest.apps:
        print(f"{app.kind:8} {app.title:24} {app.status:14} pids={app.pids} "
              f"exe={app.exe_hint} win={app.process.window_title!r}")
        for s in app.sessions:
            print(f"    pid={s.pid} dev={s.device_name} vol={s.volume:.2f} mute={s.muted} "
                  f"sys={s.is_system} lkey={s.logical_id[-24:]}")
svc.stop()
svc.join(timeout=3)