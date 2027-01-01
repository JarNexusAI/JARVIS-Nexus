"""Bounded read-only Calculator role observer, not a desktop controller.

Only the frontmost direct top-level Windows Calculator process may be read.
Hosted frames, app aliases, arbitrary targets, unknown integrity, hidden or
cross-process controls, titles, names, values and input are not admitted.
The native COM calls execute in an owned disposable worker; the host's
watchdog cancels or kills only that worker, never the observed application.
"""
from __future__ import annotations
from dataclasses import dataclass,field
import json,os,re,subprocess,sys,threading,time
from pathlib import Path,PureWindowsPath

APP="calculator"
FAMILY="Microsoft.WindowsCalculator_8wekyb3d8bbwe"
WORKER_ARG="--calculator-role-worker"
BUDGET_SECONDS=6.0
MAX_SEEN=160
MAX_DEPTH=12
MAX_CONTROLS=64
MAX_REPLY=2048
ROLES={50000:"button",50002:"checkbox",50003:"combobox",50011:"menuitem",50013:"radio",50015:"slider",50016:"spinner",50019:"tab",50031:"splitbutton"}
# Traverse only neutral structural containers; never document/text/edit/list,
# data cells, history rows, image, links or nested windows/dialogs.
CONTAINERS=frozenset({50009,50010,50021,50026,50033}) # menu, menubar, toolbar, group, pane
STATES=frozenset({"confirmed","unavailable","stale","secure","ambiguous","timeout","cancelled","busy","unsupported","unstable"})
_REQUEST=re.compile(r"(?:проверь|покажи) (?:элементы|кнопки) (?:окна )?(?:калькулятора|calculator)\Z",re.I)

@dataclass(frozen=True)
class CalculatorObservation:
    status:str
    roles:tuple[tuple[str,int],...]=()
    app_key:str=APP
    def __post_init__(self):
        if self.app_key!=APP or self.status not in STATES or type(self.roles) is not tuple:raise ValueError("Invalid observation")
        if self.status!="confirmed" and self.roles:raise ValueError("Unconfirmed roles")
        if any(type(x) is not tuple or len(x)!=2 or x[0] not in ROLES.values() or type(x[1]) is not int or not 1<=x[1]<=MAX_CONTROLS for x in self.roles):raise ValueError("Invalid roles")
        if tuple(sorted(self.roles))!=self.roles or len(dict(self.roles))!=len(self.roles) or sum(n for _,n in self.roles)>MAX_CONTROLS:raise ValueError("Invalid role counts")
        if self.status=="confirmed" and not self.roles:raise ValueError("No confirmed controls")
    def public_data(self):return {"app_key":APP,"status":self.status,"roles":dict(self.roles)}

def parse_request(text):
    if type(text) is not str or len(text)>90 or any(ord(c)<32 or 127<=ord(c)<160 for c in text):return None
    clean=" ".join(text.casefold().replace("ё","е").split()).rstrip(".!?").strip()
    return APP if _REQUEST.fullmatch(clean) else None

def is_request(text):return parse_request(text) is not None

class _Reject(RuntimeError):
    def __init__(self,status):self.status=status

def _check(condition,status="unavailable"):
    if condition is not True:raise _Reject(status)

@dataclass(frozen=True)
class WindowPin:
    hwnd:int=field(repr=False)
    pid:int=field(repr=False)
    birth:int=field(repr=False)
    thread:int=field(repr=False)
    session:int=field(repr=False)
    class_name:str=field(repr=False)

# UIA_*PropertyId. No name, text, value, automation ID or geometry properties.
PID=30002;CONTROL=30003;IS_PASSWORD=30019;IS_OFFSCREEN=30022;NATIVE_HWND=30020
IS_MODAL=30077;IS_DIALOG=30174

