"""
Core Audio / WASAPI 音频会话枚举（comtypes 手写绑定，不依赖 pycaw）。

只用 Windows 原生 COM 接口：
    IMMDeviceEnumerator -> IMMDevice -> IAudioSessionManager2
        -> IAudioSessionEnumerator -> IAudioSessionControl2  (PID / 会话标识)
                                   -> ISimpleAudioVolume     (音量 / 静音)
                                   -> IAudioMeterInformation (实时峰值)

线程模型：COM 对象**只在创建它的线程**内使用（单线程公寓 STA 语义）。
audiobuddy.sessions 用一个专用工作线程完成全部枚举与操作，UI 线程只读快照，
不直接碰 COM。comtypes 在 import 时已把主线程初始化为 STA，因此工作线程
自己调用 com_initialize() 建立属于它的公寓。

单独自检：
    python -m audiobuddy.wasapi
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import POINTER
from dataclasses import dataclass, field

import comtypes
from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

# ---------------------------------------------------------------- 基础类型

DWORD = ctypes.c_ulong
UINT = ctypes.c_uint
INT = ctypes.c_int
BOOL = ctypes.c_int
FLOAT = ctypes.c_float
LPWSTR = ctypes.c_wchar_p

_ole32 = ctypes.WinDLL("ole32")
_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
_ole32.CoTaskMemFree.restype = None

CLSID_MMDeviceEnumerator = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
CLSCTX_ALL = 23

# EDataFlow
E_RENDER = 0
E_CAPTURE = 1
# ERole
E_CONSOLE = 0
E_MULTIMEDIA = 1
# DEVICE_STATE
DEVICE_STATE_ACTIVE = 0x1

# AudioSessionState
STATE_INACTIVE = 0
STATE_ACTIVE = 1
STATE_EXPIRED = 2

STATE_NAMES = {0: "未发声", 1: "发声/会话中", 2: "已结束"}

_RPC_E_CHANGED_MODE = -2147417850


def com_initialize() -> bool:
    """在当前线程建立 COM 公寓。

    返回 True 表示由本函数初始化，线程退出前应当 com_uninitialize()；
    返回 False 表示该线程已有公寓（例如主线程被 comtypes 初始化过 STA），
    无需也不能重复反初始化。
    """
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_APARTMENTTHREADED)
        return True
    except OSError as exc:
        if getattr(exc, "winerror", None) == _RPC_E_CHANGED_MODE:
            # 线程已在别的公寓模式里，沿用即可（同线程内自洽）
            return False
        raise


def com_uninitialize() -> None:
    try:
        comtypes.CoUninitialize()
    except Exception:
        pass


def _free_str(ptr_addr: int | None) -> str:
    """读取 COM 返回的 LPWSTR 并释放，避免每次轮询泄漏内存。"""
    if not ptr_addr:
        return ""
    try:
        return ctypes.wstring_at(ptr_addr)
    except Exception:
        return ""
    finally:
        _ole32.CoTaskMemFree(ctypes.c_void_p(ptr_addr))


# ---------------------------------------------------------------- 接口定义


class IMMDevice(IUnknown):
    _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
    _methods_ = [
        COMMETHOD(
            [], HRESULT, "Activate",
            (["in"], POINTER(GUID), "iid"),
            (["in"], DWORD, "dwClsCtx"),
            (["in"], POINTER(INT), "pActivationParams"),
            (["out"], POINTER(POINTER(IUnknown)), "ppInterface"),
        ),
        COMMETHOD(
            [], HRESULT, "OpenPropertyStore",
            (["in"], DWORD, "stgmAccess"),
            (["out"], POINTER(POINTER(IUnknown)), "ppProperties"),
        ),
        # ppstrId 用 c_void_p 承接，手动 CoTaskMemFree
        COMMETHOD([], HRESULT, "GetId", (["in"], POINTER(ctypes.c_void_p), "ppstrId")),
        COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(DWORD), "pdwState")),
    ]


class IMMDeviceCollection(IUnknown):
    _iid_ = GUID("{0BD7A1BE-7A1A-44DB-8397-CC5392387B5E}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(UINT), "pcDevices")),
        COMMETHOD(
            [], HRESULT, "Item",
            (["in"], UINT, "nDevice"),
            (["out"], POINTER(POINTER(IMMDevice)), "ppDevice"),
        ),
    ]


class IMMDeviceEnumerator(IUnknown):
    _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _methods_ = [
        COMMETHOD(
            [], HRESULT, "EnumAudioEndpoints",
            (["in"], INT, "dataFlow"),
            (["in"], DWORD, "dwStateMask"),
            (["out"], POINTER(POINTER(IMMDeviceCollection)), "ppDevices"),
        ),
        COMMETHOD(
            [], HRESULT, "GetDefaultAudioEndpoint",
            (["in"], INT, "dataFlow"),
            (["in"], INT, "role"),
            (["out"], POINTER(POINTER(IMMDevice)), "ppEndpoint"),
        ),
        COMMETHOD(
            [], HRESULT, "GetDevice",
            (["in"], LPWSTR, "pwstrId"),
            (["out"], POINTER(POINTER(IMMDevice)), "ppDevice"),
        ),
        COMMETHOD([], HRESULT, "RegisterEndpointNotificationCallback",
                  (["in"], POINTER(IUnknown), "pClient")),
        COMMETHOD([], HRESULT, "UnregisterEndpointNotificationCallback",
                  (["in"], POINTER(IUnknown), "pClient")),
    ]


class IAudioSessionEnumerator(IUnknown):
    _iid_ = GUID("{E2F5BB11-0570-40CA-ACDD-3AA01277DEE8}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(INT), "SessionCount")),
        COMMETHOD(
            [], HRESULT, "GetSession",
            (["in"], INT, "SessionIndex"),
            (["out"], POINTER(POINTER(IUnknown)), "Session"),
        ),
    ]


class IAudioSessionManager2(IUnknown):
    _iid_ = GUID("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetAudioSessionControl",
                  (["in"], POINTER(GUID), "AudioSessionGuid"),
                  (["in"], DWORD, "StreamFlags"),
                  (["out"], POINTER(POINTER(IUnknown)), "SessionControl")),
        COMMETHOD([], HRESULT, "GetSimpleAudioVolume",
                  (["in"], POINTER(GUID), "AudioSessionGuid"),
                  (["in"], DWORD, "StreamFlags"),
                  (["out"], POINTER(POINTER(IUnknown)), "AudioVolume")),
        COMMETHOD([], HRESULT, "GetSessionEnumerator",
                  (["out"], POINTER(POINTER(IAudioSessionEnumerator)), "SessionEnum")),
        COMMETHOD([], HRESULT, "RegisterSessionNotification",
                  (["in"], POINTER(IUnknown), "SessionNotification")),
        COMMETHOD([], HRESULT, "UnregisterSessionNotification",
                  (["in"], POINTER(IUnknown), "SessionNotification")),
        COMMETHOD([], HRESULT, "RegisterDuckNotification",
                  (["in"], LPWSTR, "sessionID"), (["in"], POINTER(IUnknown), "duckNotification")),
        COMMETHOD([], HRESULT, "UnregisterDuckNotification",
                  (["in"], POINTER(IUnknown), "duckNotification")),
    ]


class IAudioSessionControl(IUnknown):
    _iid_ = GUID("{F4B1A599-7266-4319-A8CA-E70ACB11E8CD}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(INT), "pRetVal")),
        COMMETHOD([], HRESULT, "GetDisplayName", (["in"], POINTER(ctypes.c_void_p), "pRetVal")),
        COMMETHOD([], HRESULT, "SetDisplayName",
                  (["in"], LPWSTR, "v"),
                  (["in"], POINTER(GUID), "pGuid"),
                  (["out"], POINTER(GUID), "pRetVal")),
        COMMETHOD([], HRESULT, "GetIconPath", (["in"], POINTER(ctypes.c_void_p), "pRetVal")),
        COMMETHOD([], HRESULT, "SetIconPath",
                  (["in"], LPWSTR, "v"),
                  (["in"], POINTER(GUID), "pGuid"),
                  (["out"], POINTER(GUID), "pRetVal")),
        COMMETHOD([], HRESULT, "GetGroupingParam", (["out"], POINTER(GUID), "pRetVal")),
        COMMETHOD([], HRESULT, "SetGroupingParam",
                  (["in"], POINTER(GUID), "Override"),
                  (["in"], POINTER(GUID), "pGuid"),
                  (["out"], POINTER(GUID), "pRetVal")),
        COMMETHOD([], HRESULT, "RegisterAudioSessionNotification",
                  (["in"], POINTER(IUnknown), "pNotify")),
        COMMETHOD([], HRESULT, "UnregisterAudioSessionNotification",
                  (["in"], POINTER(IUnknown), "pNotify")),
    ]


class IAudioSessionControl2(IUnknown):
    _iid_ = GUID("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
    _methods_ = [
        # 继承的 9 个方法必须占位，否则 vtable 偏移错位
        COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(INT), "pRetVal")),
        COMMETHOD([], HRESULT, "_GetDisplayName", (["in"], POINTER(ctypes.c_void_p), "p")),
        COMMETHOD([], HRESULT, "_SetDisplayName",
                  (["in"], LPWSTR, "v"), (["in"], POINTER(GUID), "g"),
                  (["out"], POINTER(GUID), "r")),
        COMMETHOD([], HRESULT, "_GetIconPath", (["in"], POINTER(ctypes.c_void_p), "p")),
        COMMETHOD([], HRESULT, "_SetIconPath",
                  (["in"], LPWSTR, "v"), (["in"], POINTER(GUID), "g"),
                  (["out"], POINTER(GUID), "r")),
        COMMETHOD([], HRESULT, "_GetGroupingParam", (["out"], POINTER(GUID), "r")),
        COMMETHOD([], HRESULT, "_SetGroupingParam",
                  (["in"], POINTER(GUID), "o"), (["in"], POINTER(GUID), "g"),
                  (["out"], POINTER(GUID), "r")),
        COMMETHOD([], HRESULT, "_RegisterAudioSessionNotification",
                  (["in"], POINTER(IUnknown), "p")),
        COMMETHOD([], HRESULT, "_UnregisterAudioSessionNotification",
                  (["in"], POINTER(IUnknown), "p")),
        # ---- IAudioSessionControl2 自有 ----
        COMMETHOD([], HRESULT, "GetSessionIdentifier",
                  (["in"], POINTER(ctypes.c_void_p), "pRetVal")),
        COMMETHOD([], HRESULT, "GetSessionInstanceIdentifier",
                  (["in"], POINTER(ctypes.c_void_p), "pRetVal")),
        COMMETHOD([], HRESULT, "GetProcessId", (["out"], POINTER(DWORD), "pRetVal")),
        COMMETHOD([], HRESULT, "IsSystemSoundsSession"),
        COMMETHOD([], HRESULT, "SetDuckingPreference", (["in"], BOOL, "optOut")),
    ]


class ISimpleAudioVolume(IUnknown):
    _iid_ = GUID("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")
    _methods_ = [
        COMMETHOD([], HRESULT, "SetMasterVolume",
                  (["in"], FLOAT, "fLevel"),
                  (["in"], POINTER(GUID), "EventContext")),
        COMMETHOD([], HRESULT, "GetMasterVolume", (["out"], POINTER(FLOAT), "pfLevel")),
        COMMETHOD([], HRESULT, "SetMute",
                  (["in"], BOOL, "bMute"),
                  (["in"], POINTER(GUID), "EventContext")),
        COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(BOOL), "pbMute")),
    ]


class IAudioMeterInformation(IUnknown):
    _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetPeakValue", (["out"], POINTER(FLOAT), "pfPeak")),
        COMMETHOD([], HRESULT, "GetMeteringChannelCount", (["out"], POINTER(UINT), "pnChannelCount")),
        COMMETHOD([], HRESULT, "GetChannelsPeakValues",
                  (["in"], UINT, "u32ChannelCount"),
                  (["out"], POINTER(FLOAT), "afPeakValues")),
        COMMETHOD([], HRESULT, "QueryHardwareSupport",
                  (["out"], POINTER(DWORD), "pdwHardwareSupportMask")),
    ]


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", DWORD)]


class IPropertyStore(IUnknown):
    _iid_ = GUID("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(DWORD), "cProps")),
        COMMETHOD([], HRESULT, "GetAt",
                  (["in"], DWORD, "iProp"), (["in"], ctypes.c_void_p, "pkey")),
        COMMETHOD([], HRESULT, "GetValue",
                  (["in"], ctypes.c_void_p, "key"), (["in"], ctypes.c_void_p, "pv")),
        COMMETHOD([], HRESULT, "SetValue",
                  (["in"], ctypes.c_void_p, "key"), (["in"], ctypes.c_void_p, "pv")),
        COMMETHOD([], HRESULT, "Commit"),
    ]


# PKEY_Device_FriendlyName = {a45c254e-df1c-4efd-8020-67d146a850e0}, 14
_PKEY_DEVICE_FRIENDLYNAME = PROPERTYKEY(
    GUID("{a45c254e-df1c-4efd-8020-67d146a850e0}"), 14
)
_VT_LPWSTR = 31

_ole32.PropVariantClear.argtypes = [ctypes.c_void_p]
_ole32.PropVariantClear.restype = HRESULT
_shlwapi = ctypes.WinDLL("shlwapi")


def _device_friendly_name(dev: "IMMDevice") -> str:
    """通过 IPropertyStore 取设备友好名，例如 "扬声器 (Realtek(R) Audio)"。"""
    try:
        store = dev.OpenPropertyStore(0)  # STGM_READ
        store = store.QueryInterface(IPropertyStore)
    except Exception:
        return ""
    buf = ctypes.create_string_buffer(32)
    try:
        store.GetValue(ctypes.addressof(_PKEY_DEVICE_FRIENDLYNAME), ctypes.addressof(buf))
        vt = ctypes.c_ushort.from_buffer(buf).value
        if vt != _VT_LPWSTR:
            return ""
        addr = ctypes.c_void_p.from_buffer(buf, 8).value
        return ctypes.wstring_at(addr) if addr else ""
    except Exception:
        return ""
    finally:
        try:
            _ole32.PropVariantClear(ctypes.addressof(buf))
        except Exception:
            pass


def _resolve_indirect(text: str) -> str:
    """把 "@%SystemRoot%\\System32\\AudioSrv.Dll,-202" 解析成 "系统声音"。"""
    if not text or not text.startswith("@"):
        return text
    out = ctypes.create_unicode_buffer(512)
    try:
        if _shlwapi.SHLoadIndirectString(text, out, len(out), None) == 0:
            return out.value
    except Exception:
        pass
    return text


# ---------------------------------------------------------------- 数据模型

# 峰值门限：线性幅值 0.0008 ≈ -62 dBFS，低于此视为无声
PEAK_SILENCE = 0.0008


@dataclass
class RawSession:
    """一次枚举得到的原始会话快照（不含进程/窗口信息）。"""

    instance_id: str
    session_id: str
    pid: int
    state: int
    display_name: str
    muted: bool
    volume: float
    peak: float
    is_system_sounds: bool
    device_key: str
    device_name: str = ""
    handle: object = field(default=None, repr=False)  # (ctrl2, volume, meter)

    @property
    def audible(self) -> bool:
        return self.state == STATE_ACTIVE and self.peak > PEAK_SILENCE

    @property
    def state_name(self) -> str:
        return STATE_NAMES.get(self.state, f"未知({self.state})")


# ---------------------------------------------------------------- 核心类


class CoreAudio:
    """WASAPI 会话读取器。所有方法应在已 CoInitializeEx(MTA) 的线程中调用。"""

    def __init__(self) -> None:
        self._enumerator = None
        self._name_cache: dict[str, str] = {}
        self._build_enumerator()

    # -- 设备 ------------------------------------------------------------

    def _build_enumerator(self) -> None:
        self._enumerator = comtypes.CoCreateInstance(
            CLSID_MMDeviceEnumerator,
            interface=IMMDeviceEnumerator,
            clsctx=CLSCTX_ALL,
        )

    def default_device_key(self) -> str:
        try:
            dev = self._enumerator.GetDefaultAudioEndpoint(E_RENDER, E_MULTIMEDIA)
            buf = ctypes.c_void_p()
            dev.GetId(ctypes.pointer(buf))
            return _free_str(buf.value)
        except Exception:
            return ""

    def _devices(self) -> list[tuple[str, str, IMMDevice]]:
        """返回 [(device_key, friendly_name, IMMDevice)]，只取活动中的播放设备。"""
        if self._enumerator is None:
            self._build_enumerator()
        try:
            coll = self._enumerator.EnumAudioEndpoints(E_RENDER, DEVICE_STATE_ACTIVE)
        except Exception:
            # 设备热插拔后 enumerator 可能失效，重建一次
            self._build_enumerator()
            coll = self._enumerator.EnumAudioEndpoints(E_RENDER, DEVICE_STATE_ACTIVE)

        out: list[tuple[str, str, IMMDevice]] = []
        try:
            count = coll.GetCount()
        except Exception:
            count = 0
        for i in range(count):
            try:
                dev = coll.Item(i)
                buf = ctypes.c_void_p()
                dev.GetId(ctypes.pointer(buf))
                dev_id = _free_str(buf.value)
            except Exception:
                continue
            key = dev_id or f"dev{i}"
            name = self._name_cache.get(key)
            if not name:
                name = _device_friendly_name(dev) or key.rsplit(".", 1)[-1]
                self._name_cache[key] = name
            out.append((key, name, dev))

        if not out:
            # 极端情况：没有任何活动设备，退回默认设备
            try:
                dev = self._enumerator.GetDefaultAudioEndpoint(E_RENDER, E_MULTIMEDIA)
                out.append(("default", "默认播放设备", dev))
            except Exception:
                pass
        return out

    def device_names(self) -> list[tuple[str, str]]:
        return [(k, n) for k, n, _ in self._devices()]

    # -- 会话枚举 --------------------------------------------------------

    def _sessions_of(self, dev: IMMDevice, device_key: str, device_name: str) -> list[RawSession]:
        try:
            mgr_raw = dev.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None)
            mgr = mgr_raw.QueryInterface(IAudioSessionManager2)
        except Exception:
            return []

        try:
            enum = mgr.GetSessionEnumerator()
        except Exception:
            return []

        result: list[RawSession] = []
        try:
            total = enum.GetCount()
        except Exception:
            return []

        for i in range(total):
            ctrl = volume = meter = None
            try:
                ctrl = enum.GetSession(i).QueryInterface(IAudioSessionControl2)
                volume = ctrl.QueryInterface(ISimpleAudioVolume)
                try:
                    meter = ctrl.QueryInterface(IAudioMeterInformation)
                except Exception:
                    meter = None

                pid = int(ctrl.GetProcessId())
                state = int(ctrl._GetState_impl())
                muted = bool(volume.GetMute())
                vol = float(volume.GetMasterVolume())
                peak = 0.0
                if meter is not None:
                    try:
                        peak = float(meter.GetPeakValue())
                    except Exception:
                        peak = 0.0

                inst_buf = ctypes.c_void_p()
                ctrl.GetSessionInstanceIdentifier(ctypes.pointer(inst_buf))
                instance_id = _free_str(inst_buf.value)

                sess_buf = ctypes.c_void_p()
                ctrl.GetSessionIdentifier(ctypes.pointer(sess_buf))
                session_id = _free_str(sess_buf.value)

                name_buf = ctypes.c_void_p()
                ctrl._GetDisplayName_impl(ctypes.pointer(name_buf))
                display = _resolve_indirect(_free_str(name_buf.value))

                try:
                    # IsSystemSoundsSession 是 HRESULT：S_OK(0)=是系统声音，S_FALSE(1)=不是
                    is_sys = ctrl.IsSystemSoundsSession() == 0
                except Exception:
                    is_sys = False

                result.append(
                    RawSession(
                        instance_id=instance_id or f"{device_key}:{pid}:{i}",
                        session_id=session_id,
                        pid=pid,
                        state=state,
                        display_name=display,
                        muted=muted,
                        volume=vol,
                        peak=peak,
                        is_system_sounds=is_sys,
                        device_key=device_key,
                        device_name=device_name,
                        handle=(ctrl, volume, meter),
                    )
                )
            except Exception:
                # 单个会话出错（进程刚退出等）不影响其它会话
                continue
        return result

    def sessions(self) -> list[RawSession]:
        """枚举全部活动播放设备上的全部音频会话（同一会话可能在多设备各有一份）。"""
        all_sessions: list[RawSession] = []
        for device_key, device_name, dev in self._devices():
            all_sessions.extend(self._sessions_of(dev, device_key, device_name))
        return all_sessions

    # -- 操作 ------------------------------------------------------------

    def _find(self, instance_id: str, device_key: str | None = None) -> RawSession | None:
        for s in self.sessions():
            if s.instance_id == instance_id and (device_key is None or s.device_key == device_key):
                return s
        return None

    def set_mute(self, instance_id: str, mute: bool, device_key: str | None = None) -> bool:
        s = self._find(instance_id, device_key)
        if not s:
            return False
        _ctrl, volume, _meter = s.handle
        volume.SetMute(int(bool(mute)), None)
        return True

    def set_volume(self, instance_id: str, level: float, device_key: str | None = None) -> bool:
        s = self._find(instance_id, device_key)
        if not s:
            return False
        _ctrl, volume, _meter = s.handle
        volume.SetMasterVolume(float(max(0.0, min(1.0, level))), None)
        return True

    def mute_volume(self, instance_id: str, level: float = 0.0,
                    device_key: str | None = None) -> bool:
        """Windows 没有"关闭会话"API，这里用 静音 + 音量归零 模拟。"""
        ok_m = self.set_mute(instance_id, True, device_key)
        ok_v = self.set_volume(instance_id, level, device_key)
        return ok_m or ok_v


# --- 因为 IAudioSessionControl2 里继承方法被重命名为 _xxx_impl，这里补两个转发 ---


def _ctrl_state(self) -> int:
    """IAudioSessionControl2 第 0 个槽位 = GetState。"""
    return self.GetState()


def _ctrl_display_name(self, buf_ptr) -> None:
    """IAudioSessionControl2 第 1 个槽位 = GetDisplayName。"""
    return self._GetDisplayName(buf_ptr)


IAudioSessionControl2._GetState_impl = _ctrl_state
IAudioSessionControl2._GetDisplayName_impl = _ctrl_display_name


# ---------------------------------------------------------------- 自检入口


def _main() -> int:
    owned = com_initialize()
    ca = CoreAudio()
    default = ca.default_device_key()
    print("播放设备：")
    for key, name in ca.device_names():
        print(f"  {'*' if key == default else ' '} {name}   ({key})")
    print()
    try:
        import psutil

        print(f"{'PID':>7}  {'进程':<22} {'状态':<12} {'静音':<5} {'音量':<5} {'峰值':<7} 会话名")
        print("-" * 105)
        for s in ca.sessions():
            try:
                pname = psutil.Process(s.pid).name() if s.pid else "(系统)"
            except Exception:
                pname = "?"
            print(
                f"{s.pid:>7}  {pname[:22]:<22} {s.state_name:<12} {str(s.muted):<5} "
                f"{s.volume:<5.2f} {s.peak:<7.4f} {s.display_name or '(无名)'}"
                + ("  << 有音频" if s.audible else "")
                + (f"  [{s.device_name}]" if s.device_name else "")
            )
    finally:
        if owned:
            com_uninitialize()
    return 0


if __name__ == "__main__":
    sys.exit(_main())