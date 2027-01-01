"""Compact read-only request rail: immutable safe display data, no replay or I/O."""
from __future__ import annotations
from dataclasses import replace
from html import escape
from PySide6.QtCore import Qt,QSize,QAbstractListModel,QModelIndex
from PySide6.QtGui import QShortcut,QKeySequence
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QListView,QPushButton,QAbstractItemView,QSizePolicy
from .qt_history import HistoryRow,HistorySnapshot,HistoryResultDelegate,parse_history,MAX_ROWS,MAX_TEXT,_RESULT_ROLE,_DATE,_TIME,history_command_text
from .chat_recent import _project,_HIDDEN_INPUT


def _safe_sidebar_row(row):
    """Reuse the proven recent-chat user classifier, never cache a raw command."""
    if not isinstance(row,HistoryRow) or type(row.ok) is not bool or not isinstance(row.command,str):return None
    # parse_history has validated the full command using the legacy audit classifier.
    # Do not run a stronger command classifier against a truncated private tail.
    if row.redacted:
        text,_=history_command_text(row.command,already_redacted=True)
    elif row.truncated or len(row.command)>MAX_TEXT:
        text=_HIDDEN_INPUT
    else:
        _,text=_project('user',row.command)
    if not isinstance(text,str) or not text.strip():return None
    if any(ord(c)==0 or 0xD800<=ord(c)<=0xDFFF for c in text):text=_HIDDEN_INPUT
    stamp_date=row.date if isinstance(row.date,str) and _DATE.fullmatch(row.date) else ''
    stamp_time=row.time if isinstance(row.time,str) and _TIME.fullmatch(row.time) else ''
    return replace(row, command=text, date=stamp_date,time=stamp_time,redacted=row.redacted or text!=row.command)


def _preview(command):
    single=' '.join(command.split())
    return single if len(single)<=95 else single[:94]+'…'


