"""Edge reflection and selected continuous cool-spectrum primary rim.

Native QSS continues drawing and owning every control. Only a narrow,
mouse-transparent highlight is painted on a narrow edge only.
"""
from __future__ import annotations
import os
from time import perf_counter
from PySide6.QtCore import QObject,QEvent,QPoint,QPointF,QRect,QRectF,Qt,QTimer
from PySide6.QtGui import QColor,QBrush,QLinearGradient,QConicalGradient,QPainter,QPainterPath,QPen,QRegion,QImage
from PySide6.QtWidgets import QApplication,QWidget,QPushButton,QToolButton,QComboBox,QLineEdit
from shiboken6 import isValid
from .qt_render_policy import normalize_quality
from .qt_colors import glass_role

INTERVAL_MS=25  # nominal 40 updates/s, not measured application FPS
DURATION_MS=160
SPECTRUM_MS=780 # legacy caller
SPECTRUM_CYCLE_MS=4800 # active-page primary continuous cycle
_ELIGIBLE=(QPushButton,QToolButton,QComboBox,QLineEdit)
_EVENTS={QEvent.Type.Enter,QEvent.Type.Leave,QEvent.Type.MouseButtonPress,
         QEvent.Type.KeyPress,QEvent.Type.FocusIn,QEvent.Type.FocusOut,
         QEvent.Type.Hide,QEvent.Type.Close,QEvent.Type.EnabledChange,
         QEvent.Type.WindowDeactivate,QEvent.Type.WindowStateChange,
         QEvent.Type.Resize,QEvent.Type.Move,QEvent.Type.Destroy,QEvent.Type.Show,QEvent.Type.WindowActivate}


def spectrum_primary(target):
    """Only the existing command send and workflow add-block accent roles.

    Narrow ancestor context, no localized text or global accent selector;
    other accents, navigation, dialogs and segment tabs remain ordinary.
    """
    if target is not None and isValid(target) and target.objectName()=="composerCapsule":return True
    if not isinstance(target,QPushButton) or not isValid(target) or target.isCheckable() or target.property("segment") is True:return False
    if target.property("referencePrimary") is True:return True
    if target.objectName()!="accent":return False
    current=target.parentWidget()
    while current is not None and isValid(current):
        if current.objectName() in ("commandDock","workflowPage"):return True
        current=current.parentWidget()
    return False


def reference_page_primary(page):
    """Pick exactly one explicitly marked, actionable primary in the active page."""
    if page is None or not isValid(page) or not page.isVisible():return None
    selected=None
    for button in page.findChildren(QPushButton):
        if (not isValid(button) or button.property("referencePrimary") is not True
                or not spectrum_primary(button) or not button.isEnabled()
                or not button.isVisibleTo(page) or not button.isVisible()
                or button.width()<24 or button.height()<30):continue
        if selected is not None:return None  # ambiguous authoring: never animate two
        selected=button
    return selected


def _mix(left,right,amount):
    a,b=QColor(left),QColor(right)
    return QColor.fromRgbF(a.redF()*(1-amount)+b.redF()*amount,a.greenF()*(1-amount)+b.greenF()*amount,a.blueF()*(1-amount)+b.blueF()*amount)


def _spectrum_palette(tint,light):
    # Restrained cool hues, slightly tied to each theme's own reflection.
    # Over pale primary capsules use deeper ink-like hues for visibility.
    base=("#3357bc","#965dc9","#47d0e3","#c18acb") if light else ("#305fd9","#8050cd","#149db8","#b86bb6")
    return tuple(_mix(col,tint,.16) for col in base)


def _smooth(t):
    t=max(0.,min(1.,t));return t*t*(3-2*t)


def _prism_gradient(center,angle,light,tint,alpha):
    tones=("#2755DF","#8337D9","#17BCD8","#DB549E") if light else ("#3062F7","#9550F7","#18D7ED","#F15AB8")
    blue,violet,cyan,pink=tuple(_mix(c,tint,.06) for c in tones)
    stops=((0.,blue,.88),(.13,violet,1.),(.28,pink,.90),(.44,cyan,1.),(.61,blue,.95),(.79,violet,.79),(.90,cyan,.93),(1.,blue,.88))
    gradient=QConicalGradient(center,angle)
    for pos,col,weight in stops:
        ink=QColor(col);ink.setAlpha(round(alpha*weight));gradient.setColorAt(pos,ink)
    return gradient


