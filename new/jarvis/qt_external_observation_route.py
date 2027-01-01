"""One explicit 8-second selected Notepad static observation route."""
from __future__ import annotations
import time
from . import task_cancel

_COMMANDS=frozenset(("наблюдай за меню блокнота","наблюдай за меню блокнота 8 секунд"))
def parse(text):
    if type(text) is not str or len(text)>90 or any(ord(c)<32 or 127<=ord(c)<160 for c in text):return None
    return "watch_notepad" if " ".join(text.casefold().split()).rstrip(".!").strip() in _COMMANDS else None

def pending(ui):
    return getattr(ui,"_external_observation_attempt",None) is not None

def cancel(ui):
    attempt=getattr(ui,"_external_observation_attempt",None)
    if attempt is not None:attempt.cancel()

_MESSAGES={
    "interrupted":"Новая активность ввода остановила наблюдение.",
    "activity_unavailable":"Не удалось проверить активность ввода. Наблюдение остановлено.",
    "stale":"Наблюдение остановлено: выбранное окно изменилось или потеряло фокус.",
    "timeout":"Наблюдение остановлено по времени или из-за устаревшей проверки.",
    "cleanup_unconfirmed":"Не удалось подтвердить завершение проверяющего процесса.",
    "cancelled":"Наблюдение отменено.",
    "busy":"Другая проверка уже выполняется.",
}
class Attempt:
    def __init__(self,ui,mode):
        from PySide6.QtCore import QTimer
        self.ui=ui;self.mode=mode;self.generation=mode.generation;self.serial=task_cancel.generation()
        self.session=None;self.native=None;self.closed=False;self.started=False;self.end=0.
        self.timer=QTimer(ui.window);self.timer.setInterval(100);self.timer.timeout.connect(self.poll)
    def valid(self):
        return (not self.closed and self.mode.active and self.mode.generation==self.generation
                and task_cancel.current(self.serial))
    def say(self,msg):self.ui.say("jarvis",msg,guard=lambda:self.mode.active and self.mode.generation==self.generation and task_cancel.current(self.serial))
    def start(self):
        from .vision_observation import ObservationSession
        from .freefall_uia import NativeCalculator
        try:
            if not self.valid():return False
            self.native=NativeCalculator()
            self.hwnd=self.native.fg();self.pid,_=self.native._pid(self.hwnd)
            self.session=ObservationSession(self.hwnd,self.pid)
            if not self.valid() or not self.session.confirm(self.ui.window):
                self.say("Наблюдение не разрешено.");self.cancel();return False
            if not self.valid():self.cancel();return False
            self.end=time.monotonic()+12
            self.say("Вернитесь в выбранное окно Блокнота. Наблюдение начнётся после возврата фокуса.")
            self.timer.start();return True
        except Exception:
            self.say("Не удалось подтвердить выбранный классический Блокнот.");self.cancel();return False
    def poll(self):
        from . import vision_reader as reader
        if not self.valid():self.cancel();return
        try:
            if not self.started:
                if time.monotonic()>=self.end:
                    self.say("Не дождался возврата в выбранное окно.");self.cancel();return
                if self.native.fg()!=self.hwnd or self.native._pid(self.hwnd)[0]!=self.pid:return
                self.session.start();self.started=True;self.end=time.monotonic()+10;self.mode.working(True)
                return
            result=self.session.result()
            if result is None:
                if time.monotonic()>=self.end:
                    self.say("Не удалось подтвердить завершение наблюдения за отведённое время.");self.cancel()
                return
            data=self.session.publish(result)
            status=data.get("status")
            changes=data.get("changes",0)
            if status in ("confirmed","bounded") and type(changes) is int and 0<=changes<=6:
                prefix="Краткое наблюдение завершено." if status=="confirmed" else "Наблюдение завершено раньше по ограничению."
                msg=(" Положение меню не менялось." if changes==0 else f" Зафиксированы изменения положения меню: {changes}.")
                self.say(prefix+msg+" Документ не читался, действий не выполнял.")
            else:self.say(_MESSAGES.get(status,"Не удалось подтвердить наблюдение меню Блокнота."))
            self.cancel()
        except Exception as exc:
            self.say(_MESSAGES.get(reader.status(exc),"Не удалось начать или подтвердить наблюдение."))
            self.cancel()
    def cancel(self):
        if self.closed:return
        self.closed=True
        try:self.timer.stop();self.timer.deleteLater()
        except Exception:pass
        if self.session is not None:self.session.cancel()
        if getattr(self.ui,"_external_observation_attempt",None) is self:self.ui._external_observation_attempt=None
        if self.mode.active and self.mode.generation==self.generation:
            try:self.mode.working(False)
            except Exception:pass
def route(ui,text):
    if parse(text) is None:return False
    mode=getattr(ui,"_vision_mode",None);serial=task_cancel.generation()
    def say(msg):ui.say("jarvis",msg,guard=lambda:task_cancel.current(serial))
    if not mode or not mode.active:
        say("Сначала включи режим зрения Jar.");return True
    if (pending(ui) or any(getattr(ui,key,None) is not None for key in
            ("_external_vision_attempt","_external_anchor_attempt","_screen_vision_timer","_own_navigation_attempt"))):
        say("Другая проверка уже выполняется.");return True
    session=getattr(getattr(ui,"local_dialog",None),"session",None)
    if getattr(session,"busy",False):
        say("Другая проверка уже выполняется.");return True
    attempt=Attempt(ui,mode);ui._external_observation_attempt=attempt;attempt.start();return True