class RoleReader:
    def __init__(self,native,uia,*,clock=time.monotonic):
        self.native=native;self.uia=uia;self.clock=clock
    def read(self,pin,deadline):
        def guard():
            if self.clock()>=deadline:raise _Reject("timeout")
            _check(self.native.quick(pin),"stale")
        def prop(el,key,typ):
            guard();v=self.uia.property(el,key)
            _check(type(v) is typ)
            return v
        def root_valid(root):
            _check(root is not None)
            _check(prop(root,PID,int)==pin.pid,"stale")
            _check(prop(root,NATIVE_HWND,int)==pin.hwnd,"stale")
            _check(prop(root,IS_PASSWORD,bool) is False,"secure")
            _check(prop(root,IS_OFFSCREEN,bool) is False,"stale")
            _check(prop(root,CONTROL,int)==50032,"ambiguous")
            _check(prop(root,IS_MODAL,bool) is False,"secure")
            _check(prop(root,IS_DIALOG,bool) is False,"secure")
        def sample(root):
            root_valid(root);seen=0;count=0;roles={}
            def walk(parent,depth):
                nonlocal seen,count
                guard();_check(depth<=MAX_DEPTH,"ambiguous")
                child=self.uia.first_child(parent)
                while child is not None:
                    guard();seen+=1
                    _check(seen<=MAX_SEEN and depth<=MAX_DEPTH,"ambiguous")
                    # Read the ownership/privacy/visibility flags before any
                    # control role or child traversal. Unknown is refusal.
                    _check(prop(child,PID,int)==pin.pid,"ambiguous")
                    password=prop(child,IS_PASSWORD,bool)
                    _check(password is False,"secure")
                    offscreen=prop(child,IS_OFFSCREEN,bool)
                    if not offscreen:
                        hwnd=prop(child,NATIVE_HWND,int)
                        _check(hwnd>=0,"ambiguous")
                        native_visible=self.native.control_state(pin,hwnd) if hwnd else "reported"
                        _check(native_visible in ("visible","hidden","reported"),"ambiguous")
                        if native_visible=="hidden":
                            guard();child=self.uia.next_sibling(child);continue
                        role=prop(child,CONTROL,int)
                        if role in ROLES:
                            count+=1;_check(count<=MAX_CONTROLS,"ambiguous")
                            key=ROLES[role];roles[key]=roles.get(key,0)+1
                        elif role in CONTAINERS:
                            # A secure nested window must not be traversed.
                            _check(prop(child,IS_DIALOG,bool) is False,"secure")
                            walk(child,depth+1)
                    guard();child=self.uia.next_sibling(child)
            walk(root,1)
            _check(bool(roles))
            return tuple(sorted(roles.items()))
        guard();_check(self.native.snapshot()==pin,"stale")
        a=self.uia.root(pin.hwnd);one=sample(a)
        guard();_check(self.native.snapshot()==pin,"stale")
        b=self.uia.root(pin.hwnd);root_valid(b);_check(self.uia.same(a,b) is True,"stale")
        two=sample(b)
        guard();_check(self.native.snapshot()==pin,"stale")
        c=self.uia.root(pin.hwnd);root_valid(c);_check(self.uia.same(b,c) is True,"stale")
        guard();_check(one==two,"unstable")
        return CalculatorObservation("confirmed",two)