def _glow_host(target):
    # The Send capsule has only 3px of internal padding. The command dock
    # allows illumination onto its nearby glass as well as the composer.
    parent=target.parentWidget();current=parent
    if target.property("referencePrimary") is True:return parent
    while current is not None and isValid(current):
        if current.objectName()=="commandDock":return current
        if current.objectName()=="workflowPage":return parent
        current=current.parentWidget()
    return None


class _AmbientRimGlow(QWidget):
    PAD=18
    def __init__(self,parent):
        super().__init__(parent);self.target=None;self.edge=None;self._mask=None;self._frame=None;self._mask_key=None
        self.setObjectName("glassInteractionAmbientGlow")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground,True)
        self.setAutoFillBackground(False);self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet("background:transparent;border:none;");self.hide()

    def align(self,target,edge):
        self.target=target;self.edge=edge
        host=self.parentWidget()
        if host is None or not isValid(host):return
        rect=QRect(target.mapTo(host,QPoint()),target.size())
        geometry=rect.adjusted(-self.PAD,-self.PAD,self.PAD,self.PAD).intersected(host.rect())
        if geometry!=self.geometry():self.setGeometry(geometry)
        if self.isHidden():self.show();self.raise_()
        self.update()

    def _local_rect(self,widget):
        return QRect(widget.mapTo(self.parentWidget(),QPoint())-self.pos(),widget.size())

    def _protected_rects(self):
        # Exclude all neighboring controls at each level between the selected
        # button and the glow host. Ancestor surfaces remain illuminated, but
        # adjacent inputs, text, icons and buttons never receive paint.
        target=self.target;host=self.parentWidget()
        rects=[];current=target
        while current is not None and current is not host and isValid(current):
            parent=current.parentWidget()
            if parent is None or not isValid(parent):break
            for sibling in parent.findChildren(QWidget,options=Qt.FindChildOption.FindDirectChildrenOnly):
                if sibling is current or sibling is self or not isValid(sibling) or sibling.isHidden():continue
                local=self._local_rect(sibling)
                if local.adjusted(-5,-5,5,5).intersects(self.rect()):rects.append(local)
            current=parent
        return rects

    def _clear_region(self,protected=None):
        target=self.target
        clip=QRegion(self.rect())
        for rect in self._protected_rects() if protected is None else protected:
            clip=clip.subtracted(QRegion(rect))
        # Protect the actual rounded capsule, not its transparent corner
        # rectangle; otherwise the light would have a visible square notch.
        target_rect=QRectF(self._local_rect(target))
        radius=min(18.,target_rect.width()/2,target_rect.height()/2)
        body=QPainterPath();body.addRoundedRect(target_rect,radius,radius)
        return clip.subtracted(QRegion(body.toFillPolygon().toPolygon()))

    def _prepare_mask(self,rect,path,protected):
        dpr=max(1.,self.devicePixelRatioF())
        width=max(1,round(self.width()*dpr));height=max(1,round(self.height()*dpr))
        if width*height>512000:return False  # two bounded images <=4 MiB
        key=(width,height,dpr,rect.x(),rect.y(),rect.width(),rect.height(),tuple(sorted((r.x(),r.y(),r.width(),r.height()) for r in protected)))
        if key==self._mask_key:return self._mask is not None and not self._mask.isNull()
        self._mask_key=key
        self._mask=QImage(width,height,QImage.Format.Format_ARGB32_Premultiplied);self._mask.setDevicePixelRatio(dpr);self._mask.fill(Qt.GlobalColor.transparent)
        self._frame=QImage(width,height,QImage.Format.Format_ARGB32_Premultiplied);self._frame.setDevicePixelRatio(dpr)
        if self._mask.isNull() or self._frame.isNull():self._mask=None;self._frame=None;return False
        painter=QPainter(self._mask)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing,True);painter.setBrush(Qt.BrushStyle.NoBrush)
            for width,alpha in ((36.,2),(32.,4),(28.,6),(24.,8),(20.,10),(16.,12),(12.,14),(8.,15),(4.,12)):
                pen=QPen(QColor(255,255,255,alpha),width);pen.setCapStyle(Qt.PenCapStyle.RoundCap);painter.setPen(pen);painter.drawPath(path)
            # Smooth the light just outside a protected sibling. The native
            # per-frame clip still guarantees zero paint inside its rect.
            # This feather is rebuilt only when the geometry/clip key changes.
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
            for protected_rect in protected:
                for pad,alpha in ((5,13),(4,23),(3,44),(2,81),(1,144)):
                    painter.fillRect(protected_rect.adjusted(-pad,-pad,pad,pad),QColor(255,255,255,alpha))
        finally:painter.end()
        return True

    def paintEvent(self,event):
        target=self.target;edge=self.edge
        if target is None or edge is None or not isValid(target) or not isValid(edge) or not edge.continuous:return
        rect=QRectF(self._local_rect(target));protected=self._protected_rects();clip=self._clear_region(protected)
        if clip.isEmpty():return
        center=rect.center();radius=min(20.,rect.width()/2,rect.height()/2)
        path=QPainterPath();path.addRoundedRect(rect,radius,radius)
        angle=24.+360.*(edge.progress%1.)
        painter=QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing,True);painter.setClipRegion(clip)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            # The feather is rebuilt only on geometry or DPR changes. A
            # single color-gradient pass through the reusable local alpha
            # mask then paints the animated glow. No full-page capture.
            if self._prepare_mask(rect,path,protected):
                self._frame.fill(Qt.GlobalColor.transparent)
                frame_painter=QPainter(self._frame)
                try:
                    frame_painter.fillRect(QRectF(self.rect()),QBrush(_prism_gradient(center,angle,edge.spectrum_light,edge.tint,255)))
                    frame_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
                    frame_painter.drawImage(QPointF(),self._mask)
                finally:frame_painter.end()
                painter.drawImage(QPointF(),self._frame)
            else:
                for width,alpha in ((34.,12),(23.,23),(12.,39)):
                    gradient=_prism_gradient(center,angle,edge.spectrum_light,edge.tint,alpha)
                    pen=QPen(QBrush(gradient),width);pen.setCapStyle(Qt.PenCapStyle.RoundCap);painter.setPen(pen);painter.drawPath(path)
        finally:painter.end()


