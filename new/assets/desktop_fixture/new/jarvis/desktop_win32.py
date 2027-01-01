"""Windows source-only observer + one bounded cursor MOVE.

No native action is run on import; no constructors/start were exercised against
the user's desktop in this stage. Later owned fixture/worker acceptance required.
Win32 cannot atomically attest foreground/input and queue SendInput: this adapter
does last-moment re-attestation and one motion-only send; postcheck uncertainty
stops continuation. No button, keyboard, text, focus stealing, UIA mutation,
window capture, clipboard, network or shell.
"""
from __future__ import annotations
from dataclasses import dataclass,field
from pathlib import PureWindowsPath
from contextlib import contextmanager
import os,re,threading,time
from .desktop_session import AppKind,Rect,WindowPin
from .desktop_native import EventEpoch,NativeError,NativeFrame,MoveState,normalized_point

@dataclass(frozen=True)
class FixtureBinding:
    pin:WindowPin=field(repr=False)
    owned_process_handle:int=field(repr=False)
    expected_image:str=field(repr=False)
    artifact_sha256:str=field(repr=False)
    host_key:object=field(repr=False)
    def valid(self,host):
        # Only a dedicated app-owned fixture image, launched/attested by host;
        # not arbitrary Python/terminal/browser or another same-named process.
        try:path=PureWindowsPath(self.expected_image)
        except Exception:return False
        return (self.host_key is host and type(host) is object and type(self.pin) is WindowPin and self.pin.valid() and
                self.pin.app is AppKind.FIXTURE and type(self.owned_process_handle) is int and self.owned_process_handle>0 and
                path.is_absolute() and bool(re.fullmatch(r"[A-Za-z]:",path.drive)) and ".." not in path.parts and path.name.casefold()=="jarvisdesktopfixture.exe" and
                isinstance(self.artifact_sha256,str) and bool(re.fullmatch(r"[0-9a-f]{64}",self.artifact_sha256)))

