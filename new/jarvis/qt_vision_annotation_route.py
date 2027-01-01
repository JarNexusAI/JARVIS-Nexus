"""Host route for deterministic, read-only hints in the own Jar menu."""
from __future__ import annotations
import re
import time
from . import task_cancel

_COMMAND=re.compile(r"подсвети кнопку ([а-яё ]{1,24}) в jar\Z")
_MAX_TTL=5.0

def parse(text):
    if type(text) is not str or len(text)>90 or any(ord(c)<32 for c in text):
        return None
    return _COMMAND.fullmatch(" ".join(text.casefold().split()).rstrip(".!?").strip())

def route(ui,text):
    match=parse(text)
    if match is None:
        return False
    from . import screen_intelligence as screen
    from .qt_screen_annotation import ScreenAnnotation,anchor_for_widget
    mode=getattr(ui,"_vision_mode",None)
    serial=task_cancel.generation()
    stamp=getattr(mode,"generation",None)
    active=bool(mode and mode.active)
    def current_mode():
        return (task_cancel.current(serial) and getattr(ui,"_vision_mode",None) is mode
                and getattr(mode,"generation",None)==stamp and bool(mode and mode.active)==active)
    def say(message,*,lease=None):
        def current():
            if not current_mode():return False
            if lease is None:return True
            try:
                overlay,ticket=lease
                return getattr(ui,"_screen_annotation",None) is overlay and overlay.is_current(ticket)
            except Exception:return False
        ui.say("jarvis",message,guard=current)
    if not (mode and mode.active):
        say("Сначала включи режим зрения Jar.")
        return True
    key=screen.ALIASES.get(match.group(1))
    if key not in screen.LABELS:
        say("Не удалось подтвердить такую кнопку в меню Jar.")
        return True
    permit=mode.generation
    def mode_ok():
        return current_mode() and mode.active and mode.generation==permit
    try:
        adapter=getattr(ui,"_screen_adapter",None)
        if adapter is None:
            adapter=screen.QtScreenAdapter(ui);ui._screen_adapter=adapter
        snapshot=adapter.snapshot(consent=True)
        control=adapter.select(snapshot,key,consent=True)
        widget=adapter.widget_for(control,consent=True)
        token=object()
        def guard():
            try:
                if not mode_ok():return None
                current=adapter.select(snapshot,key,consent=True,max_age=_MAX_TTL)
                if current!=control or adapter.widget_for(current,consent=True) is not widget:
                    return None
                return anchor_for_widget(widget,token)
            except Exception:
                return None
        anchor=guard()
        if anchor is None:raise RuntimeError("stale")
        overlay=getattr(ui,"_screen_annotation",None)
        if overlay is None:
            overlay=ScreenAnnotation(ui.window);ui._screen_annotation=overlay
        ticket=overlay.present(anchor,explicit=True,guard=guard,generation=serial,cue="found",ttl=_MAX_TTL)
        if ticket is None:raise RuntimeError("refused")
        say("Подсветил кнопку «"+control.label+"» в меню Jar. Ничего не нажимал.",lease=(overlay,ticket))
    except Exception:
        say("Не удалось надёжно подтвердить положение кнопки Jar. Ничего не нажимал.")
    return True

def leave(ui):
    annotation=getattr(ui,"_screen_annotation",None)
    if annotation is not None:
        try:annotation.dismiss()
        except Exception:return False
    return True
