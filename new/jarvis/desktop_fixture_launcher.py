"""Explicit settings-only owned synthetic desktop fixture. No general input API.

The packaged graphical runner remains the sole source of physical permission.
No caller paths, coordinates, process IDs, shell, model, arbitrary arguments,
user profile or end-user window selection. Nothing runs on import/construct.
"""
from __future__ import annotations
from dataclasses import dataclass,field
from pathlib import Path
import hashlib,importlib.util,os,secrets,stat,struct,subprocess,sys,threading,time,types
from types import MappingProxyType

_PINS=MappingProxyType({
    'fixture_runner.py':'58ae330f87ca5be370d550b6b30cca811f4bed79019971efb30eb4f4be82fceb',
    'JarvisDesktopFixture.exe':'85324a1e9d19795bb7bdbd59a3e13175c0112ac4ea5c2a839193d6c9f464dc2c',
    'JarvisDesktopFixture.cs':'fad0399bf34423c0615458f7b08687ced41d556a19349096c178f895119c50b3',
    'JarvisDesktopFixture.manifest':'05c9e47d811554e45200dfce741fdb0c86d775233e4518200f38fd3dc6c8d848',
    'new/jarvis/desktop_session.py':'74cdcff186127caccb77347eb78d6fbe4984fbf91d437d84a6de9fe245609626',
    'new/jarvis/desktop_native.py':'a7eb363844622a24142a076d9897da66d597db89ac4ea75d0936c4d9b59e02e2',
    'new/jarvis/desktop_win32.py':'de76135736f6ca7d6541a0956687c52f7cd06efe963ece30738fcd0ce513bbd2',
    'new/jarvis/desktop_fixture_handoff.py':'dc30381f6b4f7459be73b58b884bdf438c0bdf52df57ab9e5906b0a798dbc80e',
    'new/jarvis/freefall_uia.py':'05c66fe9e0ee3c810167f6f7aa64b8102f80a190932afe704ae7836030473964',
})
MAX_FILE=1<<20
TIMEOUT=105.0 # 30s graphical permission + 65s fixture runner + bounded cleanup
_TOKEN='JARVIS_PRODUCT_FIXTURE_TOKEN'
# Exact waiting bootstrap. Parent assigns the outer Job before sending GO.
# Runner source is rehashed and compiled from those exact bytes, not reopened.
_BOOTSTRAP=r"""import os,sys,hashlib,secrets,ctypes as C,types
from pathlib import Path
from ctypes import wintypes as W
key=os.environ.pop('JARVIS_PRODUCT_FIXTURE_TOKEN','')
if os.name!='nt' or len(key)!=64 or sys.stdin is None:raise SystemExit(2)
line=sys.stdin.buffer.readline(129)
if not secrets.compare_digest(line,('FIXTURE_GUI_GO\t'+key+'\n').encode('ascii')):raise SystemExit(2)
k=C.WinDLL('kernel32',use_last_error=True)
get=k.GetCurrentProcess;get.argtypes=[];get.restype=W.HANDLE
member=k.IsProcessInJob;member.argtypes=[W.HANDLE,W.HANDLE,C.POINTER(W.BOOL)];member.restype=W.BOOL
answer=W.BOOL()
if not member(get(),None,C.byref(answer)) or not answer.value:raise SystemExit(2)
p=Path.cwd()/'fixture_runner.py'
with p.open('rb') as f:body=f.read(1048577)
if len(body)>1048576 or hashlib.sha256(body).hexdigest()!='58ae330f87ca5be370d550b6b30cca811f4bed79019971efb30eb4f4be82fceb':raise SystemExit(2)
sys.argv=[str(p),'--live-fixture-only']
program=compile(body,str(p),'exec')
module=types.ModuleType('__main__');module.__file__=str(p);module.__package__=None;sys.modules['__main__']=module
exec(program,module.__dict__)
"""

class _Unavailable(RuntimeError):pass


def _ordinary(info,directory=False):
    return (not (getattr(info,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0))
            and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)))


def _directory(path):
    if not path.is_absolute() or '..' in path.parts or str(path).startswith(('//','\\\\')):raise _Unavailable()
    for item in reversed((path,*path.parents)):
        if not _ordinary(item.lstat(),True):raise _Unavailable()
    if path.resolve(strict=True)!=path:raise _Unavailable()


