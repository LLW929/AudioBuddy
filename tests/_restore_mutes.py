"""恢复测试造成的静音：把指定 PID 的会话取消静音并恢复音量。

    python tests/_restore_mutes.py            # 恢复所有被静音的会话
    python tests/_restore_mutes.py 32444      # 只恢复指定 PID
"""

import sys

from audiobuddy import wasapi

owned = wasapi.com_initialize()
ca = wasapi.CoreAudio()
target = {int(a) for a in sys.argv[1:]} if len(sys.argv) > 1 else None
for s in ca.sessions():
    if target is not None and s.pid not in target:
        continue
    if s.muted or s.volume == 0.0:
        try:
            ca.set_mute(s.instance_id, False, s.device_key)
            ca.set_volume(s.instance_id, 1.0, s.device_key)
            print(f"restored pid={s.pid} {s.display_name!r} dev={s.device_name}")
        except Exception as exc:
            print(f"failed pid={s.pid}: {exc}")
if owned:
    wasapi.com_uninitialize()