"""Visible, explicitly selected local-vision mode. No capture or model on entry."""
from __future__ import annotations
from PySide6.QtCore import QObject,QEvent,QRect,QRectF,Qt,QTimer
from PySide6.QtGui import QColor,QPainter,QPen,QRegion
from .qt_glass_orb import GlassOrb
from . import task_cancel
from .qt_task_stop import owner as stop_owner

SIZE=64
MARGIN=8
_FLAGS=(Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint|
        Qt.WindowDoesNotAcceptFocus|Qt.NoDropShadowWindowHint)

# Truthful deterministic phases, not inferred progress percentages. This
# reuses the existing orb renderer and its one static redraw on phase change.
_PHASES={
    "ready":("Готов к проверке","#73d7ff","listening"),
    "preparing":("Готовлю снимок меню","#ffca76","thinking"),
    "waiting":("Ожидаю локальную модель","#ffca76","thinking"),
    "loading":("Загружаю локальную модель","#ffca76","thinking"),
    "thinking":("Распознаю снимок","#beb4ff","thinking"),
    "checking":("Перепроверяю интерфейс","#73d7ff","thinking"),
    "confirmed":("Элемент подтверждён","#71e2ae","listening"),
    "refused":("Результат не подтверждён","#ff9d9d","listening"),
}

class VisionModeOrb(GlassOrb):
    def __init__(self,parent):
        self.phase="ready"
        self.hotkey_available=False
        super().__init__(parent)
        self.set_phase("ready",force=True)

    def set_phase(self,value,*,force=False):
        if value not in _PHASES:value="waiting"
        if not force and value==self.phase:return
        self.phase=value
        label,_,state=_PHASES[value]
        self.set_state(state)
        self.setAccessibleName("Режим зрения Jar. "+label+". Выйти")
        self.setAccessibleDescription("Нажмите, чтобы завершить только режим зрения")
        self.setToolTip(label+". Нажмите для выхода."+(" Ctrl+Alt+J" if self.hotkey_available else ""))
        self.update()

    def paintEvent(self,event):
        super().paintEvent(event)
        _,color,_=_PHASES[self.phase]
        painter=QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            # A static status arc inside the original 64-pixel orb mask.
            # Arc length is not a task completion percentage.
            painter.setPen(QPen(QColor(color),2.2,Qt.SolidLine,Qt.RoundCap))
            painter.setBrush(Qt.NoBrush)
            rect=QRectF(self.rect()).adjusted(3.,3.,-3.,-3.)
            painter.drawArc(rect,205*16,130*16)
        finally:painter.end()

def permitted_session(ui):
    session=getattr(getattr(ui,"local_dialog",None),"session",None)
    if (getattr(session,"provider_mode",None)!="local" or getattr(session,"enabled",False) is not True
            or any(not callable(getattr(session,name,None)) for name in
                   ("submit_visual","take_visual","cancel_visual","valid"))):
        return None
    return session

