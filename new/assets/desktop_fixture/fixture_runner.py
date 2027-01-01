"""Explicit local owned-fixture acceptance runner. DEFAULT: PLAN ONLY.

Never launch with --live-fixture-only automatically. Root/user must authorize
a dedicated real run; graphical permission AND fixture physical click
are required. No user-window input, clicks, keyboard, text, network, persistence.
This graphical revision is tested with fake channels only; the prior console runner was live verified.
"""
from __future__ import annotations
from pathlib import Path
from dataclasses import dataclass
import hashlib,os,queue,re,secrets,subprocess,sys,threading,time,types

ROOT=Path(__file__).resolve().parent
EXE=ROOT/"JarvisDesktopFixture.exe"
POINT=(350,300) # exact synthetic fixture client point, displayed before approval
PINS={
 "JarvisDesktopFixture.exe":"85324a1e9d19795bb7bdbd59a3e13175c0112ac4ea5c2a839193d6c9f464dc2c",
 "JarvisDesktopFixture.cs":"fad0399bf34423c0615458f7b08687ced41d556a19349096c178f895119c50b3",
 "JarvisDesktopFixture.manifest":"05c9e47d811554e45200dfce741fdb0c86d775233e4518200f38fd3dc6c8d848",
 "new/jarvis/desktop_session.py":"74cdcff186127caccb77347eb78d6fbe4984fbf91d437d84a6de9fe245609626",
 "new/jarvis/desktop_native.py":"a7eb363844622a24142a076d9897da66d597db89ac4ea75d0936c4d9b59e02e2",
 "new/jarvis/desktop_win32.py":"de76135736f6ca7d6541a0956687c52f7cd06efe963ece30738fcd0ce513bbd2",
 "new/jarvis/desktop_fixture_handoff.py":"dc30381f6b4f7459be73b58b884bdf438c0bdf52df57ab9e5906b0a798dbc80e",
 "new/jarvis/freefall_uia.py":"05c66fe9e0ee3c810167f6f7aa64b8102f80a190932afe704ae7836030473964",
}
TOKEN_ENV="JARVIS_OWNED_FIXTURE_RUN_TOKEN"
PERMISSION_TTL=30.0
TIMEOUT=65.0

def verify_pins():
    for rel,expected in PINS.items():
        f=ROOT/rel
        if f.is_symlink() or not f.is_file() or f.resolve()!=f or hashlib.sha256(f.read_bytes()).hexdigest()!=expected:return False
    return True

def _load_stage():
    # Exact local namespace; never import installed jarvis or user profile.
    p=types.ModuleType("jarvis");p.__path__=[str(ROOT/"new/jarvis")]
    sys.modules["jarvis"]=p

def _line(raw):
    if type(raw) is not bytes or len(raw)>256 or not raw.endswith(b"\n"):return None
    try:return raw[:-1].removesuffix(b"\r").decode("ascii")
    except UnicodeError:return None

def parse_ready(raw,expected_pid):
    s=_line(raw)
    if s is None or type(expected_pid) is not int:return None
    m=re.fullmatch(r"READY\t([1-9][0-9]{0,9})\t([0-9a-f]{1,16})",s)
    if not m or int(m[1])!=expected_pid:return None
    h=int(m[2],16)
    return h if 0<h<2**63 else None

def parse_event(raw,offer,pin,alive):
    # Only an owned fixture stdout message is considered by the trusted caller.
    # This parser alone is never authority; physical proof required by handoff.
    from jarvis.desktop_fixture_handoff import OwnedFixtureEvent
    if alive is not True:return None
    s=_line(raw)
    if s is None:return None
    if s in ("CANCELLED","CANCELLED\t","CANCELLED\t"+offer.nonce):return "cancel"
    m=re.fullmatch(r"APPROVED\t([0-9a-f]{32})\t([0-9a-f]{64})",s)
    if not m or m[1]!=offer.nonce or m[2]!=offer.digest:return None
    return OwnedFixtureEvent(m[1],m[2],pin)

