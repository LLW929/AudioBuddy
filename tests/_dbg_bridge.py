"""桥接自测：起一个假扩展客户端，验证握手 / 上报 / 下发。"""

import json
import sys
import time

from websockets.sync.client import connect

from audiobuddy.bridge import Bridge

PORT = 8771


def main() -> int:
    bridge = Bridge(port=PORT, token="tok")
    bridge.start()
    time.sleep(1.0)
    print("bridge error:", repr(bridge.error), "connected:", bridge.connected)

    with connect(f"ws://127.0.0.1:{PORT}", open_timeout=4) as ws:
        ws.send(json.dumps({"type": "hello", "role": "extension",
                            "browser": "Microsoft Edge", "token": "tok"}))
        ws.send(json.dumps({"type": "tabs", "tabs": [
            {"id": 11, "windowId": 1, "title": "YouTube - 音乐", "url": "https://youtube.com/watch?v=x",
             "audible": True, "muted": False, "active": True},
            {"id": 12, "windowId": 1, "title": "新闻", "url": "https://example.com/",
             "audible": False, "muted": True, "active": False},
        ]}, ensure_ascii=False))
        time.sleep(0.8)
        snap = bridge.tabs_snapshot()
        print("tabs:", {k: [(t.tab_id, t.title, t.audible, t.muted) for t in v]
                        for k, v in snap.items()})
        print("browsers:", bridge.browsers(), "connected:", bridge.connected)

        ok = bridge.send_tab_command("Microsoft Edge", 11, "mute")
        print("send cmd:", ok)
        msg = ws.recv(timeout=3)
        print("client received:", msg)

    time.sleep(0.5)
    print("after disconnect:", bridge.connected, bridge.tabs_snapshot())
    bridge.stop()
    print("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())