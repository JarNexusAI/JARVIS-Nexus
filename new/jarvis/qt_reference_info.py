"""Page-local native widgets for the approved settings/information reference."""
from __future__ import annotations
import os
from functools import lru_cache
from PySide6.QtCore import Qt,QRectF,QPointF,QPoint,QSize,QEvent,QObject,QTimer
from PySide6.QtGui import QColor,QPainter,QPen,QLinearGradient,QRadialGradient,QPixmap,QIcon
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget,QPushButton,QHBoxLayout,QVBoxLayout,QBoxLayout,QLabel,QSizePolicy
from . import qt_colors

# Sanitized static path/rect/circle elements extracted from the approved local HTML.
ICONS={'terminal': '<path d="m5 7 5 5-5 5m8 0h6"/>', 'workflow': '<rect x="3" y="4" width="6" height="6" rx="1"/><rect x="15" y="14" width="6" height="6" rx="1"/><path d="M6 10v7h9"/>', 'bolt': '<path d="m13 2-9 12h7l-1 8 10-12h-7z"/>', 'wave': '<path d="M2 12h5l2-6 4 12 2-6h7"/>', 'sliders': '<path d="M3 6h18M3 12h18M3 18h18M9 4v4m7 2v4m-8 2v4"/>', 'help': '<path d="M8 8a4 4 0 1 1 6 3.5c-1.3.7-2 1.5-2 3m0 4h.01"/>', 'replay': '<path d="M4 4v5h5M4.5 9a8 8 0 1 1-.4 6"/>', 'plus': '<path d="M12 5v14M5 12h14"/>', 'moon': '<path d="M20 15A8.5 8.5 0 0 1 9 4a8.5 8.5 0 1 0 11 11z"/>', 'panel': '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M15 5v14"/>', 'folder': '<path d="M3 8V6h7l2 2h9v11H3z"/>', 'save': '<path d="M5 4h12l3 3v13H4V4zm3 0v5h8V4M8 20v-6h8v6"/>', 'play': '<path d="m8 5 11 7-11 7z"/>', 'copy': '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 4H6a2 2 0 0 0-2 2v10"/>', 'window': '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 9h18"/>', 'volume': '<path d="M4 9h4l4-4v14l-4-4H4zm11 0a4 4 0 0 1 0 6m2-9a8 8 0 0 1 0 12"/>', 'clock': '<circle cx="12" cy="12" r="8"/><path d="M12 7v5l3 2"/>', 'check': '<path d="m5 12 4 4L19 6"/>', 'person': '<path d="M4 21a8 8 0 0 1 16 0M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0"/>'}

def _role(key):return qt_colors.glass_role(key)

@lru_cache(maxsize=192)
def glyph(key,color):
    data=f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{ICONS[key]}</svg>'
    return QSvgRenderer(data.encode())

@lru_cache(maxsize=256)
def _icon(key,color,size):
    result=QIcon()
    for dpr in (1.,2.):
        px=round(size*dpr);im=QPixmap(px,px);im.fill(Qt.GlobalColor.transparent)
        p=QPainter(im);glyph(key,color).render(p,QRectF(0,0,px,px));p.end()
        im.setDevicePixelRatio(dpr);result.addPixmap(im)
    return result

def workspace_tokens():
    # Exact constructor palette for its three approved themes. Borrow the
    # existing immutable tokens; custom themes retain their semantic roles.
    from .qt_workflow_workspace import DARK,LIGHT,NEXUS
    key=getattr(qt_colors,"_active_key","b_dark")
    if key in ("b_dark","b_light","nexus"):
        return {"b_dark":DARK,"b_light":LIGHT,"nexus":NEXUS}[key]
    return {**DARK,"glass":_role("card_bottom"),"stroke":_role("edge"),
            "rule":_role("edge"),"field":_role("field"),"active":_role("raised_top"),
            "hover":_role("raised_top"),"selected":_role("selected_bottom"),
            "accent":_role("accent"),"text":_role("ink"),
            "primary":_role("primary_top"),"primary_text":_role("primary_ink"),
            "canvas":_role("field"),"disabled":_role("disabled")}