def exchange(channel,handoff,host,receiver,pin,*,point=POINT,clock=time.monotonic):
    """Pure glue seam: bounded owned pipe message -> exact physical handoff."""
    from jarvis.desktop_fixture_handoff import HandoffOutcome,OFFER_TTL
    from jarvis.desktop_session import Status
    refused=lambda reason:HandoffOutcome(Status.REFUSED,reason,False)
    offer=handoff.prepare(host,pin,point,confirmed_read=True)
    if offer is None:return refused("offer_refused")
    try:
        if channel.alive() is not True or not channel.send_offer(offer):
            handoff.stop();return refused("fixture_unavailable")
        raw=channel.read_line(clock()+OFFER_TTL)
        event=parse_event(raw,offer,pin,channel.alive())
        if event is None or event=="cancel":
            handoff.stop();return refused("fixture_cancelled" if event=="cancel" else "fixture_event_missing")
        return handoff.approve(receiver,event)
    finally:
        handoff.stop()

class OwnedChannel:
    """Only parent-launched dedicated fixture pipes; no generic execution protocol."""
    def __init__(self,proc):
        self.proc=proc;self._q=queue.Queue(maxsize=4);self._offered=False
        self._reader=threading.Thread(target=self._read,name="fixture-pipe-reader",daemon=True);self._reader.start()
    def _read(self):
        try:
            while True:
                line=self.proc.stdout.readline(257)
                if not line or _line(line) is None:break
                try:self._q.put_nowait(line)
                except queue.Full:break
        except Exception:pass
        finally:
            try:self._q.put_nowait(None)
            except queue.Full:pass
    def alive(self):return self.proc.poll() is None
    def read_line(self,deadline):
        left=deadline-time.monotonic()
        if left<=0:return None
        try:return self._q.get(timeout=left)
        except queue.Empty:return None
    def send_offer(self,offer):
        from jarvis.desktop_fixture_handoff import FixtureOffer
        if (self._offered or type(offer) is not FixtureOffer or not self.alive() or
                not re.fullmatch(r"[0-9a-f]{32}",offer.nonce) or not re.fullmatch(r"[0-9a-f]{64}",offer.digest) or
                any(type(x) is not int or not 0<=x<=32767 for x in (offer.client_x,offer.client_y))):
            return False
        self._offered=True
        line=f"MOVE_OFFER\t{offer.nonce}\t{offer.digest}\t{offer.client_x}\t{offer.client_y}\n".encode("ascii")
        try:
            self.proc.stdin.write(line);self.proc.stdin.flush();self.proc.stdin.close()
            return True
        except (OSError,ValueError):return False

def _env(token=None):
    """No inherited model/API secrets or user profile dirs in owned children."""
    root=os.environ.get("SystemRoot",r"C:\Windows")
    env={"SystemRoot":root,"WINDIR":root,"PATH":str(Path(root)/"System32"),
         "PYTHONDONTWRITEBYTECODE":"1","PYTHONNOUSERSITE":"1","PYTHONUTF8":"1",
         "TEMP":str(ROOT),"TMP":str(ROOT),"LOCALAPPDATA":str(ROOT),"APPDATA":str(ROOT),"USERPROFILE":str(ROOT)}
    if token is not None:env[TOKEN_ENV]=token
    return env

@dataclass(frozen=True)
class JobAccounting:
    active:int|None
    error:int
    returned:int
    expected:int

@dataclass(frozen=True)
class CleanupResult:
    status:str
    active:int|None
    error:int
    polls:int
    elapsed_ms:int

