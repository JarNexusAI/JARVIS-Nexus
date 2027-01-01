"""Explicit bounded classic Notepad static menubar observation. Read-only."""
from __future__ import annotations
import json,math,subprocess,sys,threading,time
from pathlib import Path
from dataclasses import dataclass,asdict
if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from jarvis import vision_reader as v,vision_activity as activity,notepad_anchor as native_anchor,task_cancel
else:
    from . import vision_reader as v,vision_activity as activity,notepad_anchor as native_anchor,task_cancel

clock=time.monotonic
require=v.require
DURATION=8.0
MAX_SAMPLES=40
MAX_PACKETS=8
MAX_LINE=128
AGE=.75
HEARTBEAT=1.25
SILENCE=1.8
FIRST_PACKET=2.5
FINAL_MARGIN=.20
KINDS=frozenset(("baseline","stable","layout_changed","ended","bounded"))
TERMINAL=frozenset(("ended","bounded"))

@dataclass(frozen=True)
class Result:
    status:str
    changes:int=0
    def public_data(self):
        return {"status":self.status,"changes":self.changes if self.status in ("confirmed","bounded") else 0}

def _sample(pin,n,deadline):
    """One full stable native metadata read, no document or model."""
    require(type(pin) is v.Pin and pin.app=="notepad_items" and pin.class_name=="Notepad","unsupported")
    require(clock()<deadline,"timeout")
    native_anchor.require_pmv2(n)
    v.verify(pin)
    before=native_anchor.root_geometry(pin,n)
    a=v._notepad_item_scan(pin,deadline,n)
    b=v._notepad_item_scan(pin,deadline,n)
    require(a==b,"unstable")
    after=native_anchor.root_geometry(pin,n)
    v.verify(pin)
    require(before==after and n.quick(pin),"stale")
    band,lang,rows=b
    require(lang in v._NOTEPAD_MENU_LOCALES and len(rows)==5,"unsupported")
    require(native_anchor.contains(after[0],band[2]),"stale")
    # Private identity and geometry. No raw captions or handles serialized.
    identity=(band[0],band[1],lang,tuple((sub,cmd) for sub,cmd,_ in rows),after[1])
    geometry=(band[2],after[0],tuple(rect for _,_,rect in rows))
    require(clock()<deadline,"timeout")
    return identity,geometry

def _packet(seq,kind,stamp):
    line=json.dumps([1,seq,stamp,kind],separators=(",",":"),ensure_ascii=True)+"\n"
    require(kind in KINDS and 0<=seq<MAX_PACKETS and len(line.encode("ascii"))<=MAX_LINE)
    return line

def decode_packet(line,previous,deadline,*,now=None):
    require(type(line) is bytes and 0<len(line)<=MAX_LINE and line.endswith(b"\n"))
    data=json.loads(line)
    require(type(data) is list and len(data)==4)
    version,seq,stamp,kind=data
    now=clock() if now is None else now
    require(type(version) is int and version==1 and type(seq) is int and 0<=seq<MAX_PACKETS)
    require(type(stamp) is float and math.isfinite(stamp) and 0<=now-stamp<=AGE and stamp<=deadline,"stale")
    require(type(kind) is str and kind in KINDS)
    if previous is None:require(seq==0 and kind=="baseline","unstable")
    else:
        prior_seq,prior_stamp,prior_kind=previous
        require(prior_kind not in TERMINAL and seq==prior_seq+1 and stamp>=prior_stamp and kind!="baseline","unstable")
        require(0<stamp-prior_stamp<=SILENCE,"stale")
    if kind=="ended":require(stamp>=deadline-FINAL_MARGIN-.05,"unstable")
    return seq,stamp,kind

