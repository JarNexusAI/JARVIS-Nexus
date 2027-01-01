"""Read-only command history view, from an already-owned in-memory snapshot.

No disk reads, execution/replay, profile access, or clipboard ownership here.
The copy callback is optional and reached only by explicit user action.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from functools import lru_cache
from .action_center import history_command_text
from . import qt_colors

from PySide6.QtCore import Qt,QSize,QPointF
from PySide6.QtGui import QTextOption,QColor,QIcon,QPixmap,QPainter,QPen
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QBoxLayout,QLabel,QLineEdit,
    QComboBox,QListWidget,QListWidgetItem,QAbstractItemView,QPlainTextEdit,QPushButton,QSizePolicy,
    QStyledItemDelegate,QStyle,QStyleOptionViewItem)

MAX_ROWS=200
MAX_TEXT=4096
_TIME=re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d\Z")
_DATE=re.compile(r"(?:0[1-9]|[12]\d|3[01])\.(?:0[1-9]|1[0-2])\Z")


@dataclass(frozen=True)
class HistoryRow:
    command:str
    ok:bool
    date:str
    time:str
    truncated:bool=False
    redacted:bool=False

    @property
    def display_stamp(self):
        return " ".join(part for part in (self.date,self.time) if part) or "\u2014"


@dataclass(frozen=True)
class HistorySnapshot:
    rows:tuple[HistoryRow,...]
    omitted:int=0
    limited:bool=False
    available:bool=True

    @property
    def successful(self):return sum(row.ok for row in self.rows)
    @property
    def failed(self):return len(self.rows)-self.successful


def parse_history(values):
    """Validate only display records. Never repair or persist the original data."""
    if not isinstance(values,list):
        return HistorySnapshot((),available=False)
    rows=[];omitted=0
    for value in values[:MAX_ROWS]:
        if not isinstance(value,dict):
            omitted+=1;continue
        command=value.get("c");ok=value.get("ok")
        if not isinstance(command,str) or not command[:MAX_TEXT].strip() or type(ok) is not bool:
            omitted+=1;continue
        # A crafted NUL/surrogate must never reach Qt text or clipboard.
        safe,hidden=history_command_text(command,already_redacted=value.get("redacted") is True)
        bounded=safe[:MAX_TEXT]
        if any(ord(c)==0 or 0xD800<=ord(c)<=0xDFFF for c in bounded):
            omitted+=1;continue
        date=value.get("d");when=value.get("t")
        date=date if isinstance(date,str) and _DATE.fullmatch(date) else ""
        when=when if isinstance(when,str) and _TIME.fullmatch(when) else ""
        rows.append(HistoryRow(bounded,ok,date,when,len(safe)>MAX_TEXT,hidden))
    return HistorySnapshot(tuple(rows),omitted,len(values)>MAX_ROWS)


def _label(text="",role="sectionCaption"):
    label=QLabel(text);label.setObjectName(role);label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText);label.setMinimumWidth(0);return label


def _card():
    card=QWidget();card.setObjectName("card");card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
    card.setMinimumWidth(0);card.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
    layout=QVBoxLayout(card);layout.setContentsMargins(12,12,12,12);layout.setSpacing(8)
    return card,layout


class HistorySummary(QWidget):
    """Counters only count the retained, valid rows; missed is separate."""
    def __init__(self,parent=None):
        super().__init__(parent);self.setObjectName("chatCanvas");self.setMinimumWidth(0)
        root=QVBoxLayout(self);root.setContentsMargins(0,0,0,0);root.setSpacing(4)
        self.metrics=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.metrics.setContentsMargins(0,0,0,0);self.metrics.setSpacing(8)
        root.addLayout(self.metrics)
        self.values=[]
        for caption in ("\u0412\u044b\u043f\u043e\u043b\u043d\u0435\u043d\u043e",
                        "\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c",
                        "\u0411\u0435\u0437 \u043e\u0442\u0432\u0435\u0442\u0430"):
            card,box=_card();card.setObjectName("statusPill");box.setContentsMargins(10,7,10,7);box.setSpacing(0)
            metric=QHBoxLayout();metric.setSpacing(5);box.addLayout(metric)
            title=_label(caption);metric.addWidget(title,1)
            value=_label("\u2014","heroTitle");value.setAccessibleName(caption)
            value.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
            value.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Preferred)
            metric.addWidget(value)
            self.values.append(value);self.metrics.addWidget(card,1)
        self.caption=_label("");root.addWidget(self.caption)
        self.set_snapshot(HistorySnapshot((),available=False),None)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        direction=QBoxLayout.Direction.LeftToRight if self.width()>=365 else QBoxLayout.Direction.TopToBottom
        if self.metrics.direction()!=direction:self.metrics.setDirection(direction)
    def minimumSizeHint(self):
        result=super().minimumSizeHint();result.setWidth(0);return result
    def set_history(self,rows,missed=None):
        self.set_snapshot(parse_history(rows),missed)
    def set_snapshot(self,snapshot,missed):
        values=(snapshot.successful,snapshot.failed) if snapshot.available and (snapshot.rows or not snapshot.omitted) else ("\u2014","\u2014")
        missed=missed if type(missed) is int and missed>=0 else "\u2014"
        for label,value in zip(self.values,(*values,missed)):label.setText(str(value))
        self.caption.setText(
            "\u041f\u043e \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d\u043d\u044b\u043c \u043a\u043e\u043c\u0430\u043d\u0434\u0430\u043c (\u0434\u043e 200); \u0431\u0435\u0437 \u043e\u0442\u0432\u0435\u0442\u0430 \u2014 \u043e\u0442\u0434\u0435\u043b\u044c\u043d\u044b\u0439 \u0441\u0447\u0451\u0442\u0447\u0438\u043a."
            if snapshot.available else "\u0418\u0441\u0442\u043e\u0440\u0438\u044f \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430.")
        if snapshot.omitted:self.caption.setText(self.caption.text()+f" \u041d\u0435\u043a\u043e\u0440\u0440\u0435\u043a\u0442\u043d\u044b\u0445 \u0437\u0430\u043f\u0438\u0441\u0435\u0439: {snapshot.omitted}.")


_RESULT_ROLE=int(Qt.ItemDataRole.UserRole)+1


@lru_cache(maxsize=96)
def _status_icon(ok,ink):
    # Font-independent result symbols, cached by theme-derived ink.
    icon=QIcon()
    for dpr in (1.,2.):
        pm=QPixmap(round(16*dpr),round(16*dpr));pm.fill(Qt.GlobalColor.transparent)
        painter=QPainter(pm);painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        painter.scale(dpr,dpr)
        pen=QPen(QColor(ink),2.1);pen.setCapStyle(Qt.PenCapStyle.RoundCap);pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        if ok:
            painter.drawLine(QPointF(3.1,8.3),QPointF(6.4,11.5))
            painter.drawLine(QPointF(6.4,11.5),QPointF(13.,4.5))
        else:
            painter.drawLine(QPointF(4.,4.),QPointF(12.,12.))
            painter.drawLine(QPointF(4.,12.),QPointF(12.,4.))
        painter.end();pm.setDevicePixelRatio(dpr)
        for mode in (QIcon.Mode.Normal,QIcon.Mode.Active,QIcon.Mode.Selected,QIcon.Mode.Disabled):
            icon.addPixmap(pm,mode,QIcon.State.Off)
    return icon


class HistoryResultDelegate(QStyledItemDelegate):
    def initStyleOption(self,option,index):
        super().initStyleOption(option,index)
        ok=index.data(_RESULT_ROLE)
        if type(ok) is not bool:return
        selected=bool(option.state & QStyle.StateFlag.State_Selected)
        ink=qt_colors.glass_role("nav_ink" if selected else ("green" if ok else "red"))
        option.icon=_status_icon(ok,ink)
        option.decorationSize=QSize(16,16)
        option.features |= QStyleOptionViewItem.ViewItemFeature.HasDecoration


class CommandHistoryPanel(QWidget):
    """Native searchable command history, never an execution surface."""
    def __init__(self,copy_callback=None,parent=None,*,show_summary=True):
        super().__init__(parent);self.setObjectName("chatCanvas");self.copy_callback=copy_callback;self.setMinimumWidth(0)
        self._snapshot=HistorySnapshot((),available=False)
        root=QVBoxLayout(self);root.setContentsMargins(0,0,0,0);root.setSpacing(7)
        self.summary=HistorySummary()
        if show_summary:root.addWidget(self.summary)
        else:self.summary.hide();self.summary.setParent(self)
        card,box=_card();root.addWidget(card,1);self.card=card;self.card_layout=box
        self.heading=QBoxLayout(QBoxLayout.Direction.TopToBottom);self.heading.setSpacing(6)
        self.heading.addWidget(_label("\u0418\u0441\u0442\u043e\u0440\u0438\u044f \u043a\u043e\u043c\u0430\u043d\u0434","sectionTitle"))
        self.toolbar=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.toolbar.setSpacing(8)
        self.search=QLineEdit();self.search.setPlaceholderText("\u041f\u043e\u0438\u0441\u043a \u043f\u043e \u043a\u043e\u043c\u0430\u043d\u0434\u0430\u043c")
        self.search.setAccessibleName(self.search.placeholderText());self.search.setMinimumHeight(44);self.search.setMinimumWidth(0);self.search.setMaxLength(256)
        self.search.textChanged.connect(self._filter);self.toolbar.addWidget(self.search,1)
        self.filter=QComboBox();self.filter.setMinimumHeight(44);self.filter.setMinimumWidth(0)
        self.filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.filter.setMinimumContentsLength(8)
        for caption,value in (("\u0412\u0441\u0435",None),("\u0412\u044b\u043f\u043e\u043b\u043d\u0435\u043d\u043e",True),("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c",False)):
            self.filter.addItem(caption,value)
        self.filter.setAccessibleName("\u0424\u0438\u043b\u044c\u0442\u0440 \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442\u0430")
        self.filter.currentIndexChanged.connect(self._filter);self.toolbar.addWidget(self.filter)
        self.heading.addLayout(self.toolbar,1);box.addLayout(self.heading)
        self.body=QBoxLayout(QBoxLayout.Direction.TopToBottom);self.body.setSpacing(8)
        box.addLayout(self.body)
        left=QVBoxLayout();left.setSpacing(5);right=QVBoxLayout();right.setSpacing(5)
        self.body.addLayout(left,3);self.body.addLayout(right,2)
        self.count=_label("");left.addWidget(self.count)
        self.list=QListWidget();self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setAccessibleName("\u0417\u0430\u043f\u0438\u0441\u0438 \u0438\u0441\u0442\u043e\u0440\u0438\u0438")
        self.list.setIconSize(QSize(16,16));self.list.setItemDelegate(HistoryResultDelegate(self.list))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight);self.list.setUniformItemSizes(True)
        self.list.setMinimumWidth(0);self.list.setFixedHeight(84)
        self.list.currentItemChanged.connect(self._selection);left.addWidget(self.list);left.addStretch(1)
        self.detail=QPlainTextEdit();self.detail.setReadOnly(True);self.detail.setFixedHeight(90);self.detail.setMinimumWidth(0)
        self.detail.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.detail.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.detail.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.detail.setAccessibleName("\u0422\u0435\u043a\u0441\u0442 \u0432\u044b\u0431\u0440\u0430\u043d\u043d\u043e\u0439 \u043a\u043e\u043c\u0430\u043d\u0434\u044b")
        self.detail.setObjectName("reportText");self.detail.setTabChangesFocus(True)
        self.detail.setPlaceholderText("\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0437\u0430\u043f\u0438\u0441\u044c")
        detail_actions=QHBoxLayout();detail_actions.setSpacing(5)
        detail_actions.addWidget(_label("\u0422\u0435\u043a\u0441\u0442 \u043a\u043e\u043c\u0430\u043d\u0434\u044b"),1)
        self.copy_button=QPushButton("\u041a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u0442\u044c \u043a\u043e\u043c\u0430\u043d\u0434\u0443")
        self.copy_button.setObjectName("pill");self.copy_button.setMinimumHeight(44)
        self.copy_button.setAccessibleName(self.copy_button.text());self.copy_button.setToolTip(self.copy_button.text())
        self.copy_button.setVisible(bool(copy_callback));self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self.copy_selected);detail_actions.addWidget(self.copy_button)
        right.addLayout(detail_actions);right.addWidget(self.detail)
        self.note=_label("");right.addWidget(self.note);right.addStretch(1)
        box.addStretch(1)
        self._filter()
    def resizeEvent(self,event):
        super().resizeEvent(event)
        width=event.size().width()
        direction=QBoxLayout.Direction.LeftToRight if width>=470 else QBoxLayout.Direction.TopToBottom
        if self.toolbar.direction()!=direction:self.toolbar.setDirection(direction)
        wide=width>=580;compact=width<900
        split=QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        if self.heading.direction()!=split:self.heading.setDirection(split)
        if self.body.direction()!=split:self.body.setDirection(split)
        inset=10 if compact else 12
        self.card_layout.setContentsMargins(inset,inset,inset,inset)
        self.card_layout.setSpacing(6 if compact else 8)
        self.copy_button.setText("\u041a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u0442\u044c" if compact else self.copy_button.accessibleName())
        self.detail.setFixedHeight(90 if compact else 125)
        self._fit_list_height()

    def _fit_list_height(self):
        limit=156 if self.width()<900 else 204
        self.list.setFixedHeight(min(limit,max(84,12+36*self.list.count())))
    def minimumSizeHint(self):
        result=super().minimumSizeHint();result.setWidth(0);return result
    def set_history(self,rows,missed=None):
        self._set_snapshot(parse_history(rows),missed)
    def _set_snapshot(self,snapshot,missed):
        """Consume the fresh immutable, privacy-validated display snapshot."""
        self.summary.set_snapshot(snapshot,missed)
        if snapshot==self._snapshot:return
        selected=self._selected();self._snapshot=snapshot
        self._filter(prior=selected)
    def _selected(self):
        item=self.list.currentItem()
        if item is None:return None
        idx=item.data(Qt.ItemDataRole.UserRole)
        return self._snapshot.rows[idx] if type(idx) is int and 0<=idx<len(self._snapshot.rows) else None
    def _filter(self,*_args,prior=None):
        if prior is None:prior=self._selected()
        query=self.search.text().strip().casefold()
        status=self.filter.currentData();self.list.blockSignals(True);self.list.clear()
        selected_index=-1
        for i,row in enumerate(self._snapshot.rows):
            if status is not None and row.ok is not status:continue
            if query and query not in (row.command+" "+row.display_stamp).casefold():continue
            title=f"{row.display_stamp}  \u00b7  {' '.join(row.command.split())}"
            item=QListWidgetItem(title[:240]+("\u2026" if len(title)>240 else ""))
            item.setData(Qt.ItemDataRole.UserRole,i);item.setData(_RESULT_ROLE,row.ok)
            item.setData(Qt.ItemDataRole.AccessibleTextRole,
                ("\u0412\u044b\u043f\u043e\u043b\u043d\u0435\u043d\u043e" if row.ok else "\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c")+" "+row.display_stamp+": "+row.command[:240])
            if row==prior and selected_index<0:selected_index=self.list.count()
            self.list.addItem(item)
        if not self._snapshot.available:
            text="\u0416\u0443\u0440\u043d\u0430\u043b \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u0435\u043d."
        elif not self._snapshot.rows:
            text=("\u041d\u0435\u0442 \u043a\u043e\u0440\u0440\u0435\u043a\u0442\u043d\u044b\u0445 \u0437\u0430\u043f\u0438\u0441\u0435\u0439." if self._snapshot.omitted else "\u041a\u043e\u043c\u0430\u043d\u0434 \u043f\u043e\u043a\u0430 \u043d\u0435\u0442.")
        elif not self.list.count():
            text=f"Нет совпадений (0 из {len(self._snapshot.rows)})"
        else:
            text=f"\u041f\u043e\u043a\u0430\u0437\u0430\u043d\u043e: {self.list.count()} \u0438\u0437 {len(self._snapshot.rows)}"
        if self._snapshot.omitted:text+=f". \u041f\u0440\u043e\u043f\u0443\u0449\u0435\u043d\u043e \u043d\u0435\u043a\u043e\u0440\u0440\u0435\u043a\u0442\u043d\u044b\u0445: {self._snapshot.omitted}"
        if self._snapshot.limited:text+=". \u041b\u0438\u043c\u0438\u0442 200."
        self.count.setText(text)
        self._fit_list_height()
        self.list.setCurrentRow(selected_index if selected_index>=0 else -1)
        self.list.blockSignals(False);self._selection()
    def _selection(self,*_):
        row=self._selected()
        self.detail.setPlainText(row.command if row else "")
        self.copy_button.setEnabled(bool(self.copy_callback and row and not row.truncated and not row.redacted))
        if row is None:
            if not self._snapshot.available:
                placeholder,note="История недоступна","Нет доступных записей."
            elif not self._snapshot.rows:
                placeholder,note="Нет команд","Нет записей для просмотра."
            elif not self.list.count():
                placeholder,note="Нет совпадений","Измените поиск или фильтр."
            else:
                placeholder,note="Выберите запись","Выберите запись для просмотра."
            self.detail.setPlaceholderText(placeholder)
            self.detail.setAccessibleDescription(note)
            self.note.setText(note)
            return
        self.detail.setPlaceholderText("Выберите запись")
        result="Выполнено" if row.ok else "Не удалось"
        self.detail.setAccessibleDescription(result+". Только просмотр.")
        if row and row.redacted:
            self.note.setText("\u0421\u043e\u0434\u0435\u0440\u0436\u0438\u043c\u043e\u0435 \u0441\u043a\u0440\u044b\u0442\u043e; \u043a\u043e\u043f\u0438\u044f \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430.")
            return
        self.note.setText(
            "\u0414\u043b\u0438\u043d\u043d\u0430\u044f \u0437\u0430\u043f\u0438\u0441\u044c \u043e\u0431\u0440\u0435\u0437\u0430\u043d\u0430 \u0434\u043b\u044f \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u0430; \u043a\u043e\u043f\u0438\u044f \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430."
            if row and row.truncated else result+". Только просмотр.")
    def copy_selected(self):
        row=self._selected()
        if not row or row.truncated or row.redacted or not self.copy_callback:return
        try:ok=self.copy_callback(row.command) is not False
        except Exception:ok=False
        self.note.setText("\u0421\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043e." if ok else "\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u0442\u044c.")

