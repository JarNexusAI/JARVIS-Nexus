"""Premium palette-aware liquid-glass background for the reference dashboard.

Only a size/palette change generates a raster image. No backdrop capture,
per-frame blur, live gradient animation or OS compositor integration.
"""
from __future__ import annotations
from collections import OrderedDict
import random
import os
from math import log,ceil
from time import perf_counter
from threading import RLock
from PySide6.QtCore import QPointF,QRectF,Qt,QTimer,QEvent
from PySide6.QtGui import QBrush,QColor,QImage,QLinearGradient,QPainter,QPainterPath,QRadialGradient,QPen,QTransform
from PySide6.QtWidgets import QWidget
from .qt_colors import glass_role

# Dashboard, scrollable pages and onboarding may have different sizes. A
# one-entry global cache regenerated every time focus moved between them.
# Retain a few recent exact rasters (including their palettes), while bounding
# both entry count and real QImage bytes. No extra animation or blur.
_CACHE_LIMIT=32*1024*1024
_CACHE_ENTRIES=4
_cache=OrderedDict()
_cache_bytes=0
_cache_lock=RLock()

def _cached_image(w,h,palette):
    global _cache_bytes
    key=(w,h,palette)
    with _cache_lock:
        image=_cache.get(key)
        if image is not None:
            _cache.move_to_end(key)
            return image
    # Native QWidget paints run on the UI thread, but the shared helper may
    # also be used from a passive QImage renderer. Build outside the lock; a
    # racing or reentrant request can publish first, so recheck on insertion.
    image=_make_image(w,h,palette)
    size=image.sizeInBytes()
    with _cache_lock:
        existing=_cache.get(key)
        if existing is not None:
            _cache.move_to_end(key)
            return existing
        if size<=_CACHE_LIMIT and not image.isNull():
            while _cache and (len(_cache)>=_CACHE_ENTRIES or _cache_bytes+size>_CACHE_LIMIT):
                _,evicted=_cache.popitem(last=False)
                _cache_bytes-=evicted.sizeInBytes()
                del evicted
            _cache[key]=image
            _cache_bytes+=size
    return image

def _near_cached_image(w,h,palette):
    """Borrow one existing, same-palette raster only during a resize burst.

    No new raster or longer-lived extra reference; returning a local image is
    safe if another thread evicts it while this paint is in progress.
    """
    with _cache_lock:
        key=(w,h,palette);exact=_cache.get(key)
        if exact is not None:
            _cache.move_to_end(key);return exact
        best=None;score=float("inf")
        for cw,ch,colors in _cache:
            if colors!=palette:continue
            # Prefer a similar pixel size AND aspect ratio; weighted aspect
            # match avoids distortion when switching narrow/tall pages.
            dx=log(cw/w);dy=log(ch/h)
            distance=abs(dx)+abs(dy)+1.8*abs(dx-dy)
            if distance<=score:score=distance;best=(cw,ch,colors)
        if best is not None:
            image=_cache[best];_cache.move_to_end(best);return image
    return None


def _color(value,alpha=None):
    c=QColor(value)
    if alpha is not None:c.setAlpha(alpha)
    return c

def _mix(left,right,amount):
    a,b=QColor(left),QColor(right)
    return QColor(round(a.red()*(1-amount)+b.red()*amount),round(a.green()*(1-amount)+b.green()*amount),round(a.blue()*(1-amount)+b.blue()*amount))


def _luma(color):
    c=QColor(color)
    value=lambda x:x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4
    return .2126*value(c.redF())+.7152*value(c.greenF())+.0722*value(c.blueF())


def _pastel(bg,tone,light,strength=1.):
    c=_mix(bg,tone,strength)
    if light:
        # Ice has very little spare contrast for muted labels. Keep a light
        # floor, while milk-glass B light may retain a richer pastel hue.
        floor=_luma(bg)-(.125 if _luma(bg)>.82 else -.012)
        while _luma(c)<floor:
            c=_mix(c,"#ffffff",.13)
    return c


