"""Windows multi-monitor discovery, window relocation and per-monitor screenshots."""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from pathlib import Path


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


def _user32():
    if os.name != "nt":
        raise RuntimeError("Управление несколькими мониторами доступно только в Windows.")
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetForegroundWindow.argtypes = []
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.IsIconic.argtypes = [wintypes.HWND]
    user.IsIconic.restype = wintypes.BOOL
    user.IsZoomed.argtypes = [wintypes.HWND]
    user.IsZoomed.restype = wintypes.BOOL
    user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user.ShowWindow.restype = wintypes.BOOL
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user.GetWindowRect.restype = wintypes.BOOL
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user.SetWindowPos.restype = wintypes.BOOL
    return user


def monitors() -> list[dict]:
    user = _user32()
    enum = user.EnumDisplayMonitors
    enum.argtypes = [wintypes.HDC, ctypes.POINTER(RECT), ctypes.c_void_p, wintypes.LPARAM]
    enum.restype = wintypes.BOOL
    get_info = user.GetMonitorInfoW
    get_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFOEXW)]
    get_info.restype = wintypes.BOOL
    items = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                       ctypes.POINTER(RECT), wintypes.LPARAM)

    def callback(handle, _dc, _rect, _data):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        if get_info(handle, ctypes.byref(info)):
            rc = info.rcMonitor
            work = info.rcWork
            items.append({"device": str(info.szDevice),
                          "left": int(rc.left), "top": int(rc.top),
                          "right": int(rc.right), "bottom": int(rc.bottom),
                          "work": (int(work.left), int(work.top), int(work.right), int(work.bottom)),
                          "primary": bool(info.dwFlags & 1)})
        return True

    cb = callback_type(callback)
    if not enum(None, None, cb, 0):
        error = ctypes.get_last_error()
        if not items:
            raise OSError(error, "EnumDisplayMonitors failed")
    items.sort(key=lambda m: (not m["primary"], m["left"], m["top"]))
    return items


def move_foreground_to(index: int, title_query: str | None = None) -> str:
    user = _user32()
    rows = monitors()
    index = int(index)
    if not 1 <= index <= len(rows):
        raise ValueError(f"Доступно мониторов: {len(rows)}. Укажите номер от 1 до {len(rows)}.")
    hwnd = user.GetForegroundWindow()
    if title_query:
        matches = []
        enum_windows = user.EnumWindows
        enum_windows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
        enum_windows.restype = wintypes.BOOL
        get_text_length = user.GetWindowTextLengthW
        get_text_length.argtypes = [wintypes.HWND]
        get_text_length.restype = ctypes.c_int
        get_text = user.GetWindowTextW
        get_text.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        get_text.restype = ctypes.c_int
        is_window_visible = user.IsWindowVisible
        is_window_visible.argtypes = [wintypes.HWND]
        is_window_visible.restype = wintypes.BOOL
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        wanted = str(title_query).lower()
        def collect(candidate, _lparam):
            if is_window_visible(candidate) and get_text_length(candidate) > 0:
                length = min(512, get_text_length(candidate) + 1)
                buffer = ctypes.create_unicode_buffer(length)
                get_text(candidate, buffer, length)
                title = buffer.value.strip()
                if wanted in title.lower():
                    matches.append((candidate, title))
            return True
        enum_windows(callback_type(collect), 0)
        matches = [row for row in matches if row[0]]
        if not matches:
            raise RuntimeError(f"Не нашёл открытое окно с названием «{title_query}».")
        # Prefer the foreground match, then the first visible match.
        hwnd = next((h for h, _ in matches if h == hwnd), matches[0][0])
    if not hwnd:
        raise RuntimeError("Не найдено активное окно Windows.")
    pid = wintypes.DWORD()
    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if int(pid.value) == os.getpid():
        raise RuntimeError("Сейчас активно окно JARVIS. Сначала выберите окно приложения, которое нужно переместить.")
    is_iconic = bool(user.IsIconic(hwnd))
    is_zoomed = bool(user.IsZoomed(hwnd))
    user.ShowWindow(hwnd, 9)  # SW_RESTORE
    rect = RECT()
    if not user.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError(ctypes.get_last_error(), "Не удалось получить размеры окна")
    width = max(320, int(rect.right - rect.left))
    height = max(240, int(rect.bottom - rect.top))
    monitor = rows[index - 1]
    left, top, right, bottom = monitor["work"]
    max_w, max_h = max(320, right-left), max(240, bottom-top)
    width, height = min(width, max_w), min(height, max_h)
    x = left + max(0, (max_w-width)//2)
    y = top + max(0, (max_h-height)//2)
    flags = 0x0004 | 0x0010  # SWP_NOZORDER | SWP_NOACTIVATE
    if not user.SetWindowPos(hwnd, None, x, y, width, height, flags):
        raise OSError(ctypes.get_last_error(), "Не удалось переместить окно")
    if is_zoomed:
        user.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
    elif is_iconic:
        user.ShowWindow(hwnd, 9)
    return f"Переместил активное окно на монитор {index} ({monitor['device']})."


def screenshot_monitor(index: int, folder: Path | None = None) -> Path:
    rows = monitors()
    index = int(index)
    if not 1 <= index <= len(rows):
        raise ValueError(f"Доступно мониторов: {len(rows)}. Укажите номер от 1 до {len(rows)}.")
    from PIL import ImageGrab
    monitor = rows[index - 1]
    target_dir = Path(folder or (Path.home() / "Pictures" / "JARVIS Screenshots"))
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = target_dir / f"monitor_{index}_{stamp}.png"
    image = ImageGrab.grab(bbox=(monitor["left"], monitor["top"], monitor["right"], monitor["bottom"]),
                           all_screens=True)
    image.save(path, format="PNG")
    return path
