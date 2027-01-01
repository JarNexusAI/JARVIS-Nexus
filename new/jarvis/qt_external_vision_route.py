"""One explicitly requested, consented read-only inspection of a supported foreground app.

No UIA worker reads until user confirms the exact pinned window and has returned
to that foreground. No screenshot, arbitrary provider text, actions or persistence.
"""
from __future__ import annotations
import re
import threading
import time
from . import task_cancel

CAPABILITY_QUESTIONS=('что ты можешь сделать в этом активном окне', 'что ты можешь сделать в активном окне', 'что ты можешь сделать в этом окне', 'какие действия доступны здесь', 'какие действия доступны в активном окне')
_COMMANDS={
    "какое приложение сейчас активно":"foreground",
    "какое окно сейчас активно":"foreground",
    "какое приложение на переднем плане":"foreground",
    "какое окно на переднем плане":"foreground",
    "какое сейчас активное приложение":"foreground",
    "какое сейчас активное окно":"foreground",
    "какое окно сейчас на переднем плане":"foreground",
    "какое приложение сейчас на переднем плане":"foreground",
    "какое окно сейчас в фокусе":"foreground",
    "какое приложение сейчас в фокусе":"foreground",
    "какое сейчас окно в фокусе":"foreground",
    "какое сейчас приложение в фокусе":"foreground",
    "назови активное окно":"foreground",
    "назови активное приложение":"foreground",
    "назови окно на переднем плане":"foreground",
    "назови приложение на переднем плане":"foreground",
    "осмотри стандартные кнопки активного окна":"structure_labels",
    "осмотри структуру активного окна":"structure",
    "покажи пункты меню блокнота":"notepad_items",
    "перечисли пункты меню блокнота":"notepad_items",
    "осмотри блокнот":"notepad",
    "покажи меню блокнота":"notepad",
    "осмотри калькулятор":"calculator",
    "покажи элементы калькулятора":"calculator",
    "осмотри paint":"paint",
    "осмотри пейнт":"paint",
    "покажи элементы paint":"paint",
    "покажи ленту paint":"paint",
}
_COMMANDS.update({question:"capabilities" for question in CAPABILITY_QUESTIONS})

_ROLES={"button":"кнопка","checkbox":"флажок","radio":"переключатель",
        "tab":"вкладка","slider":"ползунок","splitbutton":"кнопка с меню"}
_STRUCTURE_ROLES={"button":"кнопки","checkbox":"флажки","radio":"переключатели","scrollbar":"полосы прокрутки","toolbar":"панели инструментов"}
_ERRORS={
 "interrupted":"Обнаружена новая активность ввода. Чтение остановлено.",
 "activity_unavailable":"Не удалось проверить активность ввода. Чтение остановлено.",
 "cancelled":"Проверка отменена.","timeout":"Не удалось получить результат вовремя.",
 "stale":"Исходное окно изменилось или потеряло фокус.","secure":"Окно содержит защищённые или неподдерживаемые элементы.",
 "ambiguous":"Элементы нельзя однозначно различить.","unstable":"Состояние окна изменилось между чтениями.",
 "unsupported":"Это окно не входит в список поддерживаемых.",
 "unavailable":"Чтение окна недоступно.","busy":"Другая проверка уже выполняется.",
 "empty":"Подтверждённых элементов не найдено.","cleanup_unconfirmed":"Не удалось подтвердить завершение проверяющего процесса.",
}

def parse(text):
    if type(text) is not str or len(text)>90 or any(ord(c)<32 for c in text):return None
    operation=_COMMANDS.get(" ".join(text.casefold().split()).rstrip(".!?").strip())
    if operation in ("foreground","capabilities") and re.fullmatch(r"[А-Яа-яЁё ]{1,89}[.!?]?",text) is None:return None
    return operation

def cancel(ui):
    attempt=getattr(ui,"_external_vision_attempt",None)
    if attempt is not None:
        attempt.cancel()
        if getattr(ui,"_external_vision_attempt",None) is attempt:
            ui._external_vision_attempt=None

