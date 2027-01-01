"""One separately permitted classic Notepad menu hover; no click, key or retry."""
from __future__ import annotations
from dataclasses import asdict
from pathlib import Path
import json,subprocess,sys,threading,time
if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from jarvis import vision_reader as v,notepad_anchor as np,vision_activity as activity,task_cancel
else:
    from . import vision_reader as v,notepad_anchor as np,vision_activity as activity,task_cancel

CAPTIONS=tuple(np.MENU_CAPTIONS)
AGE=.20
QUIET=.75
TTL=10.
def _require(flag):
    if not flag:raise v.Refusal("stale")

class NativeHover:
    """Dedicated owned worker only. All private menu/point data remains here."""
    def __init__(self,n):
        self.n=n;self.C=n.C;self.W=n.W
    def _fn(self,name,ret,*args):
        return np._fn(self.n,name,ret,*args)
    def safe_input(self,pin):
        C,W=self.C,self.W
        class GUIINFO(C.Structure):
            _fields_=[("cbSize",W.DWORD),("flags",W.DWORD),
               ("hwndActive",W.HWND),("hwndFocus",W.HWND),("hwndCapture",W.HWND),
               ("hwndMenuOwner",W.HWND),("hwndMoveSize",W.HWND),("hwndCaret",W.HWND),("rcCaret",W.RECT)]
        info=GUIINFO();info.cbSize=C.sizeof(info)
        _require(self._fn("GetGUIThreadInfo",W.BOOL,W.DWORD,C.POINTER(GUIINFO))(pin.thread,C.byref(info)))
        _require(info.hwndActive==pin.hwnd and not info.flags&0x1e and not info.hwndCapture
                 and not info.hwndMenuOwner and not info.hwndMoveSize)
        key=self._fn("GetAsyncKeyState",C.c_short,C.c_int)
        # Held mouse buttons only, no keyboard state, no input detail retained.
        _require(all(not key(k)&0x8000 for k in (1,2,4,5,6)))
        _require(self.n.quick(pin))
        return True
    def sample(self,pin,caption,deadline):
        return np.sample(pin,caption,self.n,deadline)
    def check_point(self,pin,box,root,dpi,point):
        C,W=self.C,self.W
        np.require_pmv2(self.n)
        _require(np.root_geometry(pin,self.n)==(root,dpi) and self.safe_input(pin))
        _require(np.valid_box(box) and np.contains(root,box))
        x,y=point
        _require(box[0]+1<=x<box[2]-1 and box[1]+1<=y<box[3]-1)
        hit=self._fn("WindowFromPoint",W.HWND,W.POINT)
        for xx in (box[0]+1,x,box[2]-2):
            for yy in (box[1]+1,y,box[3]-2):
                _require(hit(W.POINT(xx,yy))==pin.hwnd)
        from jarvis.vision_anchor import Monitor,bounds
        mid=self._fn("MonitorFromWindow",W.HANDLE,W.HWND,W.DWORD)(pin.hwnd,0)
        mi=Monitor();mi.size=C.sizeof(mi)
        _require(mid and self._fn("GetMonitorInfoW",W.BOOL,W.HANDLE,C.POINTER(Monitor))(mid,C.byref(mi)))
        _require(np.valid_box(bounds(mi.bounds)) and np.contains(bounds(mi.bounds),box))
        clip=W.RECT()
        _require(self._fn("GetClipCursor",W.BOOL,C.POINTER(W.RECT))(C.byref(clip)))
        _require(clip.left<=x<clip.right and clip.top<=y<clip.bottom)
        _require(np.root_geometry(pin,self.n)==(root,dpi) and self.safe_input(pin))
        return True
    def move(self,point):
        return bool(self._fn("SetCursorPos",self.W.BOOL,self.C.c_int,self.C.c_int)(*point))
    def position(self):
        p=self.W.POINT()
        _require(self._fn("GetCursorPos",self.W.BOOL,self.C.POINTER(self.W.POINT))(self.C.byref(p)))
        return p.x,p.y

