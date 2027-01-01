"""Read-only, lease-scoped Qt annotation for independently verified targets.

Only the GUI host can issue an Anchor from a fresh trusted read. A model's
coordinates, arbitrary strings, screenshots and raw HWNDs are not accepted.
Coordinates are *Qt logical desktop pixels* on one exact QScreen; physical
UIA/native coordinates must be converted and independently verified by the
host before this API is called. No screen capture, cursor/input, file IO,
network, global hooks or inference is performed by this module.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from math import isfinite
from time import monotonic
from typing import Callable

from PySide6.QtCore import QObject, QEvent, QPointF, QRect, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget

from . import task_cancel

# Fixed host cue vocabulary. No labels scraped from a user screen or generated
# by an AI are accepted. Keep callout short and avoid sensitive text.
CUES = {
    "found": "Элемент найден",
    "next": "Следующий шаг",
    "look": "Посмотрите сюда",
    "confirm": "Проверьте элемент",
}
MAX_TTL = 10.0
MAX_AGE = 0.25
POLL_MS = 50
_MAX_PHYSICAL_AREA = 4_194_304
_BADGE_W, _BADGE_H, _GAP, _MARGIN = 156, 34, 16, 5
_FLAGS = (Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
          Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus |
          Qt.NoDropShadowWindowHint)


@dataclass(frozen=True, eq=False)
class Anchor:
    identity: object = field(repr=False)  # stable exact opaque host token
    screen: object = field(repr=False)    # exact QScreen instance
    target_rect: tuple[int, int, int, int]
    window_rect: tuple[int, int, int, int]
    screen_rect: tuple[int, int, int, int]
    work_rect: tuple[int, int, int, int]
    dpr: float
    observed: float = field(repr=False)


def _box(value):
    if (type(value) is not tuple or len(value) != 4 or
            any(type(n) is not int or abs(n) > 1_000_000 for n in value)):
        return None
    x, y, w, h = value
    if not (1 <= w <= 16384 and 1 <= h <= 16384):
        return None
    return QRect(x, y, w, h)


def _layout(target, area):
    """Badge outside target and a small transparent union; never clip."""
    margin = target.adjusted(-_MARGIN, -_MARGIN, _MARGIN, _MARGIN)
    if not area.contains(margin):
        return None
    x = min(max(target.center().x() - _BADGE_W // 2, area.left()), area.right() - _BADGE_W + 1)
    y = min(max(target.center().y() - _BADGE_H // 2, area.top()), area.bottom() - _BADGE_H + 1)
    candidates = (
        (QRect(x,target.top()-_GAP-_BADGE_H,_BADGE_W,_BADGE_H),"above"),
        (QRect(x,target.bottom()+1+_GAP,_BADGE_W,_BADGE_H),"below"),
        (QRect(target.right()+1+_GAP,y,_BADGE_W,_BADGE_H),"right"),
        (QRect(target.left()-_GAP-_BADGE_W,y,_BADGE_W,_BADGE_H),"left"),
    )
    for badge, direction in candidates:
        outer = margin.united(badge.adjusted(-2,-2,2,2))
        if area.contains(outer) and not target.intersects(badge):
            return outer, badge, direction
    return None


def _same(a, b):
    return (type(a) is Anchor and type(b) is Anchor and a.identity is b.identity and
            a.screen is b.screen and a.target_rect == b.target_rect and
            a.window_rect == b.window_rect and a.screen_rect == b.screen_rect and
            a.work_rect == b.work_rect and a.dpr == b.dpr)


def _live(anchor, now):
    if (type(anchor) is not Anchor or type(anchor.identity) is not object or
            type(anchor.observed) not in (float, int) or not isfinite(anchor.observed) or
            not 0 <= now-anchor.observed <= MAX_AGE or
            type(anchor.dpr) not in (float, int) or not isfinite(anchor.dpr) or
            not .5 <= anchor.dpr <= 8):
        return None
    try:
        screen=anchor.screen
        if not any(screen is s for s in QGuiApplication.screens()):
            return None
        if (screen.geometry().getRect()!=anchor.screen_rect or
                screen.availableGeometry().getRect()!=anchor.work_rect or
                float(screen.devicePixelRatio())!=float(anchor.dpr)):
            return None
        target, window, work = _box(anchor.target_rect), _box(anchor.window_rect), _box(anchor.work_rect)
        bounds=_box(anchor.screen_rect)
        if (target is None or window is None or work is None or bounds is None or
                target.width()<12 or target.height()<12 or not window.contains(target) or
                not bounds.contains(work) or not work.contains(target)):
            return None
        layout=_layout(target, work)
        if layout is None:
            return None
        outer, badge, direction = layout
        # Constrain high-DPI backing surface allocation.
        pw, ph=outer.width()*anchor.dpr, outer.height()*anchor.dpr
        if pw>4096 or ph>4096 or pw*ph>_MAX_PHYSICAL_AREA:
            return None
        return outer, target, badge, direction
    except (RuntimeError, AttributeError, TypeError, ValueError, OverflowError):
        return None


def anchor_for_widget(widget, identity):
    """Helper for an owned Qt fixture/control only, not general external UI.

    The host must have already verified the exact widget relationship and
    visibility; Qt visibility alone is not proof of an unobscured OS window.
    Do not use this helper to identify arbitrary user windows.
    """
    from PySide6.QtGui import QRegion
    if type(identity) is not object or not isinstance(widget,QWidget):
        return None
    app=QApplication.instance()
    if app is None or QThread.currentThread()!=app.thread():
        return None
    try:
        owner=widget.window()
        if not owner.isVisible() or owner.isMinimized() or not widget.isVisible() or not widget.isEnabled():
            return None
        if not QRegion(widget.rect()).subtracted(widget.visibleRegion()).isEmpty():
            return None
        target=QRect(widget.mapToGlobal(widget.rect().topLeft()),widget.size())
        screen=owner.screen()
        if screen is None:
            return None
        result=Anchor(identity,screen,target.getRect(),owner.frameGeometry().getRect(),
                      screen.geometry().getRect(),screen.availableGeometry().getRect(),
                      float(screen.devicePixelRatio()),monotonic())
        return result if _live(result,monotonic()) is not None else None
    except RuntimeError:
        return None


def _native_style(widget, *, prepare):
    """Windows-owned Qt window only: require actual extended input/focus bits.

    Qt's WindowDoesNotAcceptFocus + WA_ShowWithoutActivating can avoid
    activation without setting WS_EX_NOACTIVATE on some Windows builds.
    Set that single bit on this exact newly created overlay before showing
    it; never touch a caller-supplied HWND or other process's window.
    """
    app=QApplication.instance()
    if app is None or app.platformName()!="windows":
        return True
    try:
        import ctypes
        from ctypes import wintypes
        user=ctypes.WinDLL("user32",use_last_error=True)
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        identity=user.GetWindowThreadProcessId
        identity.argtypes=(wintypes.HWND,ctypes.POINTER(wintypes.DWORD))
        identity.restype=wintypes.DWORD
        get=user.GetWindowLongW;get.argtypes=(wintypes.HWND,ctypes.c_int);get.restype=ctypes.c_long
        set_=user.SetWindowLongW;set_.argtypes=(wintypes.HWND,ctypes.c_int,ctypes.c_long);set_.restype=ctypes.c_long
        kernel.GetCurrentProcessId.restype=wintypes.DWORD
        hwnd=int(widget.winId())
        pid=wintypes.DWORD()
        if not hwnd or not identity(hwnd,ctypes.byref(pid)) or pid.value!=kernel.GetCurrentProcessId():
            return False
        ctypes.set_last_error(0)
        style=get(hwnd,-20)&0xffffffff
        if not style and ctypes.get_last_error():
            return False
        noactivate=0x08000000
        if prepare and not style&noactivate:
            ctypes.set_last_error(0)
            previous=set_(hwnd,-20,style|noactivate)
            if previous==0 and ctypes.get_last_error():
                return False
            style=get(hwnd,-20)&0xffffffff
        # Pre-show require noactivate; then verify actual layered, transparent,
        # topmost and noactivate. The owner HWND is newly generated by Qt.
        required=noactivate if prepare else noactivate|0x80000|0x20|0x8
        return style&required==required
    except (RuntimeError,AttributeError,TypeError,OSError,ValueError):
        return False


class _Drawing(QWidget):
    def __init__(self, owner):
        super().__init__(owner, _FLAGS)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_QuitOnClose,False)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName("Подсказка Jar")
        self._shape=None

    def configure(self, outer, target, badge, direction, label):
        delta=-outer.topLeft()
        self._shape=(target.translated(delta),badge.translated(delta),direction,label)
        self.setGeometry(outer)
        self.update()

    def paintEvent(self, event):
        if self._shape is None:
            return
        target,badge,direction,label=self._shape
        t,b=QRectF(target),QRectF(badge)
        painter=QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#111827"),5))
            painter.drawRoundedRect(t.adjusted(-1,-1,1,1),5,5)
            painter.setPen(QPen(QColor("#ffd54a"),2.5))
            painter.drawRoundedRect(t.adjusted(-1,-1,1,1),5,5)
            if direction=="above":
                start,end=QPointF(b.center().x(),b.bottom()),QPointF(t.center().x(),t.top())
            elif direction=="below":
                start,end=QPointF(b.center().x(),b.top()),QPointF(t.center().x(),t.bottom())
            elif direction=="left":
                start,end=QPointF(b.right(),b.center().y()),QPointF(t.left(),t.center().y())
            else:
                start,end=QPointF(b.left(),b.center().y()),QPointF(t.right(),t.center().y())
            painter.setPen(QPen(QColor("#111827"),5))
            painter.drawLine(start,end)
            painter.setPen(QPen(QColor("#ffd54a"),2.5))
            painter.drawLine(start,end)
            dx,dy=end.x()-start.x(),end.y()-start.y()
            norm=max(1.0,(dx*dx+dy*dy)**.5)
            dx,dy=dx/norm,dy/norm
            tip=QPolygonF([end,QPointF(end.x()-9*dx-5*dy,end.y()-9*dy+5*dx),
                          QPointF(end.x()-9*dx+5*dy,end.y()-9*dy-5*dx)])
            painter.setPen(QPen(QColor("#111827"),1.5))
            painter.setBrush(QColor("#ffd54a"))
            painter.drawPolygon(tip)
            painter.setPen(QPen(QColor("#ffd54a"),1.5))
            painter.setBrush(QColor(17,24,39,248))
            painter.drawRoundedRect(b.adjusted(.8,.8,-.8,-.8),8,8)
            font=QFont("Segoe UI");font.setPixelSize(12);font.setWeight(QFont.DemiBold)
            painter.setFont(font);painter.setPen(QColor("#fff4c4"))
            painter.drawText(b.adjusted(5,0,-5,0),Qt.AlignCenter,label)
        finally:
            painter.end()


class ScreenAnnotation(QObject):
    """At most one visible bounded annotation and one exact lease.

    All present()/dismiss() operations must run on QApplication's GUI thread.
    revoke(ticket) is safe from a worker and queued to the GUI thread. The
    trusted guard must be fast, nonblocking and return a fresh Anchor for the
    same independently verified target, or None on ambiguity/error/state
    change. A live STOP callback MUST invoke dismiss() on the GUI thread for
    synchronous hiding; generation invalidation also closes on the next
    50ms GUI timer tick if the callback is delayed. Like all QWidget UI,
    automatic expiry is subject to GUI event-loop responsiveness.
    """
    _revoke=Signal(object)
    def __init__(self, owner: QWidget):
        app=QApplication.instance()
        if app is None or QThread.currentThread()!=app.thread() or not isinstance(owner,QWidget):
            raise RuntimeError("annotation requires GUI owner")
        super().__init__(owner)
        self.owner=owner
        self.overlay=_Drawing(owner)
        self.overlay.hide()
        self.overlay.installEventFilter(self)
        self.owner.installEventFilter(self)
        self._revoke.connect(self._revoke_gui,Qt.QueuedConnection)
        self._timer=QTimer(self);self._timer.setInterval(POLL_MS)
        self._timer.setTimerType(Qt.PreciseTimer);self._timer.timeout.connect(self._watch)
        self._expiry=QTimer(self);self._expiry.setSingleShot(True)
        self._expiry.setTimerType(Qt.PreciseTimer);self._expiry.timeout.connect(self.dismiss)
        self._lease=None;self._guard=None;self._anchor=None;self._screen_signals=()
        self._generation=-1;self._deadline=0.0
        app.aboutToQuit.connect(self.dismiss)

    @property
    def active(self):
        return self._lease is not None and self.overlay.isVisible()

    def _gui(self):
        if QThread.currentThread()!=self.thread():
            raise RuntimeError("annotation GUI thread required")

    def present(self, anchor: Anchor, *, explicit: bool, guard: Callable[[], Anchor|None],
                generation: int, cue: str="found", ttl: float=5.0):
        self._gui()
        if (explicit is not True or not callable(guard) or type(generation) is not int or
                not task_cancel.current(generation) or type(cue) is not str or cue not in CUES or
                type(ttl) not in (int,float) or not isfinite(ttl) or not 0.05<=ttl<=MAX_TTL):
            return None
        # Valid explicit new request replaces only this controller's annotation.
        self.dismiss()
        now=monotonic()
        if not self.owner.isVisible() or self.owner.isMinimized() or _live(anchor,now) is None:
            return None
        try:
            fresh=guard()
        except Exception:
            return None
        after=monotonic()
        layout=_live(fresh,after)
        if (not _same(anchor,fresh) or layout is None or not task_cancel.current(generation) or
                after-now>MAX_AGE):
            return None
        ticket=object()
        self._lease=ticket;self._guard=guard;self._anchor=fresh;self._generation=generation
        self._deadline=after+ttl
        try:
            signals=(fresh.screen.geometryChanged,fresh.screen.availableGeometryChanged,
                     fresh.screen.logicalDotsPerInchChanged,fresh.screen.physicalDotsPerInchChanged)
            connected=[]
            for signal in signals:
                signal.connect(self._screen_changed)
                connected.append(signal);self._screen_signals=tuple(connected)
            self.overlay.configure(*layout,CUES[cue])
            if not _native_style(self.overlay,prepare=True):
                self.dismiss();return None
            self.overlay.show()
            if (not self.overlay.isVisible() or not task_cancel.current(generation) or
                    monotonic()>=self._deadline or not _native_style(self.overlay,prepare=False)):
                self.dismiss();return None
            self._expiry.start(max(1,int((self._deadline-monotonic())*1000)))
            self._timer.start()
            return ticket
        except (RuntimeError, TypeError, ValueError):
            self.dismiss();return None

    def _screen_changed(self,*_):
        self.dismiss()

    def _watch(self):
        if self._lease is None:
            return
        if (not task_cancel.current(self._generation) or monotonic()>=self._deadline or
                not self.overlay.isVisible() or not self.owner.isVisible() or self.owner.isMinimized()):
            self.dismiss();return
        ticket=self._lease
        start=monotonic()
        try:
            fresh=self._guard()
        except Exception:
            fresh=None
        now=monotonic()
        if self._lease is not ticket:
            return
        if (not task_cancel.current(self._generation) or now>=self._deadline or now-start>MAX_AGE or
                not _same(self._anchor,fresh) or _live(fresh,now) is None):
            self.dismiss()

    def is_current(self,ticket):
        """Verify the same still-visible lease for a queued local receipt."""
        self._gui()
        if ticket is None or self._lease is not ticket:return False
        self._watch()
        return (self._lease is ticket and self.active and
                task_cancel.current(self._generation) and monotonic()<self._deadline)

    def revoke(self,ticket):
        """Revoke only the exact active lease; delayed old signals do nothing."""
        if ticket is None:
            return False
        if QThread.currentThread()==self.thread():
            return self._revoke_gui(ticket)
        self._revoke.emit(ticket)
        return True

    def _revoke_gui(self,ticket):
        if self._lease is ticket:
            self.dismiss()
            return True
        return False

    def dismiss(self):
        self._gui()
        was=self._lease is not None
        self._lease=None;self._guard=None;self._anchor=None
        self._generation=-1;self._deadline=0.0
        self._timer.stop();self._expiry.stop()
        signals,self._screen_signals=self._screen_signals,()
        for signal in signals:
            try:signal.disconnect(self._screen_changed)
            except (RuntimeError,TypeError):pass
        if self.overlay.isVisible():
            self.overlay.hide()
        self.overlay._shape=None
        return was

    def eventFilter(self,watched,event):
        if self._lease is not None:
            kind=event.type()
            if watched is self.owner and kind in (QEvent.Hide,QEvent.Close,QEvent.Move,QEvent.Resize,
                    QEvent.WindowStateChange,QEvent.ScreenChangeInternal):
                self.dismiss()
            elif watched is self.overlay and kind in (QEvent.Hide,QEvent.Close):
                self.dismiss()
        return False

