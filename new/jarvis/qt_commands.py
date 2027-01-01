"""Native Qt editor for legacy named commands; no execution outside the core callback."""
from __future__ import annotations
import copy
from functools import lru_cache
from PySide6.QtCore import Qt, QTimer, QSize, QEvent, QByteArray, QRectF
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout, QGridLayout, QLabel,
    QPushButton, QComboBox, QLineEdit, QListWidget, QListWidgetItem, 
    QMessageBox, QSizePolicy, QAbstractItemView, QStackedWidget,
)
from . import custom, command_aliases, qt_colors
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from shiboken6 import isValid

# Exact small line glyphs extracted from the approved local HTML; no external assets.
_REFERENCE_GLYPHS = {'terminal': '<path d="m5 7 5 5-5 5m8 0h6"/>', 'copy': '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 4H6a2 2 0 0 0-2 2v10"/>', 'folder': '<path d="M3 8V6h7l2 2h9v11H3z"/>', 'save': '<path d="M5 4h12l3 3v13H4V4zm3 0v5h8V4M8 20v-6h8v6"/>', 'play': '<path d="m8 5 11 7-11 7z"/>', 'replay': '<path d="M4 4v5h5M4.5 9a8 8 0 1 1-.4 6"/>', 'plus': '<path d="M12 5v14M5 12h14"/>', 'trash': '<path d="M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13m-7 4v5m4-5v5"/>', 'up': '<path d="M12 20V4M5 11l7-7 7 7"/>', 'down': '<path d="M12 4v16m-7-7 7 7 7-7"/>', 'clock': '<circle cx="12" cy="12" r="8"/><path d="M12 7v5l3 2"/>', 'undo': '<path d="M9 5 4 10l5 5m-5-5h10a5 5 0 0 1 0 10"/>', 'check': '<path d="m5 12 4 4L19 6"/>', 'sliders': '<path d="M3 6h18M3 12h18M3 18h18M9 4v4m7 2v4m-8 2v4"/>'}

@lru_cache(maxsize=96)
def _icon_cached(key,ink,disabled,size):
    icon=QIcon()
    for dpr in (1,2):
        for mode,color in ((QIcon.Mode.Normal,ink),(QIcon.Mode.Disabled,disabled)):
            svg=f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{_REFERENCE_GLYPHS[key]}</svg>'
            pixmap=QPixmap(size*dpr,size*dpr);pixmap.fill(Qt.GlobalColor.transparent);pixmap.setDevicePixelRatio(dpr)
            painter=QPainter(pixmap);QSvgRenderer(QByteArray(svg.encode())).render(painter,QRectF(0,0,size,size));painter.end();icon.addPixmap(pixmap,mode)
    return icon

def _reference_icon(key,size=16,primary=False):
    r=qt_colors.glass_role
    return QIcon(_icon_cached(key,"#13243c" if primary else r("accent"),r("disabled"),size))

def _label(text, name="sectionCaption"):
    w=QLabel(text)
    w.setObjectName(name)
    w.setWordWrap(True)
    w.setMinimumWidth(0)
    return w

def _card(title, description):
    panel=QWidget()
    panel.setObjectName("card")
    panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
    panel.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
    panel.setMinimumWidth(0)
    box=QVBoxLayout(panel)
    box.setContentsMargins(14,14,14,14)
    box.setSpacing(9)
    box.addWidget(_label(title,"sectionTitle"))
    box.addWidget(_label(description))
    return panel,box

def _button(text, fn, role="pill"):
    b=QPushButton(text)
    b.setObjectName(role)
    b.setMinimumHeight(44)
    b.setMinimumWidth(0)
    b.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    b.clicked.connect(fn)
    return b

def _grid_buttons(layout,buttons,columns):
    # Move existing widgets, never recreate them or discard a draft.
    while layout.count():layout.takeAt(0)
    for i,button in enumerate(buttons):
        row,col=divmod(i,columns)
        span=columns-col if i==len(buttons)-1 else 1
        layout.addWidget(button,row,col,1,span)

def _line(placeholder, limit):
    w=QLineEdit()
    w.setPlaceholderText(placeholder)
    w.setAccessibleName(placeholder)
    w.setMaxLength(limit)
    w.setMinimumWidth(0)
    return w

def _combo(label):
    w=QComboBox()
    w.setAccessibleName(label)
    w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    w.setMinimumContentsLength(8)
    w.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    w.setMinimumWidth(0)
    return w

class _SavedProjection(QListWidget):
    """A visible saved-record list; the existing selector remains the sole index model."""
    def __init__(self,selector,open_record,*,alias=False):
        super().__init__();self.selector=selector;self.alias=alias
        self.setObjectName("referenceSavedList")
        self.setAccessibleName("Сохранённые псевдонимы" if alias else "Сохранённые команды")
        self.setMinimumWidth(0);self.setMinimumHeight(100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setTextElideMode(Qt.TextElideMode.ElideNone);self.setWordWrap(True)
        self.setIconSize(QSize(21,21));self.setUniformItemSizes(True)
        self.empty_hint=_label("Пока нет сохранённых записей. Создайте новую.","secondary")
        self.empty_hint.setParent(self.viewport());self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,True);self.empty_hint.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.currentRowChanged.connect(self._choose)
        selector.currentIndexChanged.connect(self._sync)
        self.itemDoubleClicked.connect(lambda *_:open_record())
        self._sync()

    def _choose(self,index):
        if index!=self.selector.currentIndex():self.selector.setCurrentIndex(index)
    def _sync(self,*_):
        self.blockSignals(True);self.setCurrentRow(self.selector.currentIndex());self.blockSignals(False)
        self.empty_hint.setGeometry(self.viewport().rect().adjusted(8,4,-8,-4));self.empty_hint.setVisible(self.count()==0)
    def populate(self,rows):
        self.blockSignals(True);self.clear()
        for row in rows:
            title=row["phrase"] if self.alias else row["name"]
            detail=row["target"] if self.alias else f"Действий · {len(row['steps'])}"
            # Accessible native item, bounded visual summary; original text retains tooltip.
            item=QListWidgetItem(_reference_icon("copy" if self.alias else "terminal",size=19),f"{title}\n{detail}")
            item.setSizeHint(QSize(0,48));item.setToolTip(f"{title}\n{detail}")
            self.addItem(item)
        self.blockSignals(False);self._sync()
    def resizeEvent(self,event):
        super().resizeEvent(event);self._sync()


