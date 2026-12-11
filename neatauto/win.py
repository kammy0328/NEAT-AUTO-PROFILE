"""Win32 조작 (ctypes). 창 찾기, 실제로 보이는 창 테두리, 커서를 되돌리는 클릭, 키 입력, 메시지 상자.

Windows 에서만 동작한다. 다른 OS 에서 import 해도 깨지지 않게 하고(테스트용), 호출하면 예외를 낸다.
"""
from __future__ import annotations

import ctypes
import os
import sys
import time
from dataclasses import dataclass

IS_WIN = sys.platform == "win32"

if IS_WIN:
    import ctypes.wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")
    try:
        shcore = ctypes.WinDLL("shcore")
    except OSError:
        shcore = None

    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                    ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                    ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]

    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
    user32.EnumChildWindows.argtypes = [wt.HWND, WNDENUMPROC, wt.LPARAM]
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND
    user32.IsHungAppWindow.argtypes = [wt.HWND]
    user32.IsWindow.argtypes = [wt.HWND]
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.GetForegroundWindow.restype = wt.HWND
    user32.BringWindowToTop.argtypes = [wt.HWND]
    user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
    user32.IsIconic.argtypes = [wt.HWND]
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    dwmapi.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]


def _need_win():
    if not IS_WIN:
        raise RuntimeError("Windows 전용 기능입니다")


# ---------------------------------------------------------------- DPI
def set_dpi_aware():
    """모든 좌표를 실제 픽셀로 맞춘다 (화면 캡처 · 클릭 · 창 위치가 같은 좌표계)."""
    if not IS_WIN:
        return
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        if shcore:
            shcore.SetProcessDpiAwareness(2)
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass


def window_dpi(hwnd) -> int:
    _need_win()
    try:
        user32.GetDpiForWindow.argtypes = [wt.HWND]
        d = user32.GetDpiForWindow(hwnd)
        if d:
            return int(d)
    except Exception:  # noqa: BLE001
        pass
    return 96


# ---------------------------------------------------------------- 창
@dataclass
class Win:
    hwnd: int
    title: str
    cls: str
    pid: int
    exe: str


_exe_cache: dict[int, str] = {}


def _exe_name(pid: int) -> str:
    if pid in _exe_cache:
        return _exe_cache[pid]
    name = ""
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if h:
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = wt.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                name = os.path.basename(buf.value).lower()
        finally:
            kernel32.CloseHandle(h)
    if len(_exe_cache) > 512:
        _exe_cache.clear()
    _exe_cache[pid] = name
    return name


