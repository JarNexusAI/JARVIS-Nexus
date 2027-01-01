"""One opt-in Windows vision-mode emergency shortcut: Ctrl+Alt+J only.

No keyboard hooks, raw-input listeners, foreground manipulation, key logging,
other global keys, or action authority. Registered only for the exact active
mode and own existing HWND; posts an exact-generation mode exit to Qt.
"""
from __future__ import annotations
from dataclasses import dataclass
import ctypes
from ctypes import wintypes as W
import itertools
import os
import weakref
from PySide6.QtCore import QObject,QAbstractNativeEventFilter,QThread,QTimer
from PySide6.QtWidgets import QApplication
from . import task_cancel

WM_HOTKEY=0x0312
MOD_ALT=0x0001
MOD_CONTROL=0x0002
MOD_NOREPEAT=0x4000
MODIFIERS=MOD_ALT|MOD_CONTROL
REGISTER_MODS=MODIFIERS|MOD_NOREPEAT
VK_J=0x4A
SHORTCUT="Ctrl+Alt+J"
# Never reuse IDs in this process, even after a failed registration. Delayed
# WM_HOTKEY from an old mode cannot match a later registration on the same HWND.
_IDS=itertools.count(0x4000)
_ID_MAX=0xBFFF

@dataclass(frozen=True)
class _Registration:
    hwnd:int
    identifier:int
    generation:int
    admission:int

class WinHotkeyBackend:
    """Only fixed register/unregister and owned HWND validation."""
    def __init__(self):
        if os.name!="nt":raise RuntimeError("unavailable")
        u=ctypes.WinDLL("user32",use_last_error=True)
        self._register=u.RegisterHotKey
        self._register.argtypes=[W.HWND,ctypes.c_int,W.UINT,W.UINT];self._register.restype=W.BOOL
        self._unregister=u.UnregisterHotKey
        self._unregister.argtypes=[W.HWND,ctypes.c_int];self._unregister.restype=W.BOOL
        self._is_window=u.IsWindow
        self._is_window.argtypes=[W.HWND];self._is_window.restype=W.BOOL
        self._pid=u.GetWindowThreadProcessId
        self._pid.argtypes=[W.HWND,ctypes.POINTER(W.DWORD)];self._pid.restype=W.DWORD

    def owner_handle(self,owner,*,visible_required):
        if visible_required and (not owner.isVisible() or owner.isMinimized()):return None
        handle=owner.windowHandle()
        if handle is None:return None # never create a new native window
        hwnd=int(handle.winId())
        if hwnd<=0 or not self._is_window(hwnd):return None
        pid=W.DWORD()
        if not self._pid(hwnd,ctypes.byref(pid)) or pid.value!=os.getpid():return None
        return hwnd

    def register(self,hwnd,identifier):
        ctypes.set_last_error(0)
        ok=self._register(hwnd,identifier,REGISTER_MODS,VK_J)
        if ok:return "registered"
        return "conflict" if ctypes.get_last_error()==1409 else "unavailable"

    def unregister(self,hwnd,identifier):
        ctypes.set_last_error(0)
        ok=self._unregister(hwnd,identifier)
        # 1419 means the exact hotkey is no longer registered.
        return bool(ok or ctypes.get_last_error()==1419)

class _NativeFilter(QAbstractNativeEventFilter):
    def __init__(self,controller):
        super().__init__()
        self.controller=weakref.ref(controller)

    def nativeEventFilter(self,eventType,message):
        c=self.controller()
        # No inspection of inactive messages, or any data beyond the owned
        # WM_HOTKEY fields. No event logging or polling for physical keys.
        if c is None or not c.registered:return False,0
        try:
            if bytes(eventType) not in (b"windows_generic_MSG",b"windows_dispatcher_MSG"):
                return False,0
            address=int(message)
            if address<=0:return False,0
            msg=ctypes.cast(address,ctypes.POINTER(W.MSG)).contents
            if msg.message!=WM_HOTKEY:return False,0
            consumed=c.receive(int(msg.hWnd or 0),int(msg.message),int(msg.wParam),int(msg.lParam))
            return bool(consumed),0
        except Exception:return False,0

