"""Short-lived, exact local window context. No window titles, files or history."""
from __future__ import annotations

from dataclasses import dataclass
import os
import re
import threading
import time

TTL = 120
# Exact local executable aliases only. Never infer from fuzzy app search/history.
APPS = {
    "телеграм": "telegram.exe", "telegram": "telegram.exe",
    "блокнот": "notepad.exe", "notepad": "notepad.exe",
    "калькулятор": "calculatorapp.exe", "calculator": "calculatorapp.exe",
    "стим": "steam.exe", "steam": "steam.exe",
    "rustcord": "rustcord.exe", "расткорд": "rustcord.exe",
    "хром": "chrome.exe", "chrome": "chrome.exe",
    "эдж": "msedge.exe", "edge": "msedge.exe", "msedge": "msedge.exe",
    "firefox": "firefox.exe", "фаерфокс": "firefox.exe",
}
MINIMIZE = {"сверни его", "сверни ее", "сверни это приложение", "сверни последнее приложение",
            "сверни последнее окно", "сверни программу", "сверни ее окно", "сверни его окно"}
RESTORE = {"верни его", "верни ее", "разверни его", "разверни ее", "восстанови его",
           "восстанови ее", "верни приложение", "верни последнее приложение",
           "открой последнее приложение", "разверни последнее приложение",
           "разверни последнюю программу", "верни последнюю программу",
           "покажи последнее окно", "верни предыдущее окно", "верни предыдущую программу",
           "верни предыдущее приложение", "открой предыдущую программу", "переключись обратно"}
# An anaphoric "return it back" can refer to a window, player or volume.
# Reserve the exact forms, but never guess a target or issue a command.
BACK_REFERENCE={"верни его обратно","верни ее обратно","верни его назад","верни ее назад"}
BACK_CLARIFY="Уточните, что вернуть: окно приложения, прежнюю громкость или видео? Ничего не изменено."
UNSUPPORTED = {"закрой его", "закрой ее", "закрой это", "убери его", "убери ее",
               "закрой последнее окно", "открой его", "открой ее", "открой это",
               "покажи его", "покажи ее", "найди его", "найди ее", "найди этот файл",
               "открой этот файл", "открой тот же сайт", "верни сайт",
               "открой предыдущий сайт", "покажи предыдущий сайт", "повтори действие"}
REPEAT = {"повтори", "еще раз", "повтори еще раз", "повтори последнюю", "повтори последнюю команду",
          "повтори предыдущее действие", "повтори предыдущую команду", "повтори последнее действие",
          "сделай так же"}
READ_ONLY = {"который час", "сколько времени", "сколько сейчас времени", "какая сегодня дата",
             "какое сегодня число", "какой сегодня день"}

# These are historical context requests, not current-app checks or actions.
APP_RECEIPT_REQUESTS=frozenset(("с каким приложением мы только что работали",
    "с каким приложением ты только что работал",
    "какое приложение ты использовал последним",
    "какое приложение мы только что открывали",
    "какое приложение ты открыл последним"))
APP_RECEIPT_LABELS={
    "telegram.exe":"Telegram",
    "discord.exe":"Discord",
    "notepad.exe":"Блокнот",
    "calculatorapp.exe":"Калькулятор Windows",
    "steam.exe":"Steam",
    "rustcord.exe":"RustCord",
    "chrome.exe":"Google Chrome",
    "msedge.exe":"Microsoft Edge",
    "firefox.exe":"Firefox",
}
APP_RECEIPT_EMPTY="В недавнем контексте команд нет подтверждённого окна. По этому запросу ничего не открывал и не переключал."

def app_receipt_request(text):
    if type(text) is not str or len(text)>100 or re.fullmatch(r"[А-Яа-яЁё ]{1,99}[.!?]?",text) is None:
        return False
    return " ".join(text.casefold().replace("ё","е").split()).rstrip(".!?").strip() in APP_RECEIPT_REQUESTS


def plain(value):
    return " ".join(str(value or "").lower().replace("ё", "е").split()).strip(" .!?,;:")