def _reference(bg):
    return QColor(bg).name().lower() in {"#080910","#020f34","#10121c"}


def _chroma_tone(bg,tone,light,rotation=0.):
    """Expand the theme's own hue, not a generic rainbow overlay."""
    c=QColor(tone);h,s,l,_=c.getHslF()
    if h<0:return _pastel(bg,c,light,.95)
    if _reference(bg):
        s=min(.94,s*1.82+.08) if light else min(.87,s*1.55+.055)
        l=min(.84,l+(.045 if light else .052))
        # Keep NEXUS a deep blue instead of shifting its cyan edge to green.
        if QColor(bg).name().lower()=="#020f34" and rotation<0:rotation*=.3
        h=(h+rotation)%1.
    else:
        s=min(.86,s*1.14+.015);h=(h+rotation*.25)%1.
    return _pastel(bg,QColor.fromHslF(h,s,l),light,.98)


def _linear(w,h,start,end,stops):
    g=QLinearGradient(w*start[0],h*start[1],w*end[0],h*end[1])
    for pos,col,alpha in stops:g.setColorAt(pos,_color(col,alpha))
    return g


def _field(p,w,h,x,y,rx,ry,color,opacity):
    # Elliptical light volume, not a uniform radial circle. Transform a unit
    # gradient in image space so it stays naturally broad on tall content.
    p.save();p.translate(w*x,h*y);p.scale(max(1.,w*rx),max(1.,h*ry))
    g=QRadialGradient(QPointF(0,0),1.)
    for t,k in ((0,1.),(.2,.86),(.48,.38),(.76,.10),(1,0)):
        g.setColorAt(t,_color(color,round(opacity*k)))
    p.fillRect(QRectF(-1,-1,2,2),QBrush(g));p.restore()


def _path(w,h,start,segments):
    q=QPainterPath(QPointF(start[0],start[1]))
    for a,b,c,d,e,f in segments:q.cubicTo(a,b,c,d,e,f)
    return QTransform.fromScale(w,h).map(q)


def _sheet(w,h,upper,lower):
    q=_path(w,h,*upper);q.connectPath(_path(w,h,*lower));q.closeSubpath();return q


def _rim(p,path,gradient,width):
    pen=QPen(QBrush(gradient),max(.55,width));pen.setCapStyle(Qt.PenCapStyle.RoundCap);pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen);p.setBrush(Qt.BrushStyle.NoBrush);p.drawPath(path)


_grain={}

def _micrograin(light):
    # Texture is static, deliberately imperceptible at a distance. QImage
    # brush works from raster threads and never allocates a GPU pixmap.
    with _cache_lock:
        tile=_grain.get(light)
    if tile is not None:return tile
    rnd=random.Random(0xA1713);side=128;raw=bytearray(side*side*4)
    for i in range(side*side):
        v=255 if light or rnd.random()>.34 else 0
        alpha=rnd.randrange(0,6 if light else 5)
        raw[i*4:i*4+4]=bytes((v,v,v,alpha))
    tile=QImage(bytes(raw),side,side,side*4,QImage.Format.Format_RGBA8888).copy().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    with _cache_lock:return _grain.setdefault(light,tile)


def _base(p,w,h,bg,a,b,light):
    corner=_pastel(bg,"#ffffff" if light else "#000000",light,.32)
    shade=_pastel(bg,a,light,.22)
    p.fillRect(QRectF(0,0,w,h),QBrush(_linear(w,h,(0,0),(1,1),((0,corner,255),(.35,bg,255),(.74,shade,255),(1,bg,255)))))


