"""Native NEXUS cinematic HUD primitives for the Qt Quick home interface."""
from __future__ import annotations

import ctypes
import math
import time
import threading
import shutil
from collections import deque
from .qt_colors import color as tone, glass_role, graph_color

from PySide6.QtCore import QPointF, QRectF, QLineF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QRadialGradient, QBrush, QPainterPath, QLinearGradient
from PySide6.QtQuick import QQuickPaintedItem
from PySide6.QtWidgets import QWidget, QLabel, QHBoxLayout, QVBoxLayout, QSizePolicy

BG = "#081521"
CARD = "#0b1b2b"
RAISED = "#142636"
BORDER = "#37596d"
FG = "#ecf5fa"
MUTED = "#9bb2c5"
QUIET = "#587488"
CYAN = "#55dbe9"
INDIGO = "#788efc"
GREEN = "#66e5bc"

GRAPHITE_STYLE = """
QMainWindow, QWidget { background: #081521; color: #ecf5fa; font-family: 'Segoe UI'; font-size: 13px; }
QLabel { background: transparent; }
QWidget#sidebar { background: #0b1521; border-right: 1px solid #37596d; }
QWidget#card, QWidget#monitor { background: #0b1b2b; border: 1px solid #37596d; border-radius: 3px; }
QWidget#metric { background: #0e1d2a; border-top: 1px solid #2b4558; border-bottom: none; border-left: none; border-right: none; }
QWidget#monitor { background: #0e1d2a; }
QLabel#technical { color: #587488; font-family: Consolas; font-size: 10px; }
QLabel#brand { color: #ecf5fa; font-size: 27px; font-weight: 700; }
QLabel#status { color: #66e5bc; font-weight: 600; }
QLabel#signal { color: #55dbe9; font-family: Consolas; }
QWidget#chatCard { background: #0e1b29; border: 1px solid #37596d; border-radius: 3px; }
QLabel#panelTitle, QLabel#title { font-size: 19px; font-weight: 700; color: #ecf5fa; }
QLabel#heading { font-size: 30px; font-weight: 700; color: #ecf5fa; }
QLabel#secondary { color: #9bb2c5; font-size: 13px; }
QLabel#metricValue { font-family: Consolas; font-size: 24px; font-weight: 600; }
QLabel#metricName { font-size: 15px; font-weight: 600; }
QLabel#muted { color: #9bb2c5; font-size: 12px; }
QLabel#accent { color: #55dbe9; }
QPushButton, QComboBox, QLineEdit, QTextEdit { background: #142636; color: #ecf5fa; border: 1px solid #37596d; border-radius: 4px; padding: 8px; }
QPushButton:hover { background: #153042; border-color: #5488a1; }
QPushButton:pressed { background: #1b4053; }
QPushButton:disabled { color: #587488; }
QPushButton:focus, QLineEdit:focus, QTextEdit:focus, QComboBox:focus { border-color: #55dbe9; }
QPushButton#nav { text-align: left; padding: 10px 14px; background: transparent; color: #9bb2c5; border: none; border-left: 3px solid transparent; border-radius: 2px; }
QPushButton#nav:hover { background: #122b3b; color: #ecf5fa; }
QPushButton#nav[active='true'], QPushButton#nav:checked { font-weight: 700; color: #ecf5fa; background: #133143; border-left: 3px solid #55dbe9; }
QPushButton#accent { background: #55dbe9; color: #081521; font-weight: 700; border-color: #55dbe9; }
QPushButton#accent:hover { background: #a5faff; }
QLineEdit, QTextEdit { background: #081521; selection-background-color: #315363; }
QProgressBar { background: #243a4c; border: 0; border-radius: 4px; text-align: center; }
QProgressBar::chunk { background: #55dbe9; border-radius: 4px; }
QScrollArea { border: none; }
QScrollBar:vertical { background: #0b1521; width: 9px; border: 0; }
QScrollBar::handle:vertical { background: #294458; min-height: 24px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""

def _pen(color, width=1):
    value = QPen(QColor(color))
    value.setWidthF(width)
    value.setCapStyle(Qt.PenCapStyle.RoundCap)
    return value


def _circle(p, cx, cy, radius, color, fill=None, width=1):
    p.setPen(_pen(color, width))
    p.setBrush(QColor(fill) if fill else Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(cx-radius, cy-radius, 2*radius, 2*radius))


def _arc(p, cx, cy, radius, start, span, color, width=2):
    p.setPen(_pen(color, width))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(cx-radius, cy-radius, 2*radius, 2*radius),
              round(start*16), round(span*16))



class GraphiteOrb(QQuickPaintedItem):
    '''NEXUS layered HUD reactor; static dial and 3D spherical point cloud are cached.'''
    _cached=None
    _cache_lock=threading.Lock()
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setOpaquePainting(True)
        self.active=False;self.bands=[0.]*24;self.cost=[];self.start=time.perf_counter()
        self._last_active=None;self._last_bands=None;self._last_repaint=0.
        # The current native QtUI uses this item as its thin signal ribbon.
        # Do not rasterize the unused legacy HUD/sphere on every cold startup.
        self._plate=self._core=None
        self._scaled_size=0;self._plate_scaled=None;self._core_scaled=None
        self._hud_size=None;self._hud_background=None
        self._ribbon_key=None;self._ribbon_plate=None
        self._ribbon_motion=None;self._ribbon_motion_size=None;self._ribbon_idle_key=None

    def _ensure_legacy_art(self):
        if self._plate is not None:return
        if GraphiteOrb._cached is None:
            with GraphiteOrb._cache_lock:
                if GraphiteOrb._cached is None:
                    halo=self._build_halo();dial=self._build_dial();p=QPainter(halo);p.drawImage(0,0,dial);p.end()
                    GraphiteOrb._cached=(halo,self._build_core())
        self._plate,self._core=GraphiteOrb._cached

    @staticmethod
    def _layer(size=832):
        image=QImage(size,size,QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter=QPainter(image);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(2,2)
        return image,painter

    @staticmethod
    def _build_halo():
        image,p=GraphiteOrb._layer();c=208
        grad=QRadialGradient(QPointF(c,c),206)
        for at,rgba in ((0,(42,112,177,124)),(.32,(31,93,149,104)),(.64,(23,95,132,64)),(.85,(20,63,97,28)),(1,(0,0,0,0))):
            grad.setColorAt(at,QColor(*rgba))
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QBrush(grad));p.drawEllipse(QRectF(2,2,412,412))
        for r,start,span,col in ((170,-130,118,(21,129,215)),(170,53,123,(52,205,239)),(145,-38,112,(52,230,244)),(112,23,149,(31,230,242))):
            for width,alpha in ((24,8),(17,12),(11,16),(7,26)):
                _arc(p,c,c,r,start,span,QColor(*col,alpha),width)
        p.end();return image

    @staticmethod
    def _build_dial():
        image,p=GraphiteOrb._layer();c=208
        p.setPen(_pen("#254257",1));p.drawLine(QPointF(13,c),QPointF(403,c));p.drawLine(QPointF(c,13),QPointF(c,403))
        for r,col in ((190,"#274559"),(183,"#315b74"),(174,"#29506d"),(167,"#346681"),(155,"#2a516b"),(142,"#2d6282"),(129,"#2b4a6c"),(112,"#2d6282")):
            _circle(p,c,c,r,col)
        for i in range(100):
            theta=i*math.tau/100;major=i%5==0;r1=160 if major else 164
            p.setPen(_pen("#6c9eb4" if major else "#315b74",1.4 if major else .8))
            p.drawLine(QPointF(c+r1*math.cos(theta),c+r1*math.sin(theta)),QPointF(c+170*math.cos(theta),c+170*math.sin(theta)))
        for r,start,span,col,width in ((169,-130,118,"#549fea",3),(169,53,123,CYAN,3),(151,122,93,"#6f9ee1",4),(145,-38,112,"#a5faff",3),(112,-160,160,INDIGO,2),(112,23,149,"#a5faff",3),(129,-47,31,"#2f76ac",5),(129,-139,28,CYAN,5),(155,17,23,CYAN,4)):
            _arc(p,c,c,r,start,span,col,width)
        for j in range(8):_arc(p,c,c,183,8+j*45,8,"#3e738a",1.5)
        p.end();return image

    @staticmethod
    def _build_core():
        image,p=GraphiteOrb._layer(440);c=110;r=103
        grad=QRadialGradient(QPointF(c-34,c-36),148,QPointF(c-38,c-40))
        for at,col in ((0,"#458cbe"),(.26,"#296998"),(.58,"#1d4772"),(.82,"#142e4d"),(1,"#091923")):
            grad.setColorAt(at,QColor(col))
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QBrush(grad));p.drawEllipse(QRectF(c-r,c-r,r*2,r*2))
        # 1850 actual 3D point positions, cached once in the shaded sphere layer.
        for j in range(1850):
            v=1-2*(j+.5)/1850;a=j*2.399963;rr=math.sqrt(1-v*v);u=rr*math.cos(a);z=rr*math.sin(a)
            x=u*.84-z*.54;z1=u*.54+z*.84;y=v*.96-z1*.28;depth=v*.28+z1*.96
            if depth<=0:continue
            brightness=40+int(160*depth);rad=.75 if depth<.6 else 1.05
            p.setBrush(QColor(70+brightness//3,130+brightness//2,min(255,185+brightness//3)))
            p.drawEllipse(QRectF(c+x*98-rad,c+y*98-rad,rad*2,rad*2))
        for q in (-.5,-.25,0,.25,.5):
            radius=math.sqrt(1-q*q)*98
            p.setPen(_pen(QColor(72,177,222,135),.7));p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(c-radius,c+98*q-radius*.15,2*radius,radius*.3),-180*16,180*16)
        _arc(p,c,c,r,35,120,"#a5faff",2.5);_arc(p,c,c,r,-105,92,"#83b8ff",1.8)
        p.end();return image

    def sync(self,active,bands):
        now=time.perf_counter();active=bool(active);samples=tuple(float(v) for v in bands) if bands else ()
        if active==self._last_active and (not active or samples==self._last_bands):return False
        if active and active==self._last_active and now-self._last_repaint<.012:return False
        self.active,self.bands=active,samples;self._last_active,self._last_bands=active,samples
        self._last_repaint=now;self.update();return True

    @staticmethod
    def _draw_layer(p,target,image):
        p.drawImage(target,image,QRectF(image.rect()))

    def _background(self,w,h,dial,cx,cy):
        # Entire technical HUD is rasterized once per size, not each frame.
        key=(round(w),round(h))
        if key==self._hud_size:return self._hud_background
        image=QImage(max(1,key[0]),max(1,key[1]),QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(CARD))
        q=QPainter(image);q.setRenderHint(QPainter.RenderHint.Antialiasing)
        gradient=QRadialGradient(QPointF(cx,cy),max(w*.57,h*.85))
        gradient.setColorAt(0,QColor("#142e45"));gradient.setColorAt(.55,QColor("#0e2234"));gradient.setColorAt(1,QColor(CARD))
        q.fillRect(QRectF(0,0,w,h),QBrush(gradient))
        q.setPen(_pen("#132b3e",.55))
        grid=[QLineF(x,0,x,h-18) for x in range(18,int(w),34)]
        grid.extend(QLineF(0,y,w,y) for y in range(12,int(h)-18,34));q.drawLines(grid)
        q.setPen(_pen("#254257",.8));q.drawLine(QPointF(10,cy),QPointF(w-10,cy))
        q.drawLine(QPointF(cx,6),QPointF(cx,min(h-20,cy+dial/2)))
        if w-dial>=280:
            font=QFont("Consolas",9);q.setFont(font)
            for left,head,body,sub in ((True,"01 / ENGINE","LOCAL ASR","VOICE INPUT"),(False,"02 / RENDER","D3D11","QT QUICK")):
                start=16 if left else w-153
                q.setPen(QColor("#6388a4"));q.drawText(QRectF(start,cy-53,137,18),Qt.AlignmentFlag.AlignLeft,head)
                q.setPen(QColor("#9de1ec"));q.drawText(QRectF(start,cy-31,137,19),Qt.AlignmentFlag.AlignLeft,body)
                q.setPen(QColor("#6388a4"));q.drawText(QRectF(start,cy+14,137,19),Qt.AlignmentFlag.AlignLeft,sub)
                q.setPen(_pen("#386174",1))
                if left:
                    q.drawLine(QPointF(start,cy-4),QPointF(cx-dial*.46,cy-4))
                    q.drawLine(QPointF(cx-dial*.46,cy-4),QPointF(cx-dial*.42,cy-20))
                else:
                    q.drawLine(QPointF(cx+dial*.42,cy-20),QPointF(cx+dial*.46,cy-4))
                    q.drawLine(QPointF(cx+dial*.46,cy-4),QPointF(w-16,cy-4))
                q.setPen(_pen(CYAN,2));q.drawLine(QPointF(start,cy-4),QPointF(start+18,cy-4))
        q.end()
        self._hud_size=key;self._hud_background=image
        return image

    def _ribbon_background(self,w,h,bg,a,b):
        """Cache subtle palette-aware glass backplate per size and palette.
        No per-frame filtering, blur, emulated transparency or extra textures.
        """
        light=glass_role("light")
        key=(max(1,round(w)),max(1,round(h)),bg,a,b,
             glass_role("card_top"),glass_role("card_bottom"),light)
        if key==self._ribbon_key:return self._ribbon_plate
        image=QImage(key[0],key[1],QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(bg));q=QPainter(image)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        # The native QQuick ribbon sits near the bottom of the hero card.
        # Match its glass surface, rather than introducing a rectangular tile.
        tint=QRadialGradient(QPointF(w*.5,h*.5),max(w*.51,h*.8,1.))
        center=QColor(a);center.setAlpha(15 if light else 10)
        edge=QColor(a);edge.setAlpha(0)
        tint.setColorAt(0,center);tint.setColorAt(1,edge)
        q.fillRect(QRectF(0,0,w,h),QBrush(tint))
        q.end();self._ribbon_key=key;self._ribbon_plate=image
        return image

    def paint(self,p):
        started=time.perf_counter();w,h=max(1.,self.width()),max(1.,self.height())
        p.setRenderHint(QPainter.RenderHint.Antialiasing);p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if getattr(self,"ribbon",None):
            bg,a,b=self.ribbon
            p.drawImage(QPointF(0,0),self._ribbon_background(w,h,bg,a,b))
            power=max(self.bands,default=0.) if self.active and self.bands else 0.
            phase=(started-self.start)*3 if self.active else 0.
            # The curves are already translucent. A reusable sub-resolution
            # image and two grouped paths make their soft glow affordable.
            rw=max(1,round(w*.75));rh=max(1,round(h*.75))
            if (rw,rh)!=self._ribbon_motion_size:
                self._ribbon_motion_size=(rw,rh)
                self._ribbon_motion=QImage(rw,rh,QImage.Format.Format_ARGB32_Premultiplied)
                self._ribbon_idle_key=None
            # Idle power and phase are exactly zero. Reuse that exact raster
            # on exposes/page changes; active curves retain their old math and
            # every active paint still regenerates the motion image.
            idle_key=(rw,rh,a,b) if not self.active else None
            if idle_key is None or idle_key!=self._ribbon_idle_key:
                self._ribbon_motion.fill(Qt.GlobalColor.transparent)
                q=QPainter(self._ribbon_motion)
                q.setRenderHint(QPainter.RenderHint.Antialiasing)
                paths=(QPainterPath(),QPainterPath())
                amp=rh*(.38+.18*min(power,1.))
                for j in range(22):
                    t=j/21;shift=.14*math.sin(phase+4*t)
                    path=paths[0 if j<11 else 1]
                    path.moveTo(rw*.04,rh*.5)
                    path.cubicTo(rw*.23,rh*.5+amp*(1.5-3*t+shift),
                                 rw*.28,rh*.5-amp*(1.9-t+shift),rw*.5,rh*.5)
                    path.cubicTo(rw*.71,rh*.5+amp*(1.8-t+shift),
                                 rw*.76,rh*.5+amp*(2.8*t-1.55),rw*.96,rh*.5)
                for path,col in zip(paths,(a,b)):
                    ink=QColor(col);ink.setAlpha(145)
                    pen=QPen(ink,.85+.25*min(power,1.));pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    q.setPen(pen);q.drawPath(path)
                q.end()
                self._ribbon_idle_key=idle_key
            p.drawImage(QRectF(0,0,w,h),self._ribbon_motion,QRectF(self._ribbon_motion.rect()))
            if started-self.start>2 and len(self.cost)<10000:self.cost.append((time.perf_counter()-started)*1000)
            return
        self._ensure_legacy_art()
        dial=min(w*.95,max(40.,h-26),416.);x,y=(w-dial)/2,max(0.,(h-dial-23)/2)
        target=QRectF(x,y,dial,dial);cx,cy=target.center().x(),target.center().y()
        p.drawImage(QPointF(0,0),self._background(w,h,dial,cx,cy))
        size=max(1,round(dial))
        if self._scaled_size!=size:
            self._scaled_size=size
            self._plate_scaled=self._plate.scaled(size,size,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
            core_size=max(1,round(size*220/416))
            self._core_scaled=self._core.scaled(core_size,core_size,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
        p.drawImage(QPointF(cx-size/2,cy-size/2),self._plate_scaled)
        pulse=1.
        if self.active:
            if self.bands:pulse+=.035*max(0.,min(1.,sum(self.bands)/len(self.bands)))
            _arc(p,cx,cy,dial*178/416,(started-self.start)*55,26,"#a5faff",2)
        side=dial*220/416*pulse
        p.save();p.translate(cx,cy)
        if self.active:p.rotate((started-self.start)*13%360)
        self._draw_layer(p,QRectF(-side/2,-side/2,side,side),self._core_scaled);p.restore()
        wave_w=min(w*.86,490.);wave_y=min(h-10,y+dial+8)
        p.setPen(_pen("#315363",.8));p.setBrush(QColor("#0b1d2e"))
        left=(w-wave_w)/2-9;right=(w+wave_w)/2+9
        path=QPainterPath(QPointF(left,wave_y-12))
        path.lineTo(right-5,wave_y-12);path.lineTo(right,wave_y-7);path.lineTo(right,wave_y+12)
        path.lineTo(left+5,wave_y+12);path.lineTo(left,wave_y+7);path.closeSubpath();p.drawPath(path)
        count=max(15,min(97,int(wave_w/4.8)))
        waveform={}
        for i in range(count):
            f=i/max(1,count-1)
            if self.active and self.bands:
                band=self.bands[min(len(self.bands)-1,int(f*len(self.bands)))]
                amp=2+19*max(0.,min(1.,float(band)));color=CYAN
            else:
                amp=(2+11*abs(math.sin(i*.48)*math.cos(i*.22)))*(.35+.65*math.sin(f*math.pi))
                color="#3a728a" if f<.25 or f>.74 else CYAN
            xx=(w-wave_w)/2+f*wave_w
            waveform.setdefault(color,[]).append(QLineF(xx,wave_y-amp/2,xx,wave_y+amp/2))
        for color,lines in waveform.items():
            p.setPen(_pen(color,1.3));p.drawLines(lines)
        if started-self.start>2 and len(self.cost)<10000:self.cost.append((time.perf_counter()-started)*1000)


class _Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32),("load",ctypes.c_uint32)] + [
        (name,ctypes.c_uint64) for name in ("total","free","pt","pf","vt","vf","ev")]


class _NativeSampler:
    """No subprocess, disk or network polling; uses two inexpensive Win32 calls."""
    def __init__(self):
        self._prior = None

    def read(self):
        try:
            kernel = ctypes.windll.kernel32
            times = [ctypes.c_uint64() for _ in range(3)]
            cpu = None
            if kernel.GetSystemTimes(*(ctypes.byref(v) for v in times)):
                sample = tuple(v.value for v in times)
                if self._prior is not None:
                    idle, kern, user = (new-old for new,old in zip(sample,self._prior))
                    total = kern+user
                    if total>0:
                        cpu = max(0,min(100,round((1-idle/total)*100)))
                self._prior = sample
            mem = _Memory()
            mem.length = ctypes.sizeof(mem)
            ram = {}
            if kernel.GlobalMemoryStatusEx(ctypes.byref(mem)):
                ram = {"ram":mem.load,"ram_used":mem.total-mem.free,"ram_total":mem.total}
            return {"cpu":cpu, **ram}
        except (AttributeError,OSError):
            return {}


class _MetricChart(QWidget):
    def __init__(self, color, parent=None):
        super().__init__(parent)
        self.color = color
        self.samples = deque(maxlen=30)
        self.value = None
        self.setMinimumHeight(24)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)

    def push(self, value):
        if value is not None:
            self.samples.append(max(0.,min(100.,float(value))))
        self.value = value
        self.update()


    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w,h=self.width(),self.height();bar=max(0,w*.48)
        accent=graph_color(self.color);track=glass_role("track")
        p.setPen(Qt.PenStyle.NoPen)
        # Rounded segmented indicator retains actual utilization value.
        for i in range(22):
            on=self.value is not None and i < 22*max(0,min(100,self.value))/100
            p.setBrush(QColor(accent if on else track))
            cell=max(1.,bar/22-1.6)
            p.drawRoundedRect(QRectF(i*bar/22,h/2-3.5,cell,7),min(3,cell/2),3)
        if w>100:
            x0,span=bar+12,max(1,w-bar-14)
            grid=QColor(glass_role("edge"));grid.setAlpha(92)
            p.setPen(_pen(grid,.7))
            for j in range(3):
                yy=2+(h-4)*j/2
                p.drawLine(QPointF(x0,yy),QPointF(x0+span,yy))
            if len(self.samples)>1:
                points=[QPointF(x0+span*i/(len(self.samples)-1),h-2-(h-4)*v/100) for i,v in enumerate(self.samples)]
                path=QPainterPath(QPointF(x0,h-1));path.lineTo(points[0])
                for v in points[1:]:path.lineTo(v)
                path.lineTo(QPointF(x0+span,h-1));path.closeSubpath()
                shade=QLinearGradient(0,0,0,h)
                top=QColor(accent);top.setAlpha(70)
                bottom=QColor(accent);bottom.setAlpha(5)
                shade.setColorAt(0,top);shade.setColorAt(1,bottom)
                p.setPen(Qt.PenStyle.NoPen);p.fillPath(path,QBrush(shade))
                p.setPen(_pen(accent,1.7))
                for a,b in zip(points,points[1:]):p.drawLine(a,b)
        p.end()


class _Metric(QWidget):
    def __init__(self, name, detail, color, parent=None):
        super().__init__(parent)
        self.setObjectName("metric")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        layout=QVBoxLayout(self)
        layout.setContentsMargins(12,8,12,8)
        layout.setSpacing(3)
        top=QHBoxLayout()
        labels=QVBoxLayout()
        labels.setSpacing(1)
        self.label=QLabel(name);self.label.setObjectName("metricName")
        self.label.setFont(QFont("Segoe UI",10,QFont.Weight.DemiBold))
        self.detail=QLabel(detail)
        self.detail.setObjectName("secondary")
        labels.addWidget(self.label)
        labels.addWidget(self.detail)
        top.addLayout(labels,1)
        self.percent=QLabel("—")
        self.percent.setFont(QFont("Segoe UI",18,QFont.Weight.Bold))
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.percent)
        layout.addLayout(top)
        self.chart=_MetricChart(color)
        layout.addWidget(self.chart)

    def set_sample(self, value, detail=None):
        self.percent.setText("—" if value is None else f"{value:.0f}%")
        if detail is not None:
            self.detail.setText(detail)
        self.chart.push(value)


class MonitorPanel(QWidget):
    """Simple CPU/RAM/GPU panel with its own visibility-aware periodic refresh."""
    def __init__(self, parent=None, system=None):
        super().__init__(parent)
        self.setObjectName("monitor")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.system = system
        self._sampler = _NativeSampler()
        self._gpu_cache=None;self._gpu_busy=False;self._gpu_next=0.;self._gpu_disabled=False
        self.setMinimumWidth(218)
        layout=QVBoxLayout(self)
        layout.setContentsMargins(14,12,14,14)
        layout.setSpacing(9)
        overline=QLabel("/  TELEMETRY");overline.setObjectName("technical");layout.addWidget(overline)
        heading=QHBoxLayout()
        title=QLabel("Мониторинг системы")
        title.setObjectName("panelTitle")
        heading.addWidget(title)
        heading.addStretch()
        self.live=QLabel("● Онлайн")
        self.live.setObjectName("online")
        heading.addWidget(self.live)
        layout.addLayout(heading)
        subtitle=QLabel("Обновление в реальном времени")
        subtitle.setObjectName("secondary")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)
        self.cpu=_Metric("CPU","Процессор",CYAN)
        self.ram=_Metric("RAM","Оперативная память",INDIGO)
        self.gpu=_Metric("GPU","Графический процессор",GREEN)
        for metric in (self.cpu,self.ram,self.gpu):
            layout.addWidget(metric,1)
        self.timer=QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def _poll_gpu(self):
        # Never run nvidia-smi in the GUI thread, nor keep spawning it on
        # unsupported systems. Existing sysmon data takes precedence.
        if self.system is not None or self._gpu_disabled or self._gpu_busy or time.monotonic()<self._gpu_next:
            return
        self._gpu_busy=True;self._gpu_next=time.monotonic()+60
        def task():
            try:
                if shutil.which("nvidia-smi") is None:
                    self._gpu_disabled=True;return
                from . import sysmon
                value=sysmon.gpu()
                self._gpu_cache=value if isinstance(value,dict) else None
            except Exception:
                self._gpu_cache=None;self._gpu_disabled=True
            finally:
                self._gpu_busy=False
        threading.Thread(target=task,daemon=True,name="JARVIS-Nexus-GPU").start()

    def refresh(self):
        if not self.isVisible():
            return
        data=dict(self.system) if self.system is not None else self._sampler.read()
        self._poll_gpu()
        if self.system is None and self._gpu_cache is not None:data["gpu_info"]=self._gpu_cache
        try:
            ram_label=f'{data["ram_used"]/2**30:.1f} / {data["ram_total"]/2**30:.1f} ГБ'.replace(".",",")
        except (KeyError,TypeError,ValueError):
            ram_label="Оперативная память"
        self.cpu.set_sample(data.get("cpu"))
        self.ram.set_sample(data.get("ram"),ram_label)
        gpu=data.get("gpu_info")
        self.gpu.set_sample(gpu.get("load") if isinstance(gpu,dict) else None,
                            "Графический процессор" if isinstance(gpu,dict) else "Нет данных")
        self.live.setText("● Онлайн" if data.get("cpu") is not None or data.get("ram") is not None else "● Загрузка")
