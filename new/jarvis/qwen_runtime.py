"""Verified, private Qwen 3.5 2B CPU multimodal server. No lookup or network fallback."""
from __future__ import annotations

import ctypes
import hashlib
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import stat
import subprocess
import time

from .local_ai import LocalAI

MODEL = "Qwen_Qwen3.5-2B-Q4_K_M.gguf"
MMPROJ = "mmproj-Qwen_Qwen3.5-2B-f16.gguf"
MODEL_SHA = "57a1085840f497d764a7fc5d346922dbde961efb54cc792ea81d694fd846a1d8"
MMPROJ_SHA = "044a0ea136cca70711ae16e23b24d754b44eab6f2462d187aee4d7c7a9503d36"
MODEL_SIZE = 1396198496
MMPROJ_SIZE = 668227136
LOOPBACK = "127.0.0.1"
GIB = 1024**3
MIB = 1024**2
DEFAULT_MEMORY = (3584*MIB,1536*MIB)
VISION_ADMISSION = 4608*MIB


class Failure(Exception):
    """Only fixed status codes cross the worker boundary."""


def _present(path):
    # A broken link or inaccessible object is not an absent portable folder.
    # Never silently fall back from a present but untrusted local candidate.
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def default_root():
    # Portable release layout first. Existing users retain the exact formerly
    # verified model location only if the portable folder is absent.
    exe = Path(os.environ.get("JARVIS_LAUNCHER_EXE", ""))
    if (os.environ.get("JARVIS_LAUNCHER_PROTOCOL") == "launcher-context-v1"
            and exe.is_absolute() and len(exe.parents) > 1 and exe.suffix.lower() == ".exe"):
        portable, legacy = exe.parent/"models"/"qwen", exe.parents[1]/"QA-skydive-local-ai-next"
    else:
        here = Path(__file__).resolve()
        portable = here.parents[2]/"models"/"qwen" if len(here.parents)>2 else here.parents[1]/"models"/"qwen"
        legacy = here.parents[3]/"QA-skydive-local-ai-next" if len(here.parents)>3 else here.parents[1]
    return portable


def local_root(folder):
    path = Path(folder) if folder else default_root()
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("//", "\\")):
        raise Failure("missing")
    if os.name == "nt" and ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
        raise Failure("missing")
    return path


def _ordinary(path, directory=False):
    data = path.lstat()
    if (getattr(data,"st_file_attributes",0) & getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)
            or not (stat.S_ISDIR(data.st_mode) if directory else stat.S_ISREG(data.st_mode))):
        raise Failure("integrity")
    return data


def check_files(folder, cancelled, *, memory_ok=None, visual=False):
    root = local_root(folder)
    if cancelled.is_set():
        raise Failure("cancelled")
    model, projector, runtime = root/MODEL, root/MMPROJ, root/"llama-runtime"
    try:
        # Check ancestors before reading files. A directory junction or symlink
        # anywhere in the chosen path must not redirect the pinned verification.
        for directory in reversed((root,*root.parents)):
            _ordinary(directory, directory=True)
        _ordinary(runtime, directory=True)
        if not _present(model) and _present(root/"qwen2.5-1.5b-instruct-q4_k_m.gguf"):
            raise Failure("legacy_model")
        model_stat = _ordinary(model)
        projector_stat = _ordinary(projector) if visual else None
        pins = json.loads(Path(__file__).with_name("qwen_runtime.json").read_text("utf8"))
        if model_stat.st_size != MODEL_SIZE or (visual and projector_stat.st_size != MMPROJ_SIZE) or {f.name for f in runtime.iterdir()} != pins.keys():
            raise Failure("integrity")
        next_memory_check = 0.0
        for file, expected in [(model, MODEL_SHA), *([(projector, MMPROJ_SHA)] if visual else []), *((runtime/k, v) for k,v in pins.items())]:
            _ordinary(file)
            digest = hashlib.sha256()
            with file.open("rb") as stream:
                while True:
                    if cancelled.is_set():
                        raise Failure("cancelled")
                    # Check memory in the long hash phase as well as before/after.
                    # The SHA is never skipped or cached by timestamp.
                    if memory_ok is not None and time.monotonic() >= next_memory_check:
                        if not memory_ok():
                            raise Failure("memory")
                        next_memory_check = time.monotonic() + .25
                    block = stream.read(4*1024*1024)
                    if not block:
                        break
                    digest.update(block)
            if digest.hexdigest() != expected:
                raise Failure("integrity")
    except FileNotFoundError as exc:
        raise Failure("missing") from exc
    except (OSError,ValueError) as exc:
        raise Failure("integrity") from exc
    return model, runtime


def containment(proc):
    """A non-inheritable Windows job owns only this child, even on parent crash."""
    from ctypes import wintypes as wt
    size = ctypes.c_size_t
    class Limits(ctypes.Structure):
        _fields_ = [("per_process",ctypes.c_int64),("per_job",ctypes.c_int64),
                    ("flags",wt.DWORD),("low",size),("high",size),("count",wt.DWORD),
                    ("affinity",size),("priority",wt.DWORD),("schedule",wt.DWORD)]
    class Extended(ctypes.Structure):
        _fields_ = [("limits",Limits),("counters",ctypes.c_uint64*6),("memory",size*4)]
    kernel = ctypes.WinDLL("kernel32",use_last_error=True)
    create = kernel.CreateJobObjectW
    create.argtypes = (ctypes.c_void_p,wt.LPCWSTR)
    create.restype = wt.HANDLE
    configure = kernel.SetInformationJobObject
    configure.argtypes = (wt.HANDLE,ctypes.c_int,ctypes.c_void_p,wt.DWORD)
    assign = kernel.AssignProcessToJobObject
    assign.argtypes = (wt.HANDLE,wt.HANDLE)
    close = kernel.CloseHandle
    close.argtypes = (wt.HANDLE,)
    job = create(None,None)
    if not job:
        raise Failure("ownership")
    limits = Extended()
    limits.limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not configure(job,9,ctypes.byref(limits),ctypes.sizeof(limits)) or not assign(job,int(proc._handle)):
        close(job)
        raise Failure("ownership")
    def release():
        if not close(job):
            raise Failure("ownership")
    return release


