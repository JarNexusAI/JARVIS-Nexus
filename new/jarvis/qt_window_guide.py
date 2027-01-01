"""Only two reversible JARVIS home controls, by object identity.

The worker attests our own foreground UIA root, never enumerates descendants.
The UI thread reads the two owned buttons through Qt accessibility and uses
their existing clicked handlers. No generic input or model execution interface.
"""
import ctypes
import os
import threading
import time
from PySide6.QtCore import QObject, Qt, QEvent, QTimer, QThread
from PySide6.QtGui import QAccessible
from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QLabel
from shiboken6 import isValid
from . import skydive_context as ctx

LABELS = ("Команды", "Справка")
PAGES = ("commands", "about")
AGAIN = "Окно изменилось. Снова спросите, что можно сделать в этом окне."
UNAVAILABLE = "Не удалось подтвердить активное окно JARVIS. Вернитесь на главную и повторите запрос."
DISABLED = "Включите обзор главного окна в настройках на вкладке «Голос»."
TTL = 30


def own_foreground(hwnd):
    from .win32 import configure_user32, DWORD
    user = configure_user32()
    if not user or not hwnd or user.GetForegroundWindow() != hwnd:
        return False
    pid = DWORD()
    return bool(user.IsWindowVisible(hwnd) and user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                and pid.value == os.getpid())


def attest_root(hwnd, cancelled):
    if cancelled.is_set() or not own_foreground(hwnd):
        return False
    import comtypes
    from comtypes.client import CreateObject, GetModule
    comtypes.CoInitialize()
    try:
        api = GetModule(os.path.join(os.environ["SystemRoot"], "System32", "UIAutomationCore.dll"))
        automation = CreateObject(api.CUIAutomation, interface=api.IUIAutomation)
        if cancelled.is_set() or not own_foreground(hwnd):
            return False
        root = automation.ElementFromHandle(hwnd)
        return bool(root and root.CurrentProcessId == os.getpid()
                    and root.CurrentNativeWindowHandle == hwnd and not root.CurrentIsPassword
                    and not root.CurrentIsOffscreen and not cancelled.is_set() and own_foreground(hwnd))
    finally:
        comtypes.CoUninitialize()


class HomeControls:
    def __init__(self, ui, foreground):
        self.ui = ui
        self.foreground_check = foreground
        self.groups = (ui.native_home.nav_controls, ui.design.buttons, ui.nav_buttons)
        self.owned = tuple(tuple(group[k] for k in PAGES) for group in self.groups)
        self.revision = 0

    @property
    def buttons(self):
        for group, pair in zip(self.groups, self.owned):
            if all(isValid(b) and b.isVisible() and group.get(k) is b for b, k in zip(pair, PAGES)):
                return pair
        raise ValueError("No active navigation pair")

    def foreground(self, *, cancel):
        ui = self.ui
        w = ui.window
        if (cancel.is_set() or ui.page != "home" or not isValid(w) or not w.isVisible()
                or w.isMinimized() or QApplication.activeModalWidget() or QApplication.activePopupWidget()):
            return None
        hwnd = int(w.winId())
        if not self.foreground_check(hwnd):
            return None
        key = ctx.WindowIdentity(hwnd, os.getpid(), str(id(ui)), str(id(w)), "jarvis_home")
        return ctx.ForegroundState(key, str(self.revision), True, True, False, False, False)

    def visible_controls(self, *, expected, revision, limit, include_labels, cancel):
        ui = self.ui
        state = self.foreground(cancel=cancel)
        if not state or state.identity != expected or state.tree_revision != revision or limit < 2:
            raise ValueError()
        rows = []
        for i, button in enumerate(self.buttons):
            if (not isValid(button)
                    or button.window() is not ui.window or not button.isVisible()
                    or button.visibleRegion().isEmpty()):
                raise ValueError()
            api = QAccessible.queryAccessibleInterface(button)
            if not api or not api.isValid() or api.object() is not button:
                raise ValueError()
            flags = api.state()
            if (api.role() not in (QAccessible.Role.Button, QAccessible.Role.CheckBox)
                    or flags.invisible or flags.offscreen or flags.passwordEdit or flags.disabled):
                raise ValueError()
            rows.append(ctx.RawControl(str(i), str(id(button)), "button", True, button.isEnabled(),
                                       False, False, False, ("invoke",), True, LABELS[i]))
        return ctx.ControlBatch(expected, revision, tuple(rows))