def _finish(p,w,h,bg,light):
    # Discreet edge falloff, then actual micro-grain rather than a flat fill.
    edge=_pastel(bg,"#ffffff" if light else "#000000",light,.42)
    p.fillRect(QRectF(0,0,w,h),QBrush(_linear(w,h,(.15,0),(.70,1),((0,edge,25 if light else 28),(.34,edge,0),(.73,edge,0),(1,edge,22 if light else 34)))))
    p.fillRect(QRectF(0,0,w,h),QBrush(_micrograin(light)))

def _tonal_guard(image,bg,light):
    # The richer hue separation comes from the actual palette/geometry above,
    # not from a full-frame saturation filter. Smoothly compress only pixels
    # that approach a contrast limit, preserving their linear hue directions.
    # Compute luma from the three lookup channels and allocate a floating RGB
    # array only for affected pixels, in 48-row chunks; all work is cold-only.
    try:import numpy as np
    except ImportError:return image
    base_luma=_luma(bg)
    if light:
        limit=.800 if base_luma>.82 else base_luma+.007
        knee=limit+.032;span=knee-limit
    else:
        limit={"#080910":.076,"#020f34":.088,"#10121c":.068,"#07131d":.060}.get(QColor(bg).name().lower(),.044)
        knee=limit*.70;span=limit-knee
    lut=np.arange(256,dtype=np.float32)/255.
    lut=np.where(lut<=.04045,lut/12.92,((lut+.055)/1.055)**2.4)
    data=np.frombuffer(image.bits(),dtype=np.uint8).reshape(image.height(),image.bytesPerLine())
    for y in range(0,image.height(),48):
        pixels=data[y:y+48,:image.width()*4].reshape(-1,image.width(),4)[:,:,:3]
        luma=lut[pixels[:,:,0]]*.0722+lut[pixels[:,:,1]]*.7152+lut[pixels[:,:,2]]*.2126
        mask=luma<knee if light else luma>knee
        if not mask.any():continue
        levels=luma[mask];selected=lut[pixels[mask]]
        if light:
            target=limit+span*np.exp((levels-knee)/span)
            amount=((target-levels)/np.maximum(1.-levels,1e-6))[:,None]
            selected+=((1.-selected)*amount)
        else:
            target=knee+span*(1.-np.exp(-(levels-knee)/span))
            selected*=(target/np.maximum(levels,1e-6))[:,None]
        encoded=np.where(selected<=.0031308,selected*12.92,1.055*np.maximum(selected,0.)**(1./2.4)-.055)
        pixels[mask]=np.clip(np.rint(encoded*255.),0,255).astype(np.uint8)
    return image


def _frost_volume(p,w,h,center,radii,angle,color,opacity):
    """Static elongated light volume, not a bright outlined wave."""
    p.save()
    p.translate(w*center[0],h*center[1]);p.rotate(angle)
    p.scale(max(1.,w*radii[0]),max(1.,h*radii[1]))
    g=QRadialGradient(QPointF(0,0),1.)
    for t,k in ((0,1.),(.26,.85),(.54,.43),(.79,.12),(1,0)):
        g.setColorAt(t,_color(color,round(opacity*k)))
    p.fillRect(QRectF(-1,-1,2,2),QBrush(g));p.restore()


def _frost_texture(p,w,h,bg,shine,light):
    """Airy, almost invisible satin grain; no competing diagonal stripes."""
    # Fixed direction across aspect ratios. Contrast is kept deliberately low:
    # the texture should appear like material, not competing stripes.
    step=max(10.,min(16.,min(w,h)*.018))
    slope=.52
    bright=_mix(bg,shine,.66 if not light else .38)
    shadow=_mix(bg,"#000000" if light else "#000000",.25 if light else .36)
    p.save();p.setBrush(Qt.BrushStyle.NoBrush)
    for i in range(-2,int((w+h/slope)/step)+3):
        x=i*step
        # Nonuniform highlights break a mechanically repetitive screen pattern.
        a=(3 if light else 4)+(1 if i%7==0 else 0)
        p.setPen(QPen(_color(bright,a),.65))
        p.drawLine(QPointF(x,0),QPointF(x-h/slope,h))
        if i%3==0:
            p.setPen(QPen(_color(shadow,2 if light else 3),.5))
            p.drawLine(QPointF(x+1.4,0),QPointF(x+1.4-h/slope,h))
    p.restore()