class OwnedRuntime:
    def __init__(self):
        self.proc = self.client = self.release = None
        self._memory_policy = lambda:DEFAULT_MEMORY
        self.visual = False

    def set_memory_policy(self, policy):
        self._memory_policy = policy

    def set_visual_mode(self, visual):
        if self.proc is not None or type(visual) is not bool:raise Failure("ownership")
        self.visual=visual

    def _admission(self):
        return max(self._memory_policy()[0],VISION_ADMISSION if self.visual else 0)

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def owns(self, sock):
        if not self.alive() or sock.getpeername() != (LOOPBACK,self.port):
            return False
        peer = sock.getsockname()
        try:
            # Match the established server end, not just a PID observed during startup.
            return any(c.laddr == (LOOPBACK,self.port) and c.raddr == peer and c.status=="ESTABLISHED"
                       for c in self.process.net_connections(kind="tcp")) and self.alive()
        except Exception:
            return False

    def start(self, folder, cancelled, progress):
        if self.proc is not None or self.release is not None or self.client is not None:
            raise Failure("ownership")
        try:
            self._start(folder,cancelled,progress)
        except BaseException:
            # Even direct callers need cleanup on a partially started server.
            # The handle belongs only to this instance; never terminate by name.
            self.close()
            raise

    def _start(self, folder, cancelled, progress):
        import psutil
        if psutil.virtual_memory().available < self._admission():
            raise Failure("memory")
        progress("checking")
        model, runtime = check_files(folder, cancelled,
                                     memory_ok=lambda:psutil.virtual_memory().available >= self._admission(), visual=self.visual)
        with socket.socket() as listener:
            listener.bind((LOOPBACK,0))
            self.port = listener.getsockname()[1]
        key = secrets.token_hex(24)
        env = {k:v for k,v in os.environ.items() if k.upper() in
               {"SYSTEMROOT","WINDIR","TEMP","TMP","NUMBER_OF_PROCESSORS","PROCESSOR_ARCHITECTURE"}}
        env.update(LLAMA_API_KEY=key, PATH=str(runtime)+os.pathsep+os.path.join(env["SYSTEMROOT"],"System32"))
        threads=str(max(1,min(4,os.cpu_count() or 2))) if self.visual else "2"
        args = [str(runtime/"llama-server.exe"),"--model",str(model),"--alias","jarvis-local",
                "--host",LOOPBACK,"--port",str(self.port),"--threads",threads,"--threads-batch",threads,
                "--ctx-size","2048","--parallel","1","--n-gpu-layers","0","--cache-ram","0",
                *(["--mmproj",str(model.parent/MMPROJ),"--no-mmproj-offload",
                   "--image-min-tokens","16","--image-max-tokens","256"] if self.visual else ["--no-mmproj"]),
                "--reasoning","off","--chat-template-kwargs",'{"enable_thinking":false}',
                "--batch-size","256","--ubatch-size","128","--offline","--no-webui","--log-disable"]
        if cancelled.is_set():
            raise Failure("cancelled")
        if psutil.virtual_memory().available < self._admission():
            raise Failure("memory")
        progress("loading")
        self.proc = subprocess.Popen(args,executable=args[0],cwd=runtime,env=env,stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        self.release = containment(self.proc)
        self.process = psutil.Process(self.proc.pid)
        deadline = time.monotonic()+60
        while not cancelled.wait(.12):
            if not self.alive():
                raise Failure("runtime")
            if time.monotonic() >= deadline:
                raise Failure("timeout")
            if psutil.virtual_memory().available < self._memory_policy()[1]:
                raise Failure("memory")
            if not any(c.status == "LISTEN" and c.laddr == (LOOPBACK,self.port)
                       for c in self.process.net_connections(kind="tcp")):
                continue
            conn = http.client.HTTPConnection(LOOPBACK,self.port,timeout=.6)
            try:
                conn.connect()
                if not self.owns(conn.sock):
                    raise Failure("ownership")
                conn.request("GET","/health",headers={"Authorization":"Bearer "+key,"Connection":"close"})
                response = conn.getresponse()
                if response.status == 200:
                    self.client = LocalAI(enabled=True,port=self.port,api_key=key,timeout=65,
                                          verify_peer=self.owns)
                    return
            except (OSError,http.client.HTTPException):
                pass
            finally:
                conn.close()
        raise Failure("cancelled")

    def close(self):
        error = False
        if self.client is not None:
            client,self.client = self.client,None
            try:
                client.disable()
            except Exception:
                error = True
        if self.release is not None:
            release,self.release = self.release,None
            try:
                release()
            except Exception:
                error = True
        proc = self.proc
        if proc is not None:
            if self.alive():
                try:
                    proc.terminate()
                except OSError:
                    pass
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                try:
                    if self.alive():
                        proc.kill()
                    proc.wait(timeout=1)
                except (OSError,subprocess.TimeoutExpired) as exc:
                    # Preserve the exact owned handle for further cleanup, not
                    # a false idle/closed result.
                    raise Failure("ownership") from exc
            if self.alive():
                raise Failure("ownership")
            self.proc = None
        if error:
            raise Failure("ownership")