def _text(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def _cls(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def list_windows(exe: str | None = None, visible_only: bool = True) -> list[Win]:
    """보이는 최상위 창 목록 (위에 있는 창부터). exe 를 주면 그 프로그램 창만."""
    _need_win()
    out: list[Win] = []
    exe = exe.lower() if exe else None

    def cb(hwnd, _):
        if visible_only and not user32.IsWindowVisible(hwnd):
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = _exe_name(pid.value)
        if exe and name != exe:
            return True
        out.append(Win(int(hwnd), _text(hwnd), _cls(hwnd), int(pid.value), name))
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def is_window(hwnd) -> bool:
    return bool(IS_WIN and hwnd and user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd))


def vis_rect(hwnd) -> tuple[int, int, int, int]:
    """그림자 · 리사이즈 여백을 뺀, 실제로 보이는 창 테두리 (x, y, w, h)."""
    _need_win()
    r = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def is_hung(hwnd) -> bool:
    return bool(IS_WIN and user32.IsHungAppWindow(hwnd))


def foreground(hwnd):
    """창을 맨 앞으로. 이미 앞이면 아무것도 안 한다."""
    _need_win()
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return
    cur = kernel32.GetCurrentThreadId()
    other = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    if other and other != cur:
        user32.AttachThreadInput(cur, other, True)
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if other and other != cur:
            user32.AttachThreadInput(cur, other, False)


def bring_to_front(hwnd) -> bool:
    """창을 확실히 맨 앞으로 (최소화면 복원). Windows 는 다른 프로그램이 쓰는 중이면 SetForegroundWindow 를
    막을 수 있어서, 잠깐 '항상 위'로 올렸다가 내리는 방법을 같이 쓴다. 이미 앞이면 아무것도 안 한다."""
    _need_win()
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                                 # SW_RESTORE
    if user32.GetForegroundWindow() == hwnd:
        return True
    flags = 0x0001 | 0x0002 | 0x0040                               # NOSIZE | NOMOVE | SHOWWINDOW
    user32.SetWindowPos(hwnd, wt.HWND(-1), 0, 0, 0, 0, flags)       # HWND_TOPMOST
    user32.SetWindowPos(hwnd, wt.HWND(-2), 0, 0, 0, 0, flags)       # HWND_NOTOPMOST (순서는 맨 위에 남음)
    foreground(hwnd)
    return user32.GetForegroundWindow() == hwnd


def is_foreground(hwnd) -> bool:
    return bool(IS_WIN and hwnd and user32.GetForegroundWindow() == hwnd)


def move_window(hwnd, x: int, y: int):
    _need_win()
    user32.SetWindowPos(hwnd, 0, int(x), int(y), 0, 0, 0x0001 | 0x0004 | 0x0010)  # NOSIZE|NOZORDER|NOACTIVATE


def exclude_from_capture(hwnd) -> bool:
    """이 창을 화면 캡처에서 빼기 (Windows 10 2004 이상). 오버레이 글자가 검색에 걸리지 않게."""
    if not IS_WIN:
        return False
    try:
        return bool(user32.SetWindowDisplayAffinity(hwnd, 0x11))
    except Exception:  # noqa: BLE001
        return False


def root_hwnd(child) -> int:
    return int(user32.GetAncestor(child, 2)) if IS_WIN else 0


def virtual_screen() -> tuple[int, int, int, int]:
    _need_win()
    gs = user32.GetSystemMetrics
    return gs(76), gs(77), gs(78), gs(79)


# ---------------------------------------------------------------- 입력
def _mouse(dx, dy, flags):
    i = INPUT()
    i.type = 0
    i.u.mi = MOUSEINPUT(dx, dy, 0, flags, 0, 0)
    return i


def click(x: int, y: int):
    """(x, y) 를 클릭하고 커서를 원래 자리로 되돌린다. 한 번의 SendInput 으로 순서가 섞이지 않게."""
    _need_win()
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    vx, vy, vw, vh = virtual_screen()

    def norm(px, py):
        return (round((px - vx) * 65535 / max(1, vw - 1)), round((py - vy) * 65535 / max(1, vh - 1)))

    ax, ay = norm(x, y)
    bx, by = norm(pt.x, pt.y)
    MOVE, DOWN, UP, ABS, VD = 0x0001, 0x0002, 0x0004, 0x8000, 0x4000
    seq = [_mouse(ax, ay, MOVE | ABS | VD), _mouse(ax, ay, DOWN | ABS | VD | MOVE),
           _mouse(ax, ay, UP | ABS | VD | MOVE), _mouse(bx, by, MOVE | ABS | VD)]
    arr = (INPUT * len(seq))(*seq)
    user32.SendInput(len(seq), arr, ctypes.sizeof(INPUT))


def key(vk: int, extended: bool = False):
    _need_win()
    f = 0x0001 if extended else 0
    down, up = INPUT(), INPUT()
    down.type = up.type = 1
    down.u.ki = KEYBDINPUT(vk, 0, f, 0, 0)
    up.u.ki = KEYBDINPUT(vk, 0, f | 0x0002, 0, 0)
    arr = (INPUT * 2)(down, up)
    user32.SendInput(2, arr, ctypes.sizeof(INPUT))


VK_DOWN = 0x28
VK_SHIFT, VK_CONTROL = 0x10, 0x11


def hotkey(mods: list[int], vk: int):
    """예: hotkey([VK_SHIFT], ord('S')) → Shift+S"""
    _need_win()
    seq = []
    for m in mods:
        i = INPUT(); i.type = 1; i.u.ki = KEYBDINPUT(m, 0, 0, 0, 0); seq.append(i)
    d = INPUT(); d.type = 1; d.u.ki = KEYBDINPUT(vk, 0, 0, 0, 0); seq.append(d)
    u = INPUT(); u.type = 1; u.u.ki = KEYBDINPUT(vk, 0, 0x0002, 0, 0); seq.append(u)
    for m in reversed(mods):
        i = INPUT(); i.type = 1; i.u.ki = KEYBDINPUT(m, 0, 0x0002, 0, 0); seq.append(i)
    arr = (INPUT * len(seq))(*seq)
    user32.SendInput(len(seq), arr, ctypes.sizeof(INPUT))


# ---------------------------------------------------------------- 메시지 상자 (#32770)
def dialog_parts(hwnd) -> tuple[str, list[int]]:
    """메시지 상자의 본문 글자와 버튼 핸들들."""
    _need_win()
    texts: list[str] = []
    buttons: list[int] = []

    def cb(h, _):
        c = _cls(h).lower()
        t = _text(h)
        if c == "button":
            buttons.append(int(h))
        elif t:
            texts.append(t)
        return True

    user32.EnumChildWindows(hwnd, WNDENUMPROC(cb), 0)
    return " ".join(" ".join(texts).split()), buttons


def press_button(btn_hwnd):
    _need_win()
    user32.PostMessageW(btn_hwnd, 0x00F5, 0, 0)  # BM_CLICK


def close_window(hwnd):
    _need_win()
    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE


def beep(kind: str = "alert"):
    if not IS_WIN:
        return
    try:
        import winsound
        if kind == "done":
            winsound.Beep(880, 150)
            winsound.Beep(1320, 200)
        else:
            for _ in range(3):
                winsound.Beep(1000, 180)
                time.sleep(0.08)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- 프로세스 (다빈치 재시작용)
if IS_WIN:
    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ULONG_PTR), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                    ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]


def process_ids(exe: str) -> list[int]:
    """이름이 exe 인 실행 중인 프로세스 (창이 없어도)."""
    _need_win()
    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wt.HANDLE(-1).value:
        return []
    out = []
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() == exe.lower():
                out.append(int(e.th32ProcessID))
            ok = kernel32.Process32NextW(snap, ctypes.byref(e))
    finally:
        kernel32.CloseHandle(snap)
    return out


def process_path(pid: int) -> str:
    _need_win()
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        return buf.value if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        kernel32.CloseHandle(h)


def terminate(pid: int) -> bool:
    _need_win()
    h = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if not h:
        return False
    try:
        return bool(kernel32.TerminateProcess(h, 1))
    finally:
        kernel32.CloseHandle(h)


def launch(path: str):
    import subprocess
    subprocess.Popen([path], cwd=os.path.dirname(path), close_fds=True,
                     creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | NEW_PROCESS_GROUP
