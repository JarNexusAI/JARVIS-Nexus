"""Compact page sections retain the original controls, callbacks and state."""
from PySide6.QtWidgets import (QWidget,QHBoxLayout,QVBoxLayout,QBoxLayout,QPushButton,QLabel,
    QCheckBox,QAbstractButton,QPlainTextEdit,QTextEdit,QComboBox,QLineEdit,QFrame,
    QStackedWidget,QSizePolicy,QButtonGroup,QScrollArea)
from PySide6.QtCore import Qt,QTimer,QSize,QEvent,QPointF,QRectF
from PySide6.QtGui import QColor,QPixmap,QPainter,QPen,QIcon

def switches(layout,groups,at=0):
    bar=QWidget();bar.setObjectName("flatSwitch");bar.setStyleSheet("QWidget#flatSwitch{background:transparent;border:0;}")
    row=QHBoxLayout(bar);row.setContentsMargins(0,0,0,0);row.setSpacing(4)
    buttons=[]
    def select(which):
        for i,(_,items) in enumerate(groups):
            buttons[i].setChecked(i==which)
            for widget in items:widget.setVisible(i==which)
    for i,(title,_) in enumerate(groups):
        b=QPushButton(title);b.setCheckable(True);b.clicked.connect(lambda _,j=i:select(j))
        buttons.append(b);row.addWidget(b)
    layout.insertWidget(at,bar)
    select(0)
    return select

def child(layout,index):return layout.itemAt(index).widget()

def _reference_icon(kind,ink):
    pix=QPixmap(18,18);pix.fill(Qt.GlobalColor.transparent)
    p=QPainter(pix);p.setRenderHint(QPainter.RenderHint.Antialiasing);pen=QPen(QColor(ink),1.35)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap);pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin);p.setPen(pen)
    def line(a,b):p.drawLine(QPointF(*a),QPointF(*b))
    if kind in ("clock","alarm"):
        p.drawEllipse(QRectF(3.5,3.5,11,11));line((9,6),(9,9));line((9,9),(11.5,10.5))
        if kind=="alarm":line((2,4),(4,2));line((14,2),(16,4))
    elif kind=="rule":
        p.drawRoundedRect(QRectF(2.5,3,4,4),.8,.8);p.drawRoundedRect(QRectF(11.5,11,4,4),.8,.8);line((6.5,5),(9,5));line((9,5),(9,13));line((9,13),(11.5,13))
    elif kind=="refresh":
        p.drawArc(QRectF(3,3,12,12),40*16,285*16);line((13.5,2.5),(14.5,7));line((14.5,7),(10.5,5.5))
    elif kind=="plus":
        line((9,4),(9,14));line((4,9),(14,9))
    elif kind=="copy":
        p.drawRoundedRect(QRectF(6,6,9,9),1,1);line((3,12),(3,3));line((3,3),(12,3))
    elif kind=="wave":
        for a,b in zip(((2,9),(5,9),(7,5),(10,13),(12,8)),((5,9),(7,5),(10,13),(12,8),(16,8))):line(a,b)
    else:
        p.drawRoundedRect(QRectF(2.5,3.5,13,11),1.2,1.2);line((7,4),(7,14))
    p.end();return pix


def reference_short_height(widget):
    parent=widget.parentWidget()
    while parent is not None:
        if isinstance(parent,QScrollArea):
            return parent.viewport().height()<435
        parent=parent.parentWidget()
    return widget.height()<350


class ReferenceDivider(QWidget):
    """A passive semantic hairline, following the layout direction."""
    def __init__(self,vertical=False,parent=None):
        super().__init__(parent);self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.orient(vertical)
    def orient(self,vertical):
        if getattr(self,"vertical",None)==bool(vertical):return
        self.vertical=bool(vertical)
        self.setMinimumSize(1,1);self.setMaximumSize(16777215 if not vertical else 1,16777215 if vertical else 1)
        self.setSizePolicy(QSizePolicy.Policy.Fixed if vertical else QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding if vertical else QSizePolicy.Policy.Fixed)
        self.updateGeometry();self.update()
    def paintEvent(self,event):
        from . import qt_colors
        p=QPainter(self);edge=QColor(qt_colors.glass_role("edge"));edge.setAlpha(85)
        p.fillRect(self.rect(),edge)