def worker_action(pin,caption,last,deadline,backend,sampler,*,clock=time.monotonic):
    """Bounded transaction; backend injection is the sole synthetic test seam."""
    sent=False
    def guard():
        now=clock();tick,current=activity._validated(sampler)
        _require(now<deadline and tick==last and QUIET*1000<=((current-tick)&activity.MASK)<=activity.MAX_IDLE_AGE)
        _require(backend.safe_input(pin) is True)
    try:
        _require(type(pin) is v.Pin and pin.app=="notepad_items" and pin.class_name=="Notepad"
                 and caption in CAPTIONS and type(last) is int and 0<=last<=activity.MASK)
        guard()
        t1=clock();first=backend.sample(pin,caption,deadline);guard()
        _require(0<=clock()-t1<=AGE)
        t2=clock();second=backend.sample(pin,caption,deadline)
        _require(first==second and 0<t2-t1<=AGE and 0<=clock()-t2<=AGE)
        _,key,box,root,dpi=second
        _require(key==np.caption_scope(caption)[1] and np.valid_box(box) and np.valid_box(root)
                 and np.contains(root,box) and box[2]-box[0]>=12 and box[3]-box[1]>=12)
        point=((box[0]+box[2])//2,(box[1]+box[3])//2)
        # Third full native read immediately before dispatch. No data from
        # annotation or model, no caller-controlled coordinates.
        guard();third=backend.sample(pin,caption,deadline)
        _require(third==second and backend.check_point(pin,box,root,dpi,point) is True)
        guard();_require(0<=clock()-t2<=AGE)
        sent=True
        if backend.move(point) is not True:return "unknown"
        guard()
        if backend.position()!=point:return "unknown"
        if backend.sample(pin,caption,deadline)!=second:return "unknown"
        if backend.check_point(pin,box,root,dpi,point) is not True:return "unknown"
        guard()
        return "confirmed"
    except Exception:
        return "unknown" if sent else "refused"

def worker():
    raw=sys.stdin.buffer.readline(1025)
    _require(0<len(raw)<=1024 and raw.endswith(b"\n"))
    params,caption,last,expires=json.loads(raw)
    _require(type(expires) is float and time.monotonic()<expires<=time.monotonic()+TTL)
    pin=v.Pin(**params);v.verify(pin)
    n=v.u.NativeCalculator()
    with np.own_worker_pmv2(n):
        result=worker_action(pin,caption,last,expires,NativeHover(n),activity._WinSampler())
    sys.stdout.buffer.write(result.encode("ascii")+b"\n");sys.stdout.buffer.flush()

def launch():
    root=v.host._system_root()
    return subprocess.Popen([str(v.host._python_host()),"-I","-B",str(Path(__file__).resolve())],
        cwd=Path(__file__).parent,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,bufsize=0,shell=False,creationflags=subprocess.CREATE_NO_WINDOW,
        env={"SystemRoot":root,"WINDIR":root,"PATH":str(Path(root)/"System32")})

def supervise(pin,caption,event,generation,expires,fence,sampler,*,sent_callback):
    """Owned worker admission. Any loss after sending may be a real movement."""
    if not v._gate.acquire(False):return "refused"
    lease=runner=job=proc=None
    attempted=attached=sent=False
    result="refused"
    def guard(raw):
        _require(not event.is_set() and raw.active and task_cancel.current(generation)
                 and time.monotonic()<expires and fence.problem() is None)
    try:
        _require(not v._blocked.is_set())
        with task_cancel.DesktopInterruption(event,expected=generation) as raw:
            guard(raw);v.verify(pin);guard(raw)
            # Quiet interval starts only after user's manual return to pinned root.
            if event.wait(QUIET):return "refused"
            guard(raw);last,now=activity._validated(sampler)
            _require(((now-last)&activity.MASK)>=QUIET*1000)
            lease=v.host._bundle();runner=v.host._runner(lease);job=runner._OwnedJob()
            guard(raw);attempted=True;proc=launch();attached=job.attach(proc) is True
            _require(attached);guard(raw);v.verify(pin);guard(raw)
            # Recheck exact last tick before irrevocable single packet.
            before,now=activity._validated(sampler);_require(before==last)
            msg=json.dumps([asdict(pin),caption,last,expires]).encode("ascii")+b"\n"
            _require(len(msg)<=1024);guard(raw)
            sent=True;sent_callback()
            guard(raw)
            _require(proc.stdin.write(msg)==len(msg));proc.stdin.close()
            while proc.poll() is None:
                guard(raw);event.wait(.02)
            guard(raw)
            _require(proc.returncode==0)
            response=proc.stdout.read(32)
            if response==b"confirmed\n":
                guard(raw);v.verify(pin);guard(raw);result="confirmed"
            elif response==b"refused\n":result="refused"
            else:result="unknown"
    except Exception:result="unknown" if sent else "refused"
    finally:
        try:
            clean=v.host.DesktopFixtureLauncher()._cleanup(runner,job,proc,attached,
                proc is not None and proc.poll() is None,attempted)
            if proc is not None:proc.stdout.close()
            if clean and lease is not None:clean=lease.close()
            if not clean:v._blocked.set()
        except Exception:v._blocked.set()
        finally:v._gate.release()
    if v._blocked.is_set():return "cleanup_unconfirmed"
    if sent and (event.is_set() or not task_cancel.current(generation) or task_cancel._monitor_failed.is_set() or fence.problem() is not None):return "unknown"
    return result

class Binding:
    def __init__(self,hwnd,pid,caption):
        _require(caption in CAPTIONS)
        self.pin=v.pin_now("notepad_items",hwnd,pid);self.caption=caption
        self.generation=task_cancel.generation();self.event=threading.Event()
        self.expires=time.monotonic()+30.;self.phase="new";self.result=None;self.sent=False
    def valid(self):return not self.event.is_set() and task_cancel.current(self.generation) and time.monotonic()<self.expires
    def confirm(self,parent):
        from PySide6.QtWidgets import QMessageBox
        from PySide6.QtCore import QTimer
        if self.phase!="new" or not self.valid():return False
        self.phase="asking";box=QMessageBox(parent)
        box.setWindowTitle("JARVIS · Одно движение курсора")
        box.setText(f"Классический Блокнот · PID {self.pin.pid} · окно {self.pin.hwnd:X}\n"
            f"Однократно переместить курсор на «{self.caption}»? Без нажатия и ввода. "
            "Наведение может вызвать реакцию окна. STOP после отправки не возвращает курсор. "
            "После согласия вернитесь в выбранное окно и не трогайте мышь/клавиатуру.")
        yes=box.addButton("Разрешить",QMessageBox.AcceptRole);no=box.addButton("Отмена",QMessageBox.RejectRole)
        box.setDefaultButton(no);box.setEscapeButton(no)
        timer=QTimer(box);timer.timeout.connect(lambda:None if self.valid() else box.reject());timer.start(50)
        try:box.exec()
        finally:timer.stop()
        if box.clickedButton() is not yes or not self.valid():self.cancel();return False
        self.phase="ready";self.expires=min(self.expires,time.monotonic()+TTL);return True
    def cancel(self):self.event.set()
    def start(self):
        _require(self.phase=="ready" and self.valid())
        self.phase="running"
        v.verify(self.pin);_require(self.valid())
        sampler=activity._WinSampler()
        fence=activity.ActivityFence(sampler)
        try:
            _require(self.valid() and fence.problem() is None);v.verify(self.pin)
            threading.Thread(target=self._run,args=(fence,sampler),daemon=True).start()
        except Exception:fence.close();self.cancel();raise
    def _sent(self):self.sent=True
    def _run(self,fence,sampler):
        try:
            self.result=supervise(self.pin,self.caption,self.event,self.generation,self.expires,fence,sampler,sent_callback=self._sent)
        except Exception:self.result="unknown" if self.sent else "refused"
        finally:fence.close()

if __name__=="__main__":
    try:worker()
    except Exception:sys.exit(1)
