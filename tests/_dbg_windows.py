import ctypes
from ctypes import wintypes as wt

import psutil

user32 = ctypes.WinDLL("user32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]

out = []
count = 0


def cb(hwnd, lparam):
    global count
    count += 1
    try:
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 2)
        user32.GetWindowTextW(hwnd, buf, length + 2)
        vis = bool(user32.IsWindowVisible(hwnd))
        owner = user32.GetWindow(hwnd, 4)
        if buf.value.strip():
            out.append((pid.value, vis, owner, buf.value))
    except Exception as exc:
        print("cb error", exc)
    return True


ok = user32.EnumWindows(WNDENUMPROC(cb), 0)
print("EnumWindows ok:", ok, "cbs:", count, "titled:", len(out))
for pid, vis, owner, title in out[:25]:
    try:
        name = psutil.Process(pid).name()
    except Exception:
        name = "?"
    print(f"  pid={pid:<7} vis={vis!s:<5} owner={bool(owner)!s:<5} {name:<24} {title[:50]}")
print("last error:", ctypes.get_last_error())