class WindowsEventOnlyHooks:
    """Explicit, bounded lifetime monitor. No key values, mouse points or streams stored.

    Keyboard callback never dereferences lParam; mouse callback reads only injected
    flag and extraInfo for the one owned cursor MOVE marker. All events pass onward.
    Host must close monitor on STOP, session end and any failed activation.
    """
    def __init__(self,host_key,*,on_takeover=None,approval_target=None,approval_event=None):
        if type(host_key) is not object:raise ValueError("host")
        self._host=host_key;self.state=EventEpoch(on_takeover=on_takeover)
        # Trusted local constant-time callbacks only while a fixture offer is pending.
        self._approval_target=approval_target;self._approval_event=approval_event
        self._thread=None;self._stop=threading.Event();self._ready=threading.Event();self._lock=threading.Lock()
    def start(self,key,*,confirmed=False):
        if key is not self._host or confirmed is not True or os.name!="nt":return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():return False
            self._stop.clear();self._ready.clear()
            self._thread=threading.Thread(target=self._run,name="JARVIS-desktop-event-only",daemon=True)
            self._thread.start()
        if self._ready.wait(2.) and self.state.stamp().alive:return True
        self.close();return False
    def close(self):
        self.state.lost();self._stop.set()
        with self._lock:t=self._thread
        if t is not None and t is not threading.current_thread():t.join(1.)
        return t is None or not t.is_alive()
    def _run(self):
        hooks=[];callbacks=[];u=None
        try:
            import ctypes as C
            from ctypes import wintypes as W
            u=C.WinDLL("user32",use_last_error=True);k=C.WinDLL("kernel32",use_last_error=True)
            ULONG_PTR=C.c_size_t;LRESULT=C.c_ssize_t
            HOOKPROC=C.WINFUNCTYPE(LRESULT,C.c_int,W.WPARAM,W.LPARAM)
            class MouseFlags(C.Structure):
                # POINT is required solely for structure offset; never read it.
                _fields_=[("_unused_point",W.POINT),("_unused_mouse_data",W.DWORD),
                          ("flags",W.DWORD),("_unused_time",W.DWORD),("extra",ULONG_PTR)]
            def sig(lib,name,args,ret):
                f=getattr(lib,name);f.argtypes=args;f.restype=ret;return f
            callnext=sig(u,"CallNextHookEx",[W.HANDLE,C.c_int,W.WPARAM,W.LPARAM],LRESULT)
            install=sig(u,"SetWindowsHookExW",[C.c_int,HOOKPROC,W.HINSTANCE,W.DWORD],W.HANDLE)
            uninstall=sig(u,"UnhookWindowsHookEx",[W.HANDLE],W.BOOL)
            module=sig(k,"GetModuleHandleW",[W.LPCWSTR],W.HMODULE)(None)
            peek=sig(u,"PeekMessageW",[C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT,W.UINT],W.BOOL)
            translate=sig(u,"TranslateMessage",[C.POINTER(W.MSG)],W.BOOL)
            dispatch=sig(u,"DispatchMessageW",[C.POINTER(W.MSG)],LRESULT)
            foreground=sig(u,"GetForegroundWindow",[],W.HWND)
            def approval_signal(before,kind,injected):
                # Only coarse external input sequence/type for a selected fixture
                # pending approval. Never inspect keys, mouse point, other HWND
                # or data. No callback after offer is consumed.
                after=self.state.stamp()
                if after.epoch==before.epoch:return
                if self._approval_target is None or self._approval_event is None:return
                target=self._approval_target()
                if type(target) is not int or target<=0:return
                match=target if kind in ("left_down","left_up") and injected is False and foreground()==target else None
                self._approval_event(kind,injected,match,after.epoch)
            # Keyboard callback deliberately does not inspect key, scan code, text or lParam.
            @HOOKPROC
            def keyboard(code,wparam,lparam):
                try:
                    if code==0:
                        before=self.state.stamp();self.state.external_event();approval_signal(before,"other_input",True)
                except Exception:self.state.lost()
                return callnext(None,code,wparam,lparam)
            @HOOKPROC
            def mouse(code,wparam,lparam):
                try:
                    if code==0:
                        signal=C.cast(lparam,C.POINTER(MouseFlags)).contents
                        before=self.state.stamp();injected=bool(signal.flags&1);msg=int(wparam)
                        self.state.mouse_event(move=msg==0x0200,injected=injected,tag=int(signal.extra))
                        kind="left_down" if msg==0x0201 else ("left_up" if msg==0x0202 else "other_input")
                        approval_signal(before,kind,injected)
                except Exception:self.state.lost()
                return callnext(None,code,wparam,lparam)
            callbacks=[keyboard,mouse] # retain callbacks until unhooked
            if not module:return
            msg=W.MSG();peek(C.byref(msg),None,0,0,0) # create this thread's message queue
            for kind,callback in ((13,keyboard),(14,mouse)):
                h=install(kind,callback,module,0)
                if not h:return
                hooks.append(h)
            if self._stop.is_set() or not self.state.ready():return
            self._ready.set()
            # A short bounded pump. Unknown exit or hook installation failure
            # leaves the monitor not alive; no input if monitor health is lost.
            while not self._stop.is_set():
                while peek(C.byref(msg),None,0,0,1):
                    if msg.message==0x0012:return
                    translate(C.byref(msg));dispatch(C.byref(msg))
                self._stop.wait(.01)
        except Exception:pass
        finally:
            self.state.lost();self._ready.set()
            if u is not None:
                for handle in reversed(hooks):
                    try:uninstall(handle)
                    except Exception:pass

