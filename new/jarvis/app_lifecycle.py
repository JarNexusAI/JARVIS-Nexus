"""Explicit JARVIS self lifecycle through a verified guarded launcher.

No registry writes, process creation, or native handles at module import.
Direct/legacy/frozen launcher context cannot enable autostart or restart.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import re
import stat
import subprocess
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

PROTOCOL="launcher-context-v1"
RESTART_PROTOCOL="restart-handoff-v1"
MODES=frozenset({"auto","qt"})
HEX64=re.compile(r"[0-9a-f]{64}\Z")
WAIT_OBJECT_0=0
WAIT_TIMEOUT=258
READY_MS=6000

class LifecycleError(RuntimeError):
    pass

def _unavailable():
    return LifecycleError("\u041d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d \u043d\u043e\u0432\u044b\u0439 \u043b\u0430\u0443\u043d\u0447\u0435\u0440 JARVIS. \u041e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 \u0430\u043a\u0442\u0443\u0430\u043b\u044c\u043d\u044b\u0439 EXE \u0432\u0440\u0443\u0447\u043d\u0443\u044e.")

def _failed():
    return LifecycleError("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u044c \u043f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a. \u0422\u0435\u043a\u0443\u0449\u0438\u0439 JARVIS \u043d\u0435 \u0437\u0430\u043a\u0440\u044b\u0442.")

@dataclass(frozen=True)
class LauncherContext:
    path: str
    sha256: str
    mode: str
    restart_capable: bool=False

def _canonical_executable(value):
    if not isinstance(value,str) or not value or '"' in value or "\x00" in value:
        raise _unavailable()
    path=Path(value)
    if not path.is_absolute() or path.suffix.casefold()!=".exe":
        raise _unavailable()
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or (getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)):
        raise _unavailable()
    return str(path.resolve(strict=True))

def _parent_snapshot():
    import psutil
    pid=os.getppid()
    return pid, psutil.Process(pid).exe()

def capture_launcher_context(env=None, *, parent_snapshot=_parent_snapshot,
                             resolver=_canonical_executable, steam=False):
    """Capture while actual parent launcher is still waiting for UI readiness.

    Never accept inherited path metadata from a direct Python/legacy launcher.
    This is local provenance evidence, not a hostile-user signature check.
    """
    env=os.environ if env is None else env
    try:
        if steam or env.get("JARVIS_STEAM_MODE")=="1" or env.get("JARVIS_LAUNCHER_PROTOCOL")!=PROTOCOL:
            return None
        path=resolver(env.get("JARVIS_LAUNCHER_EXE"))
        digest=env.get("JARVIS_LAUNCHER_SHA256","")
        mode=env.get("JARVIS_UI_REQUESTED_MODE","")
        pid=env.get("JARVIS_LAUNCHER_PID","")
        if not HEX64.fullmatch(digest) or mode not in MODES or not re.fullmatch(r"[1-9][0-9]{0,9}",pid):
            return None
        actual_pid,parent_path=parent_snapshot()
        if type(actual_pid) is not int or actual_pid!=int(pid):
            return None
        if os.path.normcase(resolver(parent_path))!=os.path.normcase(path):
            return None
        return LauncherContext(path,digest,mode,
                               env.get("JARVIS_RESTART_HANDOFF_PROTOCOL")==RESTART_PROTOCOL)
    except Exception:
        return None

def _valid_context(context):
    return (type(context) is LauncherContext and type(context.mode) is str and context.mode in MODES and
            type(context.restart_capable) is bool and isinstance(context.sha256,str) and HEX64.fullmatch(context.sha256) is not None)

def launcher_args(context):
    if not _valid_context(context):
        raise _unavailable()
    return [context.path,"--ui="+context.mode]

def registry_command(context):
    # Only verified absolute executable and fixed enum argument, never command
    # text/PowerShell/shell interpolation. The path is quoted even without spaces.
    args=launcher_args(context)
    if not Path(args[0]).is_absolute() or '"' in args[0] or "\x00" in args[0] or Path(args[0]).suffix.casefold()!=".exe":
        raise _unavailable()
    command='"'+args[0]+'" '+args[1]
    if len(command)>260:
        raise LifecycleError("\u041f\u0443\u0442\u044c EXE \u0441\u043b\u0438\u0448\u043a\u043e\u043c \u0434\u043b\u0438\u043d\u043d\u044b\u0439 \u0434\u043b\u044f \u0430\u0432\u0442\u043e\u0437\u0430\u043f\u0443\u0441\u043a\u0430.")
    return command

def _kernel32():
    if os.name!="nt":
        raise _unavailable()
    return ctypes.WinDLL("kernel32",use_last_error=True)

@contextmanager
def verified_launcher(context):
    """Hold a read-only file handle denying writes/deletes through handoff.

    Verify the release bytes captured from the actual launching process, not
    simply an arbitrary executable named JARVIS. No actual file is opened until
    the user explicitly asks restart/autostart.
    """
    if not _valid_context(context):
        raise _unavailable()
    import msvcrt
    from ctypes import wintypes as w
    path=_canonical_executable(context.path)
    if os.path.normcase(path)!=os.path.normcase(context.path):
        raise _unavailable()
    kernel=_kernel32()
    create=kernel.CreateFileW
    create.argtypes=(w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID,w.DWORD,w.DWORD,w.HANDLE)
    create.restype=w.HANDLE
    close=kernel.CloseHandle;close.argtypes=(w.HANDLE,);close.restype=w.BOOL
    # GENERIC_READ, FILE_SHARE_READ only, OPEN_EXISTING, reject final reparse.
    handle=create(path,0x80000000,1,None,3,0x00200080,None)
    if handle is None or handle==ctypes.c_void_p(-1).value:
        raise _unavailable()
    fd=None
    try:
        fd=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
        handle=None # ownership moved to fd
        os.set_inheritable(fd,False)
        stream=os.fdopen(fd,"rb")
        fd=None # ownership moved to stream
        with stream:
            digest=hashlib.sha256()
            for block in iter(lambda:stream.read(1<<20),b""):
                digest.update(block)
            if digest.hexdigest()!=context.sha256:
                raise _unavailable()
            yield path
    finally:
        if fd is not None:
            os.close(fd)
        if handle is not None:
            close(handle)

class NativeRestartBridge:
    """Own only synchronization/query access to this process and three events.

    Exact kernel process handle is inherited via Windows handle_list; no PID-
    based later reopening, termination permission, kill or arbitrary delay.
    """
    def __init__(self):
        from ctypes import wintypes as w
        self.kernel=_kernel32()
        self.handles=[]
        self.process=self.ready=self.commit_event=self.cancel_event=None
        self.child=None
        self.pid=os.getpid()
        k=self.kernel
        self._close=k.CloseHandle;self._close.argtypes=(w.HANDLE,);self._close.restype=w.BOOL
        self._set=k.SetEvent;self._set.argtypes=(w.HANDLE,);self._set.restype=w.BOOL
        self._wait=k.WaitForSingleObject;self._wait.argtypes=(w.HANDLE,w.DWORD);self._wait.restype=w.DWORD
        try:
            open_process=k.OpenProcess
            open_process.argtypes=(w.DWORD,w.BOOL,w.DWORD);open_process.restype=w.HANDLE
            # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION; no terminate.
            self.process=self._own(open_process(0x00101000,False,self.pid))
            times=k.GetProcessTimes
            times.argtypes=(w.HANDLE,ctypes.POINTER(w.FILETIME),ctypes.POINTER(w.FILETIME),
                            ctypes.POINTER(w.FILETIME),ctypes.POINTER(w.FILETIME))
            times.restype=w.BOOL
            creation,exit_time,kernel_time,user_time=(w.FILETIME() for _ in range(4))
            if not times(self.process,ctypes.byref(creation),ctypes.byref(exit_time),ctypes.byref(kernel_time),ctypes.byref(user_time)):
                raise _failed()
            self.creation=(int(creation.dwHighDateTime)<<32)|int(creation.dwLowDateTime)
            if not self.creation:
                raise _failed()
            event=k.CreateEventW;event.argtypes=(w.LPVOID,w.BOOL,w.BOOL,w.LPCWSTR);event.restype=w.HANDLE
            # Noninheritable until the exact handle-list spawn, unnamed,
            # manual-reset, initially nonsignaled.
            self.ready=self._own(event(None,True,False,None))
            self.commit_event=self._own(event(None,True,False,None))
            self.cancel_event=self._own(event(None,True,False,None))
        except BaseException:
            self.close()
            raise

    def _own(self,handle):
        if not handle or handle==ctypes.c_void_p(-1).value:
            raise _failed()
        number=int(handle)
        if number in self.handles:
            raise _failed()
        self.handles.append(number)
        return number

    def start(self,path,mode):
        if mode not in MODES or tuple(self.handles)!=(self.process,self.ready,self.commit_event,self.cancel_event):
            raise _failed()
        values=(self.creation,self.process,self.ready,self.commit_event,self.cancel_event)
        handoff="--restart-handoff="+str(self.pid)+":" + ":".join(format(v,"x") for v in values)
        startupinfo=subprocess.STARTUPINFO(lpAttributeList={"handle_list":list(self.handles)})
        try:
            for handle in self.handles:
                os.set_handle_inheritable(handle,True)
            self.child=subprocess.Popen([path,"--ui="+mode,handoff],cwd=str(Path(path).parent),
                                        startupinfo=startupinfo,close_fds=True)
        finally:
            for handle in self.handles:
                try:os.set_handle_inheritable(handle,False)
                except OSError:pass

    def acknowledged(self):
        return (self.child is not None and self._wait(self.ready,READY_MS)==WAIT_OBJECT_0
                and self.child.poll() is None)

    def commit(self):
        return self.child is not None and self.child.poll() is None and bool(self._set(self.commit_event))

    def cancel(self):
        if self.cancel_event:
            self._set(self.cancel_event)

    def close(self):
        # These are our own local duplicated/inheritable handles only. Child
        # inherited copies remain valid independently after we close.
        for handle in self.handles:
            try:self._close(handle)
            except Exception:pass
        self.handles.clear()

class RegistryAutostart:
    """Called only for explicit auto/noauto command, no startup migration."""
    def enable(self,command):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\CurrentVersion\Run",0,winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key,"Jarvis",0,winreg.REG_SZ,command)
    def disable(self):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\CurrentVersion\Run",0,winreg.KEY_SET_VALUE) as key:
            try:winreg.DeleteValue(key,"Jarvis")
            except FileNotFoundError:pass

class LifecycleController:
    """Injected boundaries allow mock-only tests for every action path."""
    def __init__(self,context,*,verifier=verified_launcher,bridge_factory=NativeRestartBridge,
                 registry=None,timer_factory=threading.Timer,exit_process=os._exit,graceful=None):
        self.context=context
        self.verifier=verifier
        self.bridge_factory=bridge_factory
        self.registry=registry if registry is not None else RegistryAutostart()
        self.timer_factory=timer_factory
        self.exit_process=exit_process
        self.graceful=graceful
        self._lock=threading.Lock()
        self._pending=False

    def _after_delay(self):
        # Favor UI-owned orderly quit and CORE.close. Preserve existing
        # user-requested self-exit as bounded fallback, never kill other PIDs.
        if self.graceful is None:
            self.exit_process(0)
            return
        try:
            self.graceful()
            watchdog=self.timer_factory(5,self.exit_process,args=(0,))
            watchdog.daemon=True
            watchdog.start()
        except Exception:
            self.exit_process(0)

    def _timer(self,callback=None):
        timer=self.timer_factory(2,callback or self._after_delay)
        timer.daemon=True
        return timer

    def _restart(self):
        if not _valid_context(self.context):
            raise _unavailable()
        if not self.context.restart_capable:
            raise LifecycleError("\u0411\u0435\u0437\u043e\u043f\u0430\u0441\u043d\u044b\u0439 \u0430\u0432\u0442\u043e\u043f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a \u0432 \u044d\u0442\u043e\u0439 \u0441\u0431\u043e\u0440\u043a\u0435 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u0417\u0430\u043a\u0440\u043e\u0439\u0442\u0435 \u0438 \u043e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 JARVIS \u0432\u0440\u0443\u0447\u043d\u0443\u044e.")
        if not self._lock.acquire(blocking=False):
            raise LifecycleError("\u041f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a \u0443\u0436\u0435 \u0433\u043e\u0442\u043e\u0432\u0438\u0442\u0441\u044f.")
        bridge=None
        started=False
        decision=threading.Event()
        committed=threading.Event()
        timer=None
        def shutdown_if_committed():
            # Even a partially started timer cannot shut down the old app
            # if acknowledgement/commit failed. The decision is always set.
            decision.wait()
            if committed.is_set():
                self._after_delay()
        try:
            if self._pending:
                raise LifecycleError("\u0417\u0430\u0432\u0435\u0440\u0448\u0435\u043d\u0438\u0435 \u0443\u0436\u0435 \u0437\u0430\u043f\u0440\u043e\u0448\u0435\u043d\u043e.")
            timer=self._timer(shutdown_if_committed)
            with self.verifier(self.context) as path:
                if os.path.normcase(path)!=os.path.normcase(self.context.path):
                    raise _unavailable()
                bridge=self.bridge_factory()
                bridge.start(path,self.context.mode)
                if not bridge.acknowledged():
                    raise _failed()
                # Prepare the gated timer only after child acknowledgement.
                # If scheduling fails, never signal commit; even a timer
                # partially started by an exception will remain inert.
                timer.start()
                if not bridge.commit():
                    raise _failed()
                self._pending=True
                started=True
                committed.set()
                decision.set()
            return "\u041f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a \u0437\u0430\u043f\u0440\u043e\u0448\u0435\u043d. \u0417\u0430\u043a\u0440\u044b\u0432\u0430\u044e \u0442\u0435\u043a\u0443\u0449\u0438\u0439 JARVIS."
        except LifecycleError:
            if started:
                return "\u041f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a \u0437\u0430\u043f\u0440\u043e\u0448\u0435\u043d."
            raise
        except Exception as exc:
            if started:
                # Shutdown has already been committed and scheduled. Do not
                # misleadingly report a failed handoff/launch another child.
                return "\u041f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a \u0437\u0430\u043f\u0440\u043e\u0448\u0435\u043d."
            raise _failed() from exc
        finally:
            decision.set()
            if not started and timer is not None:
                try:timer.cancel()
                except Exception:pass
            if bridge is not None:
                if not started:
                    try:bridge.cancel()
                    except Exception:pass
                try:bridge.close()
                except Exception:pass
            self._lock.release()

    def execute(self,what):
        if what=="restart":
            return self._restart()
        if what=="exit":
            if not self._lock.acquire(blocking=False):
                raise LifecycleError("\u0417\u0430\u0432\u0435\u0440\u0448\u0435\u043d\u0438\u0435 \u0443\u0436\u0435 \u0437\u0430\u043f\u0440\u043e\u0448\u0435\u043d\u043e.")
            try:
                if self._pending:
                    raise LifecycleError("\u0417\u0430\u0432\u0435\u0440\u0448\u0435\u043d\u0438\u0435 \u0443\u0436\u0435 \u0437\u0430\u043f\u0440\u043e\u0448\u0435\u043d\u043e.")
                self._timer().start()
                self._pending=True
                return "\u0414\u043e \u0432\u0441\u0442\u0440\u0435\u0447\u0438."
            finally:
                self._lock.release()
        if what=="auto":
            if not _valid_context(self.context):
                raise _unavailable()
            with self.verifier(self.context) as path:
                if os.path.normcase(path)!=os.path.normcase(self.context.path):
                    raise _unavailable()
                self.registry.enable(registry_command(self.context))
            return "\u0410\u0432\u0442\u043e\u0437\u0430\u043f\u0443\u0441\u043a \u0432\u043a\u043b\u044e\u0447\u0451\u043d \u0434\u043b\u044f \u0442\u0435\u043a\u0443\u0449\u0435\u0433\u043e EXE."
        if what=="noauto":
            self.registry.disable()
            return "\u0410\u0432\u0442\u043e\u0437\u0430\u043f\u0443\u0441\u043a JARVIS \u043e\u0442\u043a\u043b\u044e\u0447\u0451\u043d."
        raise LifecycleError("\u041d\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u043d\u0430\u044f \u043a\u043e\u043c\u0430\u043d\u0434\u0430 \u0437\u0430\u0432\u0435\u0440\u0448\u0435\u043d\u0438\u044f.")