def _color(value):
    if value.startswith("rgba("):
        return QColor(*map(int,value[5:-1].split(",")))
    return QColor(value)


def primary_colors():
    c=workspace_tokens()
    return c["primary"],c["primary"],c["primary_text"]


class ReferenceSurface(QWidget):
    """One constructor-style glass workspace, with native transparent panes."""
    def __init__(self):
        super().__init__();self.setObjectName("referenceSurface")
        self.setMinimumWidth(0);self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        self.divisions=[];self.grid=None
    def divide(self,widget,orientation="h",peer=None):
        self.divisions.append((widget,orientation,peer))
    def paintEvent(self,event):
        c=workspace_tokens();p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect=QRectF(self.rect()).adjusted(.5,.5,-.5,-.5)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(_color(c["glass"]));p.drawRoundedRect(rect,19,19)
        p.setPen(QPen(_color(c["rule"]),1));p.setRenderHint(QPainter.RenderHint.Antialiasing,False)
        def geometry(w):
            pos=w.mapTo(self,QPoint(0,0));return QRectF(pos.x(),pos.y(),w.width(),w.height())
        for w,axis,peer in self.divisions:
            if not w.isVisibleTo(self):continue
            r=geometry(w)
            if peer is not None:
                if not peer.isVisibleTo(self):continue
                a=geometry(peer);axis="v" if r.left()>a.left()+2 else "h"
            if axis=="v":p.drawLine(QPointF(r.left(),r.top()+1),QPointF(r.left(),r.bottom()-1))
            else:p.drawLine(QPointF(max(1.,r.left()),r.top()),QPointF(min(rect.right()-1,r.right()-1),r.top()))
        if self.grid is not None:
            for i in range(self.grid.count()):
                item=self.grid.itemAt(i);w=item.widget()
                if w is None or not w.isVisibleTo(self):continue
                row,col,_,_=self.grid.getItemPosition(i);r=geometry(w)
                if row:p.drawLine(QPointF(r.left(),r.top()),QPointF(r.right(),r.top()))
                if col:p.drawLine(QPointF(r.left(),r.top()),QPointF(r.left(),r.bottom()))
        p.end()


@lru_cache(maxsize=128)
def _tile_icon(key,color,background,border,size):
    result=QIcon()
    for dpr in (1.,2.):
        px=round(size*dpr);im=QPixmap(px,px);im.fill(Qt.GlobalColor.transparent)
        p=QPainter(im);p.setRenderHint(QPainter.RenderHint.Antialiasing);p.scale(dpr,dpr)
        rect=QRectF(.5,.5,size-1,size-1)
        p.setPen(QPen(QColor(border),1));p.setBrush(QColor(background));p.drawRoundedRect(rect,7,7)
        pad=5;glyph(key,color).render(p,QRectF(pad,pad,size-2*pad,size-2*pad));p.end()
        im.setDevicePixelRatio(dpr);result.addPixmap(im)
    return result


