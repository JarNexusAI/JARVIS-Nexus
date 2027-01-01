"""Lazy local System.Speech worker with bounded sequential IPC and idle cleanup."""
from __future__ import annotations

import atexit
import base64
from contextlib import contextmanager
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
import uuid


class SpeechCancelled(Exception):
    """Only this request was cancelled; never retry a fallback."""


class SpeechProcessUnreaped(RuntimeError):
    """An owned child may still write; quarantine its output, never retry."""


def check_cancel(cancel_event=None):
    if cancel_event is not None and cancel_event.is_set():
        raise SpeechCancelled("Speech request cancelled")


def _queue_wait(lines, deadline, message, cancel_event=None):
    while True:
        check_cancel(cancel_event)
        remaining=deadline-time.monotonic()
        if remaining<=0:
            raise TimeoutError(message)
        try:
            result=lines.get(timeout=remaining if cancel_event is None else min(.05,remaining))
        except queue.Empty as exc:
            if cancel_event is None:
                raise TimeoutError(message) from exc
            continue
        check_cancel(cancel_event)
        return result


def _stop_owned_child(proc):
    """Act only on this Popen handle; success requires confirmed exit."""
    try:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.)
            except (OSError,subprocess.TimeoutExpired):
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2.)
        if proc.poll() is None:
            raise SpeechProcessUnreaped("Speech child exit unconfirmed")
    except (OSError,subprocess.SubprocessError) as exc:
        raise SpeechProcessUnreaped("Speech child exit unconfirmed") from exc