class ReferenceToolbar(QWidget):
    """One responsive glass block, with real tabs and actions."""
    def __init__(self,tabs,actions,parent=None):
        super().__init__(parent);self.setObjectName("card");self.setProperty("referenceToolbar",True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground);self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Maximum)
        self.row=QBoxLayout(QBoxLayout.Direction.LeftToRight,self);self.row.setContentsMargins(8,6,8,6);self.row.setSpacing(8)
        self.row.addWidget(tabs,0,Qt.AlignmentFlag.AlignLeft);self.row.addStretch(1);self.row.addWidget(actions,0,Qt.AlignmentFlag.AlignRight)
        self._palette_signature=None
        # A parent stylesheet can still be polishing this subtree. Defer
        # our local QSS/icon refresh out of that synchronous style event.
        self._palette_timer=QTimer(self);self._palette_timer.setSingleShot(True)
        self._palette_timer.timeout.connect(self.sync_reference_palette)
    def constructor_style(self):
        """Opt-in for Planning and Diagnostics, not Settings/About."""
        if hasattr(self,"_constructor_divider"):return
        self.setProperty("constructorBody",True)
        self.row.setContentsMargins(8,3,8,3);self.row.setSpacing(6)
        for button in self.findChildren(QPushButton):button.setMinimumHeight(32)
        for i in (0,2):
            child=self.row.itemAt(i).widget()
            if child is not None:
                child.setObjectName("profileField")
                if child.layout():child.layout().setContentsMargins(0,0,0,0)
                child.style().unpolish(child);child.style().polish(child)
        self._constructor_divider=ReferenceDivider(True)
        self.row.insertWidget(2,self._constructor_divider,0)
    def sync_reference_palette(self,force=False):
        from . import qt_colors
        roles=qt_colors.glass_role
        a,b=roles("graph_primary"),roles("graph_secondary")
        # Brighten the semantic accent pair to a contrast-safe primary fill.
        ink="#101827"
        def bright(value):
            c=QColor(value)
            for step in range(5 if qt_colors.contrast(ink,value)<4.5 else 3,11):
                ratio=step/10
                candidate=QColor(round(c.red()+(255-c.red())*ratio),round(c.green()+(255-c.green())*ratio),round(c.blue()+(255-c.blue())*ratio)).name()
                if qt_colors.contrast(ink,candidate)>=4.5:return candidate
            return "#f0f6ff"
        top,bottom=bright(b),bright(a);edge=roles("edge");disabled=roles("raised_bottom");quiet=roles("disabled")
        signature=(a,b,top,bottom,edge,disabled,quiet)
        if not force and signature==self._palette_signature:return
        self._palette_signature=signature
        sheet=f'QPushButton[referencePrimary="true"]{{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {top},stop:1 {bottom});color:{ink};border:1px solid {a};font-weight:600;}}'
        sheet+=f'QPushButton[referencePrimary="true"]:hover,QPushButton[referencePrimary="true"]:focus{{border:1px solid {b};}}'
        sheet+=f'QPushButton[referencePrimary="true"]:pressed{{background:{bottom};color:{ink};}}'
        sheet+=f'QPushButton[referencePrimary="true"]:disabled{{background:{disabled};color:{quiet};border:1px solid {edge};}}'
        sheet=qt_colors.flat_button_rims(sheet)
        if self.styleSheet()!=sheet:self.setStyleSheet(sheet)
        for button in self.findChildren(QPushButton):
            kind=button.property("referenceIcon")
            if not kind:continue
            color=ink if button.property("referencePrimary") else a
            icon=QIcon();icon.addPixmap(_reference_icon(kind,color));icon.addPixmap(_reference_icon(kind,quiet),QIcon.Mode.Disabled)
            button.setIcon(icon);button.setIconSize(QSize(16,16))
    def showEvent(self,event):
        super().showEvent(event);self.sync_reference_palette(True)
    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange,QEvent.Type.PaletteChange) and hasattr(self,"_palette_timer"):
            if not self._palette_timer.isActive():self._palette_timer.start(0)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        width=event.size().width()
        direction=QBoxLayout.Direction.LeftToRight if width>=540 else QBoxLayout.Direction.TopToBottom
        if self.row.direction()!=direction:self.row.setDirection(direction)
        if hasattr(self,"_constructor_divider"):
            self._constructor_divider.setVisible(direction==QBoxLayout.Direction.LeftToRight)
            self.setMaximumHeight(48 if direction==QBoxLayout.Direction.LeftToRight else 95)
    def minimumSizeHint(self):
        size=super().minimumSizeHint();size.setWidth(0);return size


class _DiagnosticsStack(QStackedWidget):
    """Only the selected panel determines geometry, never the hidden report."""
    def sizeHint(self):
        current=self.currentWidget();size=current.sizeHint() if current else QSize(0,0)
        size.setWidth(0);return size
    def minimumSizeHint(self):
        current=self.currentWidget();size=current.minimumSizeHint() if current else QSize(0,0)
        size.setWidth(0);return size