class Attempt:
    def __init__(self,ui,app,mode,*,native_factory=None,selection_factory=None):
        from PySide6.QtCore import QTimer
        self.ui=ui;self.mode=mode;self.generation=mode.generation;self.serial=task_cancel.generation()
        self.native_factory=native_factory;self.selection_factory=selection_factory
        self.app=app;self.selection=None;self.result=None;self.started=False;self.closed=False
        self.timer=QTimer(ui.window);self.timer.setInterval(100);self.timer.timeout.connect(self.poll)
        self.end=0;self.lock=threading.Lock()
    def valid(self):
        return not self.closed and self.mode.active and self.mode.generation==self.generation and task_cancel.current(self.serial)
    def say(self,msg):
        self.ui.say("jarvis",msg,guard=lambda:self.mode.active and self.mode.generation==self.generation and task_cancel.current(self.serial))
    def start(self):
        from . import vision_reader as reader
        from .freefall_uia import NativeCalculator
        try:
            if not self.valid():return False
            n=(self.native_factory or NativeCalculator)()
            self.native=n
            self.hwnd=n.fg()
            self.pid,_=n._pid(self.hwnd)
            self.selection=(self.selection_factory or reader.Selection)(self.app,self.hwnd,self.pid)
            if not self.valid():
                self.cancel();return False
            if not self.selection.confirm(self.ui.window):
                self.say("Чтение внешнего окна не разрешено.")
                self.cancel();return False
            if not self.valid():
                self.cancel();return False
            self.end=time.monotonic()+12
            self.say("Разрешение получено. Вернись к выбранному окну; проверка начнётся только после восстановления фокуса.")
            self.timer.start()
            return True
        except Exception:
            self.say("Не удалось подтвердить выбранное окно. Сделай поддерживаемое окно активным и произнеси запрос снова.")
            self.cancel();return False
    def run(self):
        try:result=self.selection.read()
        except Exception:
            result=None
        with self.lock:self.result=(True,result)
    def poll(self):
        from . import vision_reader as reader
        if not self.valid():
            self.cancel();return
        # Wait for exact originally selected HWND/PID after graphical confirmation.
        if not self.started:
            if time.monotonic()>=self.end:
                self.say("Не дождался возврата к выбранному окну.")
                self.cancel();return
            try:
                n=self.native
                if n.fg()!=self.hwnd or n._pid(self.hwnd)[0]!=self.pid:return
                self.selection.arm_activity()
                self.started=True
                self.mode.working(True)
                threading.Thread(target=self.run,daemon=True,name="jar-external-read").start()
            except Exception as exc:
                code=reader.status(exc)
                if code in ("interrupted","activity_unavailable"):self.say(_ERRORS[code])
                else:self.say("Не удалось подтвердить исходное окно.")
                self.cancel()
            return
        with self.lock:r=self.result
        if r is None:
            if time.monotonic()>=self.end+8:
                self.say("Проверка не завершилась вовремя.")
                self.cancel()
            return
        try:
            if not self.valid():self.cancel();return
            data=self.selection.publish(r[1]) if r[1] is not None else {"status":"unavailable","items":[]}
            if type(data) is not dict or data.get("status")!="confirmed":
                self.say(_ERRORS.get(data.get("status") if isinstance(data,dict) else None,"Не удалось подтвердить элементы окна."))
            else:
                if self.app=="structure_labels":
                    items=data.get("items")
                    if (type(items) is not list or not 1<=len(items)<=6
                            or any(type(item) is not dict or set(item)!={"target_id","role","label","visible","enabled"}
                                   or type(item["target_id"]) is not str or re.fullmatch(r"[0-9a-f]{32}",item["target_id"]) is None
                                   or item["role"]!="button" or type(item["label"]) is not str or item["label"] not in reader._STATIC_LABELS
                                   or item["visible"] is not True or item["enabled"] is not True for item in items)
                            or len({item["target_id"] for item in items})!=len(items)
                            or len({item["label"] for item in items})!=len(items)):
                        raise ValueError("unexpected static labels")
                    self.say("На момент проверки подтверждены стандартные кнопки: "+", ".join(item["label"] for item in items)+". Другие элементы не проверялись. Действия не выполнялись.")
                    return
                if self.app=="structure":
                    items=data.get("items")
                    if (type(items) is not list or not 1<=len(items)<=24
                            or any(type(item) is not dict or set(item)!={"target_id","role","label","visible","enabled"}
                                   or type(item["target_id"]) is not str or re.fullmatch(r"[0-9a-f]{32}",item["target_id"]) is None
                                   or item["role"] not in _STRUCTURE_ROLES or item["label"]!=""
                                   or item["visible"] is not True or item["enabled"] is not True for item in items)
                            or len({item["target_id"] for item in items})!=len(items)):
                        raise ValueError("unexpected structure result")
                    counts={role:sum(item["role"]==role for item in items) for role in _STRUCTURE_ROLES}
                    parts=[f"{_STRUCTURE_ROLES[role]}: {count}" for role,count in counts.items() if count]
                    self.say("На момент проверки обнаружены типы элементов: "+", ".join(parts)+". Только видимые прямые элементы. Надписи, документы и действия не проверялись.")
                    return
                if self.app=="paint":
                    items=data.get("items")
                    if (type(items) is not list or len(items)!=1 or type(items[0]) is not dict
                            or items[0].get("role")!="ribbon" or items[0].get("label")!="Лента Paint"
                            or items[0].get("visible") is not True or items[0].get("enabled") is not True):
                        raise ValueError("unexpected Paint result")
                    self.say("Подтверждена видимость ленты Paint. Отдельные кнопки не проверены. Действий не выполнял.")
                    return
                if self.app=="notepad":
                    items=data.get("items")
                    if (type(items) is not list or len(items)!=1 or type(items[0]) is not dict
                            or items[0].get("role")!="menubar" or items[0].get("label")!=reader._NOTEPAD_LABEL
                            or items[0].get("visible") is not True or items[0].get("enabled") is not True):
                        raise ValueError("unexpected Notepad result")
                    self.say("Подтверждена строка меню Блокнота. Отдельные пункты меню и содержимое документа не проверялись. Действий не выполнял.")
                    return
                if self.app=="notepad_items":
                    items=data.get("items")
                    if (type(items) is not list or len(items)!=5
                            or any(type(item) is not dict or set(item)!={"target_id","role","label","visible","enabled"}
                                   or type(item["target_id"]) is not str or re.fullmatch(r"[0-9a-f]{32}",item["target_id"]) is None
                                   or item["role"]!="menuitem" or type(item["label"]) is not str
                                   or item["visible"] is not True or item["enabled"] is not True for item in items)
                            or len({item["target_id"] for item in items})!=5):
                        raise ValueError("unexpected Notepad menu item result")
                    labels=tuple(item["label"] for item in items)
                    if labels not in reader._NOTEPAD_MENU_LOCALES.values():
                        raise ValueError("unexpected Notepad menu captions")
                    self.say("Подтверждены верхние пункты меню Блокнота: "+", ".join(labels)+". Подменю и документ не проверялись. Действий не выполнял.")
                    return
                parts=[]
                for item in data.get("items",[])[:24]:
                    if type(item) is not dict or item.get("role") not in _ROLES:
                        raise ValueError("unexpected")
                    label=item.get("label","")
                    if type(label) is not str or (label and (label not in reader.CAPTIONS or item["role"]!="button")):
                        raise ValueError("unexpected")
                    parts.append(label or _ROLES[item["role"]])
                self.say("Подтверждены элементы выбранного окна: "+", ".join(parts)+". Действий не выполнял.")
        except Exception:
            self.say("Не удалось подтвердить результат проверки.")
        finally:self.cancel()
    def cancel(self):
        if self.closed:return
        self.closed=True
        try:self.timer.stop();self.timer.deleteLater()
        except Exception:pass
        if self.selection is not None:
            try:self.selection.cancel()
            except Exception:pass
        if getattr(self.ui,"_external_vision_attempt",None) is self:
            self.ui._external_vision_attempt=None
        if self.mode.active and self.mode.generation==self.generation:
            try:self.mode.working(False)
            except Exception:pass