def finish_owned_job(job,*,clock=time.monotonic,sleep=time.sleep):
    """Bounded Job accounting drain; verified zero AND CloseHandle success.

    Process exit/communicate can precede Job counter convergence on Windows.
    The live non-GUI diagnostic saw active=1 immediately and zero within 100ms
    in three trials. Never confuse exited worker with zero active descendants.
    No mutation/retry of MOVE; only query the owned Job, then close.
    """
    start=clock();deadline=start+2.0
    def result(status,row,polls):
        active=row.active if row and type(row.active) is int and row.active>=0 else None
        error=row.error if row and type(row.error) is int and row.error>=0 else 0
        return CleanupResult(status,active,error,polls,max(0,int((clock()-start)*1000)))
    row=None
    for polls in range(1,82):
        if polls>1 and clock()>=deadline:return result("active_timeout",row,polls-1)
        try:row=job.accounting()
        except Exception:return result("query_failed",None,polls)
        if (type(row) is not JobAccounting or type(row.active) is not int or row.active<0 or
                type(row.error) is not int or row.error!=0 or type(row.returned) is not int or type(row.expected) is not int or
                row.expected!=48 or row.returned!=row.expected):
            return result("query_failed",row if type(row) is JobAccounting else None,polls)
        if clock()>=deadline:return result("active_timeout",row,polls)
        if row.active==0:
            try:closed=job.close() is True
            except Exception:closed=False
            return result("confirmed" if closed and clock()<deadline else ("close_late" if closed else "close_failed"),row,polls)
        remaining=deadline-clock()
        if remaining<=0 or polls==81:return result("active_timeout",row,polls)
        sleep(min(.025,remaining))
    return result("active_timeout",row,81)

class _OwnedJob:
    """Live-only Windows job; kill-on-close restricted to our waiting child + descendants."""
    def __init__(self):
        import ctypes as C
        from ctypes import wintypes as W
        self.C,self.W=C,W;k=C.WinDLL("kernel32",use_last_error=True)
        SZ=C.c_size_t;Q=C.c_ulonglong;L=C.c_longlong
        class Basic(C.Structure):
            _fields_=[("per_process",L),("per_job",L),("flags",W.DWORD),("min_ws",SZ),("max_ws",SZ),
                      ("active_limit",W.DWORD),("affinity",SZ),("priority",W.DWORD),("scheduling",W.DWORD)]
        class IO(C.Structure):
            _fields_=[("read_ops",Q),("write_ops",Q),("other_ops",Q),("read_bytes",Q),("write_bytes",Q),("other_bytes",Q)]
        class Extended(C.Structure):
            _fields_=[("basic",Basic),("io",IO),("process_mem",SZ),("job_mem",SZ),("peak_process",SZ),("peak_job",SZ)]
        class Accounting(C.Structure):
            _fields_=[("total_user",L),("total_kernel",L),("period_user",L),("period_kernel",L),
                      ("page_faults",W.DWORD),("total_processes",W.DWORD),("active_processes",W.DWORD),("terminated",W.DWORD)]
        self._Accounting=Accounting
        def sig(name,args,ret):
            f=getattr(k,name);f.argtypes=args;f.restype=ret;return f
        create=sig("CreateJobObjectW",[C.c_void_p,W.LPCWSTR],W.HANDLE)
        self._close=sig("CloseHandle",[W.HANDLE],W.BOOL)
        configure=sig("SetInformationJobObject",[W.HANDLE,C.c_int,C.c_void_p,W.DWORD],W.BOOL)
        self._assign=sig("AssignProcessToJobObject",[W.HANDLE,W.HANDLE],W.BOOL)
        self._member=sig("IsProcessInJob",[W.HANDLE,W.HANDLE,C.POINTER(W.BOOL)],W.BOOL)
        self._query=sig("QueryInformationJobObject",[W.HANDLE,C.c_int,C.c_void_p,W.DWORD,C.POINTER(W.DWORD)],W.BOOL)
        self.handle=create(None,None) # non-inheritable, unnamed, local ownership
        if not self.handle:raise RuntimeError("job_create")
        cfg=Extended();cfg.basic.flags=0x2000 # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not configure(self.handle,9,C.byref(cfg),C.sizeof(cfg)):
            self.close();raise RuntimeError("job_configure")
    def attach(self,proc):
        # Worker waits for private authenticated GO line before spawning fixture.
        if proc.poll() is not None or not self._assign(self.handle,int(proc._handle)):return False
        m=self.W.BOOL()
        return bool(self._member(int(proc._handle),self.handle,self.C.byref(m)) and m.value)
    def accounting(self):
        info=self._Accounting();returned=self.W.DWORD();expected=self.C.sizeof(info)
        if not self.handle:return JobAccounting(None,6,0,expected)
        self.C.set_last_error(0)
        ok=bool(self._query(self.handle,1,self.C.byref(info),expected,self.C.byref(returned)))
        error=self.C.get_last_error() if not ok else 0
        if not ok or returned.value!=expected or info.active_processes>info.total_processes:
            return JobAccounting(None,error,int(returned.value),expected)
        return JobAccounting(int(info.active_processes),0,int(returned.value),expected)
    def close(self):
        h=self.handle
        if not h:return True
        if not self._close(h):return False
        self.handle=None
        return True