class NativeCalculator:
    """Win32 target attestation; never enumerate names, titles or other app UI."""
    def __init__(self):
        _check(os.name=="nt")
        import ctypes as C
        from ctypes import wintypes as W
        self.C,self.W=C,W
        self.u=C.WinDLL("user32",use_last_error=True);self.k=C.WinDLL("kernel32",use_last_error=True)
        self.a=C.WinDLL("advapi32",use_last_error=True);self.d=C.WinDLL("dwmapi",use_last_error=True)
        H=W.HANDLE;D=W.DWORD;B=W.BOOL;P=C.c_void_p;I=C.c_int;HW=W.HWND
        def sig(lib,name,args,ret):
            v=getattr(lib,name);v.argtypes=args;v.restype=ret;return v
        self.fg=sig(self.u,"GetForegroundWindow",[],HW)
        self.window=sig(self.u,"IsWindow",[HW],B);self.visible=sig(self.u,"IsWindowVisible",[HW],B)
        self.iconic=sig(self.u,"IsIconic",[HW],B);self.enabled=sig(self.u,"IsWindowEnabled",[HW],B)
        self.ancestor=sig(self.u,"GetAncestor",[HW,W.UINT],HW);self.owner=sig(self.u,"GetWindow",[HW,W.UINT],HW)
        self.winpid=sig(self.u,"GetWindowThreadProcessId",[HW,C.POINTER(D)],D)
        self.classname=sig(self.u,"GetClassNameW",[HW,W.LPWSTR,I],I)
        self.callback=C.WINFUNCTYPE(B,HW,W.LPARAM);self.enum=sig(self.u,"EnumWindows",[self.callback,W.LPARAM],B)
        self.cloaked=sig(self.d,"DwmGetWindowAttribute",[HW,D,P,D],W.HRESULT if hasattr(W,"HRESULT") else C.c_long)
        self.open_process=sig(self.k,"OpenProcess",[D,B,D],H);self.close=sig(self.k,"CloseHandle",[H],B)
        self.image=sig(self.k,"QueryFullProcessImageNameW",[H,D,W.LPWSTR,C.POINTER(D)],B)
        self.times=sig(self.k,"GetProcessTimes",[H,C.POINTER(W.FILETIME),C.POINTER(W.FILETIME),C.POINTER(W.FILETIME),C.POINTER(W.FILETIME)],B)
        self.exitcode=sig(self.k,"GetExitCodeProcess",[H,C.POINTER(D)],B)
        self.family=sig(self.k,"GetPackageFamilyName",[H,C.POINTER(D),W.LPWSTR],C.c_long)
        self.current=sig(self.k,"GetCurrentProcess",[],H);self.threadid=sig(self.k,"GetCurrentThreadId",[],D)
        self.open_token=sig(self.a,"OpenProcessToken",[H,D,C.POINTER(H)],B)
        self.token_info=sig(self.a,"GetTokenInformation",[H,I,P,D,C.POINTER(D)],B)
        self.valid_sid=sig(self.a,"IsValidSid",[P],B);self.equal_sid=sig(self.a,"EqualSid",[P,P],B)
        self.sid_count=sig(self.a,"GetSidSubAuthorityCount",[P],C.POINTER(C.c_ubyte));self.sid_part=sig(self.a,"GetSidSubAuthority",[P,D],C.POINTER(D))
        self.input_desktop=sig(self.u,"OpenInputDesktop",[D,B,D],H);self.thread_desktop=sig(self.u,"GetThreadDesktop",[D],H)
        self.desktop_name=sig(self.u,"GetUserObjectInformationW",[H,I,P,D,C.POINTER(D)],B);self.close_desktop=sig(self.u,"CloseDesktop",[H],B)
    def _pid(self,hwnd):
        v=self.W.DWORD();thread=self.winpid(hwnd,self.C.byref(v));_check(bool(thread and v.value));return int(v.value),int(thread)
    def _name(self,hwnd):
        b=self.C.create_unicode_buffer(128);_check(0<self.classname(hwnd,b,len(b))<127);return b.value
    def _desktop(self):
        C,W=self.C,self.W
        def name(h):
            _check(bool(h),"secure");size=W.DWORD();b=C.create_unicode_buffer(128)
            _check(bool(self.desktop_name(h,2,b,C.sizeof(b),C.byref(size))),"secure")
            return b.value
        active=self.input_desktop(0,False,1) # DESKTOP_READOBJECTS only
        _check(bool(active),"secure")
        try:_check(name(active)==name(self.thread_desktop(self.threadid()))=="Default","secure")
        finally:self.close_desktop(active)
    def _shape(self,hwnd):
        C,W=self.C,self.W
        _check(bool(hwnd and self.window(hwnd) and self.visible(hwnd) and not self.iconic(hwnd) and self.enabled(hwnd)),"stale")
        _check(self.ancestor(hwnd,2)==hwnd and not self.owner(hwnd,4),"ambiguous") # GA_ROOT / GW_OWNER
        flags=W.DWORD();_check(self.cloaked(hwnd,14,C.byref(flags),C.sizeof(flags))==0 and flags.value==0,"secure")
        name=self._name(hwnd);_check(name!="#32770","secure")
        return name
    def _token(self,process):
        token=self.W.HANDLE();_check(bool(self.open_token(process,0x0008,self.C.byref(token))),"secure");return token # TOKEN_QUERY
    def _ti(self,token,kind):
        C,W=self.C,self.W;n=W.DWORD();self.token_info(token,kind,None,0,C.byref(n));_check(0<n.value<=8192,"secure")
        b=C.create_string_buffer(n.value);_check(bool(self.token_info(token,kind,b,n.value,C.byref(n))),"secure");return b
    def _dword(self,token,kind):
        b=self._ti(token,kind);_check(self.C.sizeof(b)>=4,"secure");return self.W.DWORD.from_buffer_copy(b).value
    def _sid(self,buffer):
        C=self.C;_check(C.sizeof(buffer)>=C.sizeof(C.c_void_p),"secure");p=C.c_void_p.from_buffer_copy(buffer).value;_check(bool(p and self.valid_sid(p)),"secure");return p
    def _integrity(self,token):
        b=self._ti(token,25);sid=self._sid(b);n=self.sid_count(sid);_check(bool(n and n.contents.value),"secure");p=self.sid_part(sid,n.contents.value-1);_check(bool(p),"secure");return p.contents.value
    def _same_user_session_safe(self,process):
        target=self._token(process)
        try:
            own=self._token(self.current())
            try:
                for tok in (target,own):
                    _check(self._dword(tok,20)==0 and self._dword(tok,26)==0,"secure") # elevation / UIAccess
                    _check(self._integrity(tok) in (0x1000,0x2000),"secure")
                target_session=self._dword(target,12);own_session=self._dword(own,12)
                _check(target_session==own_session and target_session>0,"secure")
                a=self._ti(target,1);b=self._ti(own,1);_check(bool(self.equal_sid(self._sid(a),self._sid(b))),"secure")
                return int(target_session)
            finally:self.close(own)
        finally:self.close(target)
    def _birth_package(self,pid):
        C,W=self.C,self.W;h=self.open_process(0x1000,False,pid);_check(bool(h))
        try:
            n=W.DWORD(32768);b=C.create_unicode_buffer(n.value);_check(bool(self.image(h,0,b,C.byref(n))))
            # Deliberately reject ApplicationFrameHost, calc launch stubs and
            # relocated arbitrary executable names. OS package family is the
            # identity; no package files or user data are read.
            _check(PureWindowsPath(b.value).name.casefold()=="calculatorapp.exe")
            n=W.DWORD();status=self.family(h,C.byref(n),None);_check(status==122 and 0<n.value<=128)
            name=C.create_unicode_buffer(n.value);_check(self.family(h,C.byref(n),name)==0 and name.value==FAMILY)
            session=self._same_user_session_safe(h)
            birth,exit,sys,kern=(W.FILETIME() for _ in range(4));_check(bool(self.times(h,C.byref(birth),C.byref(exit),C.byref(sys),C.byref(kern))))
            code=W.DWORD();_check(bool(self.exitcode(h,C.byref(code)) and code.value==259))
            ticks=(int(birth.dwHighDateTime)<<32)|int(birth.dwLowDateTime);_check(ticks>0)
            return ticks,session
        finally:self.close(h)
    def _single_visible(self,pid,hwnd):
        count=0;seen=0;bad=False;found=False
        def cb(h,_):
            nonlocal count,seen,bad,found
            try:
                seen+=1
                if seen>4096:bad=True;return False
                if self.visible(h):
                    v=self.W.DWORD();thread=self.winpid(h,self.C.byref(v))
                    if not thread:bad=True;return False
                    if v.value==pid:
                        count+=1;found=found or h==hwnd
                        if count>1:bad=True;return False
                return True
            except Exception:bad=True;return False
        ok=self.enum(self.callback(cb),0);_check(bool(ok and not bad and found and count==1),"ambiguous")
    def quick(self,pin):
        try:
            self._desktop()
            if self.fg()!=pin.hwnd:return False
            return self._pid(pin.hwnd)==(pin.pid,pin.thread) and self._shape(pin.hwnd)==pin.class_name
        except Exception:return False
    def control_state(self,pin,hwnd):
        try:
            if not hwnd or not self.window(hwnd):return "invalid"
            pid,_=self._pid(hwnd)
            if pid!=pin.pid or self.ancestor(hwnd,2)!=pin.hwnd:return "invalid"
            return "visible" if self.visible(hwnd) and not self.iconic(hwnd) else "hidden"
        except Exception:return "invalid"

    def snapshot(self):
        self._desktop();hwnd=self.fg();_check(bool(hwnd),"stale")
        klass=self._shape(hwnd);pid,thread=self._pid(hwnd);birth,session=self._birth_package(pid)
        self._single_visible(pid,hwnd)
        pin=WindowPin(int(hwnd),pid,birth,thread,session,klass);_check(self.quick(pin),"stale")
        self._desktop();return pin

