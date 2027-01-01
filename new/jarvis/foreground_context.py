"""One foreground identity pin. No title, UI, window scan or action.

Before separate consent the pin is only HWND/PID/thread/birth/session/class.
Only after consent do we query executable identity of the same foreground
process, never display path or arbitrary process text. No persistence.
"""
from __future__ import annotations
import time
from pathlib import PureWindowsPath
from . import freefall_uia as u, desktop_fixture_launcher as host, vision_activity

LABELS={
    "notepad":"классический Блокнот Windows",
    "paint":"классический Paint",
    "explorer":"Проводник Windows",
    "calculator":"Калькулятор Windows",
}
class Refusal(RuntimeError):
    def __init__(self,status):self.status=status

def require(ok,status="unavailable"):
    if not ok:raise Refusal(status)

def _label(n,handle,klass):
    C,W=n.C,n.W
    length=W.DWORD(32768);buf=C.create_unicode_buffer(length.value)
    require(n.image(handle,0,buf,C.byref(length)),"secure")
    require(0<length.value<32768 and len(buf.value)==length.value,"secure")
    exe=PureWindowsPath(buf.value)
    require(exe.is_absolute() and exe.suffix.casefold()==".exe","unsupported")
    # Fixed Windows system paths and class. No substring/title/basename-only
    # recognition. Unknown apps (including unverified browsers) stay generic.
    known={
        ("notepad.exe","Notepad"):("System32","notepad.exe","notepad"),
        ("mspaint.exe","MSPaintApp"):("System32","mspaint.exe","paint"),
        ("explorer.exe","CabinetWClass"):("explorer.exe","explorer"),
    }.get((exe.name.casefold(),klass))
    if known is not None:
        try:
            if exe==PureWindowsPath(host._system_root()).joinpath(*known[:-1]):
                return known[-1]
        except Exception:pass
        return "unknown"
    if exe.name.casefold()=="calculatorapp.exe":
        size=W.DWORD();status=n.family(handle,C.byref(size),None)
        if status==122 and 0<size.value<=128:
            family=C.create_unicode_buffer(size.value)
            if n.family(handle,C.byref(size),family)==0 and family.value==u.FAMILY:
                return "calculator"
    return "unknown"

def snapshot(n,valid,*,identify=False,expected=None):
    require(valid() is True,"cancelled")
    n._desktop();hwnd=n.fg()
    require(type(hwnd) is int and hwnd>0,"stale")
    klass=n._shape(hwnd);pid,thread=n._pid(hwnd)
    require(all(type(x) is int and x>0 for x in (pid,thread)) and type(klass) is str and 0<len(klass)<127,"stale")
    require(valid() is True,"cancelled")
    C,W=n.C,n.W;h=n.open_process(0x1000,False,pid)
    require(h,"secure")
    try:
        session=n._same_user_session_safe(h)
        times=[W.FILETIME() for _ in range(4)]
        require(n.times(h,*(C.byref(x) for x in times)))
        birth=(int(times[0].dwHighDateTime)<<32)|int(times[0].dwLowDateTime)
        code=W.DWORD()
        require(type(session) is int and session>0 and birth>0 and n.exitcode(h,C.byref(code)) and code.value==259,"stale")
        p=u.WindowPin(hwnd,pid,birth,thread,session,klass)
        require(expected is None or p==expected,"stale")
        require(n.quick(p),"stale")
        require(valid() is True,"cancelled")
        label=_label(n,h,klass) if identify else None
        # Keep same live process handle through label and final identity check.
        require(n.exitcode(h,C.byref(code)) and code.value==259 and n.quick(p),"stale")
        require(valid() is True,"cancelled")
        return p,label
    finally:n.close(h)

def pin_now(n,valid):
    p,_=snapshot(n,valid)
    return p

def read(n,pin,valid,*,clock=time.monotonic):
    require(type(pin) is u.WindowPin and valid() is True,"cancelled")
    start=clock()
    require(n.quick(pin),"stale")
    fence=vision_activity.ActivityFence.begin()
    try:
        def guard():
            return valid() is True and 0<=clock()-start<=0.75
        def check(result):
            problem=fence.problem()
            require(problem is None,problem or "activity_unavailable")
            require(guard(),"timeout" if valid() else "cancelled")
            require(result[0]==pin,"stale")
            require(result[1] in LABELS or result[1]=="unknown","unsupported")
        first=snapshot(n,guard,identify=True,expected=pin);check(first)
        second=snapshot(n,guard,identify=True,expected=pin);check(second)
        require(first==second and n.quick(pin),"stale")
        check(second)
        return second[1]
    finally:fence.close()