def _in_job(process_handle=None):
    import ctypes as C
    from ctypes import wintypes as W
    k=C.WinDLL("kernel32",use_last_error=True)
    get=k.GetCurrentProcess;get.argtypes=[];get.restype=W.HANDLE
    member=k.IsProcessInJob;member.argtypes=[W.HANDLE,W.HANDLE,C.POINTER(W.BOOL)];member.restype=W.BOOL
    m=W.BOOL();return bool(member(get() if process_handle is None else process_handle,None,C.byref(m)) and m.value)

def _owned_pin(proc,hwnd,exact_image):
    """Read only the exact owned fixture handle/window, never enumerate targets."""
    from jarvis.freefall_uia import NativeCalculator
    from jarvis.desktop_session import AppKind,WindowPin
    from pathlib import PureWindowsPath
    b=NativeCalculator();C,W=b.C,b.W;handle=int(proc._handle)
    getpid=b.k.GetProcessId;getpid.argtypes=[W.HANDLE];getpid.restype=W.DWORD
    if proc.poll() is not None or getpid(handle)!=proc.pid or not _in_job(handle):raise RuntimeError("fixture_owner")
    b._desktop();klass=b._shape(hwnd);pid,thread=b._pid(hwnd)
    if pid!=proc.pid:raise RuntimeError("fixture_pid")
    n=W.DWORD(32768);buf=C.create_unicode_buffer(n.value)
    if not b.image(handle,0,buf,C.byref(n)) or PureWindowsPath(buf.value)!=PureWindowsPath(str(exact_image)):raise RuntimeError("fixture_path")
    session=b._same_user_session_safe(handle)
    born,exited,kern,user=(W.FILETIME() for _ in range(4))
    if not b.times(handle,C.byref(born),C.byref(exited),C.byref(kern),C.byref(user)):raise RuntimeError("fixture_birth")
    birth=(int(born.dwHighDateTime)<<32)|int(born.dwLowDateTime)
    code=W.DWORD()
    if not b.exitcode(handle,C.byref(code)) or code.value!=259:raise RuntimeError("fixture_exit")
    b._single_visible(pid,hwnd)
    pin=WindowPin(AppKind.FIXTURE,"jarvis.synthetic.fixture.v1",hwnd,pid,birth,thread,session,"Default",klass)
    if not pin.valid():raise RuntimeError("fixture_pin")
    return pin