def _fixed_drive(path):
    if os.name!='nt':raise _Unavailable()
    import ctypes as C
    from ctypes import wintypes as W
    f=C.WinDLL('kernel32',use_last_error=True).GetDriveTypeW;f.argtypes=[W.LPCWSTR];f.restype=W.UINT
    if f(path.anchor)!=3:raise _Unavailable()


def _open_lease(path):
    """Share-read only handles deny writes/deletes while verified code may run."""
    if not _ordinary(path.lstat()):raise _Unavailable()
    import ctypes as C,msvcrt
    from ctypes import wintypes as W
    k=C.WinDLL('kernel32',use_last_error=True)
    create=k.CreateFileW;create.argtypes=[W.LPCWSTR,W.DWORD,W.DWORD,C.c_void_p,W.DWORD,W.DWORD,W.HANDLE];create.restype=W.HANDLE
    close=k.CloseHandle;close.argtypes=[W.HANDLE];close.restype=W.BOOL
    handle=create(str(path),0x80000000,1,None,3,0x00200000,None) # GENERIC_READ/share READ/OPEN_EXISTING/no reparse follow
    if handle in (None,0,C.c_void_p(-1).value):raise _Unavailable()
    try:fd=msvcrt.open_osfhandle(int(handle),os.O_RDONLY|os.O_BINARY)
    except Exception:close(handle);raise
    try:return os.fdopen(fd,'rb',closefd=True)
    except Exception:os.close(fd);raise


class _Lease:
    def __init__(self,root,*,opener=_open_lease):
        self.root=root;self.streams=[];self.runner=None
        try:
            _directory(root)
            for name,expected in _PINS.items():
                path=root.joinpath(*name.split('/'))
                _directory(path.parent)
                if not _ordinary(path.lstat()):raise _Unavailable()
                stream=opener(path);self.streams.append(stream)
                info=os.fstat(stream.fileno())
                if not _ordinary(info) or not 1<=info.st_size<=MAX_FILE:raise _Unavailable()
                raw=stream.read(MAX_FILE+1)
                if len(raw)!=info.st_size or hashlib.sha256(raw).hexdigest()!=expected:raise _Unavailable()
                if name=='fixture_runner.py':self.runner=raw
            if self.runner is None:raise _Unavailable()
        except Exception:
            self.close();raise
    def close(self):
        good=True
        for stream in reversed(self.streams):
            try:stream.close()
            except Exception:good=False
        self.streams=[]
        return good


def _bundle():
    # Exact application source payload location, never from an environment setting.
    root=Path(__file__).absolute().parent.parent/'assets'/'desktop_fixture'
    _fixed_drive(root)
    return _Lease(root)


def _python_host():
    if (os.name!='nt' or getattr(sys,'frozen',False) or sys.version_info[:2]!=(3,12)
            or struct.calcsize('P')!=8):raise _Unavailable()
    running=Path(sys.executable)
    if (not running.is_absolute() or running.name.casefold() not in ('python.exe','pythonw.exe')
            or running.parent!=Path(sys.prefix)/'Scripts'):raise _Unavailable()
    _fixed_drive(running);_directory(running.parent)
    host=running.parent/'python.exe' # same managed venv sibling used by launcher Ready
    if not _ordinary(running.lstat()) or not _ordinary(host.lstat()) or host.resolve(strict=True)!=host:raise _Unavailable()
    if importlib.util.find_spec('tkinter') is None:raise _Unavailable()
    return host


def _runner(lease):
    # No normal import path or side effects from __main__; verified exact source.
    name='_jarvis_owned_fixture_'+secrets.token_hex(8)
    mod=types.ModuleType(name);mod.__file__=str(lease.root/'fixture_runner.py');sys.modules[name]=mod
    try:exec(compile(lease.runner,mod.__file__,'exec'),mod.__dict__)
    finally:sys.modules.pop(name,None)
    return mod


def _system_root():
    import ctypes as C
    from ctypes import wintypes as W
    f=C.WinDLL('kernel32',use_last_error=True).GetWindowsDirectoryW
    f.argtypes=[W.LPWSTR,W.UINT];f.restype=W.UINT
    buf=C.create_unicode_buffer(32768);length=f(buf,len(buf))
    if not 0<length<len(buf) or length!=len(buf.value):raise _Unavailable()
    root=Path(buf.value);_fixed_drive(root);_directory(root)
    return str(root)


