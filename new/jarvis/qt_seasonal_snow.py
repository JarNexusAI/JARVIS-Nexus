"""Sparse seasonal decoration behind the mascot; no timer, input, or storage."""
from __future__ import annotations
import datetime
import math
import time
from PySide6.QtCore import QEvent,Qt,QPointF
from PySide6.QtGui import QColor,QPainter,QPen
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

FRAME_INTERVAL=1./15.
# Stable normalized positions/velocities, no per-frame random or particle growth.
_FLAKES=((.10,.05,.038,1.0),(.21,.36,.029,.8),(.08,.65,.043,1.3),
         (.30,.82,.032,.7),(.82,.12,.037,1.0),(.91,.42,.028,.9),
         (.73,.71,.040,1.2),(.88,.87,.031,.7),(.35,.19,.024,.7),
         (.66,.49,.035,.8))

def winter_period(day):
    """Local calendar period Dec 15 through Jan 14 inclusive."""
    return (day.month==12 and day.day>=15) or (day.month==1 and day.day<=14)

class WinterCalendar:
    """Poll the local date at most once a minute; monotonic and injectable."""
    def __init__(self,date_provider=datetime.date.today,clock=time.monotonic):
        self._date=date_provider;self._clock=clock;self._next=None;self._active=False
    def active(self):
        now=self._clock()
        if not math.isfinite(now):return False
        if self._next is None or now>=self._next or now<self._next-60.:
            self._next=now+60.
            try:self._active=bool(winter_period(self._date()))
            except (TypeError,ValueError,AttributeError,OverflowError,OSError):self._active=False
        return self._active

_FLAKE_FORMS=frozenset((0,5))

def _snow_samples(width,height,elapsed):
    """Coordinates strictly outside the mascot hit/body area, low density."""
    w=max(0.,float(width));h=max(0.,float(height))
    if min(w,h)<72:return ()
    inset=8.;cx=w/2;cy=h/2;exclusion=.47*min(w,h)
    points=[]
    for index,(fx,fy,speed,radius) in enumerate(_FLAKES):
        x=inset+(w-2*inset)*fx+math.sin(elapsed*.36+index*1.7)*2.4
        y=inset+(h-2*inset)*((fy+elapsed*speed)%1.)
        r=radius*1.38
        if math.hypot(x-cx,y-cy)>exclusion+r+2. and inset-r<=x<=w-inset+r:
            points.append((x,y,r,index))
    return tuple(points)

def snow_points(width,height,elapsed):
    """Public geometry without decoration shape metadata."""
    return tuple((x,y,r) for x,y,r,_ in _snow_samples(width,height,elapsed))

class SeasonalSnow(QWidget):
    """Sibling layer, lowered behind the actual mascot; no layout participation."""
    def __init__(self,anchor,clock=time.monotonic):
        super().__init__(anchor.parentWidget())
        self.anchor=anchor;self._clock=clock;self._enabled=False;self._light=False
        self._theme="";self._first=None;self._last=None;self._phase=0.
        self.setObjectName("seasonalSnowLayer")
        self.setStyleSheet("QWidget#seasonalSnowLayer{background:transparent;border:0;}")
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground,True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        anchor.installEventFilter(self)
        self._position()
        self.hide()
    def _position(self):
        anchor=self.anchor
        if not isValid(anchor):return False
        parent=anchor.parentWidget()
        if parent is None or not isValid(parent):return False
        changed=self.parentWidget() is not parent
        if changed:self.setParent(parent)
        geometry=anchor.geometry()
        if self.geometry()!=geometry:self.setGeometry(geometry);changed=True
        if changed or self._last is None:self.lower()
        return True
    def eventFilter(self,watched,event):
        if watched is self.anchor:
            kind=event.type()
            if kind in (QEvent.Type.Move,QEvent.Type.Resize,QEvent.Type.ParentChange):
                self._position()
            elif kind==QEvent.Type.Hide:self.clear()
        return False
    def clear(self):
        self._enabled=False;self._first=None;self._last=None;self._phase=0.
        if not self.isHidden():self.hide()
    def sync(self,enabled,*,light=False,theme=""):
        """Called by existing host tick; never repaint faster than 15 fps."""
        anchor=self.anchor
        visible=bool(enabled and isValid(anchor) and anchor.isVisible()
                     and isValid(anchor.window()) and not anchor.window().isMinimized())
        if not visible:
            self.clear();return False
        now=self._clock()
        if not math.isfinite(now):
            self.clear();return False
        if self._first is None or (self._last is not None and now<self._last):
            self._first=now;self._last=None;self._phase=0.
        if self._last is not None and now-self._last<FRAME_INTERVAL:return False
        if not self._position():
            self.clear();return False
        self._enabled=True;self._light=bool(light);self._theme=str(theme)
        self._phase=max(0.,now-self._first);self._last=now
        if self.isHidden():self.show()
        self.update();return True
    def paintEvent(self,event):
        if not self._enabled:return
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing,True)
            p.setPen(Qt.PenStyle.NoPen)
            tint=QColor("#6688bc" if self._light else "#d6ebff" if self._theme=="nexus" else "#dce5ff")
            for x,y,r,index in _snow_samples(self.width(),self.height(),self._phase):
                tint.setAlpha((66 if self._light else 92)+(index%3)*12)
                if index in _FLAKE_FORMS:
                    # Two tiny stable six-ray flakes among the snow dots.
                    # The existing +2px exclusion margin includes this extent.
                    extent=min(2.8,r+1.2)
                    pen=QPen(tint);pen.setWidthF(.82);pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    p.setPen(pen)
                    for angle in (0.,math.pi/3.,2.*math.pi/3.):
                        dx=math.cos(angle)*extent;dy=math.sin(angle)*extent
                        p.drawLine(QPointF(x-dx,y-dy),QPointF(x+dx,y+dy))
                    p.setPen(Qt.PenStyle.NoPen)
                else:
                    p.setPen(Qt.PenStyle.NoPen);p.setBrush(tint);p.drawEllipse(QPointF(x,y),r,r)
        finally:p.end()