class RequestHistoryModel(QAbstractListModel):
    """Native virtual list; only safe immutable rows, no application actions."""
    def __init__(self,parent=None):
        super().__init__(parent);self.rows=()
    def rowCount(self,parent=QModelIndex()):return 0 if parent.isValid() else len(self.rows)
    def data(self,index,role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0<=index.row()<len(self.rows):return None
        row=self.rows[index.row()];stamp=row.display_stamp;status='Выполнено' if row.ok else 'Не удалось'
        if role==Qt.ItemDataRole.DisplayRole:return _preview(row.command)+'\n'+stamp+' · '+status
        if role==Qt.ItemDataRole.AccessibleTextRole:return row.command+'\n'+stamp+' · '+status
        if role==Qt.ItemDataRole.ToolTipRole:
            # Qt tooltips may interpret HTML. Escape all stored literal content.
            return '<p>'+escape(row.command).replace('\n','<br>')+'<br>'+escape(stamp+' · '+status)+'</p>'
        if role==Qt.ItemDataRole.SizeHintRole:return QSize(0,54)
        if role==_RESULT_ROLE:return row.ok
        return None
    def replace_rows(self,rows):
        self.beginResetModel();self.rows=tuple(rows);self.endResetModel()
    def prepend(self,row,limit):
        # Valid synchronized snapshots have exactly one safe row per raw record.
        # Remove the old bounded tail first; Qt preserves all surviving selections.
        if len(self.rows)>=limit:
            first=limit-1;last=len(self.rows)-1
            self.beginRemoveRows(QModelIndex(),first,last);self.rows=self.rows[:first];self.endRemoveRows()
        self.beginInsertRows(QModelIndex(),0,0);self.rows=(row,*self.rows);self.endInsertRows()


class RequestHistorySidebar(QWidget):
    """Compact scrollable completed-request history; copy only an explicit safe selection."""
    def __init__(self,copy_callback=None,parent=None):
        super().__init__(parent);self.setObjectName('chatCanvas');self.setMinimumWidth(0);self.copy_callback=copy_callback;self._raw_count=None
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        root=QVBoxLayout(self);root.setContentsMargins(3,4,3,4);root.setSpacing(6)
        title=QLabel('Последние запросы');title.setObjectName('sectionTitle');title.setWordWrap(True);title.setTextFormat(Qt.TextFormat.PlainText);root.addWidget(title)
        self.caption=QLabel('Нет сохранённых команд');self.caption.setObjectName('sectionCaption');self.caption.setTextFormat(Qt.TextFormat.PlainText);self.caption.setWordWrap(True);root.addWidget(self.caption)
        self.model=RequestHistoryModel(self);self.list=QListView(self);self.list.setObjectName('requestHistoryList');self.list.setAccessibleName('История запросов; выбор не запускает команду')
        self.list.setModel(self.model);self.list.setItemDelegate(HistoryResultDelegate(self.list));self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection);self.list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);self.list.setWordWrap(False);self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setMinimumWidth(0);self.list.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Expanding);root.addWidget(self.list,1)
        self.copy_button=QPushButton('Копировать запрос');self.copy_button.setObjectName('pill');self.copy_button.setAccessibleName('Копировать выбранный безопасный текст запроса');self.copy_button.setMinimumHeight(44);self.copy_button.setMinimumWidth(0);self.copy_button.setVisible(bool(copy_callback));self.copy_button.setEnabled(False);self.copy_button.clicked.connect(self.copy_selected);root.addWidget(self.copy_button)
        self._copy_shortcut=QShortcut(QKeySequence(QKeySequence.StandardKey.Copy),self.list);self._copy_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut);self._copy_shortcut.activated.connect(self.copy_selected)
        self.list.selectionModel().selectionChanged.connect(self._selection_changed)
    def minimumSizeHint(self):
        size=super().minimumSizeHint();size.setWidth(0);return size
    def _selected(self):
        index=self.list.currentIndex()
        if not index.isValid() or not self.list.selectionModel().isSelected(index) or not 0<=index.row()<len(self.model.rows):return None
        return self.model.rows[index.row()]
    def _selection_changed(self,*args):self.copy_button.setEnabled(bool(self.copy_callback and self._selected() is not None))
    def _caption(self,available=True):
        count=len(self.model.rows)
        self.caption.setText(f'Сохранено: {count} из {MAX_ROWS}' if count else ('Нет сохранённых команд' if available else 'История недоступна'))
    def set_snapshot(self,snapshot,*,raw_count):
        selected=self._selected()
        if not isinstance(snapshot,HistorySnapshot):snapshot=HistorySnapshot((),available=False)
        rows=tuple(safe for row in snapshot.rows[:MAX_ROWS] if (safe:=_safe_sidebar_row(row)) is not None)
        self._raw_count=raw_count if type(raw_count) is int and 0<=raw_count<=MAX_ROWS and snapshot.available and not snapshot.omitted and len(rows)==raw_count else None
        self.model.replace_rows(rows)
        if selected is not None and selected in rows:self.list.setCurrentIndex(self.model.index(rows.index(selected),0))
        self._caption(snapshot.available);self._selection_changed()
    def prepend_record(self,record,raw_count):
        """Fast exact single-row update; return False to request one full refresh."""
        if self._raw_count is None or len(self.model.rows)!=self._raw_count or type(raw_count) is not int or raw_count!=min(MAX_ROWS,self._raw_count+1):return False
        snapshot=parse_history([record])
        if not snapshot.available or snapshot.omitted or len(snapshot.rows)!=1:return False
        row=_safe_sidebar_row(snapshot.rows[0])
        if row is None:return False
        self.model.prepend(row,raw_count);self._raw_count=raw_count;self._caption();self._selection_changed();return True
    def copy_selected(self):
        row=self._selected()
        if row is None or self.copy_callback is None:return False
        try:self.copy_callback(row.command)
        except Exception:return False
        return True
