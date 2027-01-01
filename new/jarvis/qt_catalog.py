"""Native, theme-compatible command catalog. All execution remains outside this module."""
from __future__ import annotations
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QBoxLayout,QLabel,QLineEdit,
    QComboBox,QListWidget,QListWidgetItem,QAbstractItemView,QPushButton,QSizePolicy,
)
from .command_catalog import build_catalog,categories,filter_catalog


def _label(text="",role="sectionCaption"):
    label=QLabel(text)
    label.setObjectName(role)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    return label


def _card(title,description=None):
    panel=QWidget()
    panel.setObjectName("card")
    panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
    panel.setMinimumWidth(0)
    panel.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
    box=QVBoxLayout(panel)
    box.setContentsMargins(14,14,14,14)
    box.setSpacing(9)
    box.addWidget(_label(title,"sectionTitle"))
    if description:box.addWidget(_label(description))
    return panel,box


class CatalogPanel(QWidget):
    """Search exact built-in help/workflow metadata; click to copy/prepare input."""
    def __init__(self,library,copy_callback=None,insert_callback=None,parent=None):
        super().__init__(parent)
        self.setObjectName("chatCanvas")
        self.entries=build_catalog(library)
        self.visible_entries=()
        self.copy_callback=copy_callback
        self.insert_callback=insert_callback
        self._band=None;self._layout_mode=None
        self.setMinimumWidth(0)
        outer=QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        outer.setSpacing(10)
        controls,controls_box=_card("Справочник команд",
            "Найдите готовую фразу или блок сценария. Вставка не выполняет команду.")
        outer.addWidget(controls);self._card_layouts=[controls_box]
        self.search=QLineEdit()
        self.search.setPlaceholderText("Поиск по командам и категориям")
        self.search.setAccessibleName("Поиск по справочнику")
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(180)
        self.search.setMinimumHeight(44)
        self.search.setMinimumWidth(0)
        self.category=QComboBox()
        self.category.setAccessibleName("Категория команд")
        self.category.setMinimumHeight(44)
        self.category.setMinimumWidth(0)
        self.category.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.category.setMinimumContentsLength(10)
        self.category.addItem("Все категории",None)
        for category in categories(self.entries):
            self.category.addItem(category,category)
        self.control_layout=QGridLayout()
        controls_box.addLayout(self.control_layout)
        self.count=_label("")
        controls_box.addWidget(self.count)
        self.columns=QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.columns.setSpacing(10)
        outer.addLayout(self.columns,1)

        list_panel,list_box=_card("Результаты");self._card_layouts.append(list_box)
        self.list=QListWidget()
        self.list.setAccessibleName("Список найденных команд")
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setMinimumWidth(0)
        self.list.setMinimumHeight(170)
        self.list.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        list_box.addWidget(self.list,1)
        self.columns.addWidget(list_panel,1)

        detail,detail_box=_card("Выбранная запись");self._card_layouts.append(detail_box)
        self.detail_category=_label("","statusPill")
        self.detail_category.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Preferred)
        # Category belongs beside the detail heading, not in a tall standalone
        # row that pushes the actual Copy/Insert capsules below a compact view.
        heading=detail_box.takeAt(0).widget()
        detail_header=QHBoxLayout();detail_header.setSpacing(6)
        detail_header.addWidget(heading,1)
        detail_header.addWidget(self.detail_category,0,Qt.AlignmentFlag.AlignTop)
        detail_box.insertLayout(0,detail_header)
        self.detail_title=_label("","panelTitle")
        detail_box.addWidget(self.detail_title)
        self.detail_command=_label("","title")
        self.detail_command.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|
            Qt.TextInteractionFlag.TextSelectableByKeyboard)
        detail_box.addWidget(self.detail_command)
        self.detail_description=_label("","sectionCaption")
        self.detail_description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|
            Qt.TextInteractionFlag.TextSelectableByKeyboard)
        detail_box.addWidget(self.detail_description)
        self.detail_note=_label("","secondary")
        detail_box.addWidget(self.detail_note)
        self.copy_button=QPushButton("Копировать")
        self.copy_button.setObjectName("pill")
        self.copy_button.setMinimumHeight(44)
        self.insert_button=QPushButton("Вставить в строку")
        self.insert_button.setObjectName("accent")
        self.insert_button.setMinimumHeight(44)
        actions=QGridLayout();actions.setHorizontalSpacing(6)
        for button in (self.copy_button,self.insert_button):
            button.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
        actions.addWidget(self.copy_button,0,0)
        actions.addWidget(self.insert_button,0,1)
        actions.setColumnStretch(2,1)
        detail_box.addLayout(actions)
        self.status=_label("")
        detail_box.addWidget(self.status)
        detail_box.addStretch()
        self.columns.addWidget(detail,1)
        self.search.textChanged.connect(self.rebuild)
        self.category.currentIndexChanged.connect(self.rebuild)
        self.list.currentRowChanged.connect(self._show_entry)
        self.copy_button.clicked.connect(self.copy_selected)
        self.insert_button.clicked.connect(self.insert_selected)
        self._apply_responsive(self.width())
        self.rebuild()

    def minimumSizeHint(self):
        result=super().minimumSizeHint()
        result.setWidth(0)
        return result

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._apply_responsive(event.size().width())

    def _apply_responsive(self,width):
        # Fit actual content width, not nominal window resolution. A compact
        # 640/800 desktop can still show results and selected command together.
        self._band=1 if width>=840 else 0
        inline=width>=500;side_by_side=width>=570;compact=width<900
        mode=(inline,side_by_side,compact)
        if self._layout_mode==mode:return
        self._layout_mode=mode
        for col in (self.search,self.category):self.control_layout.removeWidget(col)
        self.control_layout.setColumnStretch(0,0);self.control_layout.setColumnStretch(1,0)
        self.control_layout.setHorizontalSpacing(8);self.control_layout.setVerticalSpacing(6)
        self.control_layout.addWidget(self.search,0,0)
        if inline:self.control_layout.addWidget(self.category,0,1)
        else:self.control_layout.addWidget(self.category,1,0)
        self.control_layout.setColumnStretch(0,2 if inline else 1)
        self.control_layout.setColumnStretch(1,1 if inline else 0)
        self.category.setMaximumWidth(260 if inline else 16777215)
        self.detail_category.setMaximumWidth(128 if compact else 220)
        self.columns.setDirection(QBoxLayout.Direction.LeftToRight if side_by_side else QBoxLayout.Direction.TopToBottom)
        self.list.setMinimumHeight(120 if compact else 170)
        self.list.setMaximumHeight(16777215 if side_by_side else 180)
        self.columns.setStretch(0,1 if side_by_side else 0);self.columns.setStretch(1,1)
        for layout in self._card_layouts:
            inset=10 if compact else 14
            layout.setContentsMargins(inset,inset,inset,inset)
            layout.setSpacing(6 if compact else 9)
        self.updateGeometry()

    def _current(self):
        row=self.list.currentRow()
        return self.visible_entries[row] if 0<=row<len(self.visible_entries) else None

    def rebuild(self,*_):
        current=self._current()
        self.visible_entries=filter_catalog(self.entries,self.search.text(),self.category.currentData())
        self.list.blockSignals(True)
        self.list.clear()
        selected=-1
        for i,row in enumerate(self.visible_entries):
            item=QListWidgetItem(row.category+" · "+row.title if row.category else row.title)
            item.setData(Qt.ItemDataRole.UserRole,row.id)
            item.setToolTip(row.title)
            self.list.addItem(item)
            if current is not None and row.id==current.id:selected=i
        if self.visible_entries:self.list.setCurrentRow(selected if selected>=0 else 0)
        self.list.blockSignals(False)
        self.count.setText(f"Найдено: {len(self.visible_entries)} из {len(self.entries)}")
        self._show_entry()

    def _show_entry(self,*_):
        row=self._current()
        self.status.clear()
        if row is None:
            self.detail_category.hide();self.detail_title.setText("Ничего не найдено.")
            self.detail_command.clear();self.detail_command.hide()
            self.detail_description.setText("Попробуйте изменить поисковый запрос или выбрать все категории.")
            self.detail_note.clear()
        else:
            self.detail_category.setText(row.category);self.detail_category.setVisible(bool(row.category))
            self.detail_title.setText(row.title)
            self.detail_command.setText(row.command)
            self.detail_command.setVisible(row.usable and row.command!=row.title)
            self.detail_description.setText(row.description)
            if row.usable and row.template:
                self.detail_note.setText("Шаблон: замените выделенный параметр перед отправкой команды.")
            elif row.usable:
                self.detail_note.setText("Пример из справочника. Вставка не выполняет команду.")
            else:
                self.detail_note.setText("Справочная запись или блок конструктора; отдельно не запускается.")
        self.copy_button.setEnabled(bool(row and row.usable and self.copy_callback))
        self.insert_button.setEnabled(bool(row and row.usable and self.insert_callback))

    def copy_selected(self):
        row=self._current()
        if not row or not row.usable or not self.copy_callback:return
        try:
            result=self.copy_callback(row.command)
            self.status.setText("Фраза скопирована." if result is not False else "Копирование отменено.")
        except (RuntimeError,OSError,ValueError) as exc:
            self.status.setText(f"Не удалось скопировать: {exc}")

    def insert_selected(self):
        row=self._current()
        if not row or not row.usable or not self.insert_callback:return
        try:
            result=self.insert_callback(row.command)
            self.status.setText("Фраза вставлена. Проверьте её и отправьте вручную." if result is not False
                else "Вставка отменена.")
        except (RuntimeError,OSError,ValueError) as exc:
            self.status.setText(f"Не удалось вставить: {exc}")