class VisionHotkey(QObject):
    """Create once per mode. register() on enable, unregister() on leave.

    Conflict/unavailable is a shortcut failure, never substituted by another
    key. Sphere click/standard STOP remain available. No capture or hotkey
    exists while inactive. The registration's exact HWND/id is retained only
    for deterministic cleanup.
    """
    def __init__(self,mode,*,backend=None,post=None):
        owner=mode.ui.window
        super().__init__(owner)
        self._owner=owner
        self._mode=weakref.ref(mode)
        self._backend=backend
        self._post=post if callable(post) else lambda callback:QTimer.singleShot(0,callback)
        self._registration=None
        self._orphan=None
        self._pending=None
        self._installed=False
        self._filter=_NativeFilter(self)
        self.last_status="inactive"
        app=QApplication.instance()
        if app is not None:app.aboutToQuit.connect(self.unregister)

    @property
    def registered(self):
        return self._registration is not None

    def _gui(self):
        app=QApplication.instance()
        return app is not None and QThread.currentThread()==app.thread()

    def _ticket_current(self,ticket):
        mode=self._mode()
        return (self._registration is ticket and mode is not None and mode.active is True
                and mode.generation==ticket.generation and mode.admission==ticket.admission
                and task_cancel.current(ticket.admission))

    def register(self):
        if not self._gui():return "unavailable"
        mode=self._mode()
        if (mode is None or mode.active is not True or type(mode.generation) is not int
                or type(mode.admission) is not int or not task_cancel.current(mode.admission)):
            return "inactive"
        if self._registration is not None:
            if self._ticket_current(self._registration):return "registered"
            if not self.unregister():return "cleanup_unconfirmed"
        if (self._orphan is not None or self._installed) and not self.unregister():return "cleanup_unconfirmed"
        app=QApplication.instance()
        try:
            if self._backend is None:
                if app.platformName()!="windows":return "unavailable"
                self._backend=WinHotkeyBackend()
            hwnd=self._backend.owner_handle(self._owner,visible_required=True)
            if type(hwnd) is not int or hwnd<=0:return "unavailable"
            identifier=next(_IDS)
            if identifier>_ID_MAX:return "unavailable"
            registration=_Registration(hwnd,identifier,mode.generation,mode.admission)
            status=self._backend.register(hwnd,identifier)
            if status!="registered":
                self.last_status="conflict" if status=="conflict" else "unavailable"
                return self.last_status
            self._registration=registration
            try:
                app.installNativeEventFilter(self._filter)
                self._installed=True
            except Exception:
                self.unregister()
                self.last_status="unavailable" if self._orphan is None else "cleanup_unconfirmed"
                return self.last_status
            if not self._ticket_current(registration):
                self.unregister()
                return "inactive"
            self.last_status="registered"
            return self.last_status
        except Exception:
            self.last_status="unavailable"
            return self.last_status

    def receive(self,hwnd,message,wparam,lparam):
        """Pure exact-message gate; native filter calls only for WM_HOTKEY."""
        ticket=self._registration
        if ticket is None or not self._gui():return False
        if (type(hwnd) is not int or type(message) is not int or type(wparam) is not int or type(lparam) is not int
                or message!=WM_HOTKEY or hwnd!=ticket.hwnd or wparam!=ticket.identifier):
            return False
        if lparam not in ((VK_J<<16)|MODIFIERS,(VK_J<<16)|REGISTER_MODS):return False
        # An exact old message arriving after STOP is consumed for this
        # registration, but has no authority to exit a later mode.
        if not self._ticket_current(ticket):return True
        if self._pending is ticket:return True
        self._pending=ticket
        try:self._post(lambda:self._deliver(ticket))
        except Exception:self._pending=None
        return True

    def _deliver(self,ticket):
        if self._pending is not ticket:return
        self._pending=None
        if not self._gui() or not self._ticket_current(ticket):return
        mode=self._mode()
        if mode is None:return
        # Exact mode only. This invokes its existing cancellation/cleanup
        # path, never blanket task cancellation or simulated input.
        self.unregister()
        try:mode.leave(notify=True)
        except RuntimeError:pass

    def unregister(self):
        if not self._gui():return False
        ticket=self._registration or self._orphan
        self._registration=None
        self._pending=None
        self._orphan=None
        app=QApplication.instance()
        filter_clean=True
        if self._installed:
            try:
                app.removeNativeEventFilter(self._filter)
                self._installed=False
            except Exception:
                # No active ticket can be dispatched. Native registration
                # cleanup is still attempted; no re-register until removal.
                filter_clean=False
        if ticket is None:
            self.last_status="inactive" if filter_clean else "cleanup_unconfirmed"
            return filter_clean
        native_clean=False
        # Only retry exact registration if the original owner HWND is still
        # verifiably valid; do not unregister a guessed/recycled HWND.
        try:
            owner=self._backend.owner_handle(self._owner,visible_required=False)
            if owner==ticket.hwnd:
                for _ in range(2):
                    if self._backend.unregister(ticket.hwnd,ticket.identifier):
                        native_clean=True
                        break
        except Exception:pass
        if not native_clean:self._orphan=ticket
        self.last_status="inactive" if native_clean and filter_clean else "cleanup_unconfirmed"
        return native_clean and filter_clean


