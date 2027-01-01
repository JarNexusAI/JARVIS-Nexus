"""Explicit one-shot external annotation: exact app and static control caption.

Coordinates never originate from the model or user text. No invocation or input
injection. Protected/ambiguous/changed targets are refused by the binding.
"""
from __future__ import annotations
import time
from . import task_cancel

_COMMANDS={
 "наведи курсор на файл в классическом блокноте":("hover_notepad","Файл"),
 "наведи курсор на правку в классическом блокноте":("hover_notepad","Правка"),
 "наведи курсор на пункт файл в классическом блокноте":("hover_notepad","Файл"),
 "наведи курсор на пункт правка в классическом блокноте":("hover_notepad","Правка"),
 "наведи курсор на file в классическом блокноте":("hover_notepad","File"),
 "наведи курсор на edit в классическом блокноте":("hover_notepad","Edit"),
 "покажи где файл в блокноте":("notepad_items","Файл"),
 "покажи где правка в блокноте":("notepad_items","Правка"),
 "подсвети пункт файл в блокноте":("notepad_items","Файл"),
 "подсвети пункт правка в блокноте":("notepad_items","Правка"),
 "подсвети пункт file в блокноте":("notepad_items","File"),
 "подсвети пункт edit в блокноте":("notepad_items","Edit"),
 "подсвети кнопку плюс в калькуляторе":("calculator","Плюс"),
 "подсвети кнопку равно в калькуляторе":("calculator","Равно"),
 "подсвети кнопку очистить в калькуляторе":("calculator","Очистить"),
 "подсвети кнопку plus в калькуляторе":("calculator","Plus"),
 "подсвети кнопку equals в калькуляторе":("calculator","Equals"),
 "подсвети кнопку clear в калькуляторе":("calculator","Clear"),
 "подсвети кнопку справка в paint":("paint","Справка"),
 "подсвети кнопку help в paint":("paint","Help"),
}

def parse(text):
    if type(text) is not str or len(text)>90 or any(ord(c)<32 for c in text):return None
    return _COMMANDS.get(" ".join(text.casefold().split()).rstrip(".!?").strip())

def cancel(ui):
    attempt=getattr(ui,"_external_anchor_attempt",None)
    if attempt is not None:attempt.cancel()

class Attempt:
    def __init__(self,ui,request,mode,*,native_factory=None,binding_factory=None):
        from PySide6.QtCore import QTimer
        self.ui=ui;self.mode=mode;self.generation=mode.generation;self.serial=task_cancel.generation()
        self.native_factory=native_factory;self.binding_factory=binding_factory
        self.app,self.caption=request
        self.binding=None;self.closed=False;self.started=False;self.shown=False
        self.timer=QTimer(ui.window);self.timer.setInterval(40);self.timer.timeout.connect(self.poll)
        self.end=0.0;self.shown_until=0.0
    def valid(self):
        return not self.closed and self.mode.active and self.mode.generation==self.generation and task_cancel.current(self.serial)
    def say(self,msg):
        self.ui.say("jarvis",msg,guard=lambda:self.mode.active and self.mode.generation==self.generation and task_cancel.current(self.serial))
    def start(self):
        from .vision_anchor import Binding
        from .freefall_uia import NativeCalculator
        try:
            if not self.valid():return False
            self.native=(self.native_factory or NativeCalculator)()
            self.hwnd=self.native.fg();self.pid,_=self.native._pid(self.hwnd)
            self.binding=(self.binding_factory or Binding)(self.app,self.hwnd,self.pid,self.caption)
            if not self.valid():self.cancel();return False
            if not self.binding.confirm(self.ui.window):
                self.say("Подсветка внешнего окна не разрешена.");self.cancel();return False
            if not self.valid():self.cancel();return False
            self.end=time.monotonic()+10.0
            self.say("Разрешение получено. Вернись к выбранному окну. Ничего не нажимаю.")
            self.timer.start();return True
        except Exception:
            self.say("Не удалось подтвердить выбранное окно или кнопку. Сделай окно активным и повтори просьбу голосом.")
            self.cancel();return False
    def poll(self):
        from .qt_screen_annotation import ScreenAnnotation
        if not self.valid():self.cancel();return
        if self.binding.done:
            reason=self.binding.activity_reason
            if reason=="interrupted":self.say("Обнаружена новая активность ввода. Подсветку остановил.")
            elif reason=="activity_unavailable":self.say("Не удалось проверить активность ввода. Подсветку остановил.")
            elif not self.shown:self.say("Не удалось подтвердить положение внешней кнопки. Ничего не нажимал.")
            self.cancel();return
        try:
            if not self.started:
                if time.monotonic()>=self.end:
                    self.say("Не дождался возврата к выбранному окну.");self.cancel();return
                if self.native.fg()!=self.hwnd or self.native._pid(self.hwnd)[0]!=self.pid:return
                self.binding.start();self.started=True;self.mode.working(True)
            if self.shown:
                if time.monotonic()>=self.shown_until:self.cancel()
                return
            c=getattr(self.ui,"_screen_annotation",None)
            if c is None:
                c=ScreenAnnotation(self.ui.window);self.ui._screen_annotation=c
            if self.binding.present(c):
                self.shown=True;self.shown_until=time.monotonic()+2.0
                if self.app=="notepad_items":self.say("Подсветил подтверждённый пункт меню Блокнота «"+self.caption+"». Ничего не нажимал.")
                else:self.say("Подсветил подтверждённую внешнюю кнопку «"+self.caption+"». Ничего не нажимал.")
        except Exception:
            reason=self.binding.activity_reason
            if reason=="interrupted":self.say("Обнаружена новая активность ввода. Подсветку остановил.")
            elif reason=="activity_unavailable":self.say("Не удалось проверить активность ввода. Подсветку остановил.")
            elif not self.shown:self.say("Не удалось подтвердить внешнюю кнопку.")
            self.cancel()
    def cancel(self):
        if self.closed:return
        self.closed=True
        try:self.timer.stop();self.timer.deleteLater()
        except Exception:pass
        if self.binding is not None:
            try:self.binding.cancel()
            except Exception:pass
        if getattr(self.ui,"_external_anchor_attempt",None) is self:self.ui._external_anchor_attempt=None
        if self.mode.active and self.mode.generation==self.generation:
            try:self.mode.working(False)
            except Exception:pass