class ForegroundAttempt(Attempt):
    """Same one-owner external attempt and explicit default-No consent.

    No UIA, captures or background observations; wait only for the exact
    originally pinned foreground after the consent dialog.
    """
    prompt=("Один раз определить только тип выбранного активного приложения? "
                    "Название окна, документ, изображение и содержимое читаться не будут. "
                    "После согласия вернитесь в выбранное окно." )
    denied_message="Определение активного приложения не разрешено."
    def __init__(self,ui,mode,*,native_factory=None):
        super().__init__(ui,"foreground",mode,native_factory=native_factory)
        self.pin=None
    def valid(self):
        return super().valid() and getattr(self.ui,"_external_vision_attempt",None) is self
    def _confirm_foreground(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QMessageBox
        box=QMessageBox(self.ui.window)
        box.setWindowTitle("JARVIS — разрешение на чтение")
        box.setText(self.prompt)
        yes=box.addButton("Разрешить",QMessageBox.AcceptRole)
        no=box.addButton("Отмена",QMessageBox.RejectRole)
        box.setDefaultButton(no);box.setEscapeButton(no)
        until=time.monotonic()+20
        timer=QTimer(box)
        timer.timeout.connect(lambda:None if self.valid() and time.monotonic()<until else box.reject())
        timer.start(80)
        try:box.exec()
        finally:timer.stop()
        return box.clickedButton() is yes and self.valid() and time.monotonic()<until
    def start(self):
        from .freefall_uia import NativeCalculator
        from . import foreground_context as context
        try:
            if not self.valid():return False
            self.native=(self.native_factory or NativeCalculator)()
            # Only minimal identity pin before consent. No process name,
            # application label, or UI/content read yet.
            self.pin=context.pin_now(self.native,self.valid)
            if not self.valid():self.cancel();return False
            if not self._confirm_foreground() or not self.valid():
                if self.valid():self.say(self.denied_message)
                self.cancel();return False
            self.end=time.monotonic()+12
            self.say("Разрешение получено. Вернитесь в выбранное окно; проверка начнётся только после возврата фокуса.")
            self.timer.start();return True
        except Exception:
            if self.valid():self.say("Не удалось подтвердить безопасное активное окно для этой проверки.")
            self.cancel();return False
    def poll(self):
        from . import foreground_context as context
        if not self.valid():self.cancel();return
        if time.monotonic()>=self.end:
            self.say("Не дождался возврата в выбранное окно.")
            self.cancel();return
        try:
            foreground=self.native.fg()
        except Exception:
            self.say("Не удалось подтвердить активное окно.")
            self.cancel();return
        if foreground!=self.pin.hwnd:return
        try:
            if not self.native.quick(self.pin):
                raise context.Refusal("stale")
            label=context.read(self.native,self.pin,
                               lambda:self.valid() and time.monotonic()<self.end)
            if not self.valid() or time.monotonic()>=self.end:return
            message=("На момент проверки активно приложение: "+context.LABELS[label]+"."
                     if label in context.LABELS else
                     "На момент проверки активное окно подтверждено, но тип приложения не удалось надёжно определить.")
            observed=time.monotonic()
            mode,generation,serial=self.mode,self.generation,self.serial
            self.ui.say("jarvis",message+" Содержимое не читалось, действий не выполнялось.",
                        guard=lambda:mode.active and mode.generation==generation
                            and task_cancel.current(serial) and 0<=time.monotonic()-observed<=0.75)
        except Exception as exc:
            if self.valid():
                self.say(_ERRORS.get(getattr(exc,"status",None),"Не удалось подтвердить активное приложение."))
        finally:self.cancel()
    def cancel(self):
        if not self.closed:super().cancel()
        self.pin=None
        self.native=None


def route(ui,text):
    app=parse(text)
    if app is None:return False
    mode=getattr(ui,"_vision_mode",None)
    serial=task_cancel.generation()
    def say(msg):ui.say("jarvis",msg,guard=lambda:task_cancel.current(serial))
    if not mode or not mode.active:
        say("Сначала включи режим зрения Jar.");return True
    if getattr(ui,"_external_vision_attempt",None) is not None or getattr(ui,"_screen_vision_timer",None) is not None:
        say("Проверка уже выполняется; дождись результата или нажми STOP.");return True
    if app=="capabilities" and getattr(ui,"_private_text_dialog",None) is not None:
        say(_ERRORS["busy"]);return True
    if app in ("foreground","capabilities") and getattr(ui,"_image_ocr_attempt",None) is not None:
        say(_ERRORS["busy"]);return True
    if app in ("structure","structure_labels","foreground","capabilities"):
        dialog=getattr(ui,"local_dialog",None)
        if (any(getattr(ui,key,None) is not None for key in ("_external_observation_attempt","_external_anchor_attempt","_own_navigation_attempt"))
                or getattr(dialog,"busy",False) or getattr(dialog,"running",False)
                or getattr(getattr(dialog,"session",None),"busy",False)
                or getattr(getattr(mode,"hotkey",None),"task",None)):
            say(_ERRORS["busy"]);return True
    if app=="capabilities":
        from .window_capabilities import CapabilityAttempt
        attempt=CapabilityAttempt(ui,mode)
    else:attempt=ForegroundAttempt(ui,mode) if app=="foreground" else Attempt(ui,app,mode)
    ui._external_vision_attempt=attempt
    attempt.start();return True