class Glyph(QWidget):
    def __init__(self,key,size=16):
        super().__init__();self.key=key;self.setFixedSize(size,size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    def paintEvent(self,event):
        p=QPainter(self);glyph(self.key,_role("accent")).render(p,QRectF(self.rect()));p.end()

class Decoration(QObject):
    def __init__(self,widget,key=None,tile=False,spot=False,panel=False,catalog_list=False):
        super().__init__(widget);self.widget=widget;self.key=key;self.tile=tile;self.spot=spot;self.panel=panel;self.catalog_list=catalog_list;self._last=None;self._base_style=widget.styleSheet()
        # Parent-owned, coalesced refresh, outside Qt's style traversal.
        self._refresh_timer=QTimer(self);self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.refresh)
        widget.installEventFilter(self);self.refresh()
    def eventFilter(self,obj,event):
        if event.type() in (QEvent.Type.StyleChange,QEvent.Type.PaletteChange,QEvent.Type.Show):
            if not self._refresh_timer.isActive():self._refresh_timer.start(0)
        return False
    def refresh(self):
        w=self.widget
        values=tuple(_role(k) for k in ("accent","edge","field","selected_top","selected_bottom","card_top","card_bottom","raised_top","ink","focus","disabled"))+tuple(primary_colors())+(w.property("referenceCompact") is True,)
        if values==self._last:return
        self._last=values
        accent,edge,field,selected_top,selected_bottom,card_top,card_bottom,raised,ink,focus,disabled,p1,p2,pink,compact=values
        def rgba(color,alpha):
            q=QColor(color);return f"rgba({q.red()},{q.green()},{q.blue()},{alpha})"
        primary=w.property("referencePrimary") is True
        if self.key:
            if self.tile:
                w.setIcon(_tile_icon(self.key,accent,raised,edge,24));w.setIconSize(QSize(24,24))
            else:
                w.setIcon(_icon(self.key,pink if primary else accent,16));w.setIconSize(QSize(16,16))
        if primary:
            w.setStyleSheet(qt_colors.flat_button_rims(f"""
              QPushButton[referencePrimary="true"]{{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {p1},stop:1 {p2});color:{pink};font-weight:650;border:1px solid {p2};border-radius:10px;padding:{2 if compact else 4}px 10px;min-height:{26 if compact else 30}px;}}
              QPushButton[referencePrimary="true"]:hover{{border:1px solid {pink};}}
              QPushButton[referencePrimary="true"]:pressed{{background:{p2};}}
              QPushButton[referencePrimary="true"]:focus{{border:2px solid {pink};}}
              QPushButton[referencePrimary="true"]:disabled{{background:{field};color:{disabled};border:1px solid {edge};}}
            """))
        if self.tile:
            c=workspace_tokens()
            w.setStyleSheet(f'''
                QCheckBox#activityPill{{background:{c["field"]};border:1px solid transparent;border-radius:12px;padding:5px 9px;spacing:7px;min-height:{20 if compact else 33}px;color:{c["text"]};}}
                QCheckBox#activityPill:checked{{background:{c["selected"]};}}
                QCheckBox#activityPill:focus{{border:1px solid {focus};}}
            ''')
        elif self.catalog_list:
            c=workspace_tokens()
            w.setStyleSheet(f"""
                QListWidget{{background:{c["canvas"]};color:{c["text"]};border:1px solid {c["stroke"]};border-radius:12px;padding:4px;}}
                QListWidget:!focus{{border-color:transparent;}}
                QListWidget::item{{border:0;padding:6px 8px;border-radius:8px;}}
                QListWidget::item:selected{{background:{c["selected"]};color:{c["text"]};border:0;}}
                QListWidget::item:hover:!selected{{background:{c["hover"]};}}
            """)
        elif self.spot or self.panel:
            w.setStyleSheet("QWidget#card{background:transparent;border:none;border-radius:0px;}")
        elif self.key and not primary and isinstance(w,QPushButton):
            c=workspace_tokens()
            compact_qss=("min-height:26px;max-height:34px;padding-top:0;padding-bottom:0;" if compact else "")
            if w.property("segment") is True:
                # Match approved native glass capsule: inactive labels remain
                # quiet, the actual selected segment has a distinct outline.
                style=f"""
                    QPushButton[segment=true]{{background:transparent;border:1px solid transparent;border-radius:9px;color:{ink};padding:0 8px;}}
                    QPushButton[segment=true]:hover{{background:{c["hover"]};border-color:transparent;}}
                    QPushButton[segment=true]:checked,QPushButton#accent[segment=true]:checked{{background:{c["active"]};border-color:transparent;color:{c["text"]};font-weight:600;}}
                    QPushButton[segment=true]:focus{{border-color:{focus};}}
                    QPushButton[segment=true]:disabled{{color:{disabled};background:{field};border-color:{edge};}}
                """
                if compact:style+="QPushButton[segment=true][referenceCompact=true]{min-height:24px;max-height:30px;padding:0 6px;}"
            else:
                style=f"""
                    QPushButton{{background:{c["field"]};border:1px solid transparent;border-radius:8px;color:{c["text"]};padding:0 9px;{compact_qss}}}
                    QPushButton:hover{{background:{c["hover"]};border-color:transparent;}}
                    QPushButton:pressed{{background:{c["active"]};}}
                    QPushButton:focus{{border-color:{focus};}}
                    QPushButton:disabled{{color:{disabled};background:{field};border-color:{edge};}}
                """
            # A local font declaration alone is valid Qt shorthand, but
            # cannot be concatenated with selector blocks without wrapping it.
            base=self._base_style
            if base.strip() and "{" not in base:base="QPushButton{"+base+"}"
            w.setStyleSheet(qt_colors.flat_button_rims(base+style))