class WindowsFixtureProbe:
    """Actual Win32 observer and one motion-only SendInput call.

    Requires owned fixture binding from trusted host, plus active event monitor
    and separate controller consent. Host must run it in an owned standard-user
    bounded worker before enabling real mutation; no process launch here.
    """
    def __init__(self,host_key,*,fixture:FixtureBinding|None=None,event_epoch:EventEpoch|None=None,clock=time.monotonic):
        if type(host_key) is not object or os.name!="nt":raise NativeError("unavailable")
        if fixture is not None and (type(fixture) is not FixtureBinding or not fixture.valid(host_key)):raise NativeError("fixture")
        from .freefall_uia import NativeCalculator
        self._base=NativeCalculator() # pinned existing read-only identity primitives
        self._fixture=fixture;self._host=host_key;self._clock=clock
        self._epoch=event_epoch if type(event_epoch) is EventEpoch else None
        C,W=self._base.C,self._base.W;self.C,self.W=C,W
        self.u=self._base.u;self.k=self._base.k
        def sig(lib,name,args,ret):
            f=getattr(lib,name);f.argtypes=args;f.restype=ret;return f
        self._get_process_id=sig(self.k,"GetProcessId",[W.HANDLE],W.DWORD)
        self._get_dpi=sig(self.u,"GetDpiForWindow",[W.HWND],W.UINT)
        self._dpi_context=sig(self.u,"SetThreadDpiAwarenessContext",[C.c_void_p],C.c_void_p)
        self._client_rect=sig(self.u,"GetClientRect",[W.HWND,C.POINTER(W.RECT)],W.BOOL)
        self._client_to_screen=sig(self.u,"ClientToScreen",[W.HWND,C.POINTER(W.POINT)],W.BOOL)
        self._cursor=sig(self.u,"GetCursorPos",[C.POINTER(W.POINT)],W.BOOL)
        self._window_from_point=sig(self.u,"WindowFromPoint",[W.POINT],W.HWND)
        self._metric=sig(self.u,"GetSystemMetrics",[C.c_int],C.c_int)
        self._monitor_cb=C.WINFUNCTYPE(W.BOOL,W.HANDLE,W.HDC,C.POINTER(W.RECT),W.LPARAM)
        self._monitor_enum=sig(self.u,"EnumDisplayMonitors",[W.HDC,C.POINTER(W.RECT),self._monitor_cb,W.LPARAM],W.BOOL)
        class LastInput(C.Structure):
            _fields_=[("size",W.UINT),("tick",W.DWORD)]
        self._LastInput=LastInput
        self._last_input=sig(self.u,"GetLastInputInfo",[C.POINTER(LastInput)],W.BOOL)
        class MouseMove(C.Structure):
            _fields_=[("dx",W.LONG),("dy",W.LONG),("mouseData",W.DWORD),("flags",W.DWORD),("time",W.DWORD),("extra",C.c_size_t)]
        class InputData(C.Union):
            _fields_=[("mouse",MouseMove)]
        class MouseInput(C.Structure):
            _fields_=[("type",W.DWORD),("data",InputData)]
        self._MouseMove=MouseMove;self._MouseInput=MouseInput
        self._send_input=sig(self.u,"SendInput",[W.UINT,C.POINTER(MouseInput),C.c_int],W.UINT)
    @contextmanager
    def _physical(self):
        # PER_MONITOR_AWARE_V2 on this worker thread, restored on every exit.
        C=self.C
        old=self._dpi_context(C.c_void_p(-4))
        if not old:raise NativeError("dpi_context")
        try:yield
        finally:
            if not self._dpi_context(old):raise NativeError("dpi_restore")
    def _bounded(self,deadline,cancel):
        if cancel.is_set() or self._clock()>=deadline:raise NativeError("cancelled")
    def _tick(self):
        W,C=self.W,self.C;n=self._LastInput();n.size=C.sizeof(n)
        if not self._last_input(C.byref(n)):raise NativeError("last_input")
        return int(n.tick)
    def _fixture_identity(self,pin):
        b=self._base;C,W=self.C,self.W;f=self._fixture
        if f is None or not f.valid(self._host) or f.pin!=pin:raise NativeError("unowned")
        h=f.owned_process_handle
        # The host owns and retains the launch process handle. Never acquire
        # arbitrary process by name, nor close somebody else's handle.
        if self._get_process_id(h)!=pin.pid:raise NativeError("process")
        n=W.DWORD(32768);buf=C.create_unicode_buffer(n.value)
        if not b.image(h,0,buf,C.byref(n)):raise NativeError("image")
        if PureWindowsPath(buf.value)!=PureWindowsPath(f.expected_image):raise NativeError("image_mismatch")
        session=b._same_user_session_safe(h)
        born,exited,kern,user=(W.FILETIME() for _ in range(4))
        if not b.times(h,C.byref(born),C.byref(exited),C.byref(kern),C.byref(user)):raise NativeError("birth")
        code=W.DWORD()
        if not b.exitcode(h,C.byref(code)) or code.value!=259:raise NativeError("process_exited")
        birth=(int(born.dwHighDateTime)<<32)|int(born.dwLowDateTime)
        return birth,session
    def _attest(self,pin,foreground,deadline,cancel):
        self._bounded(deadline,cancel)
        if type(pin) is not WindowPin or not pin.valid():raise NativeError("pin")
        b=self._base;b._desktop()
        if b._shape(pin.hwnd)!=pin.klass or b._pid(pin.hwnd)!=(pin.pid,pin.thread):raise NativeError("window")
        if pin.app is AppKind.FIXTURE:birth,session=self._fixture_identity(pin)
        elif pin.app is AppKind.CALCULATOR:birth,session=b._birth_package(pin.pid)
        else:raise NativeError("unsupported")
        if (birth,session)!=(pin.birth,pin.session):raise NativeError("identity")
        b._single_visible(pin.pid,pin.hwnd)
        active=b.fg()==pin.hwnd
        if foreground and not active:raise NativeError("foreground")
        b._desktop();self._bounded(deadline,cancel)
        return bool(active)
    def _rect(self,pin):
        C,W=self.C,self.W;rect=W.RECT()
        if not self._client_rect(pin.hwnd,C.byref(rect)):raise NativeError("client")
        a=W.POINT(rect.left,rect.top);b=W.POINT(rect.right,rect.bottom)
        if not self._client_to_screen(pin.hwnd,C.byref(a)) or not self._client_to_screen(pin.hwnd,C.byref(b)):raise NativeError("client")
        r=Rect(int(a.x),int(a.y),int(b.x-a.x),int(b.y-a.y))
        if not r.valid():raise NativeError("client")
        return r
    def _monitors(self):
        rows=[];bad=False
        def cb(h,dc,rect,param):
            nonlocal bad
            if len(rows)>=16 or not rect:bad=True;return False
            a=rect.contents;r=Rect(int(a.left),int(a.top),int(a.right-a.left),int(a.bottom-a.top))
            if not r.valid():bad=True;return False
            rows.append(r);return True
        callback=self._monitor_cb(cb)
        if not self._monitor_enum(None,None,callback,0) or bad or not rows:raise NativeError("monitors")
        rows=tuple(sorted(rows,key=lambda r:(r.x,r.y,r.w,r.h)))
        virtual=Rect(*(int(self._metric(k)) for k in (76,77,78,79)))
        if not virtual.valid() or not all(virtual.encloses(r) for r in rows):raise NativeError("virtual")
        # Confirm the driver metrics agree with enumerated virtual bounds.
        if (virtual.x,virtual.y,virtual.x+virtual.w,virtual.y+virtual.h)!=(min(r.x for r in rows),min(r.y for r in rows),max(r.x+r.w for r in rows),max(r.y+r.h for r in rows)):
            raise NativeError("virtual mismatch")
        return rows,virtual
    def _point(self):
        p=self.W.POINT()
        if not self._cursor(self.C.byref(p)):raise NativeError("cursor")
        return int(p.x),int(p.y)
    def read(self,pin,*,metadata_only,deadline,cancel):
        with self._physical():
            active=self._attest(pin,not metadata_only,deadline,cancel)
            tick=self._tick();client=self._rect(pin);dpi=int(self._get_dpi(pin.hwnd));monitors,virtual=self._monitors()
            # Metadata-only and Calculator observation contain no cursor or UIA
            # data here. Existing separate Calculator role reader remains intact.
            cursor=self._point() if not metadata_only and pin.app is AppKind.FIXTURE else None
            if (not 96<=dpi<=384 or self._attest(pin,not metadata_only,deadline,cancel)!=active or
                    self._rect(pin)!=client or int(self._get_dpi(pin.hwnd))!=dpi or self._monitors()!=(monitors,virtual) or self._tick()!=tick):
                raise NativeError("changed")
            return NativeFrame(pin,client,monitors,virtual,dpi,active,tick,cursor,(),None,True)
    def hit(self,pin,point,*,deadline,cancel):
        try:
            with self._physical():
                self._attest(pin,True,deadline,cancel)
                if not self._rect(pin).point(point):return False
                h=self._window_from_point(self.W.POINT(*point))
                return bool(h and self._base.ancestor(h,2)==pin.hwnd and self._base._pid(h)[0]==pin.pid and self._base.fg()==pin.hwnd)
        except Exception:return False
    def move_once(self,frame,point,tag,*,deadline,cancel,guard):
        boundary=False
        try:
            if (type(frame) is not NativeFrame or frame.pin.app is not AppKind.FIXTURE or
                    self._fixture is None or self._epoch is None or not self._epoch.permits(tag) or frame.pin!=self._fixture.pin or not frame.client.point(point) or
                    sum(m.point(point) for m in frame.monitors)!=1 or type(tag) is not int or not 1<=tag<=2**32-1):
                return MoveState.NOT_SENT
            with self._physical():
                if not guard() or self.read(frame.pin,metadata_only=False,deadline=deadline,cancel=cancel)!=frame:return MoveState.NOT_SENT
                xy=normalized_point(point,frame.virtual)
                if xy is None or not self.hit(frame.pin,point,deadline=deadline,cancel=cancel):return MoveState.NOT_SENT
                # No button/wheel/keyboard flags; no other injection entrypoint.
                mi=self._MouseMove(xy[0],xy[1],0,0x0001|0x4000|0x8000,0,tag)
                event=self._MouseInput();event.type=0;event.data.mouse=mi
                # Immediate final foreground/hit/identity/input recheck. Win32
                # has a remaining race before queue insertion; provider postcheck
                # marks uncertainty if focus/physical input changed. No clicks.
                self._bounded(deadline,cancel)
                self._attest(frame.pin,True,deadline,cancel)
                if self._monitors()!=(frame.monitors,frame.virtual):return MoveState.NOT_SENT
                h=self._window_from_point(self.W.POINT(*point))
                if (not h or self._base.ancestor(h,2)!=frame.pin.hwnd or self._base._pid(h)[0]!=frame.pin.pid or
                        self._base.fg()!=frame.pin.hwnd or self._base._pid(frame.pin.hwnd)!=(frame.pin.pid,frame.pin.thread) or
                        self._rect(frame.pin)!=frame.client or int(self._get_dpi(frame.pin.hwnd))!=frame.dpi or
                        self._tick()!=frame.last_input_tick or not self._epoch.permits(tag) or not guard()):return MoveState.NOT_SENT
                boundary=True
                sent=int(self._send_input(1,self.C.byref(event),self.C.sizeof(event)))
                if sent==1:return MoveState.SENT
                if sent==0:return MoveState.NOT_SENT
                return MoveState.UNCERTAIN
        except Exception:return MoveState.UNCERTAIN if boundary else MoveState.NOT_SENT