def _setup_diagnostics(ui,layout):
    """Reparent the existing controls into persistent top-aligned sections."""
    state=ui.resource_panel;report=ui.diagnostic_panel
    layout.removeWidget(state);layout.removeWidget(report)
    header=QWidget();header.setObjectName("profileField");header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    header.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Maximum)
    header.setMinimumWidth(0)
    box=QVBoxLayout(header);box.setContentsMargins(0,0,0,2);box.setSpacing(5)
    title=QLabel("Диагностика");title.setObjectName("sectionTitle");title.setStyleSheet('font-family:"Inter";font-size:16px;font-weight:700;')
    hint=QLabel("Состояние JARVIS и подробный диагностический отчёт.");hint.setObjectName("sectionCaption");hint.setWordWrap(True);hint.setMinimumWidth(0)
    box.addWidget(title);title.setToolTip(hint.text());title.setAccessibleDescription(hint.text());hint.hide()
    menu=QWidget();menu.setObjectName("segmentCapsule");menu.setMinimumWidth(0)
    menu.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Fixed)
    row=QHBoxLayout(menu);row.setContentsMargins(3,3,3,3);row.setSpacing(4)
    group=QButtonGroup(menu);group.setExclusive(True);buttons=[]
    for index,text in enumerate(("Состояние","Отчёт")):
        button=QPushButton(text);button.setObjectName("pill");button.setProperty("segment",True)
        button.setCheckable(True);button.setAccessibleName(text);button.setToolTip(text);button.setProperty("referenceIcon",("wave","panel")[index])
        button.setMinimumHeight(36);button.setMinimumWidth(0)
        button.setStyleSheet('font-family:"Inter";font-size:13px;')
        group.addButton(button,index);row.addWidget(button,1);buttons.append(button)
    # Compact left-aligned control strip, not two full-page-wide buttons.
    menu.setMaximumWidth(280)
    actions=QWidget();actions.setObjectName("segmentCapsule");ar=QHBoxLayout(actions);ar.setContentsMargins(3,3,3,3);ar.setSpacing(4)
    # Reparent actual existing controls; never duplicate refresh/copy handlers.
    state.header_layout.removeWidget(state.refresh_button);ar.addWidget(state.refresh_button)
    report.toolbar.parentWidget().layout().removeWidget(report.toolbar)
    # The original grid has a 145px per-item breakpoint intended for the
    # full report panel. Here both compact buttons share one toolbar row.
    report.toolbar.min_item_width=125;report.toolbar.setMinimumWidth(288)
    report.toolbar.setMaximumWidth(330);ar.addWidget(report.toolbar)
    state.refresh_button.setProperty("referencePrimary",True);report.refresh_button.setProperty("referencePrimary",True)
    state.refresh_button.setProperty("referenceIcon","refresh");report.refresh_button.setProperty("referenceIcon","refresh");report.copy_button.setProperty("referenceIcon","copy")
    toolbar=ReferenceToolbar(menu,actions);toolbar.constructor_style();box.addWidget(toolbar)
    layout.addWidget(header,0)
    stack=_DiagnosticsStack();stack.setObjectName("profileField");stack.setMinimumWidth(0)
    stack.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Expanding)
    for widget,is_state in ((state,True),(report,False)):
        host=QWidget();host.setObjectName("profileField");host.setMinimumWidth(0)
        host_layout=QVBoxLayout(host);host_layout.setContentsMargins(0,0,0,0);host_layout.setSpacing(0)
        if is_state:
            host_layout.addWidget(widget,1)
        else:host_layout.addWidget(widget,1)
        stack.addWidget(host)
    layout.addWidget(stack,1)
    def select(index):
        if index not in (0,1):return
        stack.setCurrentIndex(index);buttons[index].setChecked(True)
        state.refresh_button.setVisible(index==0);report.toolbar.setVisible(index==1)
        stack.updateGeometry();layout.invalidate();layout.activate()
    group.idClicked.connect(select);select(0)
    ui.diagnostic_tabs=buttons;ui.diagnostic_stack=stack;ui.select_diagnostics=select


def setup(u,idx,page):
    if getattr(page,'_sections_ready',False):return
    page._sections_ready=True
    lay=page.layout()
    if idx==1:
        # Settings owns its semantic tabs at creation, including compact/fallback.
        if not hasattr(u,"select_settings"):
            u.settings_extra.install_navigation(child(lay,0),lay)
    elif idx==2:
        if hasattr(u,"planning_toolbar_host"):u.planning_toolbar_host.constructor_style()
        u.action_stack.setSizePolicy(u.action_stack.sizePolicy().horizontalPolicy(),u.action_stack.sizePolicy().Policy.Ignored)
        u.action_tabs_host.setMaximumWidth(16777215)
        u.action_stack.updateGeometry();lay.invalidate();lay.activate();page.updateGeometry()
    elif idx==5:
        _setup_diagnostics(u,lay)
    for sub in page.findChildren(QWidget):
        if sub.objectName()=='card' and sub.layout() and not sub.property('constructorBody'):
            sub.layout().setContentsMargins(10,8,10,8);sub.layout().setSpacing(5)
        if isinstance(sub,QLabel) and sub.objectName()=='secondary' and sub.wordWrap() and sub.text() and sub.parentWidget().objectName()=='card':
            if sub.text().startswith(('Имя, которым','Цвет','Выберите тему','Реакция JARVIS','Добавление, связи')):sub.hide()