def _make_image(w,h,palette):
    """Modern Frost: quiet diagonal satin depth over a theme-native aurora.

    No live gradient, texture filtering or full-frame blur. Cached as one
    opaque native raster by the unchanged size/palette LRU.
    """
    bg,a,b,shine,light=palette
    img=QImage(w,h,QImage.Format.Format_RGB32);img.fill(QColor(bg))
    p=QPainter(img);p.setRenderHint(QPainter.RenderHint.Antialiasing,True)
    area=QRectF(0,0,w,h)
    A=_chroma_tone(bg,a,light,.012);B=_chroma_tone(bg,b,light,-.012)
    S=_pastel(bg,shine,light,.80)
    pearl=_pastel(bg,"#ffffff" if light else shine,light,.46)
    shade=_pastel(bg,"#000000",light,.30)
    _base(p,w,h,bg,a,b,light)
    # Two asymmetric, elongated atmospheric planes. Each dissipates before the
    # opposite edge and lets the central content retain calm contrast.
    _frost_volume(p,w,h,(.12,.21),(.90,.39),-31,A,151 if light else 138)
    _frost_volume(p,w,h,(.91,.74),(.82,.46),-31,B,140 if light else 155)
    _frost_volume(p,w,h,(.55,-.05),(.56,.31),-25,S,32 if light else 26)
    # An almost imperceptible diagonal translucent satin reflection; no hard
    # boundaries, repetitive broad waves or bright optical edge contours.
    p.fillRect(area,QBrush(_linear(w,h,(.06,.93),(.91,.08),(
        (0,shade,25 if light else 30),(.24,shade,5),
        (.43,pearl,16 if light else 12),(.53,B,13 if light else 12),
        (.66,A,8),(.84,S,12 if light else 8),(1,shade,12)))))
    _frost_texture(p,w,h,bg,shine,light)
    _finish(p,w,h,bg,light);p.end()
    return _tonal_guard(img,bg,light)

def draw_glass_background(painter,width,height,*,allow_near=False):
    """Draw an opaque high-quality static backdrop, cached by size + palette."""
    w=max(1,round(width));h=max(1,round(height))
    palette=tuple(glass_role(k) for k in ("bg","radial_a","radial_b","shine","light"))
    # Keep a large screen background bounded to practical memory even under
    # extreme DPI/virtual sizes; QPainter rescales the smooth gradient.
    scale=min(1.,2400/w,1600/h)
    rw=max(1,round(w*scale));rh=max(1,round(h*scale))
    image=_near_cached_image(rw,rh,palette) if allow_near else None
    if image is None:image=_cached_image(rw,rh,palette)
    painter.drawImage(QRectF(0,0,w,h),image,QRectF(image.rect()))

