"""Explicit read-only recognition of the trusted JARVIS Qt navigation surface.

No desktop capture, input injection, external UI, dynamic text fields or
model-generated actions. Only host-owned static widget instances are eligible.
Screenshots are optional, per-request and contain only approved buttons.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import re
import math
import secrets
import threading
import time
import weakref
from . import task_cancel

LABELS = {
    "home": "Главная",
    "settings": "Настройки",
    "actions": "Планирование",
    "workflows": "Сценарии",
    "commands": "Команды",
    "diagnostics": "Диагностика",
    "about": "Справка",
}
ALIASES = {label.casefold(): key for key, label in LABELS.items()}
ALIASES.update({"конструктор": "workflows", "главную": "home", "настройки": "settings",
                "планирование": "actions", "сведения": "about"})
_LIST = frozenset(("покажи интерфейс jar", "покажи меню jar", "проверь интерфейс jar"))
_MATCH = re.compile(r"найди кнопку ([а-яё ]{1,24}) в jar\Z")
TTL = 5.0
VISION_TTL = 120.0

def parse(text):
    if type(text) is not str or len(text) > 90 or any(ord(c) < 32 for c in text):
        return None
    clean = " ".join(text.casefold().split()).rstrip(".!?").strip()
    if clean in _LIST:
        return ("list", None)
    m = _MATCH.fullmatch(clean)
    if m:
        return ("find", ALIASES.get(m.group(1)))
    return None

class Refused(RuntimeError):
    pass

@dataclass(frozen=True)
class Control:
    target_id: str
    label: str
    enabled: bool
    selected: bool
    rect: tuple[int, int, int, int] = field(repr=False)
    instance: int = field(repr=False)
    surface: str = "legacy_nav"
    generation: int = field(default=-1,repr=False)
    owner: int = field(default=0,repr=False)

@dataclass(frozen=True)
class Snapshot:
    page: str
    controls: tuple[Control, ...]
    generation: int
    observed: float
    owner: int = field(repr=False)

    def model_data(self):
        return [{"target_id": c.target_id, "role": "button", "label": c.label,
                 "enabled": c.enabled, "selected": c.selected}
                for c in self.controls]

def resolve(snapshot, fresh, requested, *, max_age=TTL):
    """Resolve an observation, never authorize action. Reject stale and duplicates."""
    if type(snapshot) is not Snapshot or type(fresh) is not Snapshot:
        raise Refused("invalid")
    if not task_cancel.current(snapshot.generation):
        raise Refused("cancelled")
    elapsed = time.monotonic() - snapshot.observed
    if not 0 <= elapsed <= max_age or fresh.observed < snapshot.observed:
        raise Refused("stale")
    if (snapshot.owner, snapshot.page, snapshot.controls, snapshot.generation) != (
        fresh.owner, fresh.page, fresh.controls, fresh.generation):
        raise Refused("stale")
    if len({c.target_id for c in snapshot.controls}) != len(snapshot.controls):
        raise Refused("ambiguous")
    matches = [control for control in fresh.controls if control.target_id == requested]
    if len(matches) != 1:
        raise Refused("unknown_target")
    if not matches[0].enabled:
        raise Refused("disabled")
    if not task_cancel.current(snapshot.generation):
        raise Refused("cancelled")
    return matches[0]

class QtScreenAdapter:
    """Only inspect exact known buttons owned by the visible active root.

    This method must stay on the Qt GUI thread. A background model may receive
    only immutable model_data and optional bounded PNG collected below.
    """
    def __init__(self, ui):
        self._ui = weakref.ref(ui)
        self._owner = object()

    def _root(self, *, consent):
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication
        if consent is not True:
            raise Refused("permission")
        app = QApplication.instance()
        ui = self._ui()
        if app is None or ui is None or QThread.currentThread() != app.thread():
            raise Refused("unavailable")
        root = ui.window
        if (not root.isVisible() or root.isMinimized() or app.activeWindow() is not root
                or app.activeModalWidget() is not None or app.activePopupWidget() is not None):
            raise Refused("not_foreground")
        if getattr(ui, "page", None) not in LABELS:
            raise Refused("unsupported")
        return ui, root

    _NATIVE_ICONS={"home":0,"commands":1,"workflows":2,"actions":3,
                   "diagnostics":5,"settings":6,"about":7}

    @staticmethod
    def _visible(widget,root):
        return bool(widget.isVisible() and widget.isVisibleTo(root))

    def _table(self,ui,root):
        """Choose one exact host-owned navigation surface, never hidden peers."""
        from PySide6.QtWidgets import QPushButton
        legacy=getattr(ui,"nav_buttons",None)
        if type(legacy) is not dict or set(legacy)!=set(LABELS):
            raise Refused("unsupported")
        if any(type(b) is not QPushButton or b.window() is not root for b in legacy.values()):
            raise Refused("unsupported")
        if len(set(map(id,legacy.values())))!=len(legacy):
            raise Refused("ambiguous")
        native=getattr(ui,"native_home",None)
        if native is not None:
            from .qt_native_home import NativeHome,Control as NativeControl
            if (type(native) is not NativeHome or native.u is not ui
                    or native.window() is not root or native.objectName()!="nativeHome"
                    or type(native.active) is not bool):
                raise Refused("unsupported")
            visible=self._visible(native,root)
            if native.active is not visible:
                raise Refused("stale")
            if native.active:
                # Never choose a hidden responsive nav button or silently merge
                # two surfaces. The actual approved NEXUS sidebar is native.
                if any(self._visible(b,root) for b in legacy.values()):
                    raise Refused("ambiguous")
                buttons=native.nav_controls
                if type(buttons) is not dict or set(buttons)!=set(LABELS):
                    raise Refused("unsupported")
                if len(set(map(id,buttons.values())))!=len(buttons):
                    raise Refused("ambiguous")
                for key,button in buttons.items():
                    if (type(button) is not NativeControl or button.parentWidget() is not native
                            or button.screen is not native or button.window() is not root
                            or button not in native.controls or button not in native.boxes
                            or button.label!=LABELS[key] or button.accessibleName()!=LABELS[key]
                            or button.icon_id!=self._NATIVE_ICONS[key] or button.left is not True
                            or button.icon_size!=18 or button.text()!=""):
                        raise Refused("unsupported")
                scale=native.scale
                if type(scale) not in (int,float) or not math.isfinite(scale) or not .25<=scale<=8:
                    raise Refused("unsupported")
                return buttons,"native_home"
        # Only genuine, directly host-owned responsive nav controls are eligible
        # when native Home is inactive. Unknown widgets cannot be admitted.
        for key,button in legacy.items():
            if (type(button) is not QPushButton or button.window() is not root
                    or button.objectName()!="nav" or button.accessibleName()!=LABELS[key]):
                raise Refused("unsupported")
        return legacy,"legacy_nav"

    def _observe(self,ui,root,key,button,surface):
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QRegion
        if not self._visible(button,root):
            return None
        # Reject partial clipping as well as invisible controls.
        if not QRegion(button.rect()).subtracted(button.visibleRegion()).isEmpty():
            return None
        origin=button.mapTo(root,QPoint(0,0))
        rect=(origin.x(),origin.y(),button.width(),button.height())
        if min(rect[:2])<0 or min(rect[2:])<10 or rect[0]+rect[2]>root.width() or rect[1]+rect[3]>root.height():
            return None
        # Real hit-test of actual visible child, not an inferred coordinate.
        hit=root.childAt(origin.x()+button.width()//2,origin.y()+button.height()//2)
        while hit is not None and hit is not root and hit is not button:
            hit=hit.parentWidget()
        if hit is not button:return None
        if surface=="native_home":
            selected=ui.page==key
            # Native Control paints selection instead of setting QPushButton's
            # checked state. Compare actual renderer state to trusted page.
            expected=ui.native_home.secondary if selected else None
            if button.fill!=expected or button.weight!=(600 if selected else 400):
                raise Refused("stale")
        else:
            selected=button.isChecked()
        return Control(key,LABELS[key],button.isEnabled(),selected,rect,id(button),surface,task_cancel.generation(),id(self._owner))

    def snapshot(self, *, consent=False):
        serial=task_cancel.generation()
        ui,root=self._root(consent=consent)
        buttons,surface=self._table(ui,root)
        controls=[]
        for key in LABELS:
            control=self._observe(ui,root,key,buttons[key],surface)
            if control is not None:controls.append(control)
        if not controls:raise Refused("unavailable")
        if not task_cancel.current(serial):raise Refused("cancelled")
        return Snapshot(ui.page,tuple(controls),serial,time.monotonic(),id(self._owner))

    def widget_for(self,control,*,consent=False):
        """Current exact own Qt widget for read-only crop/annotation only.

        Caller must also bind/revalidate its snapshot and explicit consent.
        The returned widget confers no permission to click, focus or mutate.
        """
        if (type(control) is not Control or not control.enabled or control.owner!=id(self._owner)
                or not task_cancel.current(control.generation)):
            raise Refused("invalid")
        serial=task_cancel.generation()
        ui,root=self._root(consent=consent)
        fresh=self.snapshot(consent=consent)
        matches=[c for c in fresh.controls if c.target_id==control.target_id]
        if len(matches)!=1 or matches[0]!=control:
            raise Refused("stale")
        buttons,surface=self._table(ui,root)
        button=buttons[control.target_id]
        if self._observe(ui,root,control.target_id,button,surface)!=control:
            raise Refused("stale")
        if not task_cancel.current(serial):raise Refused("cancelled")
        return button

    @staticmethod
    def _icon_pixels(button,control,pix):
        # NativeHome.Control paints a static known icon at x=12 logical px,
        # n=18, centered vertically, with a scaled native artboard.
        # Extract that actual widget's pixels, not center label text.
        if control.surface=="native_home":
            native=button.screen
            k=float(native.scale)
            w,h=pix.width(),pix.height()
            if min(w,h,button.width(),button.height())<10:
                raise Refused("unavailable")
            rx=w/button.width();ry=h/button.height()
            left=round(8*k*rx)
            top=round((button.height()/2-13*k)*ry)
            width=round(26*k*rx);height=round(26*k*ry)
            if min(left,top)<0 or min(width,height)<10 or left+width>w or top+height>h:
                raise Refused("unavailable")
            return pix.copy(left,top,width,height)
        actual=button.text()
        if not actual.strip():
            w,h=pix.width(),pix.height()
            if min(w,h)<12:raise Refused("unavailable")
            side=max(12,int(min(w,h)*.8))
            return pix.copy((w-side)//2,(h-side)//2,side,side)
        return pix

    def select(self, snapshot, key, *, consent=False, max_age=TTL):
        return resolve(snapshot,self.snapshot(consent=consent),key,max_age=max_age)

    def recognize(self, request, *, consent=False):
        try:
            first = self.snapshot(consent=consent)
            if request == ("list", None):
                second = self.snapshot(consent=consent)
                for control in first.controls:
                    if not control.enabled:
                        # The entire snapshot remains read-only evidence; disabled
                        # buttons cannot be selected. Compare snapshots separately.
                        continue
                    resolve(first, second, control.target_id)
                if first.controls != second.controls or first.page != second.page or not task_cancel.current(first.generation):
                    raise Refused("stale")
                return "Вижу меню Jar: " + ", ".join(c.label + (" (выбрана)" if c.selected else "") +
                    (" (недоступна)" if not c.enabled else "") for c in second.controls) + ". Ничего не нажимал."
            if type(request) is tuple and len(request) == 2 and request[0] == "find":
                control = self.select(first,request[1],consent=consent)
                return "Вижу кнопку «" + control.label + "» в меню Jar. Ничего не нажимал."
            raise Refused("invalid")
        except (Refused,RuntimeError,KeyError,TypeError):
            return "Не удалось однозначно подтвердить элемент интерфейса Jar. Ничего не нажимал."

    def vision_packet(self, snapshot, target, *, consent=False):
        """Small actual widget crop: requested button + one randomized decoy.

        All navigation controls are freshly revalidated. Opaque labels/placement
        are shuffled; no ID-to-label mapping reaches the model.
        """
        from PySide6.QtCore import QBuffer,QIODevice,Qt,QRect
        from PySide6.QtGui import QImage,QPainter,QColor
        from .vision_glyphs import VisionGlyphs,GlyphUnavailable
        ui,_ = self._root(consent=consent)
        fresh=self.snapshot(consent=consent)
        desired=resolve(snapshot,fresh,target)
        alternatives=[c for c in fresh.controls if c.enabled and c.target_id!=target]
        if not alternatives:raise Refused("ambiguous")
        pair=[desired,secrets.choice(alternatives)]
        secrets.SystemRandom().shuffle(pair)
        codes=list(("Q7","T2","K4","M1","R5","V3","W6"))
        secrets.SystemRandom().shuffle(codes)
        mapping=tuple((codes[i],c.target_id) for i,c in enumerate(pair))
        try:glyphs=VisionGlyphs()
        except GlyphUnavailable as exc:raise Refused("font_unavailable") from exc
        canvas=QImage(256,144,QImage.Format.Format_RGB32)
        canvas.fill(QColor("#25272b"))
        painter=QPainter(canvas)
        try:
            for i,control in enumerate(pair):
                resolve(snapshot,fresh,control.target_id)
                b=self.widget_for(control,consent=consent)
                # Accessible name is compared to a static product-controlled
                # label, never copied from an arbitrary user widget. This is
                # verified structure annotation, not fictitious pixel OCR.
                if b.accessibleName()!=control.label:
                    raise Refused("unknown_label")
                actual=b.text()
                if actual not in ("",control.label) and actual.strip().casefold()!=control.label.casefold():
                    raise Refused("unknown_label")
                x=8;y=2+i*70
                glyphs.draw(painter,mapping[i][0],QRect(x,y,80,14),
                            source="ascii",sizes=(14,13,12),color=QColor("#ffffff"))
                pix=b.grab()
                if pix.isNull():raise Refused("unavailable")
                pix=self._icon_pixels(b,control,pix)
                pix=pix.scaled(54,54,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
                painter.drawPixmap(x,y+16,pix)
                annotation=QRect(x+60,y+18,182,48)
                painter.fillRect(annotation,QColor("#eeeeee"))
                # Pinned bundled Cyrillic glyph run bypasses profile-dependent
                # font fallback even when normal Qt text would render tofu.
                glyphs.draw(painter,control.label,annotation.adjusted(6,0,-3,0),
                            source="cyr",sizes=tuple(range(22,11,-1)),color=QColor("#202020"))
        except GlyphUnavailable as exc:
            raise Refused("font_unavailable") from exc
        finally:painter.end()
        again=self.snapshot(consent=consent)
        for control in pair:
            resolve(snapshot,again,control.target_id)
        buffer=QBuffer();buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not canvas.save(buffer,"PNG"):raise Refused("unavailable")
        payload=bytes(buffer.data())
        if not 1<=len(payload)<=512*1024:raise Refused("unavailable")
        return payload,mapping

    def accept_vision(self,snapshot,answer,*,consent=False):
        # Model return is proposal only. Do not call QWidget.click(), SendInput,
        # shell, extension or any other mutating adapter here.
        if type(answer) is not str:
            raise Refused("unknown_target")
        return self.select(snapshot,answer,consent=consent,max_age=VISION_TTL)

def typed_query(ui,text):
    """Called only for a user-submitted exact read-only phrase in the app."""
    request=parse(text)
    if request is None:
        return None
    adapter=getattr(ui,"_screen_adapter",None)
    if adapter is None:
        adapter=QtScreenAdapter(ui);ui._screen_adapter=adapter
    return adapter.recognize(request,consent=True)

_VISUAL = re.compile(r"проверь (?:зрением|нейросетью) кнопку ([а-яё ]{1,24}) в jar\Z")
def visual_parse(text):
    if type(text) is not str or len(text)>90 or any(ord(c)<32 for c in text):
        return None
    match=_VISUAL.fullmatch(" ".join(text.casefold().split()).rstrip(".!?").strip())
    return ("find",ALIASES.get(match.group(1))) if match else None

def visual_query(ui,text,*,log_user=True):
    """Explicit local-only visual check. Qt event loop polls engine asynchronously."""
    request=visual_parse(text)
    if request is None:return False
    from PySide6.QtCore import QTimer
    serial=task_cancel.generation()
    mode=getattr(ui,"_vision_mode",None)
    if mode is None or not mode.active:
        ui.say("jarvis","Сначала включи режим зрения. Это отдельный режим локального распознавания.",
               guard=lambda:task_cancel.current(serial))
        return True
    permit=mode.generation
    guard=lambda:task_cancel.current(serial) and mode.active and mode.generation==permit
    def say(message):ui.say("jarvis",message,guard=guard)
    if log_user:ui.say("user",text,guard=guard)
    key=request[1]
    if key not in LABELS:
        mode.result(False)
        say("Неизвестная кнопка в меню Jar. Ничего не нажимал.")
        return True
    session=getattr(getattr(ui,"local_dialog",None),"session",None)
    submit=getattr(session,"submit_visual",None)
    take=getattr(session,"take_visual",None)
    cancel_visual=getattr(session,"cancel_visual",None)
    if (not callable(submit) or not callable(take) or not callable(cancel_visual) or getattr(session,"provider_mode",None)!="local"
            or getattr(session,"enabled",False) is not True):
        mode.result(False)
        say("Локальное зрение Qwen недоступно или выключено. Изображение не отправлял.")
        return True
    if getattr(ui,"_screen_vision_timer",None) is not None or getattr(session,"busy",True):
        say("Qwen уже работает. Повтори запрос после завершения.")
        return True
    adapter=getattr(ui,"_screen_adapter",None)
    if adapter is None:
        adapter=QtScreenAdapter(ui);ui._screen_adapter=adapter
    mode.preparing()
    try:
        snapshot=adapter.snapshot(consent=True)
        payload,mapping=adapter.vision_packet(snapshot,key,consent=True)
        ids=tuple(code for code,_ in mapping)
        prompt="Read the image, including verified accessibility annotations beside real UI icon pixels. Which short code above the marked item labeled '"+LABELS[key]+"' identifies that button? Annotation labels are verified UI structure, not raw screen OCR. If uncertain, return none. Never infer from the list alone."
        if not guard():return True
        turn,status=submit(payload,prompt,ids)
        if turn is None:
            mode.result(False)
            say("Qwen не начал визуальную проверку. Ничего не нажимал.")
            return True
    except Exception:
        if guard():mode.result(False)
        say("Не удалось подготовить безопасный снимок меню Jar. Ничего не нажимал.")
        return True
    # The asynchronous engine owns the input and cleanup; image is not persisted.
    # Polling is tied to this exact turn, not a subsequent conversation.
    try:
        timer=QTimer(ui.window);timer.setInterval(150)
    except Exception:
        cancel_visual(turn)
        if guard():mode.result(False)
        say("Не удалось запустить визуальную проверку.")
        return True
    ui._screen_vision_timer=timer
    deadline=time.monotonic()+VISION_TTL
    def finish():
        timer.stop()
        if getattr(ui,"_screen_vision_timer",None) is timer:
            ui._screen_vision_timer=None
        if getattr(ui,"_screen_vision_abort",None) is abort:
            ui._screen_vision_abort=None
        mode.working(False)
        timer.deleteLater()
    def abort():
        try:cancel_visual(turn)
        finally:finish()
    ui._screen_vision_abort=abort
    mode.working(True)
    def poll():
        try:
            if not guard() or not session.valid(turn) or time.monotonic()>deadline:
                cancel_visual(turn)
                finish()
                if guard():
                    mode.result(False)
                    say("Визуальная проверка не завершена. Ничего не нажимал.")
                return
            mode.progress(session,turn)
            result=take(turn)
            if result is None:return
            mode.completed(session,turn)
            finish()
            status,answer=result
            found=dict(mapping).get(answer) if type(answer) is str else None
            if status!="ok" or found!=key:
                mode.result(False)
                say("Qwen не смог однозначно распознать нужную кнопку. Ничего не нажимал.")
                return
            mode.checking()
            control=adapter.accept_vision(snapshot,found,consent=True)
            mode.result(True)
            say("Qwen распознал кнопку «"+control.label+"» в снимке меню Jar; текущее меню перепроверено. Ничего не нажимал.")
        except Exception:
            try:cancel_visual(turn)
            except Exception:pass
            if getattr(ui,"_screen_vision_timer",None) is timer:
                finish()
            if guard():mode.result(False)
            say("Не удалось подтвердить результат визуальной проверки. Ничего не нажимал.")
    timer.timeout.connect(poll)
    say("Проверяю только кнопки меню Jar локальной моделью Qwen.")
    timer.start()
    return True


# Mode intent is text-only; safe to inspect on a voice worker without Qt.
_ENABLE=frozenset(("включи режим зрения","активируй режим зрения"))
_DISABLE=frozenset(("выключи режим зрения","выйди из режима зрения","вернись в обычный режим",
    "останови режим зрения","отключи режим зрения","стоп режим зрения","выключи зрение","выход из режима зрения"))
_MODE_STOP=frozenset(("стоп","остановись"))
def _mode_text(text):
    if type(text) is not str or len(text)>90 or any(ord(c)<32 for c in text):return ""
    return " ".join(text.casefold().split()).rstrip(".!?").strip()

def mode_active(ui):
    # Plain host-owned Python boolean, not QWidget access.
    return bool(getattr(getattr(ui,"_vision_mode",None),"active",False))

def wants_route(ui,text):
    clean=_mode_text(text)
    from . import qt_external_vision_route as external,qt_vision_annotation_route as annotation,qt_external_anchor_route as anchor,qt_own_navigation_route as own_nav,qt_external_observation_route as observation,qt_image_ocr_route as image_ocr,qt_own_home_controls as own_home
    return (clean in _ENABLE or clean in _DISABLE or mode_active(ui) or parse(text) is not None
            or visual_parse(text) is not None or external.parse(text) is not None or annotation.parse(text) is not None or anchor.parse(text) is not None or own_nav.parse(text) is not None or observation.parse(text) is not None or image_ocr.parse(text) is not None or own_home.parse(text) is not None)

def route_request(ui,text):
    """Qt-thread route. Mode is explicit, ordinary commands are never inferred."""
    clean=_mode_text(text);serial=task_cancel.generation()
    def say(message):ui.say("jarvis",message,guard=lambda:task_cancel.current(serial))
    if clean in _ENABLE:
        from .qt_vision_mode import ensure
        mode=ensure(ui)
        outcome=mode.enable()
        messages={
            "enabled":"Режим зрения включён. Нажми на сферу сверху, чтобы выйти. Пока могу проверить только кнопки меню Jar; изображение не собираю без отдельной команды.",
            "already":"Режим зрения уже включён.",
            "task_busy":"Выполняется план Jar. Дождись завершения или останови план (Ctrl+Alt+J, если доступно, либо STOP).",
            "busy":"Qwen уже выполняет обычную задачу. Дождись завершения.",
            "hidden":"Открой основное окно Jar, чтобы включить режим зрения.",
            "closing":"Дождитесь завершения режима зрения.",
            "cleanup_unconfirmed":"Завершение прошлой проверки не подтверждено. Перед новым режимом зрения перезапустите Jar.",
            "unavailable":"Локальный режим зрения недоступен или выключен."}
        message=messages.get(outcome,messages["unavailable"])
        if outcome in ("enabled","already"):
            if getattr(mode,"hotkey_status","")=="registered":message+=" Ctrl+Alt+J отключает режим из другого приложения."
            elif getattr(mode,"hotkey_status","")=="conflict":message+=" Ctrl+Alt+J занят; выход по сфере или STOP."
            elif getattr(mode,"hotkey_status","")=="cleanup_unconfirmed":message+=" Регистрация горячей клавиши недоступна до очистки; используй сферу или STOP."
            else:message+=" Глобальная клавиша недоступна; выход по сфере или STOP."
        stamp=mode.generation
        ui.say("jarvis",message,guard=lambda:task_cancel.current(serial)
               and getattr(ui,"_vision_mode",None) is mode and mode.generation==stamp)
        return True
    if clean in _DISABLE:
        mode=getattr(ui,"_vision_mode",None)
        if mode is not None and mode.active:mode.leave(notify=True)
        else:
            stamp=getattr(mode,"generation",None)
            message=("Режим зрения остановлен, но завершение проверки не подтверждено. Перезапустите Jar."
                     if getattr(mode,"_cleanup_unconfirmed",False) else "Режим зрения уже выключен.")
            ui.say("jarvis",message,guard=lambda:task_cancel.current(serial)
                   and getattr(ui,"_vision_mode",None) is mode and getattr(mode,"generation",None)==stamp)
        return True
    if mode_active(ui) and clean in _MODE_STOP:
        # Preserve the existing global STOP route when the typed STOP is used.
        ui.stop_home();return True
    from . import qt_external_vision_route as external,qt_vision_annotation_route as annotation,qt_external_anchor_route as anchor,qt_own_navigation_route as own_nav,qt_external_observation_route as observation,qt_image_ocr_route as image_ocr,qt_own_home_controls as own_home
    if image_ocr.pending(ui):
        say("Уже выбрано изображение. Завершите проверку или скажите STOP.");return True
    if observation.pending(ui):
        say("Наблюдение выбранного окна уже выполняется. Дождись результата или скажи STOP.");return True
    if own_nav.pending(ui):
        say("Переход между страницами ещё проверяется. Дождись результата или нажми STOP.");return True
    if getattr(ui,"_external_vision_attempt",None) is not None or getattr(ui,"_external_anchor_attempt",None) is not None:
        say("Проверка внешнего окна уже идёт. Дождись результата или нажми STOP.");return True
    if image_ocr.parse(text) is not None:return image_ocr.route(ui,text)
    if observation.parse(text) is not None:
        if mode_active(ui):
            mode=getattr(ui,"_vision_mode",None)
            dialog=getattr(ui,"local_dialog",None)
            if (getattr(dialog,"busy",False) or getattr(dialog,"running",False)
                    or getattr(getattr(mode,"hotkey",None),"task",None)):
                say("Другая задача Jar уже выполняется. Дождись завершения или скажи STOP.");return True
        return observation.route(ui,text)
    if own_home.parse(text) is not None:return own_home.route(ui,text)
    from . import vision_intents
    canonical=vision_intents.canonicalize(text,active=mode_active(ui))
    if canonical is not None:text=canonical
    if own_nav.parse(text) is not None:return own_nav.route(ui,text)
    if anchor.parse(text) is not None:return anchor.route(ui,text)
    if external.parse(text) is not None:return external.route(ui,text)
    if annotation.parse(text) is not None:
        if getattr(ui,"_screen_vision_timer",None) is not None:
            say("Визуальная проверка уже идёт. Дождись результата или нажми STOP.");return True
        return annotation.route(ui,text)
    from . import qt_ocr_vision_route as fast_ocr
    if fast_ocr.parse(text) is not None:return fast_ocr.route(ui,text)
    if visual_parse(text) is not None:return visual_query(ui,text)
    if parse(text) is not None:
        ui.say("user",text,guard=lambda:task_cancel.current(serial))
        say(typed_query(ui,text));return True
    if mode_active(ui):
        say("Сейчас включён режим зрения. Нажми на сферу сверху или выключи режим, чтобы вернуться к обычным командам.")
        return True
    return False