class ComRoleUIA:
    def __enter__(self):
        import comtypes
        # Existing Jarvis runtime has a package gen directory. Refuse if
        # absent instead of creating a cache during observation.
        import comtypes.gen as gen
        _check(any(os.path.isdir(p) and os.access(p,os.W_OK) for p in gen.__path__))
        import comtypes.client as client
        comtypes.CoInitialize();self.ct=comtypes
        try:
            client.gen_dir=None # generate wrappers only in worker memory
            # comtypes requires one path entry even for in-memory codegen.
            # Pin a nonexistent path (no creation), not the old cache.
            memory_only=Path(__file__).resolve().with_name("_uia_memory_only_no_files")
            _check(not memory_only.exists())
            gen.__path__=[str(memory_only)]
            lib=Path(os.environ["SystemRoot"])/"System32"/"UIAutomationCore.dll"
            _check(lib.is_absolute() and lib.is_file())
            self.api=client.GetModule(str(lib));self.auto=client.CreateObject(self.api.CUIAutomation,interface=self.api.IUIAutomation)
            self.walker=self.auto.ControlViewWalker;_check(bool(self.walker));return self
        except Exception:comtypes.CoUninitialize();raise
    def __exit__(self,*a):
        self.walker=None;self.auto=None;self.ct.CoUninitialize()
    def root(self,hwnd):
        v=self.auto.ElementFromHandle(hwnd);return v if bool(v) else None
    def property(self,element,key):
        # True = ignore default. Unsupported property is never silently false.
        v=element.GetCurrentPropertyValueEx(key,True)
        from comtypes.automation import VARIANT
        if type(v) is VARIANT:v=v.value
        return v
    def first_child(self,element):
        v=self.walker.GetFirstChildElement(element);return v if bool(v) else None
    def next_sibling(self,element):
        v=self.walker.GetNextSiblingElement(element);return v if bool(v) else None
    def same(self,a,b):return bool(self.auto.CompareElements(a,b))