class GlassBackdrop(QWidget):
    """Opaque backdrop with exact final-size raster after interactive resize.

    While the visible widget is being resized, a same-palette raster already
    in the LRU can be stretched briefly. A single settle timer only runs for
    resize events; theme changes, hide/minimize and rendering-off cancel it.
    No animation, periodic redraw, backdrop capture or extra retained image.
    """
    _SETTLE_MS=105

    def __init__(self,parent=None):
        super().__init__(parent)
        self.setObjectName("glassDashboard")
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent,True)
        self._shared_backdrop=False
        self._resize_pending=False;self._resize_deadline=0.;self._resize_timer=None;self._resize_window=None

    def set_shared_backdrop(self,enabled=True):
        """Inherit the host's static backdrop; only subclass overlays paint.

        Use exclusively for pages inside the full-window GlassBackdrop.
        Standalone widgets retain their original opaque static rendering.
        """
        enabled=bool(enabled)
        if self._shared_backdrop==enabled:return
        self._shared_backdrop=enabled
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent,not enabled)
        self.setAutoFillBackground(False)
        self.setProperty("sharedBackdrop",enabled)
        self.style().unpolish(self);self.style().polish(self)
        self.invalidate_glass()

    def _backdrop_resize_pending(self):
        if self._resize_pending:return True
        if self._shared_backdrop:
            ancestor=self.parentWidget()
            while ancestor is not None:
                if isinstance(ancestor,GlassBackdrop) and not ancestor._shared_backdrop:
                    return ancestor._resize_pending
                ancestor=ancestor.parentWidget()
        return False

    def _can_defer_resize(self):
        # The full-window raster owner settles resize once. Inherited pages
        # keep no second timer; their optional overlay consults the owner.
        return (not self._shared_backdrop and os.environ.get("JARVIS_QT_NO_RENDER")!="1"
                and self.isVisible() and not self.window().isMinimized())

    def _cancel_resize_settle(self):
        self._resize_pending=False;self._resize_deadline=0.
        if self._resize_timer is not None:self._resize_timer.stop()

    def _resize_settled(self):
        if not self._resize_pending:return
        if not self._can_defer_resize():self._cancel_resize_settle();return
        # A previously queued timeout must not settle a newer resize event.
        remaining=self._resize_deadline-perf_counter()
        if remaining>0:
            self._resize_timer.start(max(1,ceil(remaining*1000)));return
        self._cancel_resize_settle();self.update()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if not self._can_defer_resize() or not event.oldSize().isValid():
            self._cancel_resize_settle();return
        if event.oldSize()==event.size():return
        self._resize_pending=True;self._resize_deadline=perf_counter()+self._SETTLE_MS/1000.
        if self._resize_timer is None:
            self._resize_timer=QTimer(self);self._resize_timer.setSingleShot(True)
            self._resize_timer.setTimerType(Qt.TimerType.PreciseTimer)
            self._resize_timer.timeout.connect(self._resize_settled)
        self._resize_timer.start(self._SETTLE_MS)

    def _unwatch_resize_window(self):
        window,self._resize_window=self._resize_window,None
        if window is not None and window is not self:
            try:window.removeEventFilter(self)
            except RuntimeError:pass

    def showEvent(self,event):
        super().showEvent(event);self._cancel_resize_settle()
        if os.environ.get("JARVIS_QT_NO_RENDER")!="1":
            window=self.window()
            if window is not self._resize_window:
                self._unwatch_resize_window();self._resize_window=window
                if window is not self:window.installEventFilter(self)
        self.update()

    def hideEvent(self,event):
        self._cancel_resize_settle();self._unwatch_resize_window();super().hideEvent(event)

    def changeEvent(self,event):
        super().changeEvent(event)
        if hasattr(self,"_resize_pending") and event.type()==QEvent.Type.WindowStateChange:
            if self.window().isMinimized():self._cancel_resize_settle()
            else:self.update()

    def eventFilter(self,watched,event):
        if watched is self._resize_window and event.type() in (QEvent.Type.Hide,QEvent.Type.WindowStateChange):
            if event.type()==QEvent.Type.Hide or self.window().isMinimized():self._cancel_resize_settle()
            else:self.update()
        return super().eventFilter(watched,event)

    def invalidate_glass(self):
        # A theme refresh is not a resize. Immediately use exact new palette.
        self._cancel_resize_settle();self.update()

    def _draw_backdrop(self,painter):
        if self._resize_pending and not self._can_defer_resize():self._cancel_resize_settle()
        if self._shared_backdrop:return
        draw_glass_background(painter,self.width(),self.height(),allow_near=self._resize_pending)

    def paintEvent(self,event):
        if self.property("nativeTransparent"):return
        painter=QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
        self._draw_backdrop(painter);painter.end()
