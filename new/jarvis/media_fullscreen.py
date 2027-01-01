"""One local foreground fullscreen shape check for passive mascot concealment.

No capture, title, URL, process image, UI tree, history, persistence or action.
Only known browser/player window classes; unknown content stays unchanged.
"""
import os
from functools import lru_cache

# Known Win32 top-level browser/player window classes. A class is only a
# passive presentation hint; no command/control authorization uses it.
CLASSES=frozenset(("chrome_widgetwin_1","mozillawindowclass","ieframe",
                   "mpv","mediaplayerclassicw","potplayer","potplayer64",
                   "wmplayerapp","vlc direct3d output","vlc video output"))
CAPTION=0x00C00000
TOLERANCE=3


def covers_media(klass,style,rect,monitor):
    if type(klass) is not str or klass.casefold() not in CLASSES:return False
    if type(style) is not int or style==0 or style & CAPTION:return False
    if type(rect) is not tuple or type(monitor) is not tuple or len(rect)!=4 or len(monitor)!=4:return False
    if any(type(n) is not int for n in (*rect,*monitor)):return False
    if monitor[2]-monitor[0]<100 or monitor[3]-monitor[1]<100:return False
    if rect[2]<=rect[0] or rect[3]<=rect[1]:return False
    return all(abs(a-b)<=TOLERANCE for a,b in zip(rect,monitor))


class _Native:
    def __init__(self):
        import ctypes as C
        from ctypes import wintypes as W
        self.C,self.W=C,W
        class Rect(C.Structure):
            _fields_=[("left",W.LONG),("top",W.LONG),("right",W.LONG),("bottom",W.LONG)]
        class Monitor(C.Structure):
            _fields_=[("cbSize",W.DWORD),("rcMonitor",Rect),("rcWork",Rect),("dwFlags",W.DWORD)]
        self.Rect,self.Monitor=Rect,Monitor
        u=C.WinDLL("user32",use_last_error=True)
        def fn(dll,name,args,result):
            call=getattr(dll,name);call.argtypes=args;call.restype=result;return call
        self.foreground=fn(u,"GetForegroundWindow",[],W.HWND)
        self.visible=fn(u,"IsWindowVisible",[W.HWND],W.BOOL)
        self.iconic=fn(u,"IsIconic",[W.HWND],W.BOOL)
        self.pid=fn(u,"GetWindowThreadProcessId",[W.HWND,C.POINTER(W.DWORD)],W.DWORD)
        self.monitor=fn(u,"MonitorFromWindow",[W.HWND,W.DWORD],W.HMONITOR)
        self.info=fn(u,"GetMonitorInfoW",[W.HMONITOR,C.POINTER(Monitor)],W.BOOL)
        self.klass=fn(u,"GetClassNameW",[W.HWND,W.LPWSTR,C.c_int],C.c_int)
        self.style=fn(u,"GetWindowLongW",[W.HWND,C.c_int],W.LONG)
        self.rect=fn(u,"GetWindowRect",[W.HWND,C.POINTER(Rect)],W.BOOL)
        try:
            d=C.WinDLL("dwmapi",use_last_error=True)
            self.frame=fn(d,"DwmGetWindowAttribute",[W.HWND,W.DWORD,C.c_void_p,W.DWORD],W.LONG)
        except (AttributeError,OSError):self.frame=None

    @staticmethod
    def _coords(rect):return tuple(int(getattr(rect,k)) for k in ("left","top","right","bottom"))

    def check(self,owner):
        C,W=self.C,self.W
        if type(owner) is not int or owner<=0:return False
        fg=self.foreground()
        if not fg or fg==owner or not self.visible(fg) or self.iconic(fg):return False
        pid=W.DWORD();thread=self.pid(fg,C.byref(pid))
        if not thread or not pid.value or pid.value==os.getpid():return False
        anchor=self.monitor(owner,2);target=self.monitor(fg,2)
        if not anchor or target!=anchor:return False
        # The available monitor here is the actual native full monitor, not
        # Qt logical coordinates or a normal maximized work area.
        info=self.Monitor();info.cbSize=C.sizeof(info)
        if not self.info(target,C.byref(info)):return False
        buf=C.create_unicode_buffer(128);length=self.klass(fg,buf,len(buf))
        if not 0<length<127 or len(buf.value)!=length:return False
        if buf.value.casefold() not in CLASSES:return False
        style=int(self.style(fg,-16))
        rect=self.Rect()
        frame_ok=self.frame is not None and self.frame(fg,9,C.byref(rect),C.sizeof(rect))==0
        if not frame_ok and not self.rect(fg,C.byref(rect)):return False
        # Recheck exact foreground identity before accepting even a passive
        # visibility change; no handle or class retained outside this call.
        current=W.DWORD();again=self.pid(fg,C.byref(current))
        if self.foreground()!=fg or again!=thread or current.value!=pid.value or self.monitor(fg,2)!=target:return False
        return covers_media(buf.value,style,self._coords(rect),self._coords(info.rcMonitor))


@lru_cache(maxsize=1)
def _native():
    try:return _Native()
    except (AttributeError,OSError,TypeError):return None


def foreground(owner,platform):
    # An offscreen fixture or non-Windows platform never queries the desktop.
    if os.name!="nt" or platform!="windows":return False
    try:
        api=_native()
        return api is not None and api.check(owner) is True
    except (AttributeError,OSError,TypeError,ValueError,OverflowError):return False
