/**
 * AudioBuddy 标签页桥接（Manifest V3 service worker）
 *
 * 与本机 AudioBuddy（声音哨兵）通信：
 *   连接  ws://127.0.0.1:8765   （只走本机回环，不联网）
 *   上行  {"type":"hello","role":"extension","browser":"Microsoft Edge","token":"..."}
 *         {"type":"tabs","tabs":[{id,windowId,title,url,audible,muted,active}]}
 *   下行  {"type":"cmd","action":"mute|unmute|close|focus","tabId":123}
 *
 * token 必须与 %APPDATA%\AudioBuddy\config.json 里的 bridge_token 一致。
 */

const PORT = 8765;
const TOKEN = "audiobuddy-local";

let ws = null;
let retry = 0;
let pushTimer = null;

function browserName() {
  const ua = navigator.userAgent || "";
  if (ua.includes("Edg/")) return "Microsoft Edge";
  if (ua.includes("EdgA/")) return "Microsoft Edge";
  if (ua.includes("OPR/") || ua.includes("Opera")) return "Opera";
  if (ua.includes("Vivaldi")) return "Vivaldi";
  if (ua.includes("Brave")) return "Brave";
  if (ua.includes("Arc")) return "Arc";
  return "Chrome";
}

function send(obj) {
  if (ws && ws.readyState === 1) {
    try {
      ws.send(JSON.stringify(obj));
    } catch (e) {
      /* 连接正在关闭，忽略 */
    }
  }
}

/* ------------------------------------------------------------ 标签页上报 */

async function collectTabs() {
  const tabs = await chrome.tabs.query({});
  return tabs
    .filter((t) => /^https?:/i.test(t.url || ""))
    .map((t) => ({
      id: t.id,
      windowId: t.windowId,
      title: t.title || "",
      url: t.url || "",
      audible: !!t.audible,
      muted: !!(t.mutedInfo && t.mutedInfo.muted),
      active: !!t.active,
    }));
}

function schedulePush() {
  if (pushTimer) return;
  pushTimer = setTimeout(async () => {
    pushTimer = null;
    try {
      const tabs = await collectTabs();
      send({ type: "tabs", tabs });
      updateBadge(tabs);
    } catch (e) {
      /* 扩展可能正在休眠 */
    }
  }, 250);
}

function updateBadge(tabs) {
  const audible = tabs.filter((t) => t.audible && !t.muted).length;
  try {
    chrome.action.setBadgeText({ text: audible ? String(audible) : "" });
    chrome.action.setBadgeBackgroundColor({ color: "#2b9f6f" });
  } catch (e) {
    /* 旧版本浏览器可能没有 action API */
  }
}

/* ------------------------------------------------------------ 命令执行 */

async function handleCommand(raw) {
  let msg;
  try {
    msg = JSON.parse(raw);
  } catch (e) {
    return;
  }
  if (!msg || msg.type !== "cmd") return;
  const id = Number(msg.tabId);
  if (!id) return;
  try {
    if (msg.action === "mute") {
      await chrome.tabs.update(id, { muted: true });
    } else if (msg.action === "unmute") {
      await chrome.tabs.update(id, { muted: false });
    } else if (msg.action === "close") {
      await chrome.tabs.remove(id);
    } else if (msg.action === "focus") {
      const tab = await chrome.tabs.get(id);
      await chrome.tabs.update(id, { active: true });
      if (tab && tab.windowId) {
        await chrome.windows.update(tab.windowId, { focused: true });
      }
    }
  } catch (e) {
    /* 标签页可能已经被关掉 */
  }
  schedulePush();
}

/* ------------------------------------------------------------ 连接管理 */

function connect() {
  if (ws && (ws.readyState === 0 || ws.readyState === 1)) return;
  try {
    ws = new WebSocket(`ws://127.0.0.1:${PORT}`);
  } catch (e) {
    scheduleReconnect();
    return;
  }
  ws.onopen = () => {
    retry = 0;
    send({ type: "hello", role: "extension", browser: browserName(), token: TOKEN });
    schedulePush();
  };
  ws.onmessage = (ev) => handleCommand(ev.data);
  ws.onclose = () => {
    ws = null;
    scheduleReconnect();
  };
  ws.onerror = () => {
    try {
      ws.close();
    } catch (e) {
      /* 已关闭 */
    }
  };
}

function scheduleReconnect() {
  const delay = Math.min(30000, 1000 * Math.pow(2, Math.min(retry++, 5)));
  setTimeout(connect, delay);
}

chrome.tabs.onUpdated.addListener((_id, info) => {
  if (
    info.audible !== undefined ||
    info.mutedInfo !== undefined ||
    info.title !== undefined ||
    info.url !== undefined ||
    info.status === "complete"
  ) {
    schedulePush();
  }
});
chrome.tabs.onRemoved.addListener(schedulePush);
chrome.tabs.onReplaced.addListener(schedulePush);
chrome.tabs.onCreated.addListener(schedulePush);

chrome.alarms.create("keepalive", { periodInMinutes: 1 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name !== "keepalive") return;
  if (!ws || ws.readyState > 1) {
    connect();
  } else {
    schedulePush(); // 顺带刷新一次，顺便当心跳
  }
});

chrome.runtime.onStartup.addListener(connect);
connect();