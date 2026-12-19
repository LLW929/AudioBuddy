"""
浏览器标签页桥接：本地 WebSocket 服务端（仅监听 127.0.0.1）。

Windows 原生 API 只能定位到浏览器进程，标签页级别必须靠浏览器扩展。
扩展连接后上报每个标签页的 标题/URL/是否发声/是否静音，
本程序据此展示标签页行，并可反向下发 静音 / 关闭 / 切到前台 命令。

协议（JSON 文本帧）：
    C->S  {"type":"hello","role":"extension","browser":"Microsoft Edge","token":"..."}
    C->S  {"type":"tabs","tabs":[{"id":1,"windowId":2,"title":"…","url":"…",
                                 "audible":true,"muted":false,"active":true}]}
    S->C  {"type":"cmd","action":"mute|unmute|close|focus","tabId":1}
"""

from __future__ import annotations

import asyncio
import json
import threading
import time

from websockets.exceptions import ConnectionClosed

from .models import TabInfo

try:  # websockets >= 13 的新 asyncio 实现
    from websockets.asyncio.server import serve as _serve
except Exception:  # 老版本兜底
    from websockets.server import serve as _serve  # type: ignore


class Bridge:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765,
                 token: str = "audiobuddy-local") -> None:
        self.host = host
        self.port = port
        self.token = token

        self._tabs: dict[str, list[TabInfo]] = {}
        self._conns: dict[str, object] = {}
        self._lock = threading.Lock()

        self._loop: asyncio.AbstractEventLoop | None = None
        self._server = None
        self._thread: threading.Thread | None = None
        self.error: str = ""
        self.last_origin: str = ""

    # ------------------------------------------------ 生命周期

    @property
    def connected(self) -> bool:
        return bool(self._conns)

    def browsers(self) -> list[str]:
        return sorted(self._conns)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._thread_main, name="AudioBuddy-Bridge", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self._shutdown(), loop).result(timeout=2)
        except Exception:
            pass
        try:
            loop.call_soon_threadsafe(loop.stop)
        except Exception:
            pass

    async def _shutdown(self) -> None:
        for ws in list(self._conns.values()):
            try:
                await ws.close(1001, "server shutdown")
            except Exception:
                pass
        if self._server is not None:
            try:
                self._server.close()
            except Exception:
                pass

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._run())
        except Exception as exc:
            self.error = f"{exc}"
        finally:
            try:
                loop.close()
            except Exception:
                pass

    async def _run(self) -> None:
        # websockets>=13: serve(...) 是异步上下文管理器
        try:
            manager = _serve(
                self._handler, self.host, self.port,
                ping_interval=20, ping_timeout=30, max_size=4 << 20,
            )
            async with manager as server:
                self._server = server
                await server.serve_forever()
        except OSError as exc:
            self.error = f"无法监听 {self.host}:{self.port}（{exc}）"
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            if not self._stopping_hint(exc):
                self.error = f"{exc}"

    @staticmethod
    def _stopping_hint(exc: Exception) -> bool:
        return isinstance(exc, (RuntimeError, ConnectionError)) and "closed" in str(exc)

    # ------------------------------------------------ 连接处理

    async def _handler(self, ws) -> None:
        browser = ""
        self.last_origin = _origin(ws)
        try:
            hello_raw = await asyncio.wait_for(ws.recv(), timeout=10)
            hello = json.loads(hello_raw)
            if str(hello.get("token", "")) != self.token:
                await ws.close(4001, "invalid token")
                return
            browser = str(hello.get("browser") or "浏览器")
            self._conns[browser] = ws
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if msg.get("type") == "tabs":
                    self._update_tabs(browser, msg.get("tabs") or [])
        except (asyncio.TimeoutError, ConnectionClosed):
            pass
        except Exception:
            pass
        finally:
            if browser:
                self._conns.pop(browser, None)
                with self._lock:
                    self._tabs.pop(browser, None)

    def _update_tabs(self, browser: str, raw_tabs: list[dict]) -> None:
        now = time.monotonic()
        with self._lock:
            prev = {t.tab_id: t for t in self._tabs.get(browser, [])}
        out: list[TabInfo] = []
        for rt in raw_tabs:
            try:
                tid = int(rt.get("id") or 0)
            except Exception:
                continue
            if not tid:
                continue
            old = prev.get(tid)
            last_audible = old.last_audible if old else 0.0
            audible = bool(rt.get("audible"))
            if audible:
                last_audible = now
            title = (rt.get("title") or "").strip()
            out.append(
                TabInfo(
                    browser=browser,
                    tab_id=tid,
                    window_id=int(rt.get("windowId") or 0),
                    title=title or "(无标题)",
                    url=str(rt.get("url") or ""),
                    audible=audible,
                    muted=bool(rt.get("muted")),
                    active=bool(rt.get("active")),
                    last_seen=now,
                    last_audible=last_audible,
                )
            )
        out.sort(key=lambda t: (not t.audible, not t.active, t.tab_id))
        with self._lock:
            self._tabs[browser] = out

    # ------------------------------------------------ 对外查询 / 下发

    def tabs_snapshot(self) -> dict[str, list[TabInfo]]:
        with self._lock:
            return {k: list(v) for k, v in self._tabs.items()}

    def send_tab_command(self, browser: str, tab_id: int, action: str) -> bool:
        loop, ws = self._loop, self._conns.get(browser)
        if loop is None or ws is None or loop.is_closed():
            return False
        payload = json.dumps({"type": "cmd", "action": action, "tabId": int(tab_id)},
                             ensure_ascii=False)
        try:
            fut = asyncio.run_coroutine_threadsafe(_safe_send(ws, payload), loop)
            return bool(fut.result(timeout=1.5))
        except Exception:
            return False


async def _safe_send(ws, payload: str) -> bool:
    try:
        await ws.send(payload)
        return True
    except Exception:
        return False


def _origin(ws) -> str:
    req = getattr(ws, "request", None)
    if req is None:
        return ""
    try:
        return str(req.headers.get("Origin") or "")
    except Exception:
        return ""