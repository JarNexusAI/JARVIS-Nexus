"""Latest-only native response speech, independent of the action mutex.
No action execution or command/context mutation occurs on this worker.
An owned ready-audio failure may request guarded, queued UI feedback.
"""
from contextlib import contextmanager
import threading


class NativeSpeech:
    def __init__(self,playback,reserve,release,*,thread_factory=threading.Thread):
        self._playback,self._reserve,self._release=playback,reserve,release
        self._thread_factory=thread_factory
        self._lock=threading.RLock()
        self._local=threading.local()
        self._current=self._staged=self._pending=self._active=self._worker=None
        self._closed=False

    def _discard(self,item):
        if item is not None:
            item[0].set();self._release(item[0])

    def cancel(self):
        with self._lock:
            active=any(item is not None and not item[0].is_set() for item in (self._staged,self._pending,self._active))
            if self._current is not None:self._current.set()
            self._discard(self._staged);self._discard(self._pending)
            self._staged=self._pending=None
            # Active worker retains its token and ownership until it returns.
            if self._active is not None:self._active[0].set()
            return active

    def begin(self):
        """Only after a command has passed ordinary action admission."""
        with self._lock:
            self.cancel()
            request=threading.Event()
            if self._closed:request.set()
            self._current=request
            return request

    @contextmanager
    def scope(self,request):
        previous=getattr(self._local,'request',None)
        self._local.request=request
        try:yield
        finally:self._local.request=previous

    def owns(self, request):
        with self._lock:
            return (not self._closed and request is not None and request is self._current
                    and not request.is_set())

    def scoped_request(self):
        request=getattr(self._local,'request',None)
        return request if self.owns(request) else None

    def stage(self,kind,text):
        """True means handled by an admitted scope, even if STOP suppressed it."""
        request=getattr(self._local,'request',None)
        if request is None:return False
        with self._lock:
            if self._closed or request is not self._current or request.is_set():return True
            if self._staged is not None:return True  # one final native response
            self._reserve(request)
            self._staged=(request,kind,text if kind=="recorded" else str(text))
            return True

    def finish(self,request,*,success=True):
        """Caller has already released the action mutex. Never execute actions."""
        with self._lock:
            if request is not self._current:return
            item=self._staged
            self._staged=None
            if item is None:return
            if not success or request.is_set() or self._closed:
                self._discard(item);return
            self._discard(self._pending)
            self._pending=item
            if self._worker is None:
                try:
                    worker=self._thread_factory(target=self._loop,daemon=True,name='JARVIS-native-speech')
                    self._worker=worker
                    worker.start()
                except Exception:
                    # Thread.start may have started then raised. Revoke exact
                    # work and worker before releasing the protected state.
                    self._worker=None
                    self._discard(self._pending);self._pending=None

    def _loop(self):
        while True:
            with self._lock:
                if self._worker is not threading.current_thread():return
                item,self._pending=self._pending,None
                if item is None:
                    self._worker=None;return
                self._active=item
            try:
                request,kind,text=item
                if not request.is_set():self._playback(kind,text,request)
            except Exception:
                pass  # speech failure must not replay actions or alter newer UI
            finally:
                with self._lock:
                    self._release(item[0])
                    if self._active is item:self._active=None

    def shutdown(self):
        with self._lock:
            self._closed=True
            self.cancel()
