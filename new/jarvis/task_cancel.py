"""Process-local cancellation fence. No input registration on import or startup."""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event, Lock, Thread
import time

_lock = Lock()
_generation = 0
_bindings = {}
_scope = ContextVar("jarvis_admission", default=None)


def generation():
    with _lock:
        return _generation


def current(expected):
    return expected == generation()


def admitted():
    owner = _scope.get()
    return owner is None or current(owner)


def owned(expected):
    """Direct host routes require an actual bound, current admission."""
    owner=_scope.get()
    return type(expected) is int and type(owner) is int and owner==expected and current(expected)


def commit_owned(expected, action):
    """Linearize a short local atomic rename against STOP. Internal only.

    Prepare I/O and validate external guards before calling. The action must
    not call cancellation APIs, block on external work, or acquire this lock.
    """
    if type(expected) is not int or not callable(action):return False
    owner=_scope.get()
    with _lock:
        if type(owner) is not int or owner!=expected or expected!=_generation:return False
        action()
        return True


@contextmanager
def bind(event, expected=None):
    """Register only a fresh event owned by the caller. Never clear cancellation."""
    key = object()
    with _lock:
        owner = _generation if expected is None else expected
        stale = owner != _generation
        if not stale:
            _bindings[key] = event
    if stale:
        event.set()
    marker = _scope.set(owner)
    try:
        yield owner
    finally:
        _scope.reset(marker)
        with _lock:
            _bindings.pop(key, None)


def cancel():
    global _generation
    with _lock:
        _generation += 1
        serial = _generation
        events = tuple(_bindings.values())
        _bindings.clear()
    for event in events:
        event.set()
    return serial


class DoubleEscape:
    """Two distinct unmodified presses, never key repeat or event propagation."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.down = False
        self.first = None

    def feed(self, pressed, now):
        if not pressed:
            self.down = False
            return False
        if self.down:
            return False
        self.down = True
        if self.first is not None and 0 <= now - self.first <= 1:
            self.first = None
            return True
        self.first = now
        return False


def install_escape(app, window, stop):
    from PySide6 import QtCore as C, QtWidgets as W

    class EscapeFilter(C.QObject):
        def __init__(self):
            super().__init__(window)
            self.state = DoubleEscape()

        def eventFilter(self, obj, event):
            kind = event.type()
            if kind in (C.QEvent.Type.WindowDeactivate, C.QEvent.Type.FocusOut):
                self.state.reset()
            if kind not in (C.QEvent.Type.KeyPress, C.QEvent.Type.KeyRelease):
                return False
            focus = app.focusWidget()
            if obj is not (focus or app.activeWindow()) or event.isAutoRepeat():
                return False
            if event.key() != C.Qt.Key.Key_Escape or event.modifiers() != C.Qt.KeyboardModifier.NoModifier:
                self.state.reset()
                return False
            node = focus
            while node is not None:
                if (isinstance(node, (W.QLineEdit, W.QTextEdit, W.QPlainTextEdit, W.QAbstractSpinBox))
                        or isinstance(node, W.QComboBox) and node.isEditable()
                        or node.testAttribute(C.Qt.WidgetAttribute.WA_InputMethodEnabled)):
                    self.state.reset()
                    return False
                node = node.parentWidget()
            if self.state.feed(kind == C.QEvent.Type.KeyPress, time.monotonic()):
                stop()
            return False

    guard = EscapeFilter()
    app.installEventFilter(guard)
    return guard


_monitor_lock = Lock()
_monitor_failed = Event()


class DesktopInterruption:
    """One short, explicitly approved desktop action. No restart on intervention."""
    def __init__(self, event, *, expected=None):
        self.event = event
        self.expected = generation() if expected is None else expected
        self.interrupted = False
        self._ready = Event()
        self._quit = Event()
        self._running = Event()
        self._thread = None
        self._wake = None

    @property
    def active(self):
        return self._running.is_set() and not self.event.is_set() and current(self.expected)

    def _input(self):
        self.interrupted = True
        self.event.set()

    def _listen(self):
        from .desktop_input_signal import monitor
        monitor(self)

    def _run(self):
        try:
            self._listen()
        except Exception:
            self.event.set()
        finally:
            self._running.clear()
            if not self._quit.is_set():
                self.event.set()
            self._ready.set()
            _monitor_lock.release()

    def __enter__(self):
        self._binding = bind(self.event, self.expected)
        self._binding.__enter__()
        if self.event.is_set() or _monitor_failed.is_set() or not _monitor_lock.acquire(False):
            self.event.set()
            return self
        try:
            self._thread = Thread(target=self._run, daemon=True, name="JarvisActionGuard")
            self._thread.start()
        except Exception:
            self._thread = None
            _monitor_lock.release()
            self.event.set()
            return self
        if not self._ready.wait(.75) or not self.active:
            self.event.set()
        return self

    def __exit__(self, *exc):
        try:
            self._quit.set()
            if self._wake:
                self._wake()
            if self._thread:
                self._thread.join(.5)
                if self._thread.is_alive():
                    self.event.set()
                    _monitor_failed.set()
        finally:
            self._binding.__exit__(*exc)
