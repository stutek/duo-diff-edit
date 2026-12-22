"""Windows only: the app's own taskbar identity and raising the agent's window (plain ctypes, no packages)."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Any, Dict, List, Tuple

import protocol

SW_RESTORE = 9


def set_app_id(app_id: str) -> None:
    """Own taskbar button instead of one grouped under python.exe."""
    shell32 = ctypes.WinDLL("shell32")
    shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
    shell32.SetCurrentProcessExplicitAppUserModelID(app_id)


def visible_windows() -> List[Tuple[int, int, str]]:
    """(handle, pid, title) of every visible top-level window with a title, front to back."""
    user32 = ctypes.WinDLL("user32")
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    found: List[Tuple[int, int, str]] = []

    def _each(hwnd, _lparam):
        length = user32.GetWindowTextLengthW(hwnd)
        if length and user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title, length + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found.append((hwnd, pid.value, title.value))
        return True

    user32.EnumWindows(enum_proc(_each), 0)
    return found


def raise_agent_window(session: Dict[str, Any]) -> bool:
    """Bring the window that fits the session reference best to the front."""
    windows = visible_windows()
    best = protocol.best_window(session, [(pid, title) for _hwnd, pid, title in windows])
    if best is None:
        return False
    hwnd = windows[best][0]
    user32 = ctypes.WinDLL("user32")
    for fn in (user32.IsIconic, user32.SetForegroundWindow):
        fn.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    return bool(user32.SetForegroundWindow(hwnd))
