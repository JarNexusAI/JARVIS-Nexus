"""Home-only optional CPU sheen. Uses the caller's existing render tick.

No new QTimer, animation child, input interception, OS setting or app service.
The inherited GlassBackdrop resize-settle timer and static raster are retained.
"""
from __future__ import annotations
import math,os
from time import perf_counter
from PySide6.QtCore import QEvent,QSignalBlocker
from PySide6.QtWidgets import QCheckBox
from .qt_glass_background import GlassBackdrop
from .qt_ambient_sheen import AmbientSheen,SheenInputs

PREF_KEY="qt_ambient_sheen"
NOTICE="\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u044d\u0444\u0444\u0435\u043a\u0442 \u0441\u0442\u0435\u043a\u043b\u0430."
LABEL="\u041f\u0435\u0440\u0435\u043b\u0438\u0432\u044b \u0441\u0442\u0435\u043a\u043b\u0430"
TIP="\u0422\u043e\u043b\u044c\u043a\u043e \u0432 \u0430\u043a\u0442\u0438\u0432\u043d\u043e\u043c \u043e\u043a\u043d\u0435 \u043f\u0440\u0438 \u043e\u0431\u0449\u0435\u043d\u0438\u0438; \u043e\u0442\u043a\u043b\u044e\u0447\u0430\u044e\u0442\u0441\u044f \u043f\u0440\u0438 \u043d\u0438\u0437\u043a\u043e\u043c \u043a\u0430\u0447\u0435\u0441\u0442\u0432\u0435 \u0438\u043b\u0438 \u0431\u043e\u043b\u044c\u0448\u043e\u043c \u0440\u0430\u0437\u0440\u0435\u0448\u0435\u043d\u0438\u0438."

def read_opt_in(getter):
    try:return getter(PREF_KEY,False) is True
    except (OSError,ValueError,RuntimeError):return False

def read_reduced_motion(getter):
    try:return getter("reduced_motion",False) is not False
    except (OSError,ValueError,RuntimeError):return True

def make_option(current,on_toggle):
    box=QCheckBox(LABEL);box.setObjectName("glassToggle");box.setMinimumHeight(44);box.setAccessibleName(LABEL)
    box.setToolTip(TIP);box.setAccessibleDescription(TIP)
    box.setChecked(current is True);box.setEnabled(callable(on_toggle))
    if callable(on_toggle):box.toggled.connect(on_toggle)
    return box

def save_option(requested,previous,writer,box,notice):
    """Only a user toggle calls this. Restore the control without new signals."""
    previous=previous is True
    if type(requested) is not bool:return False
    if requested is previous:return True
    try:
        if writer(PREF_KEY,requested) is False:raise RuntimeError("Preference write failed")
    except (OSError,ValueError,RuntimeError):
        if box is not None:
            blocker=QSignalBlocker(box);box.setChecked(previous);del blocker
        notice(NOTICE);return False
    return True

class AmbientDashboard(GlassBackdrop):
    """Optional effects are painted by the same QWidget, never by an overlay."""
    _PERIOD=.025
    def __init__(self,parent=None):
        super().__init__(parent)
        self._sheen=None;self._ambient_enabled=False;self._ambient_quality="off"
        self._ambient_reduced=True;self._ambient_engaged=False
        self._ambient_phase=0.;self._ambient_shown=False
        self._ambient_last=None;self._ambient_due=None

    def configure_ambient(self,enabled,quality,reduced):
        self._ambient_enabled=enabled is True
        self._ambient_quality=quality
        self._ambient_reduced=reduced is not False
        if not self._ambient_enabled or self._ambient_reduced or quality not in ("auto","high","medium"):
            self._ambient_reset()
            if self._sheen is not None:self._sheen.clear()

    def _ambient_inputs(self):
        window=self.window()
        return SheenInputs(opted_in=self._ambient_enabled,visible=self.isVisible(),
            foreground=window.isActiveWindow(),engaged=self._ambient_engaged,
            minimized=window.isMinimized(),reduced_motion=self._ambient_reduced,
            quality=self._ambient_quality,enabled=os.environ.get("JARVIS_QT_NO_RENDER")!="1" and os.environ.get("JARVIS_QT_SMOKE")!="1")

    def _ambient_size_ok(self):
        return self.width()*self.height()*self.devicePixelRatioF()**2<=AmbientSheen.MAX_PHYSICAL_PIXELS

    def _ambient_reset(self,*,repaint=True,freeze=False):
        was_shown=self._ambient_shown
        self._ambient_shown=False;self._ambient_last=self._ambient_due=None
        if not freeze:self._ambient_phase=0.;self._ambient_engaged=False
        if was_shown and repaint and self.isVisible() and not self.window().isMinimized():self.update()

    def tick_ambient(self,engaged,now=None):
        # Default path costs only a branch; no new Qt timer or texture.
        if not self._ambient_enabled:return False
        self._ambient_engaged=engaged is True
        if not self._ambient_inputs().eligible() or not self._ambient_size_ok():
            self._ambient_reset();return False
        if self._backdrop_resize_pending():
            self._ambient_reset(freeze=True);return False
        now=perf_counter() if now is None else now
        if type(now) not in (float,int) or not math.isfinite(now):
            self._ambient_reset();return False
        if self._ambient_last is not None and now<self._ambient_last:
            self._ambient_reset();return False
        if self._ambient_due is not None and now+1e-9<self._ambient_due:return False
        if self._ambient_last is not None:
            self._ambient_phase=(self._ambient_phase+min(.1,now-self._ambient_last)*math.tau/6.)%math.tau
        self._ambient_last=now
        # Strict 25ms minimum, even when the existing high-quality timer
        # fires every 16ms. Never catch up or slow the timer owner itself.
        self._ambient_due=now+self._PERIOD
        self._ambient_shown=True;self.update();return True

    def hideEvent(self,event):
        self._ambient_reset(repaint=False)
        super().hideEvent(event)

    def eventFilter(self,watched,event):
        if watched is self._resize_window:
            t=event.type()
            if t==QEvent.Type.WindowDeactivate:
                self._ambient_reset()
            elif t in (QEvent.Type.Hide,QEvent.Type.WindowStateChange) and (t==QEvent.Type.Hide or self.window().isMinimized()):
                self._ambient_reset(repaint=False)
        return super().eventFilter(watched,event)

    def changeEvent(self,event):
        super().changeEvent(event)
        if hasattr(self,"_ambient_shown"):
            t=event.type()
            if t==QEvent.Type.WindowDeactivate or (t==QEvent.Type.WindowStateChange and self.window().isMinimized()):self._ambient_reset()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self._backdrop_resize_pending():self._ambient_reset(repaint=False,freeze=True)

    def invalidate_glass(self):
        self._ambient_reset()
        if self._sheen is not None:self._sheen.clear()
        super().invalidate_glass()

    def _draw_backdrop(self,painter):
        super()._draw_backdrop(painter)
        if not self._ambient_shown or self._backdrop_resize_pending() or not self._ambient_size_ok():return
        inputs=self._ambient_inputs()
        if not inputs.eligible():return
        if self._sheen is None:self._sheen=AmbientSheen()
        self._sheen.draw(painter,self.width(),self.height(),self._ambient_phase,inputs)