class _EdgeReflection(QWidget):
    def __init__(self,parent):
        super().__init__(parent)
        self.setObjectName("glassInteractionReflection")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground,True)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet("background:transparent;border:none;")
        self.kind="hover";self.progress=0.;self.spectrum=False;self.continuous=False;self.spectrum_light=False
        self.tint=QColor("#ffffff");self.spectrum_colors=_spectrum_palette(self.tint,False)
        self.paint_count=0
        self.hide()

    def paintEvent(self,event):
        self.paint_count+=1
        w=float(self.width());h=float(self.height())
        if w<24 or h<30:return
        t=max(0.,min(1.,self.progress))
        if self.spectrum:
            self._paint_spectrum(w,h,t);return
        # Cubic ease-out: a short specular streak crosses the rim then dies.
        travel=1.-(1.-t)**3
        if self.kind=="press":travel=1.-travel
        center=(travel*(w+20.)-10.)
        alpha=(1.-t)
        alpha=round((124 if self.kind=="hover" else 106)*alpha)
        if self.kind=="focus":alpha=min(alpha,82)
        if alpha<=0:return
        base=QColor(self.tint)
        # Stroke stays in a 2–6px edge band; content/text is never painted.
        span=max(14.,min(58.,w*.29))
        gradient=QLinearGradient(center-span,0.,center+span,0.)
        transparent=QColor(base);transparent.setAlpha(0)
        soft=QColor(base);soft.setAlpha(round(alpha*.38))
        peak=QColor(base);peak.setAlpha(alpha)
        for pos,col in ((0.,transparent),(.28,soft),(.48,peak),(.66,soft),(1.,transparent)):
            gradient.setColorAt(pos,col)
        edge=4.0 if self.kind=="focus" else 3.0
        radius=max(7.,min(17.,h*.5-edge,w*.5-edge))
        # Follow only one capsule lip. Even the curve never enters text area.
        y=h-edge if self.kind=="press" else edge
        path=QPainterPath(QPointF(edge+radius,y))
        path.lineTo(w-edge-radius,y)
        painter=QPainter(self);painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        pen=QPen(QBrush(gradient),1.7 if self.kind!="focus" else 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap);painter.setPen(pen)
        painter.drawPath(path)
        painter.end()

    def _paint_spectrum(self,w,h,t):
        """One rotating conical gradient on a thin inset capsule path.

        No brush/fill and no content region changes; preserve native focus
        ring by drawing slightly further inside when keyboard focused.
        """
        fade=1. if self.continuous else _smooth(t/.13)*_smooth((1.-t)/.24)
        if fade<=0:return
        direction=-1 if self.kind=="press" else 1
        angle=24.+360.*(t%1.) if self.continuous else 24.+direction*275.*t
        gradient=QConicalGradient(QPointF(w*.5,h*.5),angle)
        blue,violet,cyan,pink=self.spectrum_colors
        if self.continuous:
            self._paint_prism(w,h,angle);return
        alpha=(178 if self.spectrum_light else 185)*fade
        if self.kind=="focus":alpha*=.84
        for position,col,strength in ((0.,blue,.42),(.14,violet,.82),(.30,pink,.55),(.46,cyan,1.),(.67,blue,.68),(.83,violet,.27),(1.,blue,.42)):
            ink=QColor(col);ink.setAlpha(max(0,min(255,round(alpha*strength))));gradient.setColorAt(position,ink)
        edge=3.9 if self.kind=="focus" else 2.5
        rect=QRectF(edge,edge,w-2*edge,h-2*edge)
        radius=min(18.,rect.width()/2,rect.height()/2)
        if radius<=0:return
        path=QPainterPath();path.addRoundedRect(rect,radius,radius)
        painter=QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            pen=QPen(QBrush(gradient),1.35 if self.kind=="focus" else 1.55)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap);painter.setPen(pen);painter.drawPath(path)
        finally:painter.end()


    def _paint_prism(self,w,h,angle):
        """Continuous prism: luminous thin chromatic rim with an outward lip.

        Keep the original QSS fill, center and icon untouched. The glow is
        deliberately clipped within the button's own edge; no enlarged hitbox
        or sibling-layer/window composition is required.
        """
        center=QPointF(w*.5,h*.5)
        edge=3.25
        rect=QRectF(edge,edge,w-2*edge,h-2*edge)
        radius=min(18.,rect.width()/2,rect.height()/2)
        if radius<=0:return
        path=QPainterPath();path.addRoundedRect(rect,radius,radius)
        painter=QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            # One feathered outward lip and one distinct core, no blur or
            # per-frame image allocation; both are confined to the edge.
            for width,alpha in ((4.2,44),(2.05,245 if self.spectrum_light else 252)):
                gradient=_prism_gradient(center,angle,self.spectrum_light,self.tint,alpha)
                pen=QPen(QBrush(gradient),width);pen.setCapStyle(Qt.PenCapStyle.RoundCap);painter.setPen(pen);painter.drawPath(path)
        finally:painter.end()