def _native_overlay(widget):
    parent=widget.parentWidget()
    while parent is not None:
        if parent.objectName()=="glassDashboard" and parent.property("nativeTransparent") is True:return True
        parent=parent.parentWidget()
    return False


def _heading_glyph(key):
    icon=QLabel()
    icon.setFixedSize(17,17)
    icon.setProperty("referenceHeadingGlyph",key)
    icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,True)
    icon.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    icon.setPixmap(_reference_icon(key,15).pixmap(15,15))
    return icon


def _toolbar_group(buttons):
    group=QWidget();group.setObjectName("segmentCapsule");group.setMinimumWidth(0)
    layout=QGridLayout(group);layout.setContentsMargins(4,4,4,4);layout.setSpacing(3)
    for button in buttons:button.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
    _grid_buttons(layout,buttons,len(buttons))
    return group,layout


def _toolbar_button(button,key=None,*,primary=False,destructive=False):
    if key:button.setProperty("referenceIcon",key);button.setIcon(_reference_icon(key,size=15,primary=primary));button.setIconSize(QSize(15,15))
    button.setAccessibleName(button.text());button.setMinimumWidth(0)
    if primary:button.setProperty("referencePrimary",True)
    if destructive:button.setProperty("referenceDestructive",True)
    return button


class _StepList(QListWidget):
    """An honest empty-state cue, never a fake selectable or executable row."""
    def __init__(self):
        super().__init__()
        self.empty_hint=_label("Пока нет шагов. Выберите действие и нажмите «Добавить шаг».","secondary")
        self.empty_hint.setParent(self.viewport());self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setTextFormat(Qt.TextFormat.PlainText);self.empty_hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents,True)
        self.empty_hint.setFocusPolicy(Qt.FocusPolicy.NoFocus);self.sync_empty_hint()
    def sync_empty_hint(self):
        empty=self.count()==0
        self.empty_hint.setGeometry(self.viewport().rect().adjusted(8,4,-8,-4));self.empty_hint.setVisible(empty)
        description=self.empty_hint.text() if empty else ""
        if self.accessibleDescription()!=description:self.setAccessibleDescription(description)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,"empty_hint"):self.sync_empty_hint()

class _ActiveStack(QStackedWidget):
    """Hidden drafts do not impose their height on the shorter visible editor."""
    def sizeHint(self):
        active=self.currentWidget()
        return active.sizeHint() if active is not None else super().sizeHint()

    def minimumSizeHint(self):
        active=self.currentWidget()
        return active.minimumSizeHint() if active is not None else super().minimumSizeHint()

