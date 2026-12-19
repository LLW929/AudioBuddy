"""测试声源：循环 Beep 制造一个真实的音频会话。"""

import sys
import time
import winsound

duration = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0
end = time.time() + duration
while time.time() < end:
    winsound.Beep(880, 400)
    time.sleep(0.15)