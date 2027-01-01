"""Explicit, deterministic navigation of own Jar pages during vision mode.

No injected input, screenshots, external effects, model output or history writes.
Admission and confirmation are separate, both on the Qt GUI thread.
"""
from __future__ import annotations
import re
import time
from . import task_cancel
from . import screen_intelligence as screen
from PySide6.QtCore import QThread,QTimer
from PySide6.QtWidgets import QApplication

_INDEX={"home":0,"settings":1,"actions":2,"commands":3,"workflows":4,"diagnostics":5,"about":7}
_LABELS={"главную":"home","главная":"home","настройки":"settings",
         "планирование":"actions","сценарии":"workflows","конструктор":"workflows",
         "команды":"commands","диагностику":"diagnostics","диагностика":"diagnostics",
         "справку":"about","справка":"about","сведения":"about"}
_COMMAND=re.compile(r"(?:открой |перейди на страницу )([а-яё ]{1,30}) в jar\Z")

def parse(text):
    """Return label match (including unknown), or None for unrelated text."""
    if type(text) is not str or len(text)>90 or any(ord(c)<32 for c in text):
        return None
    clean=" ".join(text.casefold().split()).rstrip(".!?").strip()
    return _COMMAND.fullmatch(clean)

def pending(ui):
    return getattr(ui,"_own_navigation_attempt",None) is not None

def cancel(ui):
    """Invalidate only this route; queued callbacks will have no authority."""
    ui._own_navigation_attempt=None

def _gui():
    app=QApplication.instance()
    return app is not None and QThread.currentThread()==app.thread()

def _busy(ui,mode):
    return (getattr(ui,"_external_vision_attempt",None) is not None
            or getattr(ui,"_external_anchor_attempt",None) is not None
            or getattr(ui,"_screen_vision_timer",None) is not None
            or getattr(getattr(mode,"_session",None),"busy",True))

def route(ui,text):
    match=parse(text)
    if match is None:return False
    if not _gui():return True  # never handle QWidget or post from a worker
    serial=task_cancel.generation()
    def say(message,guard=None):
        ui.say("jarvis",message,guard=guard or (lambda:task_cancel.current(serial)))
    mode=getattr(ui,"_vision_mode",None)
    if not (mode is not None and mode.active and mode.admission==serial):
        say("Сначала включи режим зрения Jar.");return True
    key=_LABELS.get(match.group(1))
    if key not in _INDEX or key not in screen.LABELS:
        say("Эта страница Jar не поддерживается. Ничего не изменено.");return True
    if pending(ui) or _busy(ui,mode):
        say("Другая проверка уже выполняется. Ничего не изменено.");return True
    from .qt_vision_mode import permitted_session
    permit=mode.generation
    session=mode._session
    root=ui.window
    token=object()
    def mode_ok():
        return (task_cancel.current(serial) and task_cancel.admitted()
                and getattr(ui,"_vision_mode",None) is mode and mode.active
                and mode.generation==permit and mode.admission==serial
                and mode._session is session and session is not None
                and permitted_session(ui) is session and ui.window is root)
    def own():
        return mode_ok() and getattr(ui,"_own_navigation_attempt",None) is token
    def finish(ok,message):
        if getattr(ui,"_own_navigation_attempt",None) is not token:return
        ui._own_navigation_attempt=None
        if mode_ok():
            mode.result(ok)
            say(message,mode_ok)
    def confirmed():
        if not 0<=time.monotonic()-first.observed<=screen.TTL:
            raise screen.Refused("confirmation_timeout")
        fresh=adapter.snapshot(consent=True)
        actual=adapter.select(fresh,key,consent=True)
        if (fresh.page!=key or actual.selected is not True or ui.page!=key
                or ui.stack.currentIndex()!=_INDEX[key]
                or ui.stack.currentWidget() is None
                or sum(c.selected for c in fresh.controls)!=1):
            raise screen.Refused("unconfirmed")
        if actual.surface=="native_home" and key=="home":
            if not (ui.native_home.home and ui.native_home.isVisibleTo(root)
                    and ui.glass_orb.isVisibleTo(root) and not ui.stack.isVisible()):
                raise screen.Refused("hidden_home")
        elif not ui.stack.currentWidget().isVisibleTo(root):
            raise screen.Refused("hidden_page")
        adapter.widget_for(actual,consent=True)
        return True
    def verify():
        if not own():
            finish(False,"");return
        try:
            confirmed()
            finish(True,"Открыта страница Jar: «"+screen.LABELS[key]+"».")
        except Exception:
            finish(False,"Не удалось подтвердить открытие страницы Jar. Проверь экран.")
    def dispatch():
        if not own():
            finish(False,"");return
        called=False
        try:
            if _busy(ui,mode):raise screen.Refused("busy")
            current=adapter.select(first,key,consent=True)
            if current!=target or adapter.widget_for(current,consent=True) is not widget:
                raise screen.Refused("stale")
            if not own():raise screen.Refused("cancelled")
            if target.selected:
                confirmed()
                finish(True,"Страница Jar уже открыта: «"+screen.LABELS[key]+"».")
                return
            # Only the existing host callback for this exact static key.
            # No Qt event synthesis or arbitrary callable from an observation.
            if not own():raise screen.Refused("cancelled")
            called=True
            ui.go_page(key)
            if not own():
                finish(False,"");return
            QTimer.singleShot(180,verify)
        except Exception:
            finish(False,("Не удалось подтвердить открытие страницы Jar. Проверь экран."
                          if called else "Не удалось подтвердить доступную страницу Jar. Ничего не изменено."))
    try:
        if not mode_ok():raise screen.Refused("cancelled")
        adapter=getattr(ui,"_screen_adapter",None)
        if adapter is None:adapter=screen.QtScreenAdapter(ui);ui._screen_adapter=adapter
        if type(adapter) is not screen.QtScreenAdapter:raise screen.Refused("unsupported")
        first=adapter.snapshot(consent=True)
        target=adapter.select(first,key,consent=True)
        widget=adapter.widget_for(target,consent=True)
        if not mode_ok():raise screen.Refused("cancelled")
        ui._own_navigation_attempt=token
        mode.checking()
        QTimer.singleShot(0,dispatch)
    except Exception:
        if getattr(ui,"_own_navigation_attempt",None) is token:ui._own_navigation_attempt=None
        if mode_ok():
            mode.result(False)
            say("Не удалось подтвердить доступную страницу Jar. Ничего не изменено.",mode_ok)
    return True





