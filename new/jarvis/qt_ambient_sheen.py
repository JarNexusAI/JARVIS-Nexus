"""Optional CPU caustic layers; no widget, no timer, no animation by default.
Host owns a single repaint timer and must require explicit foreground opt-in,
actual activity, and reduced-motion preference. Existing static background is
always painted first. This module intentionally has no application wiring.
"""
from dataclasses import dataclass
import math
from PySide6.QtCore import QPointF,QRectF,Qt
from PySide6.QtGui import QImage,QPainter,QColor,QPainterPath,QPen,QBrush,QLinearGradient,QRadialGradient
from . import qt_glass_background as bg
from .qt_colors import glass_role

@dataclass(frozen=True)
class SheenInputs:
    opted_in:bool=False
    visible:bool=False
    foreground:bool=False
    engaged:bool=False
    minimized:bool=False
    reduced_motion:bool=True
    quality:str="off"
    enabled:bool=False

    def eligible(self):
        return (self.opted_in is True and self.visible is True and
                self.foreground is True and self.engaged is True and
                self.minimized is False and self.reduced_motion is False and
                self.enabled is True and self.quality in ("auto","high","medium"))

def palette():
    return tuple(glass_role(k) for k in ("bg","radial_a","radial_b","shine","light","ink","muted"))

def lin(x):return x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4

def enc(x):return x*12.92 if x<=.0031308 else 1.055*x**(1/2.4)-.055

def color_luma(c):
    c=QColor(c);return .2126*lin(c.redF())+.7152*lin(c.greenF())+.0722*lin(c.blueF())

def safe_tint(p,tone):
    c=QColor(tone);light=p[4];ink=color_luma(p[5]);muted=color_luma(p[6])
    L=color_luma(c);values=[lin(c.redF()),lin(c.greenF()),lin(c.blueF())]
    if light:
        floor=max(ink,muted)*4.5+.225-.05+.055
        target=max(L,min(.98,floor));mix=max(0.,(target-L)/max(1e-6,1-L));values=[x+(1-x)*mix for x in values]
    else:
        ceiling=(min(ink,muted)+.05)/4.5-.05-.006
        target=min(L,max(.01,ceiling));factor=min(1.,target/max(L,1e-6));values=[x*factor for x in values]
    return QColor.fromRgbF(*[max(0.,min(1.,enc(v))) for v in values])

def color_alpha(c,alpha):
    col=QColor(c);col.setAlpha(alpha);return col

def sprite(p,kind):
    light=p[4];w,h=512,320
    image=QImage(w,h,QImage.Format.Format_ARGB32_Premultiplied);image.fill(Qt.GlobalColor.transparent)
    painter=QPainter(image);painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
    a=safe_tint(p,bg._chroma_tone(p[0],p[1],light,.012));b=safe_tint(p,bg._chroma_tone(p[0],p[2],light,-.008))
    pearl=safe_tint(p,QColor("#ffffff" if light else p[3]));clear=color_alpha(a,0)
    def ellipse(cx,cy,rx,ry,color,alpha):
        painter.save();painter.translate(w*cx,h*cy);painter.scale(w*rx,h*ry)
        grad=QRadialGradient(QPointF(0,0),1.)
        for pos,f in ((0,1.),(.25,.86),(.60,.33),(.85,.08),(1,0)):
            grad.setColorAt(pos,color_alpha(color,round(alpha*f)))
        painter.fillRect(QRectF(-1,-1,2,2),QBrush(grad));painter.restore()
    if kind=="caustic":
        ellipse(.28,.35,.42,.36,a,85 if light else 76);ellipse(.76,.63,.34,.36,b,72)
        path=QPainterPath(QPointF(-.10*w,.84*h));path.cubicTo(.23*w,.16*h,.52*w,.91*h,.81*w,.28*h);path.cubicTo(.95*w,.02*h,1.05*w,.13*h,1.13*w,.17*h)
        grad=QLinearGradient(0,0,w,h)
        for pos,col,alpha in ((0,a,0),(.18,a,28),(.36,pearl,72 if light else 52),(.56,b,66),(.83,pearl,32),(1,b,0)):grad.setColorAt(pos,color_alpha(col,alpha))
        for width,factor in ((14,.30),(6,.66),(1.6,1.)):
            painter.setOpacity(factor);pen=QPen(QBrush(grad),width);pen.setCapStyle(Qt.PenCapStyle.RoundCap);painter.setPen(pen);painter.setBrush(Qt.BrushStyle.NoBrush);painter.drawPath(path)
    else:
        ellipse(.70,.30,.44,.38,b,90 if light else 76);ellipse(.17,.83,.39,.28,pearl,75 if light else 58)
        ellipse(.42,.58,.29,.23,a,43)
    painter.end();return image


def state_geometry(w,h,phase,strength,motion,reduced):
    moving=motion and not reduced and strength>0;strength=max(0,min(1,strength))
    a=(w*1.34,h*1.26,w/2+w*.105*math.sin(phase),h/2+h*.065*math.cos(phase*.81),3.8*math.sin(phase*.67),strength*(.52+.20*math.cos(phase*.83)) if moving else 0.)
    b=(w*1.16,h*1.15,w/2+w*.09*math.cos(phase*.66),h/2+h*.08*math.sin(phase*.75),-2.6*math.cos(phase*.59),strength*(.45+.18*math.sin(phase*.58)) if moving else 0.)
    return a,b



class AmbientSheen:
    """Single palette, 1.25MiB retained; no duplicate static backdrop reference.

    Use only on the Qt GUI thread. Inputs must be freshly derived each paint,
    not latched when a timer was started. No preparation occurs while dormant.
    Existing resize coalescing remains independent. Release on host disposal.
    """
    MAX_BYTES=2*512*320*4
    MAX_PHYSICAL_PIXELS=1_000_000
    def __init__(self):
        self._key=None
        self._images=()
        self.preparations=0

    @property
    def retained_bytes(self):
        return sum(i.sizeInBytes() for i in self._images)

    def clear(self):
        self._key=None;self._images=()

    def draw(self,painter,width,height,phase,inputs,*,strength=.75):
        if not isinstance(inputs,SheenInputs) or not inputs.eligible():return False
        if type(phase) not in (int,float) or not math.isfinite(phase):return False
        if type(strength) not in (int,float) or not math.isfinite(strength) or strength<=0:return False
        if not painter.isActive() or width<=0 or height<=0:return False
        # Bound optional CPU fill cost on very high DPI/extreme viewports.
        dpr=painter.device().devicePixelRatioF()
        if width*height*dpr*dpr>self.MAX_PHYSICAL_PIXELS:return False
        key=palette()
        if key!=self._key:
            self.clear()
            images=tuple(sprite(key,name) for name in ("caustic","glow"))
            if any(i.isNull() for i in images) or sum(i.sizeInBytes() for i in images)>self.MAX_BYTES:return False
            self._images=images;self._key=key;self.preparations+=1
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
            for image,(ww,hh,cx,cy,angle,opacity) in zip(self._images,state_geometry(width,height,phase,strength,True,False)):
                painter.save()
                try:
                    painter.translate(cx,cy);painter.rotate(angle);painter.setOpacity(opacity)
                    painter.drawImage(QRectF(-ww/2,-hh/2,ww,hh),image,QRectF(image.rect()))
                finally:painter.restore()
        finally:painter.restore()
        return True