class HoverAttempt(Attempt):
    """Separate consent and one-shot owned worker, same cancellation slot."""
    def start(self):
        from .cursor_hover import Binding
        from .freefall_uia import NativeCalculator
        try:
            if not self.valid():return False
            self.native=(self.native_factory or NativeCalculator)()
            self.hwnd=self.native.fg();self.pid,_=self.native._pid(self.hwnd)
            self.binding=(self.binding_factory or Binding)(self.hwnd,self.pid,self.caption)
            if not self.valid():self.cancel();return False
            if not self.binding.confirm(self.ui.window):
                self.say("Перемещение курсора не разрешено.");self.cancel();return False
            if not self.valid():self.cancel();return False
            self.end=time.monotonic()+10.
            self.say("Вернитесь в выбранный Блокнот и оставьте мышь неподвижной. Только одно наведение, без нажатия.")
            self.timer.start();return True
        except Exception:
            self.say("Не удалось подтвердить выбранный классический Блокнот. Курсор не перемещён.")
            self.cancel();return False
    def poll(self):
        if not self.valid():self.cancel();return
        try:
            if not self.started:
                if time.monotonic()>=self.end:
                    self.say("Не дождался возврата к выбранному окну. Курсор не перемещён.")
                    self.cancel();return
                if self.native.fg()!=self.hwnd or self.native._pid(self.hwnd)[0]!=self.pid:return
                self.binding.start();self.started=True;self.mode.working(True)
            result=self.binding.result
            if result is None:return
            messages={"confirmed":"Навёл курсор на подтверждённый пункт «"+self.caption+"». Ничего не нажимал.",
                      "refused":"Не удалось подтвердить безопасное наведение. Курсор не перемещён.",
                      "unknown":"Перемещение могло произойти, но результат не подтверждён. Повторно не перемещаю.",
                      "cleanup_unconfirmed":"Не удалось подтвердить завершение проверки. Курсор мог переместиться. Повтор заблокирован."}
            self.say(messages.get(result,messages["unknown"]));self.cancel()
        except Exception:
            self.say("Результат наведения не подтверждён. Повторно не перемещаю." if self.binding.sent else
                     "Не удалось подтвердить безопасное наведение. Курсор не перемещён.")
            self.cancel()

def route(ui,text):
    request=parse(text)
    if request is None:return False
    mode=getattr(ui,"_vision_mode",None);serial=task_cancel.generation()
    def say(msg):ui.say("jarvis",msg,guard=lambda:task_cancel.current(serial))
    if not mode or not mode.active:
        say("Сначала включи режим зрения Jar.");return True
    if (getattr(ui,"_external_anchor_attempt",None) is not None or getattr(ui,"_external_vision_attempt",None) is not None
            or getattr(ui,"_screen_vision_timer",None) is not None):
        say("Другая проверка уже выполняется. Нажми STOP или дождись результата.");return True
    existing=getattr(ui,"_screen_annotation",None)
    if existing is not None:
        try:existing.dismiss()
        except Exception:pass
    if request[0]=="hover_notepad":
        # Existing mode route serializes external jobs, but this direct gate
        # also refuses a busy task or pending observation/navigation.
        dialog=getattr(ui,"local_dialog",None)
        if (getattr(ui,"_external_observation_attempt",None) is not None
                or getattr(ui,"_own_navigation_attempt",None) is not None
                or getattr(dialog,"busy",False) or getattr(dialog,"running",False)
                or getattr(getattr(mode,"hotkey",None),"task",None)):
            say("Другая задача Jar уже выполняется. Дождитесь её завершения.");return True
        attempt=HoverAttempt(ui,request,mode)
    else:attempt=Attempt(ui,request,mode)
    ui._external_anchor_attempt=attempt;attempt.start();return True
