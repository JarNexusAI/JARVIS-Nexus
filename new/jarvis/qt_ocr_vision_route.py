"""Fast offline OCR verification of a host-owned compact menu crop."""
from __future__ import annotations
import re
import time
from . import task_cancel

_FAST=re.compile(r"проверь зрением кнопку ([а-яё ]{1,24}) в jar\Z")
_FALLBACK=frozenset(("unknown","unavailable","timeout"))
_TTL=12.0

def parse(text):
    if type(text) is not str or len(text)>90 or any(ord(c)<32 for c in text):return None
    return _FAST.fullmatch(" ".join(text.casefold().split()).rstrip(".!?").strip())

def route(ui,text):
    match=parse(text)
    if match is None:return False
    from PySide6.QtCore import QTimer
    from . import screen_intelligence as screen
    from .vision_ocr import OcrJob
    serial=task_cancel.generation();mode=getattr(ui,"_vision_mode",None)
    if not mode or not mode.active:
        ui.say("jarvis","Сначала включи режим зрения Jar.",guard=lambda:task_cancel.current(serial));return True
    permit=mode.generation
    guard=lambda:task_cancel.current(serial) and mode.active and mode.generation==permit
    def say(msg):ui.say("jarvis",msg,guard=guard)
    ui.say("user",text,guard=guard)
    key=screen.ALIASES.get(match.group(1))
    if key not in screen.LABELS:
        mode.result(False);say("Неизвестная кнопка меню Jar. Ничего не нажимал.");return True
    session=getattr(getattr(ui,"local_dialog",None),"session",None)
    if (getattr(ui,"_screen_vision_timer",None) is not None or getattr(session,"busy",True)
            or getattr(ui,"_external_vision_attempt",None) is not None or getattr(ui,"_external_anchor_attempt",None) is not None):
        say("Уже выполняется проверка. Дождись результата или нажми STOP.");return True
    if getattr(session,"provider_mode",None)!="local" or getattr(session,"enabled",False) is not True:
        mode.result(False);say("Локальный режим зрения недоступен.");return True
    adapter=getattr(ui,"_screen_adapter",None)
    if adapter is None:
        adapter=screen.QtScreenAdapter(ui);ui._screen_adapter=adapter
    mode.preparing()
    job=None
    try:
        snapshot=adapter.snapshot(consent=True)
        payload,mapping=adapter.vision_packet(snapshot,key,consent=True)
        rows=tuple((code,screen.LABELS[target]) for code,target in mapping)
        if not guard():return True
        timer=QTimer(ui.window);timer.setInterval(80)
        job=OcrJob(payload,rows,screen.LABELS[key],timeout=8.0)
    except Exception:
        if job is not None:job.cancel()
        if guard():mode.result(False)
        say("Не удалось подготовить безопасную проверку интерфейса Jar.");return True
    ui._screen_vision_timer=timer;deadline=time.monotonic()+_TTL
    def finish():
        timer.stop()
        if getattr(ui,"_screen_vision_timer",None) is timer:ui._screen_vision_timer=None
        if getattr(ui,"_screen_vision_abort",None) is abort:ui._screen_vision_abort=None
        mode.working(False);timer.deleteLater()
    def abort():
        try:job.cancel()
        finally:finish()
    ui._screen_vision_abort=abort
    mode.working(True)
    def poll():
        try:
            if not guard() or time.monotonic()>deadline:
                abort()
                if guard():mode.result(False);say("Проверка OCR отменена по времени. Ничего не нажимал.")
                return
            reply=job.poll()
            if reply is None:return
            finish() # .poll delivers only after exact child cleanup
            if not guard():return
            if reply.status=="ok" and reply.evidence=="ocr_verified_label_row" and dict(mapping).get(reply.target_id)==key:
                mode.checking()
                control=adapter.select(snapshot,key,consent=True,max_age=_TTL)
                mode.result(True)
                say("Локальный OCR подтвердил подпись «"+control.label+"» в проверенной области меню Jar; положение элемента перепроверено. Ничего не нажимал.")
                return
            if reply.status in _FALLBACK:
                # Revalidate exact original observation before asking the heavier local model.
                adapter.select(snapshot,key,consent=True,max_age=_TTL)
                if guard():
                    say("OCR не подтвердил подпись. Подключаю локальный Qwen; это займёт больше времени.")
                    screen.visual_query(ui,text,log_user=False)
                return
            mode.result(False)
            if reply.status=="ownership":
                say("Не удалось вовремя подтвердить завершение процесса OCR. Ничего не нажимал; перезапусти Jar перед следующей проверкой зрением.")
            else:say("OCR не подтвердил безопасный результат. Ничего не нажимал.")
        except Exception:
            if getattr(ui,"_screen_vision_timer",None) is timer:abort()
            if guard():mode.result(False);say("Положение элемента изменилось; проверка отменена.")
    timer.timeout.connect(poll)
    say("Проверяю компактный снимок меню Jar быстрым локальным OCR.")
    timer.start();return True