def stream(pin,deadline,*,emit):
    """Owned worker only. Parent deadline includes launch, not an extension."""
    now=clock()
    require(type(deadline) is float and math.isfinite(deadline) and 0<deadline-now<=DURATION,"timeout")
    n=v.u.NativeCalculator()
    with native_anchor.own_worker_pmv2(n):
        identity,geometry=_sample(pin,n,deadline)
        samples=1;packets=0;stable=0
        last_emit=clock()
        emit(_packet(packets,"baseline",last_emit));packets+=1
        while True:
            now=clock()
            require(now<deadline,"timeout")
            if now>=deadline-FINAL_MARGIN:
                emit(_packet(packets,"ended",now));return
            if samples>=MAX_SAMPLES or packets>=MAX_PACKETS-1:
                emit(_packet(packets,"bounded",now));return
            time.sleep(min(.4 if stable>=3 else .12,max(0,deadline-FINAL_MARGIN-now)))
            now=clock()
            require(now<deadline,"timeout")
            if now>=deadline-FINAL_MARGIN:
                emit(_packet(packets,"ended",now));return
            next_identity,next_geometry=_sample(pin,n,deadline)
            samples+=1
            require(next_identity==identity,"unstable")
            now=clock()
            require(now<deadline,"timeout")
            if next_geometry!=geometry:
                # Two agreeing native scans inside _sample; do not follow or
                # highlight any target. Only notify that layout changed.
                geometry=next_geometry;stable=0
                emit(_packet(packets,"layout_changed",now));packets+=1;last_emit=now
            else:
                stable+=1
                if now-last_emit>=HEARTBEAT and deadline-FINAL_MARGIN-last_emit>SILENCE-.10:
                    emit(_packet(packets,"stable",now));packets+=1;last_emit=now

def worker():
    raw=sys.stdin.buffer.readline(1025)
    require(0<len(raw)<=1024 and raw.endswith(b"\n"))
    payload=json.loads(raw)
    require(type(payload) is list and len(payload)==2)
    params,deadline=payload
    pin=v.Pin(**params)
    require(pin.app=="notepad_items" and pin.class_name=="Notepad","unsupported")
    v.verify(pin)
    stream(pin,deadline,emit=lambda line:print(line,end="",flush=True))