class VisionMode(QObject):
    """One host-owned overlay; clicking only exits the current vision mode."""
    def __init__(self,ui):
        super().__init__(ui.window)
        self.ui=ui;self.active=False;self.generation=0;self.admission=-1
        self._session=None;self._retained_turn=None
        self._cleanup_unconfirmed=False;self._closing=False
        self.orb=VisionModeOrb(ui.window)
        self.orb.setWindowFlags(_FLAGS)
        self.orb.setAttribute(Qt.WA_ShowWithoutActivating)
        self.orb.setAttribute(Qt.WA_QuitOnClose,False)
        self.orb.setAttribute(Qt.WA_TranslucentBackground)
        self.orb.setFocusPolicy(Qt.NoFocus)
        self.orb.setFixedSize(SIZE,SIZE)
        self.orb.setMask(QRegion(QRect(0,0,SIZE,SIZE),QRegion.Ellipse))
        # Idle mode has no animation loop. The same existing character
        # renderer is reused; switch only its static expression/state.
        self.orb.set_animation_quality("off")
        self.orb.clicked.connect(lambda *_:self.leave(notify=True))
        self.orb.hide()
        self.hotkey=stop_owner(ui)
        self.hotkey_status="inactive"
        self.watcher=QTimer(self);self.watcher.setInterval(200)
        self.watcher.timeout.connect(self._watch)
        ui.window.installEventFilter(self)
        ui.app.aboutToQuit.connect(lambda:self.leave(notify=False))

    def _position(self):
        screen=self.ui.window.screen()
        if screen is None:return False
        area=screen.availableGeometry()
        if area.width()<SIZE or area.height()<SIZE+MARGIN:return False
        x=area.left()+(area.width()-SIZE)//2
        y=area.top()+MARGIN
        if not area.contains(QRect(x,y,SIZE,SIZE)):return False
        if self.orb.pos().x()!=x or self.orb.pos().y()!=y:self.orb.move(x,y)
        return True

    def enable(self):
        if self._closing:return "closing"
        if self.active:return "already"
        if self._cleanup_unconfirmed:return "cleanup_unconfirmed"
        # A single emergency key must not abandon an approved running task,
        # including a plan whose native hotkey was unavailable/conflicted.
        self.hotkey.check()
        if self.hotkey.task or getattr(getattr(self.ui,"local_dialog",None),"running",False):
            return "task_busy"
        session=permitted_session(self.ui)
        if session is None:return "unavailable"
        if getattr(session,"busy",True):return "busy"
        owner=self.ui.window
        if not owner.isVisible() or owner.isMinimized():return "hidden"
        if not self._position():return "unavailable"
        self._session=session;self._retained_turn=None;self.generation+=1;self.admission=task_cancel.generation()
        self.active=True
        try:
            self.orb.set_theme(getattr(self.ui,"preview_theme","dark"))
            self.orb.set_mascot(getattr(self.ui,"mascot_id","sphere"))
            self.orb.set_phase("ready")
            self.orb.show()
            if not self.orb.isVisible():raise RuntimeError("overlay unavailable")
            self.watcher.start()
            self.hotkey_status=self.hotkey.vision_start(self)
            self.orb.hotkey_available=(self.hotkey_status=="registered")
            self.orb.set_phase("ready",force=True)
        except Exception:
            self.leave(notify=False)
            return "unavailable"
        return "enabled"

    def working(self,value):
        if self.active:self.orb.set_phase("waiting" if value else "ready")

    def preparing(self):
        if self.active:self.orb.set_phase("preparing")

    def progress(self,session,turn):
        if not self.active or session is not self._session:return
        phase=getattr(turn,"phase",None)
        state=getattr(session,"state",None)
        if phase=="loading" or state=="loading":cue="loading"
        elif phase=="thinking" or state=="thinking":cue="thinking"
        else:cue="waiting"
        self.orb.set_phase(cue)

    def checking(self):
        if self.active:self.orb.set_phase("checking")

    def result(self,ok):
        if self.active:self.orb.set_phase("confirmed" if ok is True else "refused")

    def completed(self,session,turn):
        # Exact completed visual turn only; engine implements atomic release.
        if self.active and session is self._session:self._retained_turn=turn
    def leave(self, *, notify=False):
        if not self.active:return False
        # Invalidate the exact mode BEFORE any potentially failing cleanup.
        # The visible escape widget and its own timer do not depend on a
        # worker, native observation fence, annotation or hotkey cleanup.
        self._closing=True
        self.active=False;self.generation+=1
        stamp=self.generation
        session,retained=self._session,self._retained_turn
        abort=getattr(self.ui,"_screen_vision_abort",None)
        self._session=None;self._retained_turn=None
        failed=False
        def cleanup(action):
            nonlocal failed
            try:return action()
            except Exception:
                failed=True
                return None
        cleanup(lambda:self.watcher.stop())
        cleanup(lambda:self.orb.hide())
        self.orb.hotkey_available=False
        try:
            clean=self.hotkey.vision_end(self)
            self.hotkey_status="inactive" if clean else "cleanup_unconfirmed"
        except Exception:self.hotkey_status="cleanup_unconfirmed"
        # Each route owns its exact current object and generation. A failure
        # must not leave other owned routes, annotation or visual turn alive.
        from importlib import import_module
        for module,name in (("qt_external_observation_route","cancel"),
                            ("qt_own_navigation_route","cancel"),
                            ("qt_external_vision_route","cancel"),
                            ("qt_external_anchor_route","cancel"),
                            ("qt_vision_annotation_route","leave")):
            result=cleanup(lambda: getattr(import_module("."+module,__package__),name)(self.ui))
            if module=="qt_vision_annotation_route" and result is False:failed=True
        if callable(abort):
            current=getattr(self.ui,"_screen_vision_abort",None)
            if current is abort:cleanup(abort)
            elif current is not None:failed=True  # ownership changed; never cancel replacement
        release=getattr(session,"release_visual",None)
        if retained is not None and callable(release):cleanup(lambda:release(retained))
        # Do not permit a new vision session over an unconfirmed previous
        # route cleanup. Other Jar commands, and unrelated windows, untouched.
        self._cleanup_unconfirmed=failed;self._closing=False
        if notify:
            serial=task_cancel.generation()
            message="Режим зрения выключен. Обычные команды снова доступны."
            if failed:message="Режим зрения остановлен, но завершение проверки не подтверждено. Перед новым режимом зрения перезапустите Jar."
            if self.hotkey_status=="cleanup_unconfirmed":message+=" Не удалось подтвердить снятие горячей клавиши; перезапустите Jar."
            self.ui.say("jarvis",message,
                        guard=lambda:task_cancel.current(serial) and not self.active and self.generation==stamp
                        and getattr(self.ui,"_vision_mode",None) is self)
        return True

    def _watch(self):
        if not self.active:return
        if (not task_cancel.current(self.admission) or permitted_session(self.ui) is not self._session
                or not self.ui.window.isVisible() or self.ui.window.isMinimized()
                or not self.orb.isVisible() or not self._position()):
            self.leave(notify=False)

    def eventFilter(self,watched,event):
        if watched is self.ui.window and self.active:
            kind=event.type()
            if kind in (QEvent.Hide,QEvent.Close) or (kind==QEvent.WindowStateChange and watched.isMinimized()):
                self.leave(notify=False)
            elif kind in (QEvent.Move,QEvent.Resize):
                if not self._position():self.leave(notify=False)
        return False

def ensure(ui):
    mode=getattr(ui,"_vision_mode",None)
    if mode is None:
        mode=VisionMode(ui);ui._vision_mode=mode
    return mode


