"""Static accessible previews, no animation timer or extra renderer work outside settings."""
from PySide6.QtCore import Qt,QRectF
from PySide6.QtGui import QColor,QPainter,QPen,QFont
from PySide6.QtWidgets import QWidget,QPushButton,QSizePolicy
from .qt_minimal_core import CharacterCoreRenderer
from . import qt_colors

def _draw(p,renderer,kind,ui,size,x,y):
    key=ui.preview_theme
    family="light" if key=="b_light" else "blue" if key=="nexus" else "dark"
    p.save()
    try:
        p.translate(x,y)
        renderer.draw(p,size,size,p.device().devicePixelRatioF(),family,
            qt_colors.glass_role("shine"),qt_colors.glass_role("focus"),
            "idle",0.,0.,True,False,"off",False,mascot=kind)
    finally:p.restore()

class MascotPreview(QWidget):
    def __init__(self,ui):
        super().__init__();self.ui=ui;self.renderer=CharacterCoreRenderer()
        self.setFixedHeight(116);self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            size=min(116,self.width(),self.height())
            if size>0:_draw(p,self.renderer,self.ui.mascot_id,self.ui,size,(self.width()-size)/2,(self.height()-size)/2)
        finally:p.end()

class MascotTile(QPushButton):
    def __init__(self,key,title,ui):
        super().__init__(title);self.key=key;self.ui=ui;self.renderer=CharacterCoreRenderer()
        self.setAccessibleName(title);self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setCheckable(True)
        self.setFixedHeight(84);self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        self.clicked.connect(lambda _:self.choose())
        self.refresh()
    def choose(self):
        self.ui.set_mascot(self.key)
        self.refresh()
    def refresh(self):
        self.setChecked(self.ui.mascot_id==self.key);self.update()
    def paintEvent(self,event):
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing,True)
            r=QRectF(self.rect()).adjusted(1,1,-1,-1)
            selected=self.ui.mascot_id==self.key
            p.setPen(QPen(QColor("#f4f5fb"),1.5) if selected else Qt.PenStyle.NoPen)
            p.setBrush(QColor(qt_colors.glass_role("card_top")))
            p.drawRoundedRect(r,12,12)
            size=max(12,min(62,self.width()-6,self.height()-21))
            _draw(p,self.renderer,self.key,self.ui,size,(self.width()-size)/2,2)
            p.setPen(QColor(qt_colors.glass_role("ink")))
            font=QFont(self.font());font.setPointSizeF(9);p.setFont(font)
            title=p.fontMetrics().elidedText(self.text(),Qt.TextElideMode.ElideRight,max(0,self.width()-8))
            p.drawText(QRectF(4,self.height()-21,self.width()-8,18),Qt.AlignmentFlag.AlignCenter,title)
            if self.hasFocus():
                p.setPen(QPen(QColor(qt_colors.glass_role("focus")),2))
                p.drawLine(int(self.width()/2-9),self.height()-3,int(self.width()/2+9),self.height()-3)
        finally:p.end()