def _worker():
    """Private owned helper; no live launch without parent waiting-job handshake."""
    token=os.environ.pop(TOKEN_ENV,"")
    if os.name!="nt" or not re.fullmatch(r"[0-9a-f]{64}",token) or not verify_pins():
        print("RESULT\trefused\thandshake",flush=True);return 2
    line=sys.stdin.buffer.readline(129)
    expected=("OWNED_FIXTURE_TEST\t"+token+"\n").encode("ascii")
    if not secrets.compare_digest(line,expected):
        print("RESULT\trefused\thandshake",flush=True);return 2
    if not _in_job():
        print("RESULT\trefused\tjob",flush=True);return 2
    _load_stage()
    from jarvis.desktop_win32 import FixtureBinding,WindowsEventOnlyHooks,WindowsFixtureProbe
    from jarvis.desktop_native import NativeDesktopProvider
    from jarvis.desktop_fixture_handoff import ClickKind,FixtureHandoff
    from jarvis.desktop_session import Status
    proc=None;hooks=None;handoff=None;may_run=False;result=None;clean=True
    try:
        # Exact pinned dedicated image; no shell, no arbitrary app/path/profile.
        if not verify_pins():raise RuntimeError("fixture_pin_before")
        proc=subprocess.Popen([str(EXE)],cwd=ROOT,env=_env(),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,creationflags=0x08000000)
        if not _in_job(int(proc._handle)):raise RuntimeError("fixture_job")
        channel=OwnedChannel(proc);hwnd=parse_ready(channel.read_line(time.monotonic()+10.),proc.pid)
        if hwnd is None or not verify_pins():raise RuntimeError("fixture_ready")
        pin=_owned_pin(proc,hwnd,EXE)
        host,observer,receiver=object(),object(),object();holder={}
        def takeover():
            h=holder.get("handoff")
            if h is not None:h.takeover()
        def target():
            h=holder.get("handoff")
            return h.clicks.target(observer) if h is not None else None
        def approval_signal(kind,injected,match,epoch):
            h=holder.get("handoff")
            if h is not None:h.clicks.event(observer,ClickKind(kind),injected=injected,foreground_hwnd=match,epoch=epoch)
        # Explicit parent graphical permission already supplied; actual MOVE still
        # requires exact owned fixture physical click. No monitor until here.
        hooks=WindowsEventOnlyHooks(host,on_takeover=takeover,approval_target=target,approval_event=approval_signal)
        if not hooks.start(host,confirmed=True):raise RuntimeError("hooks")
        binding=FixtureBinding(pin,int(proc._handle),str(EXE),PINS[EXE.name],host)
        probe=WindowsFixtureProbe(host,fixture=binding,event_epoch=hooks.state)
        provider=NativeDesktopProvider(probe,hooks.state)
        handoff=FixtureHandoff(provider,hooks.state.stamp,host,observer,receiver);holder["handoff"]=handoff
        # Any exception crossing this exchange boundary is conservatively
        # uncertain until exact receipt says otherwise.
        may_run=True
        result=exchange(channel,handoff,host,receiver,pin,point=POINT)
        if result.status is Status.CONFIRMED:
            # Leave fixture visible briefly so user can see the benign marker.
            time.sleep(1.5)
    except Exception:pass
    finally:
        if handoff is not None:handoff.stop()
        if hooks is not None:
            try:clean=hooks.close() is True and clean
            except Exception:clean=False
        if proc is not None:
            try:
                if proc.poll() is None:proc.terminate() # our owned fixture only
                proc.wait(timeout=2.)
            except Exception:clean=False # parent job closes all owned descendants
            for stream in (proc.stdin,proc.stdout):
                try:stream.close()
                except Exception:clean=False
    if not clean:
        print("RESULT\t"+("uncertain" if may_run else "refused")+"\tcleanup",flush=True)
        return 1
    if result is None:
        print("RESULT\t"+("uncertain" if may_run else "refused")+"\tworker_error",flush=True)
        return 1
    # Closed-enum safe status, no title, coordinates, IDs, profile or raw error.
    print("RESULT\t"+result.status.value+"\t"+result.reason,flush=True)
    return 0 if result.status is Status.CONFIRMED else 1

def _parse_result(out):
    if type(out) is not bytes or len(out)>256:return None
    s=_line(out)
    return re.fullmatch(r"RESULT\t(confirmed|refused|uncertain)\t([a-z_]{1,64})",s or "")

class _Permission:
    """One-shot local launch consent; NEVER permission to send a MOVE."""
    def __init__(self,clock=time.monotonic):
        self.clock=clock;self.deadline=clock()+PERMISSION_TTL;self.decided=False;self.allowed=False
    def decide(self,allow):
        if self.decided:return False
        self.decided=True;self.allowed=allow is True and self.clock()<self.deadline
        return self.allowed