class ObservationSession:
    """One explicit selected foreground, finite worker, never global polling."""
    def __init__(self,hwnd,pid):
        self._pin=v.pin_now("notepad_items",hwnd,pid)
        self._generation=task_cancel.generation()
        self._stop=threading.Event()
        self._lock=threading.Lock()
        self._phase="new"
        self._until=clock()+30
        self._deadline=0.
        self._activity=None
        self._latest=None
        self._changes=0
        self._protocol_error=None
        self._eof=False
        self._result=None
        self._published=False

    def valid(self):
        return not self._stop.is_set() and task_cancel.current(self._generation) and clock()<self._until

    def cancel(self):
        self._stop.set()
        fence=self._activity
        if fence is not None:fence.close()

    def confirm(self,parent):
        from PySide6.QtWidgets import QMessageBox
        from PySide6.QtCore import QTimer
        require(self._phase=="new" and self.valid(),"cancelled")
        self._phase="asking"
        p=self._pin
        box=QMessageBox(parent)
        box.setWindowTitle("JARVIS — краткое наблюдение")
        box.setText(f"Классический Блокнот · PID {p.pid} · окно {p.hwnd:X}\n"
                    "Наблюдать только структуру и положение верхнего меню до 8 секунд? "
                    "Без документа, снимков, действий или хранения. Вернитесь в выбранное окно. Новый ввод или STOP завершит наблюдение.")
        yes=box.addButton("Разрешить",QMessageBox.AcceptRole)
        no=box.addButton("Отмена",QMessageBox.RejectRole)
        box.setDefaultButton(no);box.setEscapeButton(no)
        timer=QTimer(box);timer.timeout.connect(lambda:None if self.valid() else box.reject())
        timer.start(80)
        try:box.exec()
        finally:timer.stop()
        return self._approve(box.clickedButton() is yes)

    def _approve(self,allowed):
        if self._phase!="asking":return False
        self._phase="ready" if allowed is True and self.valid() else "closed"
        self._until=min(self._until,clock()+12)
        return self._phase=="ready"

    def start(self):
        require(self._phase=="ready" and self.valid(),"cancelled")
        try:
            v.verify(self._pin)
            require(self.valid(),"cancelled")
            self._activity=activity.ActivityFence.begin()
            v.verify(self._pin)
            require(self.valid(),"cancelled")
            problem=self._activity.problem()
            require(problem is None,problem or "activity_unavailable")
            self._deadline=clock()+DURATION
            require(clock()<self._deadline-FINAL_MARGIN,"timeout")
            self._until=self._deadline
            self._phase="running"
            threading.Thread(target=self._run,daemon=True,name="jar-static-observation").start()
        except Exception:
            self.cancel()
            raise

    def _receive(self,proc):
        try:
            for _ in range(MAX_PACKETS+1):
                line=proc.stdout.readline(MAX_LINE+1)
                if not line:
                    with self._lock:self._eof=True
                    return
                require(not self._stop.is_set() and task_cancel.current(self._generation),"cancelled")
                with self._lock:
                    packet=decode_packet(line,self._latest,self._deadline)
                    self._latest=packet
                    if packet[2]=="layout_changed":self._changes+=1
            raise v.Refusal("unavailable")
        except Exception as exc:
            with self._lock:self._protocol_error=v.status(exc)

    def _run(self):
        result=Result("unavailable")
        if not v._gate.acquire(False):
            self._finish(Result("busy"));return
        if v._blocked.is_set():
            v._gate.release();self._finish(Result("cleanup_unconfirmed"));return
        lease=runner=job=proc=reader=None
        attempted=attached=False
        def guard(n):
            require(not self._stop.is_set() and task_cancel.current(self._generation),"cancelled")
            require(clock()<self._deadline,"timeout")
            require(n.quick(self._pin),"stale")
            require(self._activity is not None,"activity_unavailable")
            problem=self._activity.problem()
            require(problem is None,problem or "activity_unavailable")
        try:
            require(not v._blocked.is_set(),"cleanup_unconfirmed")
            with task_cancel.bind(self._stop,self._generation):
                n=v.u.NativeCalculator()
                guard(n);v.verify(self._pin);guard(n)
                lease=v.host._bundle();runner=v.host._runner(lease);job=runner._OwnedJob()
                root=v.host._system_root();exe=v.host._python_host()
                guard(n)
                attempted=True
                proc=subprocess.Popen([str(exe),"-I","-B",str(Path(__file__).resolve())],
                    cwd=Path(__file__).parent,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,bufsize=0,shell=False,creationflags=subprocess.CREATE_NO_WINDOW,
                    env={"SystemRoot":root,"WINDIR":root,"PATH":str(Path(root)/"System32")})
                attached=job.attach(proc) is True
                require(attached)
                guard(n);v.verify(self._pin);guard(n)
                msg=json.dumps([asdict(self._pin),self._deadline]).encode("ascii")+b"\n"
                require(len(msg)<=1024 and proc.stdin.write(msg)==len(msg))
                proc.stdin.close()
                started=clock()
                reader=threading.Thread(target=self._receive,args=(proc,),daemon=True)
                reader.start()
                while proc.poll() is None:
                    guard(n)
                    with self._lock:
                        latest=self._latest;error=self._protocol_error
                    require(error is None,error or "unavailable")
                    require(clock()-(latest[1] if latest is not None else started)<(SILENCE if latest is not None else FIRST_PACKET),"timeout")
                    self._stop.wait(.03)
                guard(n)
                reader.join(.20)
                require(not reader.is_alive(),"timeout")
                with self._lock:
                    latest=self._latest;error=self._protocol_error;eof=self._eof;changes=self._changes
                require(error is None,error or "unavailable")
                require(proc.returncode==0 and eof and latest is not None and latest[2] in TERMINAL)
                guard(n);v.verify(self._pin);guard(n)
                result=Result("confirmed" if latest[2]=="ended" else "bounded",changes)
        except Exception as exc:
            result=Result(v.status(exc))
        finally:
            try:
                clean=v.host.DesktopFixtureLauncher()._cleanup(runner,job,proc,attached,
                    proc is not None and proc.poll() is None,attempted)
                if reader is not None:
                    reader.join(.4);clean=clean and not reader.is_alive()
                if proc is not None:proc.stdout.close()
                if lease is not None:clean=lease.close() and clean
                if not clean:v._blocked.set()
            except Exception:v._blocked.set()
            finally:v._gate.release()
        if v._blocked.is_set():result=Result("cleanup_unconfirmed")
        elif self._stop.is_set() or not task_cancel.current(self._generation):result=Result("cancelled")
        self._finish(result)

    def _finish(self,result):
        with self._lock:
            self._result=result
            self._phase="closed"
            self._until=clock()+.75
        if result.status not in ("confirmed","bounded") and self._activity is not None:self._activity.close()

    def result(self):
        with self._lock:return self._result

    def publish(self,result):
        with self._lock:
            if self._phase!="closed" or self._published or result is not self._result or result is None or not self.valid():
                if not self.valid():self.cancel()
                return Result("cancelled").public_data()
            self._published=True
        try:
            if result.status in ("confirmed","bounded"):
                require(self._activity is not None,"activity_unavailable")
                problem=self._activity.problem();require(problem is None,problem or "activity_unavailable")
                v.verify(self._pin)
                problem=self._activity.problem();require(problem is None,problem or "activity_unavailable")
            return (result if self.valid() else Result("cancelled")).public_data()
        except Exception as exc:
            return Result(v.status(exc) if self.valid() else "cancelled").public_data()
        finally:self.cancel()

if __name__=="__main__":
    try:worker()
    except Exception:sys.exit(1)