class WindowGuide(QObject):
    def __init__(self, ui, foreground=own_foreground, attest=attest_root):
        super().__init__(ui.window)
        self.ui = ui
        self.provider = HomeControls(ui, foreground)
        self.session = ctx.ContextSession(self.provider)
        self.attest = attest
        self.read = self.execute = False
        self.speech = threading.Event()
        self.speech.set()
        self._spoken = False
        self._lock = threading.RLock()
        self._ticket = threading.Event()
        self._flight = threading.Lock()
        self._deadline = 0
        self.snapshot = self.selection = self.frame = self._pending = None
        self._expiry = QTimer(self)
        self._expiry.setSingleShot(True)
        self._expiry.timeout.connect(self.stop)
        ui.window.installEventFilter(self)
        for pair in self.provider.owned:
            for button in pair:
                button.installEventFilter(self)
        self._clicking = False

    def add_settings(self, layout):
        read = QCheckBox("Обзор главного окна JARVIS")
        act = QCheckBox("Разрешить переход по команде")
        act.setEnabled(False)
        help_text = QLabel("Только «Команды» и «Справка». Разрешения действуют до закрытия приложения.")
        help_text.setObjectName("secondary")
        help_text.setWordWrap(True)
        def change():
            if not read.isChecked():
                act.setChecked(False)
            act.setEnabled(read.isChecked())
            self.permissions(read.isChecked(), act.isChecked())
        read.toggled.connect(change)
        act.toggled.connect(change)
        for widget in (read, act, help_text):
            layout.addWidget(widget)
        self.read_box, self.act_box = read, act

    def permissions(self, read, execute):
        self.stop()
        self.read, self.execute = bool(read), bool(read and execute)
        self.ui._sync_orb_cue(self.ui._orb_visual_state())

    @property
    def mode(self):
        return "Управление" if self.execute else "Обзор" if self.read else ""

    @property
    def listening(self):
        return time.monotonic() < self._deadline and not self._ticket.is_set()

    def changed(self, *_):
        self.provider.revision += 1
        if not self._clicking:
            self.stop()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.WindowDeactivate, QEvent.Type.Hide, QEvent.Type.WinIdChange,
                            QEvent.Type.ParentChange, QEvent.Type.EnabledChange):
            self.changed()
        elif obj is self.ui.window and event.type() == QEvent.Type.Resize and self.snapshot:
            self.changed()
        return False

    @property
    def active(self):
        return self.listening or self._pending is not None or not self.speech.is_set()

    def ticket(self):
        with self._lock:
            return self._ticket

    def stop_if_current(self, ticket):
        with self._lock:
            if ticket is self._ticket:
                self.stop()

    def stop(self):
        with self._lock:
            self.speech.set()
            self._ticket.set()
            self._ticket = threading.Event()
            self._deadline = 0
            self.session.stop()
            if QThread.currentThread() == self.thread():
                self.clear()
            else:
                # A queued cleanup must not erase a later explicit task.
                next_ticket = self._ticket
                self.ui.post(lambda: self.clear() if self.ticket() is next_ticket else None)

    def unmark(self):
        if self.frame is not None and isValid(self.frame):
            self.frame.hide()
            self.frame.deleteLater()
        self.frame = None

    def clear(self):
        self._pending = None
        self._expiry.stop()
        self.unmark()
        self.snapshot = self.selection = None
        self._deadline = 0
        self.session.stop()

    def submit(self, operation, ticket, *, spoken=False):
        self.ui.post(lambda: self.start(operation, ticket, spoken))

    def reply(self, text, ticket):
        if not ticket.is_set():
            self.ui.say("jarvis", text, guard=lambda: not ticket.is_set())

            if self._spoken:
                from . import voice
                request = self.speech = threading.Event()
                def speak():
                    try:
                        if not ticket.is_set():
                            voice.speak_guidance(text, request)
                    finally:
                        request.set()
                try:
                    threading.Thread(target=speak, name="JARVIS-guide-voice", daemon=True).start()
                except RuntimeError:
                    request.set()

    def start(self, operation, prior, spoken):
        with self._lock:
            if prior is not self._ticket or prior.is_set():
                return
            self.speech.set()
            self._spoken = spoken
            prior.set()
            token = self._ticket = threading.Event()
        if not self.read:
            self.reply(DISABLED, token)
            return
        if operation == "inspect":
            self.clear()
        elif not self.listening or self.snapshot is None:
            self.clear()
            self.reply(AGAIN, token)
            return
        state = self.provider.foreground(cancel=token)
        if not state or not self._flight.acquire(False):
            self.clear()
            self.reply(UNAVAILABLE, token)
            return
        self._pending = token
        gate = threading.Event()
        accepted = False

        def probe():
            # A start failure can still leave a worker behind. Only the
            # accepted worker owns _flight and is allowed to touch UIA.
            gate.wait()
            if not accepted:
                return
            ok = False
            try:
                ok = self.attest(state.identity.hwnd, token)
            except Exception:
                pass
            finally:
                self._flight.release()
            if not token.is_set():
                self.ui.post(lambda: self.complete(operation, token, state, ok))
        try:
            threading.Thread(target=probe, name="JARVIS-owned-UIA", daemon=True).start()
            accepted = True
        except RuntimeError:
            self._flight.release()
            self.clear()
            self.reply(UNAVAILABLE, token)
            return
        finally:
            gate.set()
        QTimer.singleShot(2500, self, lambda: self.timeout(token))

    def timeout(self, token):
        if self._pending is token and not token.is_set():
            self.stop()
            self.reply(UNAVAILABLE, self.ticket())

    def complete(self, operation, token, state, ok):
        with self._lock:
            if token.is_set() or token is not self._ticket or self._pending is not token:
                return
            self._pending = None
            try:
                if not ok or not self.read or self.provider.foreground(cancel=token) != state:
                    self.clear()
                    result = UNAVAILABLE
                else:
                    result = self.resolve(operation, token, state)
            except Exception:
                self.clear()
                result = AGAIN
            self.reply(result, token)

    def resolve(self, operation, token, state):
        if operation == "inspect":
            self.session.begin(ctx.TaskConsent(True, "jarvis_home", TTL, 2, LABELS))
            self.snapshot = self.session.observe()
            if tuple(t.label for t in self.snapshot.targets) != LABELS:
                raise ValueError()
            self._deadline = time.monotonic() + TTL
            self._expiry.start(TTL * 1000)
            return "Первая кнопка открывает список команд. Вторая открывает справку."
        if not self.listening or not self.snapshot:
            self.clear()
            return AGAIN
        index = {"first": 0, "second": 1}.get(operation, self.selection)
        if index is None:
            return "Сначала выберите первую или вторую кнопку."
        snap = self.snapshot
        target = snap.targets[index]
        self.session.validate(ctx.ActionProposal(snap.session_id, snap.snapshot_id,
                                                 target.target_id, "context.highlight_control"))
        button = self.provider.buttons[index]
        if not target.enabled or not button.isEnabled() or token.is_set():
            raise ValueError()
        if operation in ("first", "second"):
            self.unmark()
            self.selection = index
            self.frame = QFrame(button)
            self.frame.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.frame.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.frame.setStyleSheet("background: transparent; border: 2px solid palette(highlight); border-radius: 12px;")
            self.frame.setGeometry(button.rect().adjusted(1, 1, -1, -1))
            self.frame.show()
            self.frame.raise_()
            return f"Выделена кнопка «{target.label}»."
        if operation != "press" or not self.execute:
            return "Управление выключено. Разрешите переход в настройках голоса."
        destination = PAGES[index]
        if (self.provider.foreground(cancel=token) != state or self.provider.buttons[index] is not button
                or not self.execute or not self.listening or not button.isEnabled() or token.is_set()):
            raise ValueError()
        self.clear()
        if token.is_set() or not self.execute:
            return AGAIN
        self._clicking = True
        try:
            button.click()
        finally:
            self._clicking = False
        if self.ui.page != destination or self.ui.stack.currentIndex() != (3, 7)[index] or not self.ui.stack.isVisible():
            return "Не удалось подтвердить переход."
        return f"Открыта вкладка «{target.label}»."