def decorate(widget,key=None,*,tile=False,spot=False,panel=False,catalog_list=False):
    obj=Decoration(widget,key,tile,spot,panel,catalog_list);widget._reference_decoration=obj
    return widget

def add_header(layout,key):
    """Insert icon beside the existing first title label; preserve label itself."""
    item=layout.itemAt(0);title=item.widget() if item else None
    if not isinstance(title,QLabel):
        header=item.layout() if item else None
        if header is not None:header.insertWidget(0,Glyph(key),0)
        return
    layout.takeAt(0)
    row=QHBoxLayout();row.setSpacing(7);row.addWidget(Glyph(key),0);row.addWidget(title,1)
    layout.insertLayout(0,row)

def compact_control(widget,compact):
    """Scoped responsive height; restore exact original dimensions/QSS on return."""
    if isinstance(widget,ThemeTile):return
    saved=getattr(widget,"_reference_size_restore",None)
    if saved is None:
        saved=(widget.minimumHeight(),widget.maximumHeight(),widget.styleSheet())
        widget._reference_size_restore=saved
    changed=widget.property("referenceCompact") is not compact
    if changed:
        widget.setProperty("referenceCompact",compact)
        binding=getattr(widget,"_reference_decoration",None)
        if binding:binding.refresh()
        else:
            widget.setStyleSheet(saved[2]+(
                "QPushButton,QComboBox,QLineEdit{min-height:26px;max-height:34px;padding-top:0;padding-bottom:0;border-radius:9px;}"
                if compact else ""))
    # Inherited theme polish can reapply a larger height even if mode stayed
    # compact. Reassert exact geometry without resetting styles or signals.
    segment=widget.property("segment") is True
    # Both desktop and compact reference use the constructor's small
    # document controls; keep slightly more height for editable fields.
    target_min,target_max=(28,30) if segment else (30,34)
    if widget.maximumHeight()!=target_max:widget.setMaximumHeight(target_max)
    if widget.minimumHeight()!=target_min:widget.setMinimumHeight(target_min)


class ReferenceToolbar(QWidget):
    def __init__(self):
        super().__init__();self.setObjectName("referenceToolbar");self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        self.row=QBoxLayout(QBoxLayout.Direction.LeftToRight,self)
        self.row.setContentsMargins(8,6,8,6);self.row.setSpacing(6)
        self.group=QWidget();self.group.setObjectName("segmentCapsule");self.group.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.group.setMinimumWidth(0);self.group.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
        self.tabs=QHBoxLayout(self.group);self.tabs.setContentsMargins(0,0,0,0);self.tabs.setSpacing(4)
        self.row.addWidget(self.group,0,Qt.AlignmentFlag.AlignLeft);self.row.addStretch(1)
        self.actions=QWidget();self.actions.setObjectName("referenceActions");self.actions.setMinimumWidth(0)
        self.actions.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground,True)
        self.actions.setStyleSheet("QWidget#referenceActions{background:transparent;border:none;}")
        self.action_row=QHBoxLayout(self.actions);self.action_row.setContentsMargins(0,0,0,0);self.action_row.setSpacing(6)
        self.row.addWidget(self.actions,0,Qt.AlignmentFlag.AlignRight)
        self._capsule_palette=None
        self._capsule_timer=QTimer(self);self._capsule_timer.setSingleShot(True)
        self._capsule_timer.timeout.connect(self._sync_capsule)
        self._sync_capsule()
    def _sync_capsule(self):
        colors=(_role("raised_top"),_role("edge"))
        if colors==self._capsule_palette:return
        self._capsule_palette=colors
        self.group.setStyleSheet("QWidget#segmentCapsule{background:transparent;border:none;border-radius:0;}")
        self.update()
    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange,QEvent.Type.PaletteChange) and hasattr(self,"_capsule_timer"):
            if not self._capsule_timer.isActive():self._capsule_timer.start(0)
    def showEvent(self,event):
        super().showEvent(event);self._sync_capsule();self.sync_direction()
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect=QRectF(self.rect()).adjusted(.5,.5,-.5,-.5)
        c=workspace_tokens()
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(_color(c["glass"]));p.drawRoundedRect(rect,19,19)
        if self.actions.isVisible() and self.row.direction()==QBoxLayout.Direction.LeftToRight and any(b.isVisibleTo(self) for b in self.actions.findChildren(QPushButton)):
            x=self.actions.x()-5;p.setPen(QPen(_color(c["rule"]),1));p.drawLine(QPointF(x,8),QPointF(x,self.height()-8))
        p.end()
    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.sync_direction()
    def sync_direction(self):
        # Keep small action groups (e.g. the About version badge) inline
        # until their measured content actually needs a second row.
        margins=self.row.contentsMargins()
        required=self.group.sizeHint().width()+self.actions.sizeHint().width()+margins.left()+margins.right()+2*self.row.spacing()
        direction=QBoxLayout.Direction.TopToBottom if not self.actions.isHidden() and self.width()<required else QBoxLayout.Direction.LeftToRight
        if self.row.direction()!=direction:self.row.setDirection(direction)