class CustomCommandPage(QWidget):
    """Edit an inert draft, commit only through strict, conflict-aware custom APIs."""
    def __init__(self,on_run=None,parent=None,*,position_provider=None):
        super().__init__(parent)
        self.on_run=on_run
        self._position_provider=position_provider if position_provider is not None else (lambda: custom.pyautogui.position())
        self._capture_remaining=0
        self._capture_timer=QTimer(self)
        self._capture_timer.setInterval(1000)
        self._capture_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._capture_timer.timeout.connect(self._capture_tick)
        self.snapshot=[];self.snapshot_bytes=None
        self.steps=[]
        self.original_name=None
        self._dirty=False
        self._loading=False
        self._layout_band=None
        self.setMinimumWidth(0)
        shell=QVBoxLayout(self)
        shell.setContentsMargins(0,0,0,0)
        shell.setSpacing(12)
        self.page_title=_label("Команды","sectionTitle")
        self.page_title.setStyleSheet("font-size:15px;font-weight:700;")
        shell.addWidget(self.page_title)
        self.reference_toolbar=QWidget();self.reference_toolbar.setObjectName("referenceToolbar")
        self.reference_toolbar.setProperty("referenceToolbar",True);self.reference_toolbar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.toolbar_root=QVBoxLayout(self.reference_toolbar)
        self.toolbar_root.setContentsMargins(8,6,8,6);self.toolbar_root.setSpacing(5)
        self.toolbar_layout=QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.toolbar_layout.setContentsMargins(0,0,0,0);self.toolbar_layout.setSpacing(5)
        self.toolbar_root.addLayout(self.toolbar_layout)
        segment=QWidget();segment.setObjectName("segmentCapsule");segment.setMaximumWidth(300)
        selector=QHBoxLayout(segment);selector.setContentsMargins(4,4,4,4);selector.setSpacing(3)
        self.commands_tab=_button("Мои команды",lambda:self.switch_panel(0),"accent")
        self.aliases_tab=_button("Псевдонимы",lambda:self.switch_panel(1))
        for b in (self.commands_tab,self.aliases_tab):
            b.setCheckable(True);b.setAutoExclusive(True);b.setProperty("segment",True);b.setAccessibleName(b.text())
        self.commands_tab.setChecked(True)
        selector.addWidget(self.commands_tab);selector.addWidget(self.aliases_tab)
        _toolbar_button(self.commands_tab,"terminal");_toolbar_button(self.aliases_tab,"copy")
        self.toolbar_layout.addWidget(segment,0,Qt.AlignmentFlag.AlignLeft)
        self.toolbar_layout.addStretch(1)
        self.action_stack=_ActiveStack();self.action_stack.setMinimumWidth(0)
        self.action_stack.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Fixed)
        self.toolbar_layout.addWidget(self.action_stack,0,Qt.AlignmentFlag.AlignRight)
        shell.addWidget(self.reference_toolbar)
        self.inner_stack=_ActiveStack()
        self.inner_stack.currentChanged.connect(self.inner_stack.updateGeometry)
        shell.addWidget(self.inner_stack,1)
        self.commands_host=QWidget();self.commands_host.setObjectName("commandSurface");self.commands_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.alias_host=QWidget()
        self.alias_page=None
        self.inner_stack.addWidget(self.commands_host)
        self.inner_stack.addWidget(self.alias_host)
        outer=QVBoxLayout(self.commands_host)
        outer.setContentsMargins(0,0,0,0)
        outer.setSpacing(10)
        self.columns=QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.columns.setSpacing(0)
        outer.addLayout(self.columns,1)
        list_card,list_box=_card("Сохранённые","Ваши фразы и последовательности действий.")
        list_card.setObjectName("commandLibrary");list_box.setContentsMargins(12,10,12,10);list_box.setSpacing(7)
        heading=list_box.takeAt(0).widget();description=list_box.takeAt(0).widget()
        heading.setToolTip(description.text());description.hide();description.deleteLater()
        row=QHBoxLayout();row.setSpacing(6);row.addWidget(_heading_glyph("folder"));row.addWidget(heading,1);self.saved_count=_label("0","statusPill");self.saved_count.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed);row.addWidget(self.saved_count)
        list_box.addLayout(row)
        self.list_card=list_card
        self.columns.addWidget(list_card,1)
        self.saved=_combo("Сохранённые команды");self.saved.setParent(self.list_card)
        self.saved.setPlaceholderText("Нет сохранённых команд")
        self.saved.setParent(self.list_card);self.saved.hide() # Compatibility selector is the index model, not a second visible control.
        self.saved_list=_SavedProjection(self.saved,self.open_selected)
        list_box.addWidget(self.saved_list,1)
        self.empty=_label("Пока нет своих команд. Создайте первую.");self.empty.hide()
        self.open_button=_button("Открыть",self.open_selected)
        self.new_button=_button("Новая",self.new)
        self.reload_button=_button("Обновить",self.reload)
        self.delete_button=_button("Удалить",self.delete_selected)
        self.saved_tools=QGridLayout()
        self.saved_buttons=(self.reload_button,self.delete_button)
        _toolbar_button(self.reload_button,"replay");_toolbar_button(self.delete_button,"trash",destructive=True)
        list_box.addLayout(self.saved_tools)
        self.saved.currentIndexChanged.connect(self._selection_changed)

        editor,box=_card("Редактор","Укажите название, фразы запуска и действия по порядку.")
        self.editor_card=editor;editor.setObjectName("commandEditor");box.setContentsMargins(12,10,12,10);box.setSpacing(7)
        self.columns.addWidget(editor,2)
        title=box.takeAt(0).widget()
        description=box.takeAt(0).widget()
        editor.setAccessibleName(title.text());editor.setToolTip(description.text())
        title.hide();title.deleteLater();description.hide();description.deleteLater()
        self.identity_host=QWidget();self.identity_host.setObjectName("commandIdentity");self.identity_host.setMinimumWidth(0);self.identity_host.setAutoFillBackground(False)
        self.identity=QBoxLayout(QBoxLayout.Direction.TopToBottom,self.identity_host);self.identity.setContentsMargins(0,0,0,0);self.identity.setSpacing(6)
        left=QVBoxLayout();left.setSpacing(4)
        right=QVBoxLayout();right.setSpacing(4)
        
        self.name=_line("Название команды",120)
        left.addWidget(self.name)
        
        self.phrases=_line("Например: мой сценарий, запусти задачи",4200)
        self.phrases.setAccessibleName("Фразы запуска через запятую");self.phrases.setToolTip("Фразы запуска через запятую")
        right.addWidget(self.phrases)
        self.identity.addLayout(left,1);self.identity.addLayout(right,1)
        self.toolbar_root.addWidget(self.identity_host)
        self.name.textEdited.connect(self.mark_dirty)
        self.phrases.textEdited.connect(self.mark_dirty)
        self.step_columns=QBoxLayout(QBoxLayout.Direction.TopToBottom);self.step_columns.setSpacing(8)
        sequence=QVBoxLayout();sequence.setSpacing(4)
        self.fields_panel=QWidget();self.fields_panel.setObjectName("commandFields");self.fields_panel.setMinimumWidth(0)
        fields=QVBoxLayout(self.fields_panel);fields.setContentsMargins(11,0,0,0);fields.setSpacing(5)
        box.addLayout(self.step_columns,1)
        self.step_columns.addLayout(sequence,3);self.step_columns.addWidget(self.fields_panel,2)
        self.step_caption=_label("Последовательность","sectionTitle")
        self._step_caption_text=self.step_caption.text()
        step_heading=QHBoxLayout();step_heading.setSpacing(6);step_heading.addWidget(_heading_glyph("terminal"));step_heading.addWidget(self.step_caption,1);sequence.addLayout(step_heading)
        self.step_list=_StepList()
        self.step_list.setAccessibleName("Порядок действий")
        self.step_list.setUniformItemSizes(True)
        self.step_list.setMinimumWidth(0)
        self.step_list.setObjectName("referenceStepList");self.step_list.setMinimumHeight(112)
        self.step_list.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        self.step_list.setIconSize(QSize(18,18))
        self.step_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.step_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.step_list.setTextElideMode(Qt.TextElideMode.ElideNone);self.step_list.setWordWrap(True)
        self.step_list.currentRowChanged.connect(self._step_selected)
        sequence.addWidget(self.step_list,1)
        self.step_tools=QGridLayout();self.step_tools.setSpacing(5)
        self.up_button=_button("↑ Выше",lambda:self.move_step(-1))
        self.down_button=_button("↓ Ниже",lambda:self.move_step(1))
        self.remove_button=_button("Удалить шаг",self.remove_step)
        self.step_buttons=(self.up_button,self.down_button,self.remove_button)
        self.up_button.setText("Выше");self.down_button.setText("Ниже")
        _toolbar_button(self.up_button,"up");_toolbar_button(self.down_button,"down");_toolbar_button(self.remove_button,"trash",destructive=True)
        sequence.addLayout(self.step_tools)
        field_heading=QHBoxLayout();field_heading.setSpacing(6);field_heading.addWidget(_heading_glyph("sliders"));field_heading.addWidget(_label("Действие","sectionTitle"),1);fields.addLayout(field_heading)
        fields.addWidget(_label("Тип","fieldCaption"))
        self.kind=_combo("Тип действия")
        for kind in custom.TYPES:
            self.kind.addItem(kind,kind)
        fields.addWidget(self.kind)
        fields.addWidget(_label("Значение","fieldCaption"))
        self.arg=_line("Значение действия",2000)
        fields.addWidget(self.arg)
        self.capture_button=_button("\u0421\u043d\u044f\u0442\u044c X/Y \u0447\u0435\u0440\u0435\u0437 3 \u0441",self.toggle_capture)
        self.capture_button.setToolTip("\u041f\u0435\u0440\u0435\u043c\u0435\u0441\u0442\u0438\u0442\u0435 \u043a\u0443\u0440\u0441\u043e\u0440. \u041a\u043e\u043e\u0440\u0434\u0438\u043d\u0430\u0442\u044b \u043f\u043e\u043f\u0430\u0434\u0443\u0442 \u0442\u043e\u043b\u044c\u043a\u043e \u0432 \u043f\u043e\u043b\u0435 \u0448\u0430\u0433\u0430.")
        fields.addWidget(self.capture_button)
        self.arg.textChanged.connect(self._cancel_capture)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self._kind_changed()
        self.steps_toolbar=QGridLayout();steps_toolbar=self.steps_toolbar
        self.add_button=_button("Добавить шаг",self.add_step)
        self.replace_button=_button("Заменить шаг",self.replace_step)
        _toolbar_button(self.add_button,"plus");self.add_button.setProperty("referenceAdd",True);_toolbar_button(self.replace_button,"undo")
        steps_toolbar.addWidget(self.add_button,0,0)
        steps_toolbar.addWidget(self.replace_button,1,0)
        fields.addLayout(steps_toolbar)
        fields.addStretch(1)
        self.save_button=_button("Сохранить",self.save,"accent")
        self.run_button=_button("Проверить",self.run)
        _toolbar_button(self.new_button,"plus");_toolbar_button(self.open_button,"folder");_toolbar_button(self.run_button,"play")
        _toolbar_button(self.save_button,"save",primary=True)
        self.command_action_buttons=(self.new_button,self.open_button,self.run_button,self.save_button)
        self.command_actions,self.editor_actions=_toolbar_group(self.command_action_buttons)
        self.action_stack.addWidget(self.command_actions)
        self.status=_label("");box.addWidget(self.status)
        self._refresh_reference_style()
        self._apply_responsive(self.width())
        self.refresh()
        self._sync_controls()

    def switch_panel(self,index):
        self._cancel_capture()
        if index==1 and self.alias_page is None:
            # Lazy local data read, only when opening the alias editor.
            self.alias_page=AliasPanel()
            self.inner_stack.removeWidget(self.alias_host)
            self.alias_host.deleteLater()
            self.inner_stack.addWidget(self.alias_page)
            self.alias_page.toolbar_group.setParent(None)
            self.action_stack.addWidget(self.alias_page.toolbar_group)
            self._reference_colors=None;self._refresh_reference_style()
        self.identity_host.setVisible(index==0)
        self.action_stack.setCurrentIndex(index)
        self.inner_stack.setCurrentIndex(index)
        self.inner_stack.updateGeometry();self.updateGeometry()
        for i,b in enumerate((self.commands_tab,self.aliases_tab)):
            b.setChecked(i==index)
            b.setObjectName("accent" if i==index else "pill")
            b.style().unpolish(b);b.style().polish(b)
        self.refresh()

    def minimumSizeHint(self):
        hint=super().minimumSizeHint()
        hint.setWidth(0)
        return hint

    def sizeHint(self):
        hint=super().sizeHint()
        key=getattr(self,"_responsive_key",None)
        if key and key[-1]:hint.setHeight(self.minimumSizeHint().height())
        return hint

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._apply_responsive(event.size().width())

    def _refresh_reference_style(self):
        if not hasattr(self,"reference_toolbar") or getattr(self,"_reference_style_busy",False):return
        r=qt_colors.glass_role
        compact=_native_overlay(self)
        control_height=30 if compact else 42
        colors=(compact,)+tuple(r(k) for k in ("card","card_top","card_bottom","field","raised_top","raised_bottom","edge","ink","muted","accent","disabled","primary_ink","primary_bottom","focus","red"))
        if colors==getattr(self,"_reference_colors",None):return
        self._reference_colors=colors;self._reference_style_busy=True
        try:
            self.setStyleSheet(qt_colors.flat_button_rims(f"""
              QWidget#referenceToolbar{{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {r('card_top')},stop:1 {r('card_bottom')});border:1px solid transparent;border-radius:16px;}}
              QWidget#commandSurface,QWidget#aliasSurface,QWidget#card{{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {r('card')},stop:1 {r('card_bottom')});border:1px solid transparent;border-radius:16px;}}
              QWidget#commandIdentity,QWidget#commandLibrary,QWidget#commandEditor,QWidget#commandFields,QWidget#aliasLibrary,QWidget#aliasEditor{{background:transparent;border:none;}}
              QWidget#commandEditor[referenceSplit="true"],QWidget#commandFields[referenceSplit="true"],QWidget#aliasEditor[referenceSplit="true"]{{border-left:1px solid {r('edge')};}}
              QWidget#referenceToolbar QWidget#segmentCapsule{{background:transparent;border:1px solid transparent;border-radius:12px;}}
              QWidget#referenceToolbar QLineEdit{{min-height:26px;padding:0 8px;border:1px solid {r('edge')};border-radius:9px;}}
              QPushButton[referenceAdd="true"]:enabled{{background:{r('raised_top')};color:{r('accent')};font-weight:600;}}
              QWidget#referenceToolbar QPushButton{{min-height:{control_height}px;padding:0 9px;border-radius:9px;border:1px solid transparent;background:transparent;color:{r('ink')};}}
              QWidget#referenceToolbar QPushButton:checked{{background:{r('raised_top')};color:{r('ink')};border:1px solid {r('focus')};font-weight:600;}}
              QPushButton#pill{{min-height:{control_height}px;border:1px solid {r('edge')};border-radius:9px;background:{r('raised_bottom')};color:{r('ink')};padding:0 7px;}}
              QPushButton#pill:hover:enabled,QWidget#referenceToolbar QPushButton:hover:enabled{{background:{r('raised_top')};border:1px solid {r('focus')};}}
              QPushButton#pill[referenceDestructive="true"],QWidget#referenceToolbar QPushButton[referenceDestructive="true"]{{color:{r('red')};}}
              QWidget#referenceToolbar QPushButton[referencePrimary="true"],QPushButton[referencePrimary="true"]{{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #b9f1f0,stop:1 #b7bbff);color:#13243c;border:1px solid {r('focus')};border-radius:10px;font-weight:600;}}
              QPushButton#pill:disabled,QWidget#referenceToolbar QPushButton:disabled{{color:{r('disabled')};background:transparent;border:1px solid transparent;}}
              QPushButton:focus{{border:1px solid {r('focus')};}}
              QListWidget#referenceSavedList,QListWidget#referenceStepList{{background:{r('field')};border:1px solid {r('edge')};border-radius:12px;color:{r('ink')};padding:5px;}}
              QListWidget#referenceSavedList:!focus,QListWidget#referenceStepList:!focus{{border-color:transparent;}}
              QListWidget#referenceSavedList::item,QListWidget#referenceStepList::item{{padding:5px 7px;border:1px solid transparent;border-radius:9px;color:{r('ink')};}}
              QListWidget#referenceSavedList::item:selected,QListWidget#referenceStepList::item:selected{{background:{r('raised_top')};border:1px solid {r('focus')};color:{r('ink')};}}
              QListWidget#referenceSavedList::item:hover,QListWidget#referenceStepList::item:hover{{background:{r('raised_bottom')};}}
            """))
            for glyph in self.findChildren(QLabel):
                key=glyph.property("referenceHeadingGlyph")
                if key:glyph.setPixmap(_reference_icon(key,15).pixmap(15,15))
            for button in self.findChildren(QPushButton):
                key=button.property("referenceIcon")
                if key:button.setIcon(_reference_icon(key,15,bool(button.property("referencePrimary"))))
            for row in range(self.saved_list.count()):self.saved_list.item(row).setIcon(_reference_icon("terminal",19))
            for row,step in enumerate(self.steps):
                item=self.step_list.item(row)
                if item:item.setIcon(_reference_icon("clock" if "Пауза" in step[0] else "terminal",18))
            if self.alias_page is not None:
                for row in range(self.alias_page.saved_list.count()):self.alias_page.saved_list.item(row).setIcon(_reference_icon("copy",19))
        finally:self._reference_style_busy=False
    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange,QEvent.Type.StyleChange) and hasattr(self,"step_list") and not getattr(self,"_reference_style_busy",False):
            if not getattr(self,"_reference_refresh_pending",False):
                self._reference_refresh_pending=True
                QTimer.singleShot(0,self._finish_reference_refresh)
    def _finish_reference_refresh(self):
        if not isValid(self):return
        self._reference_refresh_pending=False;self._refresh_reference_style()
        self._apply_responsive(self.width())
        if self.alias_page is not None:self.alias_page._responsive_alias(self.alias_page.width())
    def _apply_responsive(self,width):
        band=width>=730 or (_native_overlay(self) and width>=570)
        inside=width*8//11-24 if band else width-24
        split=inside>=480
        identity_split=width>=480
        toolbar_wide=width>=720
        action_cols=4 if width>=540 else 2
        saved_cols=2 if width>=420 else 1
        step_cols=3 if inside>=340 else 2
        inline_step_actions=split and inside>=640 and self.window().height()<560
        key=(band,split,identity_split,toolbar_wide,step_cols,action_cols,saved_cols,inline_step_actions)
        if key==getattr(self,"_responsive_key",None):return
        self._responsive_key=key;self._layout_band=int(band)
        self.toolbar_layout.setDirection(QBoxLayout.Direction.LeftToRight if toolbar_wide else QBoxLayout.Direction.TopToBottom)
        self.toolbar_layout.setStretch(1,1 if toolbar_wide else 0)
        self.columns.setDirection(QBoxLayout.Direction.LeftToRight if band else QBoxLayout.Direction.TopToBottom)
        self.columns.setStretch(0,3 if band else 0);self.columns.setStretch(1,8 if band else 1)
        self.columns.setAlignment(self.list_card,Qt.AlignmentFlag(0) if band and split else Qt.AlignmentFlag.AlignTop)
        self.columns.setAlignment(self.editor_card,Qt.AlignmentFlag(0) if band else Qt.AlignmentFlag.AlignTop)
        self.saved_list.setMaximumHeight(360 if band and split else 146 if band else 120)
        self.step_list.setMaximumHeight(146 if inline_step_actions else 360 if band and split else 164);self.step_list.setMinimumHeight(min(self.step_list.maximumHeight(),max(112,10+44*min(4,len(self.steps)))))
        self.identity.setDirection(QBoxLayout.Direction.LeftToRight if identity_split else QBoxLayout.Direction.TopToBottom)
        self.step_columns.setDirection(QBoxLayout.Direction.LeftToRight if split else QBoxLayout.Direction.TopToBottom)
        for panel,value in ((self.editor_card,band),(self.fields_panel,split)):
            panel.setProperty("referenceSplit",value);panel.style().unpolish(panel);panel.style().polish(panel)
        self.fields_panel.layout().setContentsMargins(11 if split else 0,0,0,0)
        _grid_buttons(self.saved_tools,self.saved_buttons,saved_cols)
        _grid_buttons(self.editor_actions,self.command_action_buttons,action_cols)
        self.action_stack.updateGeometry()
        _grid_buttons(self.step_tools,self.step_buttons,step_cols)
        _grid_buttons(self.steps_toolbar,(self.add_button,self.replace_button),2 if inline_step_actions else 1)
        self.updateGeometry()

    def mark_dirty(self,*_):
        if not self._loading:
            self._dirty=True
            self.status.setText("Черновик — изменения не сохранены.")

    def _discard_ok(self):
        if not self._dirty:
            return True
        return QMessageBox.question(
            self,"Несохранённые изменения","Отбросить текущий черновик?",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )==QMessageBox.StandardButton.Yes

    def _selection_changed(self,*_):
        self._sync_controls()

    def _sync_controls(self):
        selected=self.saved.currentIndex()
        has_record=0<=selected<len(self.snapshot)
        self.open_button.setEnabled(has_record)
        self.delete_button.setEnabled(has_record)
        self.empty.hide();self.saved_count.setText(str(len(self.snapshot)))
        self.step_list.sync_empty_hint()
        row=self.step_list.currentRow()
        chosen=0<=row<len(self.steps)
        self.up_button.setEnabled(chosen and row>0)
        self.down_button.setEnabled(chosen and row<len(self.steps)-1)
        self.remove_button.setEnabled(chosen)
        self.replace_button.setEnabled(chosen)
        self.add_button.setEnabled(len(self.steps)<30)
        self.run_button.setEnabled(bool(self.on_run and self.steps))

    def _kind_changed(self,*_):
        self._cancel_capture()
        self.capture_button.setVisible(self.kind.currentData()=="\u041a\u043b\u0438\u043a \u043c\u044b\u0448\u044c\u044e")
        hints={
            "Команда Джарвиса":"Обычная команда JARVIS",
            "Открыть сайт":"https://example.com",
            "Открыть программу":"Название программы",
            "Нажать клавиши":"ctrl+shift+m",
            "Напечатать текст":"Текст для ввода",
            "Пауза (сек)":"0–30 секунд, например 1.5",
            "Клик мышью":"Координаты X Y, например 120 300",
        }
        self.arg.setPlaceholderText(hints.get(self.kind.currentData(),"Значение действия"))

    def toggle_capture(self):
        if self._capture_remaining:
            self._cancel_capture()
            return
        if self.kind.currentData()!="\u041a\u043b\u0438\u043a \u043c\u044b\u0448\u044c\u044e" or not self.capture_button.isVisible():
            return
        self._capture_remaining=3
        self._update_capture_label()
        self._capture_timer.start()

    def _update_capture_label(self):
        self.capture_button.setText(
            f"\u041e\u0442\u043c\u0435\u043d\u0430 ({self._capture_remaining} \u0441)"
            if self._capture_remaining else "\u0421\u043d\u044f\u0442\u044c X/Y \u0447\u0435\u0440\u0435\u0437 3 \u0441")

    def _cancel_capture(self,*_):
        self._capture_timer.stop()
        self._capture_remaining=0
        self._update_capture_label()

    def _capture_tick(self):
        if not self._capture_remaining:return
        if not self.capture_button.isVisible() or self.window().isMinimized():
            self._cancel_capture();return
        self._capture_remaining-=1
        if self._capture_remaining:
            self._update_capture_label();return
        self._cancel_capture()
        try:
            x,y=self._position_provider()
            if type(x) is not int or type(y) is not int:
                raise ValueError("Invalid coordinates")
            value=f"{x} {y}"
            custom.validate_item("step",["step"],[(self.kind.currentData(),value)])
        except Exception:
            self.status.setText("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043d\u044f\u0442\u044c \u043a\u043e\u043e\u0440\u0434\u0438\u043d\u0430\u0442\u044b.")
            return
        self.arg.setText(value)
        self.status.setText("\u041a\u043e\u043e\u0440\u0434\u0438\u043d\u0430\u0442\u044b \u0432 \u043f\u043e\u043b\u0435. \u0414\u043e\u0431\u0430\u0432\u044c\u0442\u0435 \u0438\u043b\u0438 \u0437\u0430\u043c\u0435\u043d\u0438\u0442\u0435 \u0448\u0430\u0433.")

    def hideEvent(self,event):
        self._cancel_capture()
        super().hideEvent(event)

    def _step_selected(self,row):
        self._cancel_capture()
        if 0<=row<len(self.steps):
            kind,arg=self.steps[row]
            index=self.kind.findData(kind)
            if index>=0:self.kind.setCurrentIndex(index)
            self.arg.setText(arg)
        self._sync_controls()

    def _show_steps(self,select=-1):
        self.step_caption.setText(f"{self._step_caption_text} ({len(self.steps)}/30)")
        self.step_list.setMinimumHeight(min(self.step_list.maximumHeight(),max(112,10+44*min(4,len(self.steps)))))
        self.step_list.blockSignals(True)
        self.step_list.clear()
        for number,(kind,arg) in enumerate(self.steps,1):
            text=f"{number}. {kind.removesuffix(' (сек)')} · {arg} с\n{kind}" if kind=="Пауза (сек)" else f"{number}. {arg}\n{kind}"
            item=QListWidgetItem(_reference_icon("clock" if "Пауза" in kind else "terminal",size=18),text if len(text)<=240 else text[:239]+"…")
            item.setSizeHint(QSize(0,48));item.setToolTip(text)
            self.step_list.addItem(item)
        self.step_list.setCurrentRow(select)
        self.step_list.blockSignals(False)
        self._step_selected(select)
        
    def _load_draft(self,item=None):
        self._cancel_capture()
        self._loading=True
        try:
            self.original_name=item["name"] if item else None
            self.name.setText(item["name"] if item else "")
            self.phrases.setText(", ".join(item["phrases"]) if item else "")
            self.steps=[tuple(s) for s in item["steps"]] if item else []
            self.arg.clear()
            self.kind.setCurrentIndex(0)
            self._show_steps()
        finally:
            self._loading=False
        self._dirty=False
        self._sync_controls()

    def _populate(self,prefer=None):
        self.saved.blockSignals(True)
        self.saved.setPlaceholderText("");self.saved.clear()
        for row in self.snapshot:
            self.saved.addItem(row["name"],row["name"])
            self.saved.setItemData(self.saved.count()-1,", ".join(row["phrases"]),Qt.ItemDataRole.ToolTipRole)
        if prefer is not None:
            index=self.saved.findData(prefer)
            if index>=0:self.saved.setCurrentIndex(index)
        if not self.saved.count():self.saved.setPlaceholderText("Нет сохранённых команд")
        elif self.saved.currentIndex()<0:self.saved.setCurrentIndex(0)
        self.saved.blockSignals(False)
        self.saved_list.populate(self.snapshot)
        self._sync_controls()

    def refresh(self):
        """Navigation-safe refresh; never silently replace an in-progress draft."""
        if self.inner_stack.currentIndex()==1 and self.alias_page is not None:
            self.alias_page.refresh();return
        if self._dirty:return
        try:
            old_name=self.original_name
            selected=self.saved.currentData()
            self.snapshot,self.snapshot_bytes=custom.editor_snapshot()
            self._populate(old_name or selected)
            if old_name is not None:
                record=next((r for r in self.snapshot if r["name"]==old_name),None)
                self._load_draft(record)
        except (OSError,ValueError) as exc:
            self.status.setText(str(exc))
        else:
            self.status.setText(f"Сохранено команд: {len(self.snapshot)}.")

    def reload(self):
        self._cancel_capture()
        if self._discard_ok():
            if self.original_name is None:self._load_draft()
            self._dirty=False
            self.refresh()

    def open_selected(self):
        self._cancel_capture()
        index=self.saved.currentIndex()
        if 0<=index<len(self.snapshot) and self._discard_ok():
            self._load_draft(self.snapshot[index])
            self.status.setText("Команда открыта.")

    def new(self):
        self._cancel_capture()
        if self._discard_ok():
            self._load_draft()
            self.status.setText("Новая команда.")

    def _validated_step(self):
        # Reuse the same strict normalization/rejection as persistence. No calls to run().
        return tuple(custom.validate_item("step",["step"],[(self.kind.currentData(),self.arg.text())])["steps"][0])

    def add_step(self):
        self._cancel_capture()
        if len(self.steps)>=30:return
        try:step=self._validated_step()
        except (ValueError,OSError) as exc:
            self.status.setText(str(exc));return
        self.steps.append(step)
        self._show_steps(len(self.steps)-1)
        self.arg.clear()
        self.mark_dirty()

    def replace_step(self):
        self._cancel_capture()
        row=self.step_list.currentRow()
        if not 0<=row<len(self.steps):return
        try:step=self._validated_step()
        except (ValueError,OSError) as exc:
            self.status.setText(str(exc));return
        self.steps[row]=step
        self._show_steps(row)
        self.mark_dirty()

    def remove_step(self):
        self._cancel_capture()
        row=self.step_list.currentRow()
        if not 0<=row<len(self.steps):return
        self.steps.pop(row)
        self._show_steps(min(row,len(self.steps)-1))
        if not self.steps:self.arg.clear()
        self.mark_dirty()

    def move_step(self,offset):
        self._cancel_capture()
        row=self.step_list.currentRow()
        target=row+offset
        if not (0<=row<len(self.steps) and 0<=target<len(self.steps)):return
        self.steps[row],self.steps[target]=self.steps[target],self.steps[row]
        self._show_steps(target)
        self.mark_dirty()

    def _collect(self):
        return custom.validate_item(self.name.text(),
            [p.strip() for p in self.phrases.text().split(",") if p.strip()],
            list(self.steps))

    def save(self):
        self._cancel_capture()
        try:
            row=self._collect()
            saved,self.snapshot,self.snapshot_bytes=custom.save_item(row["name"],row["phrases"],row["steps"],
                original_name=self.original_name,expected_snapshot=self.snapshot,
                expected_bytes=self.snapshot_bytes,return_snapshot=True)
            self._populate(saved["name"])
            self._load_draft(saved)
            self.status.setText("Команда сохранена.")
        except (ValueError,OSError) as exc:self.status.setText(str(exc))

    def delete_selected(self):
        self._cancel_capture()
        index=self.saved.currentIndex()
        if not 0<=index<len(self.snapshot):return
        if self._dirty:
            self.status.setText("Сначала сохраните или отмените изменения черновика.");return
        name=self.snapshot[index]["name"]
        shown=copy.deepcopy(self.snapshot);shown_bytes=self.snapshot_bytes
        answer=QMessageBox.question(self,"Удалить команду?",f"Удалить команду «{name}»?",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        if answer!=QMessageBox.StandardButton.Yes:return
        try:
            if not custom.delete_item(name,expected_snapshot=shown,expected_bytes=shown_bytes):
                raise ValueError("Команда изменилась. Обновите список.")
            if self.original_name==name:self._load_draft()
            self.refresh()
            self.status.setText("Команда удалена.")
        except (ValueError,OSError) as exc:self.status.setText(str(exc))

    def run(self):
        self._cancel_capture()
        try:
            row=self._collect()
            if not self.on_run:raise ValueError("Обработчик ядра недоступен.")
            answer=QMessageBox.question(self,"Проверка команды",
                f"Выполнить {len(row['steps'])} действий команды «{row['name']}»? Действия могут управлять программами, мышью или клавиатурой.",
                QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
            if answer!=QMessageBox.StandardButton.Yes:return
            self.on_run(list(row["steps"]))
            self.status.setText("Команда передана ядру.")
        except (ValueError,OSError) as exc:self.status.setText(str(exc))



class AliasPanel(QWidget):
    """Small editor for normal JARVIS aliases; never executes the target text."""
    def __init__(self,parent=None):
        super().__init__(parent)
        self.snapshot=[];self.snapshot_bytes=None
        self.original_phrase=None
        self.dirty=False
        self.available=False
        self.setMinimumWidth(0)
        root=QVBoxLayout(self)
        root.setContentsMargins(0,0,0,0)
        panel,box=_card("Псевдонимы","Свяжите свою короткую фразу с обычной текстовой командой JARVIS. Команда здесь не запускается.")
        self.alias_surface=QWidget();self.alias_surface.setObjectName("aliasSurface");self.alias_surface.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.alias_columns=QBoxLayout(QBoxLayout.Direction.TopToBottom,self.alias_surface);self.alias_columns.setContentsMargins(0,0,0,0);self.alias_columns.setSpacing(0)
        root.addWidget(self.alias_surface,1)
        self.library_card=panel;panel.setObjectName("aliasLibrary");box.setContentsMargins(12,10,12,10);box.setSpacing(7)
        self.alias_columns.addWidget(panel,3)
        editor,form=_card("\u0420\u0435\u0434\u0430\u043a\u0442\u043e\u0440","\u0418\u0437\u043c\u0435\u043d\u0435\u043d\u0438\u044f \u0432\u0441\u0442\u0443\u043f\u044f\u0442 \u0432 \u0441\u0438\u043b\u0443 \u043f\u043e\u0441\u043b\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0438\u044f.")
        self.form_card=editor;editor.setObjectName("aliasEditor");form.setContentsMargins(12,10,12,10);form.setSpacing(7)
        self.alias_columns.addWidget(editor,8)
        self.saved=_combo("Сохранённые псевдонимы")
        self.saved.setPlaceholderText("Нет сохранённых псевдонимов")
        self.saved.setParent(self.library_card);self.saved.hide();self.saved_list=_SavedProjection(self.saved,self.open_selected,alias=True)
        title=box.takeAt(0).widget();desc=box.takeAt(0).widget();title.setToolTip(desc.text());desc.hide();desc.deleteLater()
        heading=QHBoxLayout();heading.setSpacing(6);heading.addWidget(_heading_glyph("copy"));heading.addWidget(title,1);self.saved_count=_label("0","statusPill");self.saved_count.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed);heading.addWidget(self.saved_count);box.addLayout(heading)
        box.addWidget(self.saved_list,1)
        self.alias_tools=QGridLayout();self.alias_tools.setSpacing(6)
        self.open_button=_button("Открыть",self.open_selected)
        self.new_button=_button("Новый",self.new)
        self.reload_button=_button("Обновить",self.reload)
        self.delete_button=_button("Удалить",self.delete_selected)
        self.alias_buttons=(self.reload_button,self.delete_button)
        _toolbar_button(self.reload_button,"replay");_toolbar_button(self.delete_button,"trash",destructive=True)
        box.addLayout(self.alias_tools)
        form.addWidget(_label("Ваша фраза","fieldCaption"))
        self.phrase=_line("Например: утро",command_aliases.MAX_PHRASE)
        form.addWidget(self.phrase)
        form.addWidget(_label("Команда JARVIS","fieldCaption"))
        self.target=_line("Например: который час",command_aliases.MAX_TARGET)
        form.addWidget(self.target)
        self.save_button=_button("Сохранить псевдоним",self.save,"accent")
        _toolbar_button(self.save_button,"save",primary=True)
        _toolbar_button(self.new_button,"plus");_toolbar_button(self.open_button,"folder")
        self.toolbar_buttons=(self.new_button,self.open_button,self.save_button)
        self.toolbar_group,self.toolbar_buttons_layout=_toolbar_group(self.toolbar_buttons)
        root.insertWidget(0,self.toolbar_group,0,Qt.AlignmentFlag.AlignRight)
        form.addWidget(_label("Сохранение псевдонима не запускает команду."))
        form.addStretch(1)
        self.status=_label("");form.addWidget(self.status)
        self.saved.currentIndexChanged.connect(self._sync)
        self.phrase.textEdited.connect(self.mark_dirty)
        self.target.textEdited.connect(self.mark_dirty)
        self._responsive_alias(self.width())
        self.refresh()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._responsive_alias(event.size().width())

    def _responsive_alias(self,width):
        wide=width>=730 or (_native_overlay(self) and width>=570)
        cols=2 if width>=420 else 1
        tool_cols=3 if width>=540 else 2
        key=(wide,cols,tool_cols)
        if key==getattr(self,"_alias_layout_key",None):return
        self._alias_layout_key=key
        self.alias_columns.setDirection(QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom)
        self.form_card.setProperty("referenceSplit",wide);self.form_card.style().unpolish(self.form_card);self.form_card.style().polish(self.form_card)
        for card in (self.library_card,self.form_card):
            self.alias_columns.setAlignment(card,Qt.AlignmentFlag(0) if wide else Qt.AlignmentFlag.AlignTop)
        self.saved_list.setMaximumHeight(360 if wide else 120)
        _grid_buttons(self.alias_tools,self.alias_buttons,cols)
        _grid_buttons(self.toolbar_buttons_layout,self.toolbar_buttons,tool_cols)
        self.updateGeometry()

    def minimumSizeHint(self):
        hint=super().minimumSizeHint()
        hint.setWidth(0)
        return hint

    def mark_dirty(self,*_):
        self.dirty=True
        self.status.setText("Изменения не сохранены.")

    def _discard_ok(self):
        if not self.dirty:return True
        return QMessageBox.question(self,"Несохранённый псевдоним","Отбросить изменения?",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes

    def _sync(self,*_):
        selected=self.available and 0<=self.saved.currentIndex()<len(self.snapshot)
        self.open_button.setEnabled(selected)
        self.delete_button.setEnabled(selected)
        self.new_button.setEnabled(self.available)
        self.phrase.setEnabled(self.available)
        self.target.setEnabled(self.available)
        self.save_button.setEnabled(self.available)

    def _load(self,item=None):
        self.original_phrase=item["phrase"] if item else None
        self.phrase.setText(item["phrase"] if item else "")
        self.target.setText(item["target"] if item else "")
        self.dirty=False

    def _populate(self,prefer=None):
        self.saved.blockSignals(True)
        self.saved.setPlaceholderText("");self.saved.clear()
        for item in self.snapshot:
            self.saved.addItem(item["phrase"],item["phrase"])
            self.saved.setItemData(self.saved.count()-1,item["target"],Qt.ItemDataRole.ToolTipRole)
        if prefer is not None:
            index=self.saved.findData(prefer)
            if index>=0:self.saved.setCurrentIndex(index)
        if not self.saved.count():self.saved.setPlaceholderText("Нет сохранённых псевдонимов" if self.available else "Список недоступен")
        elif self.saved.currentIndex()<0:self.saved.setCurrentIndex(0)
        self.saved.blockSignals(False)
        self.saved_list.populate(self.snapshot);self.saved_count.setText(str(len(self.snapshot)))
        self._sync()

    def refresh(self):
        if self.dirty:return
        try:
            old=self.original_phrase
            self.snapshot,self.snapshot_bytes=command_aliases.editor_snapshot()
            self.available=True
            self._populate(old)
            if old is not None:
                match=next((r for r in self.snapshot if command_aliases.normalize(r["phrase"])==command_aliases.normalize(old)),None)
                self._load(match)
            self.status.setText(f"Псевдонимов: {len(self.snapshot)}.")
        except (ValueError,OSError) as exc:
            self.snapshot=[]
            self.available=False
            self._populate()
            self.status.setText(str(exc))

    def reload(self):
        if self._discard_ok():
            if self.original_phrase is None:self._load()
            self.dirty=False
            self.refresh()

    def open_selected(self):
        index=self.saved.currentIndex()
        if self.available and 0<=index<len(self.snapshot) and self._discard_ok():
            self._load(self.snapshot[index])
            self.status.setText("Псевдоним открыт.")

    def new(self):
        if self.available and self._discard_ok():
            self._load()
            self.status.setText("Новый псевдоним.")

    def save(self):
        if not self.available:return
        try:
            item,self.snapshot,self.snapshot_bytes=command_aliases.save_alias(self.phrase.text(),self.target.text(),
                original_phrase=self.original_phrase,expected_snapshot=self.snapshot,
                expected_bytes=self.snapshot_bytes,return_snapshot=True)
            self._populate(item["phrase"])
            self._load(item)
            self.status.setText("Псевдоним сохранён.")
        except (ValueError,OSError) as exc:self.status.setText(str(exc))

    def delete_selected(self):
        index=self.saved.currentIndex()
        if not self.available or not 0<=index<len(self.snapshot):return
        if self.dirty:
            self.status.setText("Сначала сохраните или отмените изменения.");return
        phrase=self.snapshot[index]["phrase"]
        shown=copy.deepcopy(self.snapshot);shown_bytes=self.snapshot_bytes
        if QMessageBox.question(self,"Удалить псевдоним?",f"Удалить фразу «{phrase}»?",
                QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes:return
        try:
            if not command_aliases.delete(phrase,expected_snapshot=shown,expected_bytes=shown_bytes):
                raise ValueError("Псевдоним изменился. Обновите список.")
            if self.original_phrase==phrase:self._load()
            self.refresh()
            self.status.setText("Псевдоним удалён.")
        except (ValueError,OSError) as exc:self.status.setText(str(exc))