def _spawn(lease,host,token):
    # No inherited credentials, PYTHONPATH, user paths or general command arguments.
    system=_system_root()
    env={'SystemRoot':system,'WINDIR':system,'PATH':str(Path(system)/'System32'),
         'PYTHONNOUSERSITE':'1','PYTHONDONTWRITEBYTECODE':'1','PYTHONUTF8':'1',
         'LOCALAPPDATA':str(lease.root),'APPDATA':str(lease.root),'USERPROFILE':str(lease.root),
         'TEMP':str(lease.root),'TMP':str(lease.root),_TOKEN:token}
    return subprocess.Popen([str(host),'-I','-B','-c',_BOOTSTRAP],cwd=lease.root,env=env,shell=False,
        stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,bufsize=0,creationflags=0x08000000)


def _terminate_job(job):
    """Terminate only the known outer Job; verify accounting before releasing it."""
    C,W=job.C,job.W
    f=C.WinDLL('kernel32',use_last_error=True).TerminateJobObject;f.argtypes=[W.HANDLE,W.UINT];f.restype=W.BOOL
    return bool(job.handle and f(job.handle,1))


@dataclass(frozen=True)
class FixtureSnapshot:
    generation:int
    state:str
    active:bool
    can_start:bool
    action:str=''
    target:tuple|None=None


@dataclass(eq=False)
class _Turn:
    generation:int
    cancel:threading.Event=field(default_factory=threading.Event)
    gate:threading.Event=field(default_factory=threading.Event)
    admitted:bool=False
    request:tuple|None=None
    serial:int=0
    target:tuple|None=None