def _worker_result():
    try:
        deadline=time.monotonic()+BUDGET_SECONDS
        native=NativeCalculator();pin=native.snapshot()
        with ComRoleUIA() as uia:return RoleReader(native,uia).read(pin,deadline)
    except _Reject as exc:return CalculatorObservation(exc.status)
    except Exception:return CalculatorObservation("unavailable")

def _decode(value):
    if type(value) is not bytes or not 1<=len(value)<=MAX_REPLY:raise ValueError("Invalid worker response")
    def pairs(items):
        out={}
        for k,v in items:
            if k in out:raise ValueError("duplicate")
            out[k]=v
        return out
    v=json.loads(value.decode("ascii"),object_pairs_hook=pairs)
    if type(v) is not dict or set(v)!={"app_key","status","roles"} or v["app_key"]!=APP or type(v["roles"]) is not dict:raise ValueError("Invalid worker response")
    if any(k not in ROLES.values() or type(n) is not int for k,n in v["roles"].items()):raise ValueError("Invalid roles")
    return CalculatorObservation(v["status"],tuple(sorted(v["roles"].items())))

def _launch():
    # Existing owned Jarvis runtime only. -I excludes cwd/PYTHONPATH and user
    # site, -B avoids bytecode writes. No inherited model keys, no shell.
    exe=Path(sys.executable).resolve(strict=True)
    _check(exe.name.casefold() in ("python.exe","pythonw.exe"))
    exe=exe.with_name("python.exe").resolve(strict=True);script=Path(__file__).resolve(strict=True)
    _check(exe.is_file() and script.is_file() and exe.is_absolute() and script.is_absolute())
    root=os.environ.get("SystemRoot");_check(bool(root and Path(root).is_absolute()))
    env={k:os.environ[k] for k in ("SystemRoot","WINDIR","SYSTEMDRIVE","TEMP","TMP") if k in os.environ};env["PATH"]=str(Path(root)/"System32")
    return subprocess.Popen([str(exe),"-I","-B",str(script),WORKER_ARG],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd=str(script.parent),env=env,shell=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))

