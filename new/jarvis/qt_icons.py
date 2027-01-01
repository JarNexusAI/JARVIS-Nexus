"""Small original vector icons for native Qt chrome.

No symbol-font dependency, SVG runtime, remote asset or per-frame drawing.
The brand uses the bundled PETAL wink multires ICO, shared with system chrome.
Transparent high-DPI pixmaps are lazily cached on the UI thread.
"""
from __future__ import annotations
from functools import lru_cache
from math import cos,sin,pi
from pathlib import Path
from PySide6.QtCore import QPointF,QRectF,QSize,Qt
from PySide6.QtGui import QColor,QIcon,QPainter,QPainterPath,QPen,QPixmap,QGuiApplication
from . import qt_colors

NAV_KEYS=("home","settings","actions","workflows","commands","diagnostics","stats","about")
GLYPH_KEYS=NAV_KEYS+("brand","mic","mic_muted","send","chevron_down","chevron_up","copy","check")


def _path(points,closed=False):
    p=QPainterPath(QPointF(*points[0]))
    for point in points[1:]:p.lineTo(QPointF(*point))
    if closed:p.closeSubpath()
    return p


def _shape(p,key):
    def line(*points):p.drawPath(_path(points))
    def rect(x,y,w,h,r=0):p.drawRoundedRect(QRectF(x,y,w,h),r,r)
    def circle(x,y,r):p.drawEllipse(QPointF(x,y),r,r)
    if key=="brand":
        # Emergency local fallback: native PETAL wink renderer, not ARC/J.
        from .qt_minimal_core import CharacterCoreRenderer,CharacterPose
        CharacterCoreRenderer().draw(p,24.,24.,1.,"dark","#a0b2ff","#72dfff",
            "idle",0.,0.,True,True,"high",False,CharacterPose(eye_left=.138,eye_right=1.))
    elif key=="home":
        line((3.5,11),(12,3.5),(20.5,11))
        line((6,9.5),(6,20),(10,20),(10,14),(14,14),(14,20),(18,20),(18,9.5))
    elif key=="settings":
        # Eight rounded mechanical teeth, center bore; independent stroke.
        points=[]
        for i in range(8):
            a=-pi/2+i*pi/4
            for offset,r in ((-.20,7.7),(-.14,9.7),(.14,9.7),(.20,7.7)):
                points.append((12+cos(a+offset)*r,12+sin(a+offset)*r))
        p.drawPath(_path(points,True));circle(12,12,3.1)
    elif key=="actions":
        p.drawArc(QRectF(4.3,4.3,15.4,15.4),46*16,282*16)
        line((3.8,7.7),(3.8,3.8),(7.7,3.8))
        line((3.8,7.7),(7.3,7.7))
        line((12,7.5),(12,12),(15.3,14))
    elif key=="workflows":
        # A visual branching graph, deliberately different from terminal/history.
        line((8.5,12),(12,12),(12,6),(15.5,6))
        line((12,12),(12,18),(15.5,18))
        rect(3,9.6,5.5,4.8,1.2);rect(15.5,3.6,5.5,4.8,1.2);rect(15.5,15.6,5.5,4.8,1.2)
    elif key=="commands":
        rect(3.5,4.8,17,14.4,2.3)
        line((7.3,9),(10.4,12),(7.3,15));line((12.3,15),(16.8,15))
    elif key=="diagnostics":
        rect(3.5,4.4,17,15.2,2.4)
        line((5.8,12),(8.6,12),(10.6,8.1),(13.0,16),(15,10.5),(16.8,12),(18.2,12))
    elif key=="stats":
        line((4.5,4),(4.5,20),(20,20))
        rect(7.3,12.8,2.7,4.9,.7);rect(11.7,9.5,2.7,8.2,.7);rect(16.1,5.8,2.7,11.9,.7)
    elif key=="about":
        circle(12,12,8.5);circle(12,8,0.7);line((12,11.3),(12,16.3))
    elif key in ("mic","mic_muted"):
        rect(9,3.5,6,11,3)
        p.drawArc(QRectF(6.2,8.2,11.6,9.4),180*16,180*16)
        line((6.2,12.8),(6.2,11));line((17.8,12.8),(17.8,11))
        line((12,17.6),(12,20.5));line((8.8,20.5),(15.2,20.5))
        if key=="mic_muted":line((4,4),(20,20))
    elif key=="send":
        p.drawPath(_path(((3.6,10.8),(20.5,3.8),(13.4,20.5),(10.5,13.7)),True))
        line((10.5,13.7),(20.5,3.8))
    elif key=="copy":
        rect(8,8,12,12,2.2);line((5,16),(4,16),(4,4),(16,4),(16,5))
    elif key=="check":line((5,12),(10,17),(19,7))
    elif key=="chevron_down":line((6.5,9),(12,14.5),(17.5,9))
    elif key=="chevron_up":line((6.5,15),(12,9.5),(17.5,15))