class DesktopFixtureLauncher:
    """One bounded explicit graphical fixture run; UI polls snapshots only."""
    def __init__(self):
        self._lock=threading.RLock();self._turn=None;self._generation=0;self._state='idle'
        self._closed=False;self._blocked=False;self._retained=None;self._action=''

    def snapshot(self):
        with self._lock:return FixtureSnapshot(self._generation,self._state,self._turn is not None,
            self._turn is None and not self._closed and not self._blocked,self._action,
            self._turn.target if self._turn and not self._turn.cancel.is_set() else None)

    def start_confirmed(self,*,user_confirmed=False,action='',text=''):
        if user_confirmed is not True or type(action) is not str or type(text) is not str:return False
        if action:
            from . import desktop_actions,task_cancel
            if not desktop_actions.valid(action,text):return False
            serial=task_cancel.generation()
        elif text:return False
        with self._lock:
            if self._closed or self._blocked or self._turn is not None:return False
            self._generation+=1;turn=_Turn(self._generation);self._turn=turn;self._state='checking'
            self._action=action
            if action:turn.request=(action,text);turn.serial=serial
            try:
                worker=threading.Thread(target=self._work,args=(turn,),daemon=True,name='JARVIS-owned-fixture')
                worker.start();turn.admitted=True;return True
            except Exception:
                # Thread.start may have started then raised: private gate prevents work.
                turn.cancel.set();self._turn=None;self._state='unavailable';return False
            finally:turn.gate.set()

    def cancel(self):
        with self._lock:
            if self._turn is None:return False
            self._turn.cancel.set();self._state='cancelling';return True

    def shutdown(self):
        with self._lock:
            self._closed=True;self.cancel()

    def _set_state(self,turn,state):
        with self._lock:
            if self._turn is turn and not turn.cancel.is_set():self._state=state

    def _finish(self,turn,status,retained=None,*,go_sent=False):
        with self._lock:
            if self._turn is not turn:return
            if retained is not None:self._retained=retained;self._blocked=True
            elif turn.cancel.is_set() and not (turn.request and status=='confirmed'):status='stopped_unconfirmed' if go_sent else 'cancelled'
            self._state=status;self._turn=None

    def _send_go(self,turn,proc,token):
        # The message is < 128 bytes into a new empty unbuffered pipe. Holding
        # the lock across exactly one send orders user STOP against admission.
        with self._lock:
            if self._turn is not turn or turn.cancel.is_set():return False
            self._state='awaiting_user'
            line=('FIXTURE_GUI_GO\t'+token+'\n').encode('ascii')
            if proc.stdin.write(line)!=len(line):raise _Unavailable()
            proc.stdin.close()
            return True

    @staticmethod
    def _close_pipe(proc):
        if proc is not None:
            try:proc.stdin.close()
            except Exception:pass

    def _cleanup(self,runner,job,proc,attached,interrupt,spawn_attempted):
        """No successful status unless process exit and exact Job zero/close proved."""
        clean=True
        if proc is None and spawn_attempted:clean=False # uncertain child creation
        if proc is not None:
            try:
                live=proc.poll() is None
                if interrupt:
                    if attached:
                        # Even an exited parent may leave an owned descendant.
                        if _terminate_job(job) is not True:clean=False
                    elif live:proc.terminate() # never released GO, exact waiting child only
                elif live:clean=False
                proc.wait(timeout=2.)
                if proc.poll() is None:clean=False
            except Exception:clean=False
            self._close_pipe(proc)
        if job is not None:
            try:
                result=runner.finish_owned_job(job)
                if result.status!='confirmed':clean=False
            except Exception:clean=False
            if not clean:
                # Best-effort kill-on-close only the same job. No retry of
                # an input action; inability to attest zero remains uncertain.
                try:job.close()
                except Exception:pass
        return clean

    def _work(self,turn):
        turn.gate.wait()
        with self._lock:
            if not turn.admitted or self._turn is not turn:return
        if turn.request:
            from . import desktop_actions
            try:desktop_actions.run(self,turn)
            except Exception:self._finish(turn,'cleanup_unconfirmed',(turn.generation,))
            return
        lease=runner=job=proc=None;attached=False;spawn_attempted=False;go_sent=False;interrupt=False
        status='unavailable';deadline=time.monotonic()+TIMEOUT
        try:
            if turn.cancel.is_set():status='cancelled';return
            lease=_bundle();host=_python_host();runner=_runner(lease)
            if turn.cancel.is_set():status='cancelled';return
            if time.monotonic()>=deadline:status='timeout_unconfirmed';return
            job=runner._OwnedJob();token=secrets.token_hex(32)
            spawn_attempted=True;proc=_spawn(lease,host,token)
            attached=job.attach(proc) is True
            if not attached:status='refused';interrupt=True;return
            if turn.cancel.is_set():status='cancelled';interrupt=True;return
            # Mark uncertainty before attempting GO; partial write is never replayed.
            go_sent=True
            if not self._send_go(turn,proc,token):go_sent=False;status='cancelled';interrupt=True;return
            while True:
                if turn.cancel.is_set():status='stopped_unconfirmed';interrupt=True;break
                if time.monotonic()>=deadline:status='timeout_unconfirmed';interrupt=True;break
                code=proc.poll()
                if code is not None:
                    status='confirmed' if type(code) is int and code==0 else 'refused' if type(code) is int and code==2 else 'unconfirmed'
                    break
                turn.cancel.wait(.05)
        except Exception:
            status='stopped_unconfirmed' if turn.cancel.is_set() and go_sent else 'unconfirmed' if go_sent else 'cancelled' if turn.cancel.is_set() else 'unavailable'
            interrupt=proc is not None or spawn_attempted
        finally:
            clean=self._cleanup(runner,job,proc,attached,interrupt,spawn_attempted)
            if clean:
                if lease is not None and not lease.close():clean=False
            if not clean:
                self._finish(turn,'cleanup_unconfirmed',(job,proc,lease));return
            # STOP that arrives after child exit but before cleanup cannot prove
            # whether MOVE occurred. Commit result under the same lock as STOP.
            self._finish(turn,status,go_sent=go_sent)


# Product-only lazy singleton: STOP/shutdown never create an instance.
_singleton_lock=threading.Lock()
_singleton=None
_singleton_closed=False

def get_launcher():
    global _singleton
    with _singleton_lock:
        if _singleton_closed:raise RuntimeError("fixture launcher unavailable")
        if _singleton is None:_singleton=DesktopFixtureLauncher()
        return _singleton

def cancel_if_exists():
    with _singleton_lock:current=_singleton
    return current.cancel() if current is not None else False

def shutdown_if_exists():
    global _singleton_closed
    with _singleton_lock:
        _singleton_closed=True;current=_singleton
    if current is not None:current.shutdown()
