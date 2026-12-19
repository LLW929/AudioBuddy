"""端到端测试声源：本地 HTTP 服务一个自动循环播放音频的页面。

    python tests/serve_tone.py [秒数]

页面: http://127.0.0.1:8899/tone.html  (打开即循环播放 440Hz 正弦波)
"""

from __future__ import annotations

import io
import math
import struct
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8899

HTML = b"""<!doctype html><meta charset="utf-8"><title>AudioBuddy tone test</title>
<audio autoplay loop src="tone.wav"></audio>
<h1>AudioBuddy tone test</h1><p>This page loops a 440 Hz tone.</p>"""


def make_wav(seconds: float = 1.0, freq: float = 440.0, rate: int = 22050) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(rate * seconds)):
            v = int(22000 * math.sin(2 * math.pi * freq * i / rate))
            frames += struct.pack("<h", v)
        w.writeframes(bytes(frames))
    return buf.getvalue()


TONE = make_wav()


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/tone.html", "/", "/index.html"):
            body, ctype = HTML, "text/html; charset=utf-8"
        elif self.path == "/tone.wav":
            body, ctype = TONE, "audio/wav"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"serving http://127.0.0.1:{PORT}/tone.html for {seconds:.0f}s")
    time.sleep(seconds)
    srv.shutdown()
    return 0


if __name__ == "__main__":
    main()