class ThemeTile(QPushButton):
    def __init__(self,key,text,current,choose):
        super().__init__(text);self.key=key;self.current=current
        self.setAccessibleName(text);self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed);self.setMinimumWidth(0)
        self.setFixedHeight(88);self.clicked.connect(lambda:choose(key))
    def paintEvent(self,event):
        c=qt_colors.B[self.key];chosen=self.current()==self.key
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r=QRectF(self.rect()).adjusted(1,1,-1,-1)
        g=QRadialGradient(QPointF(r.right()-r.width()*.25,r.top()),r.width()*.85)
        g.setColorAt(0,QColor(c[2]));g.setColorAt(1,QColor(c[0]))
        # The check glyph still identifies the selection. Keep a rim only for keyboard focus.
        p.setPen(QPen(QColor(c[6]),2) if self.hasFocus() else Qt.PenStyle.NoPen);p.setBrush(g);p.drawRoundedRect(r,12,12)
        glyph("check" if chosen else "moon",c[6]).render(p,QRectF(r.center().x()-8,r.center().y()-20,16,16))
        p.setPen(QColor(c[4]));p.drawText(r.adjusted(4,20,-4,-4),Qt.AlignmentFlag.AlignCenter,self.text());p.end()

class LiveSignal(QWidget):
    """Only the already-produced microphone bands; no audio capture or fake data."""
    def __init__(self,ui):
        super().__init__();self.ui=ui;self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Уровень сигнала микрофона")
        self.timer=QTimer(self);self.timer.setInterval(100);self.timer.timeout.connect(self._tick)
    def showEvent(self,event):
        super().showEvent(event)
        if os.environ.get("JARVIS_QT_NO_RENDER")!="1":self.timer.start()
    def hideEvent(self,event):self.timer.stop();super().hideEvent(event)
    def _tick(self):
        if self.isVisible() and not self.ui.window.isMinimized():self.update()
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r=QRectF(self.rect()).adjusted(.5,.5,-.5,-.5)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor(_role("field")));p.drawRoundedRect(r,12,12)
        bands=[] if self.ui.off else list(getattr(self.ui,"bands",[]))[:24]
        center=r.center().y();step=(r.width()-24)/max(1,len(bands))
        p.setPen(QPen(QColor(_role("accent")),2,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
        for i,v in enumerate(bands):
            try:val=max(0.,min(1.,float(v)))
            except (ValueError,TypeError):val=0.
            h=max(1.,val*(r.height()-12)/2);x=r.left()+12+step*(i+.5)
            p.drawLine(QPointF(x,center-h),QPointF(x,center+h))
        p.end()