def run_cancellable(argv, env, cancel_event, timeout=40.):
    """Cancellable owned one-shot fallback; no pipe-output blocking."""
    check_cancel(cancel_event)
    proc=subprocess.Popen(argv,env=env,creationflags=0x08000000,
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    deadline=time.monotonic()+timeout
    try:
        while True:
            check_cancel(cancel_event)
            remaining=deadline-time.monotonic()
            if remaining<=0:
                raise subprocess.TimeoutExpired(argv,timeout)
            try:
                rc=proc.wait(timeout=min(.05,remaining))
            except subprocess.TimeoutExpired:
                continue
            check_cancel(cancel_event)
            if rc:
                raise subprocess.CalledProcessError(rc,argv)
            return
    except BaseException:
        _stop_owned_child(proc)
        raise


class SpeechWorker:
    def __init__(self, idle_seconds=90., timeout=40., startup_timeout=8.):
        self.idle_seconds=float(idle_seconds)
        self.timeout=float(timeout)
        self.startup_timeout=float(startup_timeout)
        self._lock=threading.RLock()
        self._proc=None
        self._helper=None
        self._lines=None
        self._reader=None
        self._timer=None
        self._generation=0
        self._unreaped=False

    @staticmethod
    def _encode(value):
        return base64.b64encode(str(value).encode("utf8")).decode("ascii")

    def _cancel_timer_locked(self):
        self._generation+=1
        if self._timer is not None:
            self._timer.cancel()
            self._timer=None

    def _schedule_idle_locked(self):
        self._cancel_timer_locked()
        generation=self._generation
        process=self._proc
        timer=threading.Timer(self.idle_seconds,self._idle_close,args=(generation,process))
        timer.daemon=True
        self._timer=timer
        timer.start()

    def _idle_close(self,generation,process):
        # A stale timer must neither interrupt a request nor close its successor.
        with self._lock:
            if generation==self._generation and process is self._proc:
                self._stop_locked(graceful=True)

    @staticmethod
    def _read_output(process,lines):
        try:
            for line in process.stdout:
                lines.put(line.rstrip("\r\n"))
        except (OSError,UnicodeError,ValueError):
            pass
        finally:
            lines.put(None)

    @staticmethod
    def _receive(lines,deadline,cancel_event=None):
        result=_queue_wait(lines,deadline,"Speech worker response timeout",cancel_event)
        if result is None:
            raise EOFError("Speech worker closed")
        return result

    @contextmanager
    def _request_lock(self,cancel_event):
        if cancel_event is None:
            with self._lock:
                yield
            return
        while True:
            check_cancel(cancel_event)
            if self._lock.acquire(timeout=.05):
                break
        try:
            check_cancel(cancel_event)
            yield
        finally:
            self._lock.release()

    def _start_locked(self,helper,deadline,cancel_event=None):
        if self._proc is not None:
            if not self._unreaped and self._proc.poll() is None and self._helper==helper:
                return
            self._stop_locked(graceful=False)
        check_cancel(cancel_event)
        env=dict(os.environ)
        env.pop("JT",None);env.pop("JW",None)
        proc=subprocess.Popen([str(helper),"--worker"],stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding="ascii",
            bufsize=1,creationflags=0x08000000,env=env)
        self._proc=proc
        self._helper=helper
        lines=queue.Queue()
        self._lines=lines
        reader=threading.Thread(target=self._read_output,args=(proc,lines),
                                daemon=True,name="JARVIS-TTS-reader")
        self._reader=reader
        reader.start()
        if self._receive(lines,min(deadline,time.monotonic()+self.startup_timeout),cancel_event)!="READY":
            raise ValueError("Speech worker protocol startup failed")

    @staticmethod
    def _send(process,payload,deadline,cancel_event=None):
        # A blocked pipe write is also subject to the request deadline. The
        # sender owns no shared state and exits after the child is terminated.
        check_cancel(cancel_event)
        completion=queue.Queue(maxsize=1)
        def writer():
            try:
                process.stdin.write(payload)
                process.stdin.flush()
                completion.put(True)
            except (OSError,ValueError,UnicodeError):
                completion.put(False)
        threading.Thread(target=writer,daemon=True,name="JARVIS-TTS-writer").start()
        ok=_queue_wait(completion,deadline,"Speech worker write timeout",cancel_event)
        if not ok:
            raise OSError("Speech worker write failed")

    def _stop_locked(self,graceful=False):
        self._cancel_timer_locked()
        proc=self._proc
        if proc is None:
            return
        # Keep this process attached until it has definitely exited. If an OS
        # failure prevents reaping, propagate instead of starting fallback
        # writes to the same WAV while the original worker may still own it.
        allow_graceful=graceful and not self._unreaped
        # A failed reap poisons this worker until this same child is confirmed
        # exited, even if the initial poll itself fails.
        self._unreaped=True
        try:
            if allow_graceful and proc.poll() is None:
                try:
                    self._send(proc,"QUIT\n",time.monotonic()+.3)
                    proc.wait(timeout=.7)
                except (OSError,TimeoutError,subprocess.TimeoutExpired):
                    pass
            _stop_owned_child(proc)
        except (OSError,subprocess.SubprocessError) as exc:
            raise SpeechProcessUnreaped("Speech child exit unconfirmed") from exc
        self._unreaped=False
        # No live writer remains able to write the output: the child is reaped.
        for pipe in (proc.stdin,proc.stdout):
            try:
                pipe.close()
            except (OSError,ValueError):
                pass
        if self._reader is not None:
            self._reader.join(timeout=.5)
        self._proc=self._helper=self._lines=self._reader=None

    def close(self):
        """Graceful idle/app-exit shutdown; safe to call repeatedly."""
        with self._lock:
            self._stop_locked(graceful=True)

    def synthesize(self,helper,text,path,validate,cancel_event=None,*,voice_token=None):
        """Return True for valid WAV; False only when it is safe to retry."""
        helper=Path(helper)
        with self._request_lock(cancel_event):
            self._cancel_timer_locked()
            deadline=time.monotonic()+self.timeout
            try:
                self._start_locked(helper,deadline,cancel_event)
                check_cancel(cancel_event)
                request=uuid.uuid4().hex
                payload=request+"\t"+self._encode(text)+"\t"+self._encode(path)
                if voice_token is not None:
                    payload+="\t"+self._encode(voice_token)
                payload+="\n"
                self._send(self._proc,payload,deadline,cancel_event)
                if self._receive(self._lines,deadline,cancel_event)!=request+"\tOK":
                    raise ValueError("Speech worker protocol response failed")
                if not validate(path):
                    raise ValueError("Speech worker returned invalid PCM WAV")
            except SpeechCancelled:
                self._stop_locked(graceful=False)
                raise
            except (OSError,EOFError,TimeoutError,ValueError,subprocess.SubprocessError):
                self._stop_locked(graceful=False)
                check_cancel(cancel_event)
                return False
            self._schedule_idle_locked()
            check_cancel(cancel_event)
            return True


_worker=SpeechWorker()
atexit.register(_worker.close)


def synthesize(helper,text,path,validate,cancel_event=None):
    return _worker.synthesize(helper,text,path,validate,cancel_event)


def close():
    _worker.close()
