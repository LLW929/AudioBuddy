# 声音哨兵 AudioBuddy

Windows 实时声音检测与监控桌面小工具：**监测当前有哪些程序在发声、是谁在出声（哪个程序 / 哪个浏览器标签页），并可一键静音 / 关闭 / 结束它。**

系统托盘常驻 + 深色控制面板，基于 Windows 原生 Core Audio / WASAPI 音频会话枚举与
实时峰值电平检测，不依赖任何第三方音频驱动，不联网。

---

## 项目缘起

本项目来自作者的另一个开源项目 —— **雪夜粒子圣诞树**。

制作圣诞树贺卡时，Edge 和 Chrome 两个窗口会同时出声，而 Windows 自带的音量合成器
只能按「整个浏览器」静音，分不清到底是哪个窗口、哪个标签页在响。AudioBuddy 就是为
解决这个「声音来源定位」问题而写的：先看清楚现在是谁在出声，再一键静音 / 关闭它。

- 🎄 圣诞树项目：[LLW929/xmas-particle-tree](https://github.com/LLW929/xmas-particle-tree)
- 🛠 本项目：AudioBuddy（声音哨兵）

---

## 一、功能总览

| 能力 | 说明 |
| --- | --- |
| 实时列出声音来源 | 应用名、进程名、PID、会话状态、音量、实时电平条、最近发声时间、输出设备 |
| 正在发声高亮 | ● 播放中（绿色底） / ◐ 静音中但仍出声（琥珀底） / ○ 静默（灰色） |
| 单个来源操作 | 静音、取消静音、关闭声音、结束进程、打开所在位置（双击 = 静音，右键有菜单） |
| 批量操作 | 全部静音 / 全部关闭声音 / 全部结束进程（均带**二次确认**，列明影响范围） |
| 浏览器标签页级识别 | 原生 API 只能到进程；配套浏览器扩展可精确到标签页（标题 / 网址 / 静音 / 关闭 / 切前台） |
| 系统托盘 | 图标动态显示：出声来源数 → 绿色边框；无声音 → 灰色；托盘菜单可显示面板 / 全部静音 / 退出 |
| 自动刷新 | 0.5 ~ 5 秒可调（默认 1.5 秒），也可手动立即刷新（F5 / Ctrl+R） |
| 单实例 | 重复启动不会开第二个窗口，而是把已有面板弹到前台 |
| 安全退出 | 关闭按钮默认隐藏到托盘（可在配置里改）；退出不影响系统音量，工具本身从不碰总音量 |

---

## 二、技术实现

### 1. 音频会话枚举（核心）

直接用 `comtypes` 手写 Core Audio COM 接口（不依赖 pycaw）：

```
IMMDeviceEnumerator（MMDeviceEnumerator）
  └─ EnumAudioEndpoints(eRender, ACTIVE)          ← 所有活动中的播放设备
       └─ IMMDevice::Activate(IAudioSessionManager2)
            └─ GetSessionEnumerator()              ← 该设备上的全部音频会话
                 ├─ IAudioSessionControl2          ← PID / 会话标识 / 是否系统声音
                 ├─ ISimpleAudioVolume             ← 音量 / 静音（操作入口）
                 └─ IAudioMeterInformation         ← 实时峰值（判断"正在出声"）
```

- **"正在出声"的判定**：会话状态为 Active 且 `GetPeakValue() > 0.0008`（约 -62 dBFS）。
  峰值是**瞬时值**，靠轮询采样。
- **静音与出声是两回事**：程序仍在播放但被静音时，显示"◐ 静音中"（峰值是静音前的信号）。
- **设备友好名**：`IPropertyStore` 读 `PKEY_Device_FriendlyName`（如 "扬声器 (Realtek(R) Audio)"）。
- **同一会话多设备副本**：Windows 会在每个输出设备上各报告一份会话，工具按"逻辑会话 ID"
  （去掉设备前缀的 `GetSessionInstanceIdentifier`）合并成一行。
- **线程模型**：COM 对象只在创建它的线程中使用（STA 语义）。全部枚举与操作都在一个专用
  工作线程里做，UI 线程只读不可变快照（`Snapshot`），操作通过命令队列投递 —— 既满足 COM
  公寓约束，又保证界面永不卡顿。
- **间接字符串**：系统声音条目的显示名是 `@%SystemRoot%\System32\AudioSrv.Dll,-202` 这类
  资源引用，用 `SHLoadIndirectString` 解析成"系统声音"。

### 2. 进程与窗口信息

- `psutil`：进程名、可执行路径、命令行、用户名。
- `OpenProcessToken + GetTokenInformation(TokenElevation)`：判断目标进程是否管理员权限
  （界面会标注"管理员进程"，提示哪些操作会失败）。
- `EnumWindows`：按 PID 找主窗口标题（如 "雪夜粒子圣诞树 - 用户配置 1 - Microsoft Edge"）。
  浏览器的音频会话常挂在**子进程**（音频服务 / 渲染进程）上，本身没有窗口 —— 此时按
  exe 名回退到该应用主窗口的标题。
- 浏览器识别表：Chrome / Edge / Brave / Vivaldi / Opera / Firefox / 360 / QQ 等，
  并通过命令行识别 `--type=renderer / utility` 等子进程角色。

### 3. 浏览器标签页方案（为什么需要扩展）

**Windows 原生音频会话 API 只有 PID，没有标签页概念。** WASAPI 能告诉你是
`msedge.exe` 在响，甚至（Chromium 每个标签页多为独立渲染进程时）能给出多条会话，
但拿不到"哪个标签页、什么标题、什么网址"。

要精确到标签页，业界唯一可行的落地方式就是 **浏览器扩展 + 本地程序通信**，本项目实现：

```
浏览器扩展 (Manifest V3)                AudioBuddy 本体
chrome.tabs.query({})                   ┌──────────────────────┐
  ├─ 读取 每个标签页 audible/muted       │  WebSocket 服务端      │
  └─ ── ws://127.0.0.1:8765 ──────────▶ │  （仅监听本机回环）     │
       hello + tabs 上报                 │  合并进会话列表          │
       ◀── {"type":"cmd","action":...} ──│  反向下发操作           │
           mute/unmute/close/focus       └──────────────────────┘
```

- 上报：标签页标题、网址、`audible`、`muted`、是否活动页（250ms 防抖）。
- 下发：`chrome.tabs.update({muted})` / `chrome.tabs.remove` / 切到前台。
- 服务 worker 保活：服务端 20s 心跳 + `chrome.alarms` 每分钟自检重连。
- 安全：只监听 `127.0.0.1`；连接必须携带 token（与 `%APPDATA%\AudioBuddy\config.json`
  的 `bridge_token` 一致）；工具只把操作发给**通过握手验证的扩展连接**。
- 扩展装好后，浏览器分组下会出现"标签页"子行，可直接静音 / 关闭单个标签页。

### 4. 关键限制（无法绕过，已在界面"说明"里写明）

| 限制 | 原因 | 本工具的替代方案 |
| --- | --- | --- |
| 不能"销毁"某个音频会话 | Windows 没有公开的 CloseSession API | "关闭声音" = 会话静音 + 音量归零；要彻底停声用"结束进程"或扩展的"关闭标签页" |
| 原生会话拿不到标签页 | API 只有 PID | 安装配套浏览器扩展（见 `extension/INSTALL.md`） |
| 结束管理员进程会失败 | 普通权限无法操作提升进程 | 以管理员身份运行本工具（状态栏会显示当前权限） |
| 极短的提示音可能漏报 | 峰值靠轮询采样 | 把刷新间隔调到 0.5 秒 |
| 同一程序多条会话 | 每个输出设备 / 每个进程一条 | 已自动按"逻辑会话"合并；分组内可看到每条会话 |

---

## 三、项目结构

```
AudioBuddy/
├─ run.py                  # 源码运行入口
├─ build.bat               # 一键打包
├─ requirements.txt
├─ icon.ico
├─ audiobuddy\
│  ├─ app.py               # 装配层：单实例 / DPI / 托盘 / 日志 / 主循环
│  ├─ ui.py                # 控制面板（tkinter/ttk 深色主题）
│  ├─ theme.py             # 颜色令牌与 ttk 样式
│  ├─ sessions.py          # 音频服务线程：枚举 / 聚合 / 命令执行
│  ├─ models.py            # UI 与后台之间的数据模型
│  ├─ wasapi.py            # Core Audio COM 绑定（可单独自检：python -m audiobuddy.wasapi）
│  ├─ procinfo.py          # 进程 / 窗口标题 / 权限 / 浏览器识别
│  ├─ bridge.py            # 浏览器扩展 WebSocket 服务端
│  ├─ tray.py              # 系统托盘（pystray + Pillow 动态绘制图标）
│  └─ config.py            # %APPDATA%\AudioBuddy\config.json
├─ extension\              # 浏览器扩展（加载已解压扩展程序选这个目录）
│  ├─ manifest.json
│  ├─ background.js        # 上报标签页 / 执行下发命令
│  └─ INSTALL.md           # 安装指南
├─ tests\
│  ├─ test_headless.py     # 无界面冒烟测试
│  ├─ make_sound.py        # 制造一个测试声源（循环 Beep）
│  └─ serve_tone.py        # 本地 HTTP 自动播放页（模拟网页出声）
└─ dist\AudioBuddy\AudioBuddy.exe   # 打包产物（运行 build.bat 生成，不随仓库提交）
```

运行时数据（配置 / 错误日志）：`%APPDATA%\AudioBuddy\`

---

## 四、运行方式

### 方式 A：直接运行打包版（推荐）

先运行 `build.bat` 生成 `dist\AudioBuddy\AudioBuddy.exe`（见下文"打包"），
之后双击该 exe 即可。

建议右键 → 发送到桌面快捷方式；想要开机自启，把快捷方式放进
`shell:startup`（Win+R 输入）。

### 方式 B：源码运行（需要 Python 3.10+）

```powershell
cd AudioBuddy
python -m pip install -r requirements.txt
python run.py
```

自检命令：

```powershell
python -m audiobuddy.wasapi      # 直接打印当前所有音频会话（排查问题的第一步）
python tests\test_headless.py 5  # 后台服务跑 5 秒，无界面
```

### 打包

```powershell
cd AudioBuddy
build.bat          # 产出 dist\AudioBuddy\AudioBuddy.exe
```

等价命令（build.bat 的内容）：

```powershell
python -m PyInstaller --noconfirm --clean --windowed --onedir `
  --name AudioBuddy --icon icon.ico `
  --hidden-import comtypes.stream --hidden-import pystray._win32 `
  --collect-submodules websockets run.py
```

---

## 五、权限说明

| 操作 | 需要管理员吗 |
| --- | --- |
| 枚举会话 / 看音量 / 看峰值 | ❌ 不需要 |
| 静音 / 取消静音 / 关闭声音（本用户启动的程序） | ❌ 不需要 |
| 结束本用户启动的进程 | ❌ 不需要 |
| 读写**管理员身份运行**的程序的会话 / 结束它 | ✅ 需要，请右键"以管理员身份运行" |
| 浏览器标签页识别 | ❌ 不需要（扩展与本体都是普通权限） |

本工具**从不修改系统总音量、从不修改其它用户的会话**；退出时也不会残留任何音频设置
（可选开启"退出时恢复本工具的静音"，见配置）。

---

## 六、配置项（%APPDATA%\AudioBuddy\config.json）

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `interval` | 1.5 | 自动刷新间隔（秒），0.5 ~ 10 |
| `auto_refresh` | true | 关掉后只在手动刷新时重画 |
| `show_quiet` | true | 是否显示"有音频会话但没在响"的程序 |
| `show_system` | true | 是否显示"系统声音"条目 |
| `minimize_to_tray` | true | 关闭按钮 → 隐藏到托盘（false = 直接退出） |
| `restore_mutes_on_exit` | false | 退出时把"本工具静音的会话"全部恢复 |
| `start_minimized` | false | 启动即藏进托盘 |
| `bridge_port` | 8765 | 扩展桥接端口（改了要同步改扩展 background.js 的 PORT） |
| `bridge_token` | audiobuddy-local | 桥接令牌（改了要同步改扩展 background.js 的 TOKEN） |
| `notify_on_new_sound` | false | 预留：有新声源时托盘气泡提示 |

改完保存后重启工具生效。

---

## 七、已知限制与排错

**排错第一步**：命令行跑 `python -m audiobuddy.wasapi`（源码环境）——
如果这里都看不到会话，说明是系统/驱动层问题，与本工具无关。

| 现象 | 处理 |
| --- | --- |
| 面板空白的、什么都没有 | 检查"自动刷新"是否被关掉；点"立即刷新"；确认没有禁用音频设备（`mmsys.cpl`） |
| 程序在响但列表里没有 | 它在往**别的输出设备**播？工具会枚举所有活动设备；若设备是"独占模式"（ASIO/WASAPI 独占），Windows 层面就不存在会话，无解 |
| 电平条一直是空但程序明明在响 | 该程序用的是独占/低层 API（如某些 ASIO 输出、声卡驱动直通），Windows 看不到它的会话 |
| 静音后程序自己又把声音打开了 | 程序主动调用了音量接口，这是正常现象，再点一次静音即可 |
| "结束进程"失败，提示权限不足 | 目标是管理员进程；右键 AudioBuddy → 以管理员身份运行 |
| 托盘图标不见了 | `explorer.exe` 重启过；从开始菜单再启动一次即可（单实例机制会唤醒原面板） |
| 扩展一直"未连接" | 见 `extension/INSTALL.md` 的常见问题表；先确认 AudioBuddy 在运行 |
| 双击某个程序把它误静音 | 双击 = 静音是刻意设计；取消静音请点"取消静音"按钮或右键 |
| 报错弹不出来 / 界面闪退 | 看 `%APPDATA%\AudioBuddy\error.log`，里面是完整堆栈 |

**其它说明**

- 会话状态里的"○ 静默"表示该程序有音频会话但此刻没出声 —— 保留它是因为"刚刚响过"
  和"随时会响"的程序通常正是你要找的。可以在配置里关掉 `show_quiet`。
- "最近发声"最长只保留本工具运行期间的记忆（重启后清零）。
- 界面为深色主题；ttk 原生控件在暗色下的兼容性以 clam 主题为准，Windows 11 上测试通过。
- 标签页级识别依赖浏览器扩展，浏览器未运行时该功能自动隐藏，不影响其它功能。

---

## 八、隐私与安全

- 不联网、不上传任何数据；唯一对外监听是 `127.0.0.1:8765`（可关）。
- 扩展上报的数据（标签页标题 / 网址 / 声音状态）只存在于本机内存里，不落盘。
- "结束进程 / 关闭标签页"这类破坏性操作全部有二次确认，且明确列出影响对象。

---

## 九、开源协议

本项目代码以 [MIT License](LICENSE) 开源，版权归 yuqilei 所有。