def _graphical_permission():
    """Separate app-owned GUI; no stdout/stdin or model-controlled approval."""
    dialog=None;consent=_Permission()
    try:
        import tkinter as tk
        from tkinter import ttk
        dialog=tk.Tk();dialog.title("JARVIS — разрешение на тест")
        dialog.resizable(False,False)
        frame=ttk.Frame(dialog,padding=24);frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="Разрешить тест движения курсора?",font=("Segoe UI",15,"bold")).pack(anchor="w",pady=(0,12))
        ttk.Label(frame,text="Цель: отдельное тестовое окно JARVIS.\nОдно перемещение к отметке (350, 300) внутри окна.\nБез нажатий, клавиш, текста и действий в других программах.\nПосле разрешения подтвердите движение кнопкой в тестовом окне.",justify="left",wraplength=500,font=("Segoe UI",10)).pack(anchor="w",pady=(0,16))
        def decide(allow):
            consent.decide(allow)
            dialog.quit()
        row=ttk.Frame(frame);row.pack(fill="x")
        deny=ttk.Button(row,text="Отмена",command=lambda:decide(False));deny.pack(side="right",padx=(8,0))
        ttk.Button(row,text="Разрешить тест",command=lambda:decide(True)).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW",lambda:decide(False));dialog.bind("<Escape>",lambda event:decide(False))
        dialog.after(int(PERMISSION_TTL*1000),lambda:decide(False));deny.focus_set()
        dialog.mainloop()
        return consent.decided and consent.allowed and consent.clock()<consent.deadline
    except (KeyboardInterrupt,Exception):return False
    finally:
        if dialog is not None:
            try:dialog.destroy()
            except Exception:pass


def _live():
    if os.name!="nt" or not verify_pins():
        print("Отказ: запуск требует Windows и точную сборку.");return 2
    if _graphical_permission() is not True:
        print("Разрешение не получено. Тест не запускался.");return 2
    job=None;worker=None;go_sent=False
    try:
        job=_OwnedJob();token=secrets.token_hex(32)
        worker=subprocess.Popen([sys.executable,"-I","-B",str(Path(__file__).resolve()),"--owned-worker"],
            cwd=ROOT,env=_env(token),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=0x08000000)
        if not job.attach(worker):
            worker.terminate();return 2 # waiting worker received no GO, spawned no fixture
        go_sent=True
        out,_=worker.communicate(("OWNED_FIXTURE_TEST\t"+token+"\n").encode("ascii"),timeout=TIMEOUT)
        r=_parse_result(out)
        if r is None:
            print("Результат не подтверждён. Повторная команда не отправлена.");return 1
        if r[1]=="confirmed" and worker.returncode==0:
            cleanup=finish_owned_job(job)
            # Numeric accounting only; no process names, paths or personal data.
            print("Job cleanup:",cleanup.status,"active=",cleanup.active,"error=",cleanup.error,
                  "polls=",cleanup.polls,"elapsed_ms=",cleanup.elapsed_ms)
            if cleanup.status!="confirmed":
                print("Результат движения получен, но очистка тестовых процессов не подтверждена.");return 1
            job=None
            print("Подтверждено: один MOVE внутри тестового окна.");return 0
        print("Действие не подтверждено; повторной отправки нет.")
        print("Статус:",r[1],r[2]);return 1
    except (KeyboardInterrupt,Exception):
        print("Остановлено. "+("Отправка движения не подтверждена." if go_sent else "Ввод не запускался."));return 1
    finally:
        try:
            if job is not None:job.close() # only owned worker + owned fixture descendants
        except Exception:pass
        if worker is not None:
            try:
                if worker.poll() is None:worker.terminate()
                worker.wait(timeout=2.)
            except Exception:pass

def main(argv=None):
    argv=sys.argv[1:] if argv is None else argv
    if argv==["--owned-worker"]:return _worker()
    if argv==["--live-fixture-only"]:return _live()
    if argv in ([],["--plan"]):
        print("PLAN ONLY — no GUI, hooks or input. Live fixture run needs explicit local consent.")
        print("Verify pinned source and EXE:", "OK" if verify_pins() else "FAILED")
        print("Later: python -I -B fixture_runner.py --live-fixture-only")
        return 0 if verify_pins() else 2
    return 2

if __name__=="__main__":raise SystemExit(main())