def intent(command):
    value = re.sub(r"^(?:а )?теперь ", "", plain(command))
    if value in MINIMIZE: return "minimize"
    if value in BACK_REFERENCE: return "clarify_back"
    if value in RESTORE: return "restore"
    if value in UNSUPPORTED: return "clarify"
    if value in REPEAT: return "repeat"
    return None

def named_minimize(command):
    """Exact explicit app name; never infer a target from recent history."""
    m=re.fullmatch(r"(?:сверни|свернуть) (?:приложение |программу |окно )?(.+)",plain(command))
    return APPS.get(m[1]) if m else None


def app_target(command):
    value = plain(command)
    match = re.fullmatch(r"(?:открой|запусти|покажи|разверни|восстанови) (?:приложение |программу |окно )?(.+)|(?:переключись|перейди|вернись) (?:на |в |во )?(?:приложение |программу |окно )?(.+)", value)
    if not match: return None
    return APPS.get(match.group(1) or match.group(2))

@dataclass(frozen=True)
class WindowIdentity:
    hwnd: int
    pid: int
    birth: float
    exe: str
    window_class: str

@dataclass(frozen=True,repr=False)
class AppReceipt:
    """Transient read guard. Identity stays local; never passed to a model."""
    sequence:int
    admission:int
    updated:float|None
    target:WindowIdentity|None
    minimized:bool
    label:str|None


@dataclass(frozen=True)
class Outcome:
    ok: bool
    message: str

class NativeBackend:
    """Lazy native adapter. Never enumerate or read titles of other windows."""
    own_pid = os.getpid()

    def snapshot(self, hwnd):
        if not hwnd: return None
        try:
            import ctypes
            import psutil
            from . import apps
            u = apps.U
            if not u.IsWindow(hwnd) or not u.IsWindowVisible(hwnd) or u.GetWindow(hwnd, 4):
                return None
            if u.GetWindowLongW(hwnd, -20) & 0x80: return None
            pid = ctypes.c_ulong()
            if not u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value:
                return None
            process = psutil.Process(pid.value)
            birth = process.create_time()
            exe = os.path.basename(process.exe()).casefold()
            cls = ctypes.create_unicode_buffer(256)
            if not u.GetClassNameW(hwnd, cls, len(cls)): return None
            # Check ownership again after the process query.
            current = ctypes.c_ulong()
            if not u.IsWindow(hwnd) or not u.GetWindowThreadProcessId(hwnd, ctypes.byref(current)) or current.value != pid.value:
                return None
            return WindowIdentity(int(hwnd), int(pid.value), birth, exe, cls.value)
        except Exception:
            return None

    def foreground(self):
        try:
            from . import apps
            return self.snapshot(apps.U.GetForegroundWindow())
        except Exception:
            return None

    def iconic(self, hwnd):
        try:
            from . import apps
            return bool(apps.U.IsIconic(hwnd)) if apps.U.IsWindow(hwnd) else None
        except Exception:
            return None

    def show(self, hwnd, op):
        from . import apps
        # Targeted state change to exact verified HWND; no keyboard shortcuts.
        import ctypes
        from .win32 import HWND, BOOL
        show = apps.U.ShowWindowAsync
        show.argtypes, show.restype = [HWND, ctypes.c_int], BOOL
        if not show(hwnd, 6 if op == "minimize" else 9):
            raise OSError("Window state request was not accepted")

