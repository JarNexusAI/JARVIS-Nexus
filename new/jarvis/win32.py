"""Typed Win32 API declarations.

ctypes assumes 32-bit int arguments for undeclared functions. HWND and LPARAM are
pointer-sized on 64-bit Windows, so every desktop/window call must declare its
argtypes/restype before it is used.
"""
from __future__ import annotations

import ctypes
import os

HWND = ctypes.c_void_p
HANDLE = ctypes.c_void_p
DWORD = ctypes.c_ulong
UINT = ctypes.c_uint
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
BOOL = ctypes.c_int


def configure_user32(user=None):
    if user is None:
        if os.name != "nt":
            return None
        user = ctypes.windll.user32
    signatures = {
        "IsWindow": ([HWND], BOOL),
        "IsWindowVisible": ([HWND], BOOL),
        "ShowWindow": ([HWND, ctypes.c_int], BOOL),
        "BringWindowToTop": ([HWND], BOOL),
        "GetForegroundWindow": ([], HWND),
        "AllowSetForegroundWindow": ([DWORD], BOOL),
        "SetForegroundWindow": ([HWND], BOOL),
        "SetActiveWindow": ([HWND], HWND),
        "GetWindowThreadProcessId": ([HWND, ctypes.POINTER(DWORD)], DWORD),
        "GetWindowTextLengthW": ([HWND], ctypes.c_int),
        "GetWindowTextW": ([HWND, ctypes.POINTER(ctypes.c_wchar), ctypes.c_int], ctypes.c_int),
        "AttachThreadInput": ([DWORD, DWORD, BOOL], BOOL),
        "keybd_event": ([ctypes.c_ubyte, ctypes.c_ubyte, DWORD, WPARAM], None),
        "PostMessageW": ([HWND, UINT, WPARAM, LPARAM], BOOL),
        "GetWindowLongW": ([HWND, ctypes.c_int], ctypes.c_long),
        "GetWindow": ([HWND, UINT], HWND),
        "GetClassNameW": ([HWND, ctypes.POINTER(ctypes.c_wchar), ctypes.c_int], ctypes.c_int),
        "GetWindowRect": ([HWND, ctypes.c_void_p], BOOL),
        "SetWindowPos": ([HWND, HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, UINT], BOOL),
        "SetFocus": ([HWND], HWND),
        "MessageBoxW": ([HWND, ctypes.c_wchar_p, ctypes.c_wchar_p, UINT], ctypes.c_int),
        "IsIconic": ([HWND], BOOL),
        "GetParent": ([HWND], HWND),
        "SetWindowLongW": ([HWND, ctypes.c_int, ctypes.c_long], ctypes.c_long),
        "SetWindowRgn": ([HWND, HANDLE, BOOL], ctypes.c_int),
    }
    for name, (args, result) in signatures.items():
        fn = getattr(user, name, None)
        if fn is None:
            continue
        try:
            fn.argtypes = args
            fn.restype = result
        except (AttributeError, TypeError):
            pass
    return user


def configure_kernel32(kernel=None):
    if kernel is None:
        if os.name != "nt":
            return None
        kernel = ctypes.windll.kernel32
    signatures = {
        "GetCurrentThreadId": ([], DWORD),
        "OpenProcess": ([DWORD, BOOL, DWORD], HANDLE),
        "QueryFullProcessImageNameW": ([HANDLE, DWORD, ctypes.POINTER(ctypes.c_wchar), ctypes.POINTER(DWORD)], BOOL),
        "CloseHandle": ([HANDLE], BOOL),
        "GetExitCodeProcess": ([HANDLE, ctypes.POINTER(DWORD)], BOOL),
        "GetSystemPowerStatus": ([ctypes.c_void_p], BOOL),
        "GlobalMemoryStatusEx": ([ctypes.c_void_p], BOOL),
        "GetSystemTimes": ([ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p], BOOL),
        "GetTickCount64": ([], ctypes.c_ulonglong),
        "GetLogicalDrives": ([], DWORD),
        "GetDriveTypeW": ([ctypes.c_wchar_p], UINT),
    }
    for name, (args, result) in signatures.items():
        fn = getattr(kernel, name, None)
        if fn is None:
            continue
        try:
            fn.argtypes = args
            fn.restype = result
        except (AttributeError, TypeError):
            pass
    return kernel