def _kill_owned(proc):
    # Only the Popen object created for this worker, never a system PID.
    try:
        if proc.poll() is None:proc.kill()
        proc.communicate(timeout=.4)
    except Exception:pass

def observe_worker(*,consent=False,stopped=lambda:False,launch=_launch,clock=time.monotonic):
    if consent is not True:return CalculatorObservation("unsupported")
    if stopped():return CalculatorObservation("cancelled")
    deadline=clock()+BUDGET_SECONDS;proc=None
    try:
        proc=launch()
        while True:
            if stopped():_kill_owned(proc);return CalculatorObservation("cancelled")
            remaining=deadline-clock()
            if remaining<=0:_kill_owned(proc);return CalculatorObservation("timeout")
            try:out,_=proc.communicate(timeout=min(.15,remaining))
            except subprocess.TimeoutExpired:continue
            if stopped():return CalculatorObservation("cancelled")
            if clock()>=deadline:return CalculatorObservation("timeout")
            if proc.returncode!=0:return CalculatorObservation("unavailable")
            return _decode(out)
    except Exception:
        if proc is not None:_kill_owned(proc)
        return CalculatorObservation("cancelled" if stopped() else "unavailable")

_lock=threading.Lock();_active=None

def cancel_existing():
    with _lock:
        if _active is None:return False
        _active.set();return True

def observe_calculator(*,consent=False,observer=observe_worker):
    global _active
    if consent is not True:return CalculatorObservation("unsupported")
    with _lock:
        if _active is not None:return CalculatorObservation("busy")
        event=threading.Event();_active=event
    try:
        v=observer(consent=True,stopped=event.is_set)
        if event.is_set():return CalculatorObservation("cancelled")
        return v if type(v) is CalculatorObservation else CalculatorObservation("unavailable")
    except Exception:return CalculatorObservation("cancelled" if event.is_set() else "unavailable")
    finally:
        with _lock:
            if _active is event:_active=None

def format_result(v):
    if type(v) is not CalculatorObservation:raise ValueError("Invalid observation")
    if v.status!="confirmed":return {"cancelled":"Наблюдение отменено.","timeout":"Проверка окна не успела завершиться.","busy":"Наблюдение уже выполняется.","secure":"Безопасность активного окна не подтверждена.","ambiguous":"Окно калькулятора не удалось однозначно подтвердить.","stale":"Активное окно изменилось в процессе проверки.","unstable":"Набор элементов изменился в процессе проверки.","unavailable":"Откройте обычное активное окно Калькулятора Windows. Эта проверка не поддерживает окна, принадлежащие системному хосту.","unsupported":"Наблюдение доступно только по явной команде."}[v.status]+" Ничего не нажимал."
    labels={"button":"кнопки","checkbox":"флажки","combobox":"списки","menuitem":"пункты меню","radio":"переключатели","slider":"ползунки","spinner":"регуляторы","tab":"вкладки","splitbutton":"составные кнопки"}
    return "Калькулятор: "+", ".join(f"{labels[k]} — {n}" for k,n in v.roles)+". Проверены только типы элементов, отмеченных UIA видимыми, без содержимого. Это не визуальная проверка экрана. Ничего не нажимал."

if __name__=="__main__":
    if sys.argv[1:]!=[WORKER_ARG]:raise SystemExit(2)
    sys.stdout.write(json.dumps(_worker_result().public_data(),ensure_ascii=True,separators=(",",":")))