class Context:
    def __init__(self, backend, clock=time.monotonic, ttl=TTL):
        self.backend, self.clock, self.ttl = backend, clock, ttl
        self.lock = threading.RLock()
        self.sequence = 0
        self.target = None
        self.anchor = None
        self.updated = None
        self._receipt_admission = None
        self.minimized = False
        self.safe_query = ""
        self.safe_at = None

    def clear(self):
        with self.lock:
            self.sequence += 1
            self.target = self.anchor = self.updated = None
            self._receipt_admission = None
            self.minimized = False
            self.safe_query, self.safe_at = "", None

    def begin(self, command):
        """Admitted command boundary: non-reference input invalidates old target."""
        with self.lock:
            if intent(command) is None:
                self.sequence += 1
                self.target = self.anchor = self.updated = None
                self._receipt_admission = None
                self.minimized = False
                self.safe_query, self.safe_at = "", None
            return self.sequence

    def _valid(self, at):
        return at is not None and 0 <= self.clock() - at <= self.ttl

    def _invalidate(self,ticket):
        with self.lock:
            if ticket == self.sequence:
                self.clear()

    def _active(self, ticket):
        with self.lock:
            return ticket == self.sequence

    def _current(self,ticket,target):
        with self.lock:
            return ticket == self.sequence and self.target == target and self._valid(self.updated)

    def commit(self, ticket, command, success):
        """Record only successful direct literal actions, with fresh OS proof."""
        if success is not True or not self._active(ticket): return False
        value = plain(command)
        if value in READ_ONLY:
            with self.lock:
                if ticket != self.sequence: return False
                self.safe_query, self.safe_at = value, self.clock()
                return True
        expected = app_target(command)
        if not expected: return False
        # Many launchers return immediately. Capture the exact foreground only,
        # with a short bounded stabilization interval; no polling other windows.
        try:
            candidate = None
            for attempt in range(7):
                if not self._active(ticket): return False
                active = self.backend.foreground()
                if (active and active.exe == expected and active.pid != self.backend.own_pid
                        and self.backend.snapshot(active.hwnd) == active
                        and self.backend.iconic(active.hwnd) is False):
                    candidate = active
                    break
                if attempt < 6:
                    # Synthetic clocks/providers can opt out of the native wait.
                    if type(self.backend) is NativeBackend: time.sleep(.06)
            if candidate is None: return False
        except Exception:
            return False
        with self.lock:
            if ticket != self.sequence: return False
            self.target, self.updated = candidate, self.clock()
            self._receipt_admission = None
            self.minimized, self.anchor = False, None
            return True

    def revoke_verified(self,ticket):
        self._invalidate(ticket)

    def commit_verified(self,ticket,target,*,stopped=lambda:False):
        """Bind an already observed exact identity from a confirmed typed alias."""
        if (type(target) is not WindowIdentity or target.exe not in {"telegram.exe","discord.exe"}
                or target.pid==self.backend.own_pid or stopped() or not self._active(ticket)):
            return False
        try:
            if (self.backend.snapshot(target.hwnd)!=target or self.backend.foreground()!=target
                    or self.backend.iconic(target.hwnd) is not False):return False
        except Exception:return False
        with self.lock:
            if stopped() or ticket!=self.sequence:return False
            self.target,self.updated=target,self.clock()
            self._receipt_admission=None
            self.minimized,self.anchor=False,None
        return True

    def can_minimize_named(self,command):
        expected=named_minimize(command)
        with self.lock:
            return bool(expected and self.target is not None and self.target.exe==expected
                        and not self.minimized and self._valid(self.updated))

    def safe_repeat(self, command):
        if intent(command) != "repeat": return None
        with self.lock:
            return self.safe_query if self._valid(self.safe_at) else None

    def act(self, command):
        op = intent(command)
        if op is None: return None
        if op=="clarify_back":
            # Pure local clarification. Even a cached minimized identity
            # cannot decide which referent the user means. No native probe,
            # no mutation, no consumption of an existing undo context.
            with self.lock:
                minimized=self.target is not None and self.minimized and self._valid(self.updated)
            message=BACK_CLARIFY
            if minimized:
                message+=" Если речь о свёрнутом окне, скажите «верни приложение»."
            return Outcome(False,message)
        if op in {"clarify", "repeat"}:
            return Outcome(False, "Уточните, что именно нужно сделать. Я не повторяю непроверенные или изменяющие состояние команды.")
        with self.lock:
            target, ticket, anchor, minimized = self.target, self.sequence, self.anchor, self.minimized
            recent = self._valid(self.updated)
        def failure():
            self._invalidate(ticket)
            return Outcome(False, "Не могу подтвердить последнее окно. Назовите приложение явно.")
        if not recent or not target: return failure()
        try:
            actual = self.backend.snapshot(target.hwnd)
            active = self.backend.foreground()
            state = self.backend.iconic(target.hwnd)
            if actual != target or state is None: return failure()
            own = active is not None and active.pid == self.backend.own_pid
            if op == "minimize":
                if minimized or state or (active != target and not own): return failure()
            else:
                if not minimized or not state or (active != anchor and not own): return failure()
            # Revalidate immediately before handing off one native mutation.
            if not self._current(ticket,target) or self.backend.snapshot(target.hwnd) != target: return failure()
            if self.backend.iconic(target.hwnd) is not state: return failure()
            if self.backend.foreground() != active or not self._current(ticket,target): return failure()
            # STOP and the final nonblocking native admission share one tiny
            # critical section. No lock is held across state polling.
            with self.lock:
                if not self._current(ticket,target): return failure()
                self.backend.show(target.hwnd, op)
            # One asynchronous native mutation only; poll confirmation, never resend.
            expected = op == "minimize"
            confirmed = False
            for attempt in range(8):
                if not self._active(ticket):break
                if self.backend.snapshot(target.hwnd) != target:break
                if self.backend.iconic(target.hwnd) is expected:
                    confirmed = True
                    break
                if type(self.backend) is NativeBackend and attempt < 7:time.sleep(.04)
            if not confirmed:
                self._invalidate(ticket)
                return Outcome(False, "Не удалось подтвердить новое состояние окна. Проверьте его перед повтором.")
            new_anchor = self.backend.foreground() if op == "minimize" else None
            with self.lock:
                if ticket != self.sequence:
                    return Outcome(False, "Команда отменена на границе действия. Проверьте состояние окна.")
                self.minimized, self.anchor, self.updated = op == "minimize", new_anchor, self.clock()
            return Outcome(True, "Свернул последнее окно." if op == "minimize" else "Восстановил последнее окно.")
        except Exception:
            self._invalidate(ticket)
            return Outcome(False, "Не удалось подтвердить состояние окна. Проверьте его перед повтором.")

    def mark_confirmed_app_receipt(self,ticket,admission,*,stopped=lambda:False):
        # Called only after the existing conversation/session confirmation
        # succeeds. This is a historical read marker, never action authority.
        from . import task_cancel
        with self.lock:
            if (ticket!=self.sequence or not task_cancel.admitted() or not task_cancel.current(admission)
                    or stopped() or type(self.target) is not WindowIdentity or not self._valid(self.updated)
                    or self.target.exe not in APP_RECEIPT_LABELS):return False
            self._receipt_admission=admission
            return True

    def _app_receipt_locked(self):
        from . import task_cancel
        target=self.target
        admission=task_cancel.generation()
        label=(APP_RECEIPT_LABELS.get(target.exe)
               if type(target) is WindowIdentity and self._receipt_admission==admission
                  and self._valid(self.updated) else None)
        # Not recent/unknown => no native identity held by this read guard.
        return AppReceipt(self.sequence,admission,self.updated if label else None,
                          target if label else None,self.minimized if label else False,label)

    def read_app_receipt(self):
        """Read only the last observed command target; no native query or TTL refresh."""
        with self.lock:
            receipt=self._app_receipt_locked()
            message=(f"Последнее подтверждённое окно: {receipt.label}. Текущее состояние не проверял; "
                     "по этому запросу ничего не открывал и не переключал."
                     if receipt.label else APP_RECEIPT_EMPTY)
            return receipt,message

    def valid_app_receipt(self,receipt):
        from . import task_cancel
        if type(receipt) is not AppReceipt or not task_cancel.admitted():return False
        with self.lock:
            return (task_cancel.current(receipt.admission)
                    and self._app_receipt_locked()==receipt)

    def snapshot(self):
        with self.lock:
            if not self._valid(self.updated) or self.target is None:
                return {"bound": False, "state": ""}
            return {"bound": True, "state": "minimized" if self.minimized else "visible"}