@lru_cache(maxsize=320)
def _pixmap(key,ink,logical,dpr):
    pixels=round(logical*dpr)
    if key=="brand":
        # One device-independent identity: decode the same local multires ICO
        # used by the launcher, actual window and tray. It includes optical
        # correction at tiny sizes, so the two expressions remain distinct.
        root=Path(__file__).resolve().parents[1]
        pix=QIcon(str(root/"jarvis.ico")).pixmap(QSize(pixels,pixels))
        if pix.isNull():pix=QPixmap(str(root/"assets"/"jarvis_icon.png"))
        if not pix.isNull():
            if pix.size()!=QSize(pixels,pixels):
                pix=pix.scaled(pixels,pixels,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
            pix.setDevicePixelRatio(dpr)
            return pix
    pix=QPixmap(pixels,pixels)
    pix.fill(Qt.GlobalColor.transparent)
    painter=QPainter(pix);painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
    painter.scale(pixels/24.,pixels/24.)
    pen=QPen(QColor(ink),1.75 if key!="brand" else 1.65)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap);pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen);painter.setBrush(Qt.BrushStyle.NoBrush)
    _shape(painter,key);painter.end()
    pix.setDevicePixelRatio(dpr)
    return pix


def icon_palette(role):
    """Ink for the exact Liquid Lens role and native QIcon mode/state."""
    if role=="copy":
        r=qt_colors.glass_role
        return (r("muted"),r("ink"),r("ink"),r("ink"),r("disabled"))
    p=qt_colors.premium_control_palette("liquid")
    if role=="nav":normal,hover,on,on_hover="nav","hover","selected","selected_hover"
    elif role=="send":normal,hover,on,on_hover="primary","primary_hover","primary","primary_hover"
    elif role=="mic_muted":normal,hover,on,on_hover="muted","muted_hover","muted","muted_hover"
    else:normal,hover,on,on_hover="normal","hover","selected","selected_hover"
    return (p[normal]["ink"],p[hover]["ink"],p[on]["ink"],p[on_hover]["ink"],p["disabled"]["ink"])


@lru_cache(maxsize=96)
def _icon(key,logical,inks):
    normal,hover,on,on_hover,disabled=inks
    result=QIcon()
    M=QIcon.Mode;S=QIcon.State
    for dpr in (1.,2.):
        for mode,state,color in ((M.Normal,S.Off,normal),(M.Active,S.Off,hover),
            (M.Normal,S.On,on),(M.Active,S.On,on_hover),(M.Selected,S.Off,hover),(M.Selected,S.On,on),
            (M.Disabled,S.Off,disabled),(M.Disabled,S.On,disabled)):
            result.addPixmap(_pixmap(key,color,logical,dpr),mode,state)
    return result


def vector_icon(key,role="nav",size=22):
    if key not in GLYPH_KEYS:raise ValueError("Unknown JARVIS icon key")
    if QGuiApplication.instance() is None:return QIcon()
    return QIcon(_icon(key,int(size),icon_palette(role)))


def apply_nav_icon(button,key,title,compact):
    # Visible desktop title and existing tooltip/accessibility are preserved.
    button.setText("" if compact else title)
    button.setIcon(vector_icon(key,"nav",22) if compact else QIcon())
    button.setIconSize(QSize(22,22))


def apply_brand_icon(label):
    if QGuiApplication.instance() is None:return
    label.setText("")
    label.setPixmap(_pixmap("brand","petal",28,2.))
    label.setFixedSize(28,28)
    label.setAccessibleName("JARVIS")


def apply_mic_icon(button,muted=False):
    key="mic_muted" if muted else "mic"
    button.setText("");button.setIcon(vector_icon(key,key,22));button.setIconSize(QSize(22,22))
    state="\u041c\u0438\u043a\u0440\u043e\u0444\u043e\u043d \u0432\u044b\u043a\u043b\u044e\u0447\u0451\u043d" if muted else "\u041c\u0438\u043a\u0440\u043e\u0444\u043e\u043d \u0432\u043a\u043b\u044e\u0447\u0451\u043d"
    button.setAccessibleDescription(state)


def apply_send_icon(button,icon_only=False):
    caption="\u041e\u0442\u043f\u0440\u0430\u0432\u0438\u0442\u044c"
    button.setText("" if icon_only else caption)
    size=22 if icon_only else 16
    button.setIcon(vector_icon("send","send",size));button.setIconSize(QSize(size,size))
    button.setAccessibleName(caption)
    if icon_only:button.setToolTip(caption+" (Enter)")


def apply_system_icon(button,expanded=False):
    button.setText("\u0421\u0438\u0441\u0442\u0435\u043c\u0430")
    button.setIcon(vector_icon("chevron_up" if expanded else "chevron_down","pill",15))
    button.setIconSize(QSize(15,15));button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