class GlassInteractionController(QObject):
    """One timer and at most one edge widget for each window.

    quality_getter returns cached auto/high/medium/low/off.
    enabled_getter is an optional caller-owned passive/no-render guard.
    With a primary_getter, a single visible active-page primary can animate
    continuously. With no selected primary, transient interaction behavior
    is unchanged. No timer is active while hidden/minimized or disabled.
    """
    def __init__(self,window,quality_getter=lambda:"auto",enabled_getter=lambda:True,primary_getter=None):
        super().__init__(window)
        self.window=window;self.quality_getter=quality_getter;self.enabled_getter=enabled_getter;self.primary_getter=primary_getter
        self._app=QApplication.instance()
        self._target=None;self._overlay=None;self._glow=None;self._started=0.;self._duration_ms=DURATION_MS;self._closed=False
        self._timer=QTimer(self);self._timer.setInterval(INTERVAL_MS)
        self._timer.timeout.connect(self._tick)
        self._ticks=0
        if self._app is not None:self._app.installEventFilter(self)

    @property
    def active(self):
        return bool(not self._closed and isValid(self._timer) and self._timer.isActive())

    def _window_allowed(self,continuous=False):
        if self._closed or not isValid(self.window):return False
        if os.environ.get("JARVIS_QT_NO_RENDER")=="1" or os.environ.get("JARVIS_QT_SMOKE")=="1":return False
        if not self.window.isVisible() or self.window.isMinimized() or (not continuous and not self.window.isActiveWindow()):return False
        try:return normalize_quality(self.quality_getter()) not in ("low","off") and self.enabled_getter() is True
        except Exception:return False

    def _target_allowed(self,target,continuous=False):
        return (self._window_allowed(continuous) and target is not None and isValid(target)
                and target.isEnabled() and target.isVisibleTo(self.window)
                and target.isVisible() and target.width()>=24 and target.height()>=30
                and target.window() is self.window)

    def _primary(self):
        if self.primary_getter is None or not self._window_allowed(True):return None
        try:
            target=self.primary_getter()
            return target if spectrum_primary(target) and self._target_allowed(target,True) else None
        except (RuntimeError,TypeError,AttributeError):return None

    def _start(self,target,kind):
        if self.primary_getter is not None:
            primary=self._primary()
            if primary is not None:
                self.sync();return
            if spectrum_primary(target):return
        self._begin(target,kind,False)

    def _begin(self,target,kind,continuous):
        if not self._target_allowed(target,continuous):return
        if kind=="focus" and self.active and self._target is target and self._overlay.kind=="press":return
        if self._overlay is None or not isValid(self._overlay):
            self._overlay=_EdgeReflection(target)
        elif self._overlay.parentWidget() is not target:
            self._overlay.hide();self._overlay.setParent(target)
        self._target=target
        self._overlay.kind=kind;self._overlay.progress=0.
        self._overlay.continuous=continuous
        self._overlay.spectrum=continuous or (self.primary_getter is None and spectrum_primary(target))
        self._duration_ms=SPECTRUM_CYCLE_MS if continuous else SPECTRUM_MS if self._overlay.spectrum else DURATION_MS
        self._refresh_palette()
        self._overlay.setGeometry(target.rect());self._overlay.raise_();self._overlay.show()
        self._started=perf_counter();self._overlay.update();self._align_glow();self._timer.start()

    def _refresh_palette(self):
        if self._overlay is None or not isValid(self._overlay):return
        try:
            tint=QColor(glass_role("shine"));light=bool(glass_role("light"))
            self._overlay.spectrum_light=light
            self._overlay.spectrum_colors=_spectrum_palette(tint,light)
            if not light:
                tint=QColor(round((tint.red()+255)/2),round((tint.green()+255)/2),round((tint.blue()+255)/2))
            self._overlay.tint=tint
        except Exception:
            self._overlay.tint=QColor("#ffffff");self._overlay.spectrum_light=False
            self._overlay.spectrum_colors=_spectrum_palette(self._overlay.tint,False)
        self._overlay.update()
        if self._glow is not None and isValid(self._glow):self._glow.update()

    def _align_glow(self):
        if self._target is None or not isValid(self._target) or self._overlay is None or not isValid(self._overlay) or not self._overlay.continuous:
            if self._glow is not None and isValid(self._glow):self._glow.hide()
            return
        parent=_glow_host(self._target)
        if parent is None or not isValid(parent):
            if self._glow is not None and isValid(self._glow):self._glow.hide()
            return
        if self._glow is None or not isValid(self._glow):self._glow=_AmbientRimGlow(parent)
        elif self._glow.parentWidget() is not parent:
            self._glow.hide();self._glow.setParent(parent)
        self._glow.align(self._target,self._overlay)

    def _tick(self):
        if self._overlay is None or not isValid(self._overlay) or not self._target_allowed(self._target,self._overlay.continuous):
            self.stop();return
        fraction=(perf_counter()-self._started)*1000./self._duration_ms
        if self._overlay.continuous:
            if self._primary() is not self._target:
                self.sync();return
            fraction%=1.
        elif fraction>=1.:
            self.stop();return
        self._ticks+=1;self._overlay.progress=fraction;self._overlay.update()
        if self._overlay.continuous:self._align_glow()

    def stop(self):
        if isValid(self._timer):self._timer.stop()
        if self._overlay is not None and isValid(self._overlay):self._overlay.hide()
        if self._glow is not None and isValid(self._glow):self._glow.hide()
        self._target=None

    def sync(self):
        primary=self._primary()
        if primary is not None:
            if not self.active or self._target is not primary or self._overlay is None or not isValid(self._overlay) or not self._overlay.continuous:
                self._begin(primary,"steady",True)
            else:self._refresh_palette();self._align_glow()
            return
        if self.active and (not self._target_allowed(self._target) or (self._overlay is not None and isValid(self._overlay) and self._overlay.continuous)):
            self.stop()

    def close(self):
        if self._closed:return
        self.stop();self._closed=True
        if self._app is not None and isValid(self._app):self._app.removeEventFilter(self)

    def eventFilter(self,watched,event):
        kind=event.type()
        if kind not in _EVENTS or self._closed:return False
        if watched is self.window:
            if kind in (QEvent.Type.Hide,QEvent.Type.Close,QEvent.Type.WindowDeactivate,QEvent.Type.WindowStateChange,QEvent.Type.Destroy):
                if kind==QEvent.Type.Destroy:self.close()
                elif kind==QEvent.Type.WindowDeactivate and self._overlay is not None and isValid(self._overlay) and self._overlay.continuous:pass
                else:self.stop()
                if kind==QEvent.Type.WindowStateChange:self.sync()
            elif kind in (QEvent.Type.WindowActivate,QEvent.Type.Show):self.sync()
            return False
        if watched is self._target:
            if kind in (QEvent.Type.Hide,QEvent.Type.Close,QEvent.Type.Destroy):
                self.stop();return False
            if kind==QEvent.Type.EnabledChange:
                if not watched.isEnabled():self.stop()
                else:self.sync()
                return False
            if kind==QEvent.Type.Leave:
                if not (self._overlay is not None and isValid(self._overlay) and self._overlay.continuous):self.stop()
                return False
            if kind==QEvent.Type.FocusOut and self._overlay is not None and isValid(self._overlay) and self._overlay.kind=="focus":
                self.stop();return False
            if kind==QEvent.Type.Resize and self._overlay is not None and isValid(self._overlay):
                self._overlay.setGeometry(watched.rect())
        if not isinstance(watched,_ELIGIBLE) or not isValid(watched):return False
        if kind in (QEvent.Type.Show,QEvent.Type.EnabledChange) and self.primary_getter is not None:
            if spectrum_primary(watched):self.sync()
        elif kind==QEvent.Type.Enter:
            self._start(watched,"hover")
        elif kind==QEvent.Type.MouseButtonPress and event.button()==Qt.MouseButton.LeftButton:
            self._start(watched,"press")
        elif kind==QEvent.Type.FocusIn and event.reason() in (Qt.FocusReason.TabFocusReason,Qt.FocusReason.BacktabFocusReason,Qt.FocusReason.ShortcutFocusReason):
            self._start(watched,"focus")
        elif kind==QEvent.Type.KeyPress and isinstance(watched,(QPushButton,QToolButton)) and not event.isAutoRepeat() and event.key() in (Qt.Key.Key_Space,Qt.Key.Key_Return,Qt.Key.Key_Enter):
            self._start(watched,"press")
        return False  # never consume or synthesize any user input

