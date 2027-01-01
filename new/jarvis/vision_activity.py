"""One bounded input-activity fence for explicit external read-only work.

No hooks, key/mouse details, log, background thread or startup sampling.
GetLastInputInfo is session-specific and cannot attribute physical input.
Any changed tick (including backward changes) fails closed.
"""
from __future__ import annotations
import os
import threading

MASK=0xffffffff
MAX_IDLE_AGE=0x7fffffff
MAX_SAMPLE_GAP=60_000

class ActivityUnavailable(RuntimeError):
    status="activity_unavailable"

class _WinSampler:
    def __init__(self):
        if os.name!="nt":raise ActivityUnavailable()
        import ctypes as C
        from ctypes import wintypes as W
        class LastInput(C.Structure):
            _fields_=[("cbSize",W.UINT),("dwTime",W.DWORD)]
        self.C=C;self.Info=LastInput
        self.last=C.WinDLL("user32",use_last_error=True).GetLastInputInfo
        self.last.argtypes=[C.POINTER(LastInput)];self.last.restype=W.BOOL
        self.tick=C.WinDLL("kernel32",use_last_error=True).GetTickCount
        self.tick.argtypes=[];self.tick.restype=W.DWORD
    def __call__(self):
        info=self.Info();info.cbSize=self.C.sizeof(info)
        if not self.last(self.C.byref(info)):raise ActivityUnavailable()
        return int(info.dwTime),int(self.tick())

def _validated(sampler):
    pair=sampler()
    if (type(pair) is not tuple or len(pair)!=2 or any(type(x) is not int or not 0<=x<=MASK for x in pair)):
        raise ActivityUnavailable()
    last,now=pair
    # DWORD modular arithmetic permits actual 49.7-day wrap. Implausibly
    # future/very old timestamps or uptime regression fail closed.
    if ((now-last)&MASK)>MAX_IDLE_AGE:raise ActivityUnavailable()
    return last,now

class ActivityFence:
    """Lifetime is exactly one consented foreground observation, not a service."""
    def __init__(self,sampler):
        self._lock=threading.Lock()
        self._sampler=sampler
        self._last,self._now=_validated(sampler)
        self._failure=None
    @classmethod
    def begin(cls):
        try:return cls(_WinSampler())
        except Exception:raise ActivityUnavailable() from None
    def _erase(self):
        self._sampler=self._last=self._now=None
    def problem(self):
        with self._lock:
            if self._failure is not None:return self._failure
            if self._sampler is None:return "activity_unavailable"
            try:
                last,now=_validated(self._sampler)
                if last!=self._last:
                    self._failure="interrupted"
                elif ((now-self._now)&MASK)>MAX_SAMPLE_GAP:
                    self._failure="activity_unavailable"
                else:
                    self._now=now
            except Exception:
                self._failure="activity_unavailable"
            if self._failure is not None:self._erase()
            return self._failure
    def close(self):
        with self._lock:self._erase()

