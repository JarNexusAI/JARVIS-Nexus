"""Transient hardware signal for an explicitly approved Windows desktop turn.

No hooks, suppression, device queries, key codes, text, positions or packet
payloads. SendInput/UIA synthetic events do not generate raw device input.
Any ambiguous device notification is treated as a reason to stop.
"""
import ctypes as c
from ctypes import wintypes as W

from .task_cancel import _monitor_failed


def monitor(guard):
    user = c.WinDLL("user32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    pointer = c.c_void_p
    uint = W.UINT
    intptr = c.c_ssize_t
    uintptr = c.c_size_t
    proc = c.WINFUNCTYPE(intptr, W.HWND, uint, uintptr, intptr)

    class Device(c.Structure):
        _fields_ = [("page", W.WORD), ("usage", W.WORD), ("flags", W.DWORD), ("hwnd", W.HWND)]

    class WindowClass(c.Structure):
        _fields_ = [("style", uint), ("callback", proc), ("cls", c.c_int), ("wnd", c.c_int),
                    ("module", pointer), ("icon", pointer), ("cursor", pointer), ("brush", pointer),
                    ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]

    def api(dll, name, result, *args):
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = result, args
        return fn

    query = api(user, "GetRegisteredRawInputDevices", uint, pointer, c.POINTER(uint), uint)
    register = api(user, "RegisterRawInputDevices", W.BOOL, pointer, uint, uint)
    default = api(user, "DefWindowProcW", intptr, W.HWND, uint, uintptr, intptr)
    create = api(user, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR,
                 W.DWORD, c.c_int, c.c_int, c.c_int, c.c_int, W.HWND, pointer, pointer, pointer)
    add = api(user, "RegisterClassW", W.WORD, pointer)
    remove = api(user, "UnregisterClassW", W.BOOL, W.LPCWSTR, pointer)
    destroy = api(user, "DestroyWindow", W.BOOL, W.HWND)
    timer = api(user, "SetTimer", uintptr, W.HWND, uintptr, uint, pointer)
    post = api(user, "PostMessageW", W.BOOL, W.HWND, uint, uintptr, intptr)
    get = api(user, "GetMessageW", W.BOOL, pointer, W.HWND, uint, uint)
    dispatch = api(user, "DispatchMessageW", intptr, pointer)
    module = api(kernel, "GetModuleHandleW", pointer, W.LPCWSTR)(None)
    size = c.sizeof(Device)

    def owners():
        n = uint()
        if query(None, c.byref(n), size) != 0 or n.value > 256:
            raise OSError("registration unavailable")
        if not n.value:
            return []
        devices = (Device * n.value)()
        if query(devices, c.byref(n), size) != len(devices):
            raise OSError("registration changed")
        return [d for d in devices if d.page == 1 and d.usage in (0, 2, 6)]

    @proc
    def callback(hwnd, msg, wparam, lparam):
        # WM_INPUT is sufficient. Do not call GetRawInputData, even for a header.
        if msg == 0xff:
            guard._input()
        return default(hwnd, msg, wparam, lparam)

    name = "JarvisActionSignal" + str(id(guard))
    wc = WindowClass(callback=callback, module=module, name=name)
    if guard._quit.is_set() or guard.event.is_set() or not module or not add(c.byref(wc)):
        return
    hwnd = None
    installed = False
    try:
        hwnd = create(0, name, "", 0, 0, 0, 0, 0, -3, None, module, None)
        if not hwnd or not timer(hwnd, 1, 15000, None) or owners():
            return
        if guard._quit.is_set() or guard.event.is_set():
            return
        # INPUTSINK only; no NOLEGACY, capture or keyboard suppression.
        devices = (Device * 2)(Device(1, 2, 0x100, hwnd), Device(1, 6, 0x100, hwnd))
        if not register(devices, 2, size):
            return
        installed = True
        guard._wake = lambda: post(hwnd, 0x8001, 0, 0)
        guard._running.set()
        guard._ready.set()
        msg = W.MSG()
        while not guard._quit.is_set() and not guard.event.is_set():
            if get(c.byref(msg), hwnd, 0, 0) <= 0 or msg.message in (0x113, 0x8001):
                break
            dispatch(c.byref(msg))
    finally:
        guard._running.clear()
        if not guard._quit.is_set():
            guard.event.set()
        guard._wake = None
        if installed:
            try:
                ours = [Device(1, d.usage, 1, None) for d in owners() if d.hwnd == hwnd]
                if ours and not register((Device * len(ours))(*ours), len(ours), size):
                    _monitor_failed.set()
                if len(ours) != 2:
                    _monitor_failed.set()
                    guard.event.set()
            except Exception:
                _monitor_failed.set()
                guard.event.set()
        if hwnd and not destroy(hwnd):
            _monitor_failed.set()
        if not remove(name, module):
            _monitor_failed.set()
