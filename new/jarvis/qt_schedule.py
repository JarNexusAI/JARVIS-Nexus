"""Native schedule management panel using injected, already-owned core APIs.

No imports of alarm/reminder managers here: a view must not start a worker, audio,
OS wake timer or notification. Read-only when exact mutation callbacks are absent.
"""
from __future__ import annotations
import copy
import datetime as dt
import math
import re
import threading

from PySide6.QtCore import Qt,Signal,QDate,QTime,QPointF,QRectF,QRect,QSize
from PySide6.QtGui import QPainter,QPen,QColor,QFont,QFontMetrics,QRadialGradient,QBrush
from PySide6.QtWidgets import (
    QWidget,QVBoxLayout,QHBoxLayout,QBoxLayout,QLabel,QPushButton,QListWidget,QListWidgetItem,
    QAbstractItemView,QStyledItemDelegate,QStyleOptionViewItem,QStyle,QMessageBox,QSizePolicy,QDialog,QDialogButtonBox,QLineEdit,QSpinBox,QComboBox,QDateEdit,QTimeEdit,QCheckBox,
)

_MAX_ITEMS=100
_MAX_REMINDER_ROWS=300
_REQUIRED_REMINDER={"id","message","interval_seconds","next_at","enabled","created_at"}
_REQUIRED_ALARM={"revision","enabled","active","at","snooze_at","daily"}

def _label(text="",role="sectionCaption"):
    item=QLabel(text)
    item.setObjectName(role)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setWordWrap(True)
    item.setMinimumWidth(0)
    return item

def _card(title,caption=None):
    panel=QWidget()
    panel.setObjectName("card")
    panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
    panel.setMinimumWidth(0)
    panel.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
    box=QVBoxLayout(panel);box.setContentsMargins(12,12,12,12);box.setSpacing(7)
    box.addWidget(_label(title,"sectionTitle"))
    if caption:box.addWidget(_label(caption))
    return panel,box

def _button(text,slot,role="pill"):
    b=QPushButton(text);b.setObjectName(role);b.setMinimumHeight(44)
    b.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
    b.setMinimumWidth(0)
    b.clicked.connect(slot)
    return b

def _local_time(value):
    try:
        if isinstance(value,bool):return ""
        raw=float(value)
        if not math.isfinite(raw) or raw<=0:return ""
        return dt.datetime.fromtimestamp(raw).strftime("%d.%m.%Y, %H:%M")
    except (ValueError,TypeError,OverflowError,OSError):return ""

def _alarm_time(value):
    try:
        if not isinstance(value,str) or not value:return ""
        return dt.datetime.fromisoformat(value).strftime("%d.%m.%Y, %H:%M")
    except (TypeError,ValueError):return ""

def _interval(value):
    if type(value) is not int or value<60 or value>365*24*3600:return ""
    parts=[]
    for unit,count in (("дн.",86400),("ч",3600),("мин",60),("сек",1)):
        if value>=count:
            quotient,value=divmod(value,count)
            parts.append(f"{quotient} {unit}")
    return " ".join(parts)

_CONDITIONAL_STATES={"waiting_due":"Ожидает времени","waiting_process":"Ожидает завершения процесса",
    "unknown":"Состояние не подтверждено","ready":"Ожидает сохранения"}

def _conditional_valid(row):
    if not isinstance(row,dict) or row.get("kind")!="conditional":return False
    return (isinstance(row.get("id"),str) and bool(re.fullmatch(r"cond-[0-9a-f]{24}",row["id"]))
        and isinstance(row.get("process"),str) and bool(re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,60}\.exe",row["process"],re.ASCII))
        and ".." not in row["process"] and type(row.get("status")) is str and row["status"] in _CONDITIONAL_STATES
        and type(row.get("interval_seconds")) is int and row["interval_seconds"]==0)

def _conditional_caption(row):
    return _CONDITIONAL_STATES[row["status"]]+" · "+row["process"] if _conditional_valid(row) else ""

def _reminder_timing(row):
    if row.get("kind")=="conditional":return _conditional_caption(row)
    if row.get("kind")=="once":
        return "Однократно" if type(row.get("interval_seconds")) is int and row["interval_seconds"]==0 else ""
    if "kind" in row and row["kind"]!="recurring":return ""
    return _interval(row.get("interval_seconds"))


def _observe(callback):
    if callback is None:return (False,None,"Нет безопасного подключения к планировщику.")
    try:return (True,copy.deepcopy(callback()),"")
    except Exception as exc:return (False,None,str(exc))

def _default_submit(job):
    threading.Thread(target=job,daemon=True,name="JARVIS-schedule-panel").start()


_PLAN_ROW_ROLE=int(Qt.ItemDataRole.UserRole)+17

class PlanningRowDelegate(QStyledItemDelegate):
    """Native selection, keyboard and identity retained; paint two real data lines."""
    def sizeHint(self,option,index):
        original=super().sizeHint(option,index)
        if index.data(_PLAN_ROW_ROLE):original.setHeight(49)
        return original
    def paint(self,painter,option,index):
        data=index.data(_PLAN_ROW_ROLE)
        if not isinstance(data,(list,tuple)) or len(data)!=3:
            super().paint(painter,option,index);return
        from . import qt_colors
        title,subtitle,kind=map(str,data);opt=QStyleOptionViewItem(option);self.initStyleOption(opt,index)
        opt.text="";style=opt.widget.style() if opt.widget else None
        if style is not None:style.drawControl(QStyle.ControlElement.CE_ItemViewItem,opt,painter,opt.widget)
        painter.save();painter.setClipRect(option.rect);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect=option.rect.adjusted(7,3,-8,-3);center=QPointF(rect.left()+13,rect.center().y())
        accent=QColor(qt_colors.glass_role("graph_primary"));ink=QColor(qt_colors.glass_role("ink"))
        selected=bool(option.state&QStyle.StateFlag.State_Selected)
        if selected:ink=QColor(qt_colors.glass_role("nav_ink"))
        secondary=QColor(ink);secondary.setAlpha(175 if selected else 190)
        # A neutral outlined clock or automation glyph, not emoji/raster.
        painter.setPen(QPen(accent,1));painter.drawEllipse(center,11,11)
        if kind=="rule":
            for dx,dy in ((-5,-3),(4,3)):
                painter.drawRect(QRectF(center.x()+dx-2,center.y()+dy-2,4,4))
            painter.drawLine(QPointF(center.x()-3,center.y()-2),QPointF(center.x()+2,center.y()+2))
        else:
            painter.drawLine(center,QPointF(center.x(),center.y()-5))
            painter.drawLine(center,QPointF(center.x()+4,center.y()+2))
        x=int(center.x()+20);available=max(1,rect.right()-x-(16 if selected else 0))
        font=QFont(option.font);font.setPixelSize(13);font.setWeight(QFont.Weight.DemiBold);painter.setFont(font);painter.setPen(ink)
        painter.drawText(QRect(x,rect.top(),available,rect.height()//2),Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(font).elidedText(title,Qt.TextElideMode.ElideRight,available))
        font.setPixelSize(11);font.setWeight(QFont.Weight.Normal);painter.setFont(font);painter.setPen(secondary)
        painter.drawText(QRect(x,rect.top()+rect.height()//2,available,rect.height()-rect.height()//2),Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(font).elidedText(subtitle,Qt.TextElideMode.ElideRight,available))
        if selected:
            painter.setPen(QPen(accent,1.4));cx=rect.right()-5;cy=rect.center().y()
            painter.drawLine(QPointF(cx-5,cy),QPointF(cx-2,cy+3));painter.drawLine(QPointF(cx-2,cy+3),QPointF(cx+3,cy-3))
        painter.restore()


class SelectionDial(QWidget):
    """Static exact selected value, never a clock, playback or telemetry feed."""
    def __init__(self,parent=None):
        super().__init__(parent);self.setObjectName("profileField");self._value=""
        self.setMinimumWidth(0);self.setFixedHeight(148);self.hide()
    def set_value(self,value):
        self._value=str(value or "").strip();self.setAccessibleName(self._value)
        self.setToolTip(self._value);self.setVisible(bool(self._value));self.update()
    def paintEvent(self,event):
        if not self._value:return
        from . import qt_colors
        painter=QPainter(self);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center=QPointF(self.width()/2,self.height()/2);radius=max(8,min(self.width(),self.height())/2-5)
        ink=QColor(qt_colors.glass_role("ink"));accent=QColor(qt_colors.glass_role("graph_primary"))
        halo=QRadialGradient(center,radius);near=QColor(accent);near.setAlpha(32);far=QColor(accent);far.setAlpha(0)
        halo.setColorAt(0,near);halo.setColorAt(1,far);border=QColor(accent);border.setAlpha(85)
        painter.setBrush(QBrush(halo));painter.setPen(QPen(border,1));painter.drawEllipse(center,radius,radius)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(60):
            angle=i*math.pi/30;inner=radius-(7 if i%5==0 else 4)
            tick=QColor(accent);tick.setAlpha(160 if i%5==0 else 85);painter.setPen(QPen(tick,1))
            painter.drawLine(QPointF(center.x()+math.sin(angle)*inner,center.y()-math.cos(angle)*inner),
                             QPointF(center.x()+math.sin(angle)*(radius-2),center.y()-math.cos(angle)*(radius-2)))
        font=QFont(self.font());font.setPixelSize(max(14,min(22,round(radius*.42))));font.setWeight(QFont.Weight.Bold)
        painter.setFont(font);painter.setPen(ink)
        text=painter.fontMetrics().elidedText(self._value,Qt.TextElideMode.ElideRight,max(10,int(radius*1.55)))
        painter.drawText(QRectF(center.x()-radius,center.y()-radius,radius*2,radius*2),Qt.AlignmentFlag.AlignCenter,text)


class SchedulePanel(QWidget):
    """Existing reminders/alarm snapshots; mutations require confirmed exact callback.

    Callbacks: list_reminders() -> list[dict]; alarm_snapshot() -> snapshot dict
    (or status string for legacy read-only); cancel_reminder_exact(id, expected)
    and cancel_alarm_pending(expected) -> bool. No generic cancel-by-text.
    Call refresh() only when the enclosing Action Center opens.
    """
    result=Signal(int,object)

    def __init__(self,list_reminders=None,alarm_snapshot=None,
                 cancel_reminder_exact=None,cancel_alarm_pending=None,
                 submit=None,parent=None,*,add_reminder_ui=None,add_alarm_ui=None):
        super().__init__(parent)
        self.list_reminders=list_reminders
        self.alarm_snapshot=alarm_snapshot
        self.cancel_reminder_exact=cancel_reminder_exact
        self.add_reminder_ui=add_reminder_ui
        self.add_alarm_ui=add_alarm_ui
        self._alarm_valid=False
        self._alarm_wake_warning=None
        self._rows_valid=False
        self._reminder_fresh=False
        self.cancel_alarm_pending=cancel_alarm_pending
        self.submit=submit or _default_submit
        self._request=0
        self._section="both"
        self._busy=False
        self._rows=[]
        self._alarm=None
        self._alarm_rows=[]
        self._alarm_collection=False
        self.result.connect(self._finish,Qt.ConnectionType.QueuedConnection)
        self.setMinimumWidth(0)
        root=QVBoxLayout(self);root.setContentsMargins(0,0,0,0);root.setSpacing(10)
        self.schedule_root=root
        header,header_box=_card("Напоминания и будильник",
            "Локальные расписания. Отмена возможна только после выбора и подтверждения.")
        header.setObjectName("chatCanvas")
        root.addWidget(header)
        title=header_box.takeAt(0).widget()
        caption=header_box.takeAt(0).widget()
        self.schedule_heading=(title,caption)
        self._combined_heading=(title.text(),caption.text())
        header_row=QHBoxLayout();header_row.setSpacing(8)
        self.header_row=header_row
        headline=QVBoxLayout();headline.setSpacing(3)
        headline.addWidget(title);headline.addWidget(caption)
        title.setObjectName("sectionTitle")
        header_row.addLayout(headline,1)
        self.refresh_button=_button("Обновить расписание",self.refresh)
        header_row.addWidget(self.refresh_button)
        header_box.addLayout(header_row)
        self.refresh_button.setAccessibleName(self.refresh_button.text())
        self.header=header
        self.status=_label("Откройте расписание, чтобы обновить данные.")
        headline.addWidget(self.status)
        self.status.setAccessibleDescription(caption.text())
        self.refresh_button.setToolTip(caption.text())

        alarm,alarm_box=_card("Будильники","Все ожидающие и звучащие будильники; выберите конкретный для отмены.")
        self.cards=QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.cards.setContentsMargins(0,0,0,0);self.cards.setSpacing(10)
        root.addLayout(self.cards,1)
        self.alarm_card=alarm
        self.alarm_caption=alarm_box.itemAt(1).widget()
        alarm.setObjectName("chatCanvas");alarm_box.setContentsMargins(0,0,0,0)
        list_card,list_box=_card("\u0423\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u043d\u044b\u0435 \u0431\u0443\u0434\u0438\u043b\u044c\u043d\u0438\u043a\u0438")
        detail_card,detail_box=_card("\u0412\u044b\u0431\u0440\u0430\u043d\u043d\u044b\u0439 \u0431\u0443\u0434\u0438\u043b\u044c\u043d\u0438\u043a")
        # The historical heading/caption remain available for accessible context;
        # the list and detail cards supply the visible, more precise headings.
        alarm_box.itemAt(0).widget().hide();self.alarm_caption.hide()
        self.alarm_body=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.alarm_body.setSpacing(8)
        self.alarm_body.addWidget(list_card,3);self.alarm_body.addWidget(detail_card,2);alarm_box.addLayout(self.alarm_body)
        self.alarm_list_box=list_box;self.alarm_detail_box=detail_box
        self.cards.addWidget(alarm,2)
        self.alarm_text=_label("Состояние не загружено.","sectionCaption")
        list_box.addWidget(self.alarm_text)
        self.alarm_list=QListWidget()
        self.alarm_list.setAccessibleName("Установленные будильники")
        self.alarm_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.alarm_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.alarm_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.alarm_list.setMinimumWidth(0)
        self.alarm_list.setFixedHeight(84)
        self.alarm_list.setUniformItemSizes(True)
        self.alarm_list.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self.alarm_list.hide()
        list_box.addWidget(self.alarm_list,1)
        self.alarm_dial=SelectionDial();detail_box.addWidget(self.alarm_dial)
        self.alarm_note=_label("")
        detail_box.addWidget(self.alarm_note)
        self.cancel_alarm_button=_button("Отменить выбранный будильник",self.cancel_alarm)
        detail_box.addStretch(1)
        self.cancel_alarm_button.setAccessibleName(self.cancel_alarm_button.text())
        self.cancel_alarm_button.setToolTip(self.cancel_alarm_button.text())
        self.alarm_actions=QBoxLayout(QBoxLayout.Direction.TopToBottom);self.alarm_actions.setSpacing(6)
        self.alarm_actions.addWidget(self.cancel_alarm_button,0,Qt.AlignmentFlag.AlignLeft)
        self.add_alarm_button=_button("\u041f\u043e\u0441\u0442\u0430\u0432\u0438\u0442\u044c \u0431\u0443\u0434\u0438\u043b\u044c\u043d\u0438\u043a",self.add_alarm,"accent")
        self.add_alarm_button.setAccessibleName(self.add_alarm_button.text())
        self.add_alarm_button.setVisible(bool(self.add_alarm_ui))
        self.alarm_actions.addWidget(self.add_alarm_button,0,Qt.AlignmentFlag.AlignLeft)
        self.alarm_actions.addStretch(1)
        detail_box.addLayout(self.alarm_actions)

        recurring,recurring_box=_card("Активные напоминания",
            "Разовые и повторяющиеся напоминания. Разовые работают до закрытия JARVIS.")
        self.reminders_card=recurring
        self.reminder_caption=recurring_box.itemAt(1).widget()
        recurring.setObjectName("chatCanvas");recurring_box.setContentsMargins(0,0,0,0)
        list_card,list_box=_card("\u0410\u043a\u0442\u0438\u0432\u043d\u044b\u0435 \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u044f")
        detail_card,detail_box=_card("\u0412\u044b\u0431\u0440\u0430\u043d\u043d\u043e\u0435 \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0435")
        recurring_box.itemAt(0).widget().hide();self.reminder_caption.hide()
        self.reminder_body=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.reminder_body.setSpacing(8)
        self.reminder_body.addWidget(list_card,3);self.reminder_body.addWidget(detail_card,2);recurring_box.addLayout(self.reminder_body)
        self.schedule_boxes=(self.alarm_list_box,self.alarm_detail_box,list_box,detail_box)
        self.schedule_header_box=header_box
        self.cards.addWidget(recurring,3)
        self.count=_label("")
        list_box.addWidget(self.count)
        self.reminder_list=QListWidget()
        self.reminder_list.setAccessibleName("Активные напоминания")
        self.reminder_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.reminder_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.reminder_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.reminder_list.setMinimumWidth(0)
        self.reminder_list.setFixedHeight(84)
        self.reminder_list.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self.reminder_list.setUniformItemSizes(True)
        list_box.addWidget(self.reminder_list,1)
        self.reminder_dial=SelectionDial();detail_box.addWidget(self.reminder_dial)
        self.selected_detail=_label("")
        self.selected_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|
            Qt.TextInteractionFlag.TextSelectableByKeyboard)
        detail_box.addWidget(self.selected_detail)
        detail_box.addStretch(1)
        self.cancel_reminder_button=_button("Отменить выбранное",self.cancel_reminder)
        self.cancel_reminder_button.setAccessibleName(self.cancel_reminder_button.text());self.cancel_reminder_button.setToolTip(self.cancel_reminder_button.text())
        self.reminder_actions=QBoxLayout(QBoxLayout.Direction.TopToBottom);self.reminder_actions.setSpacing(6)
        self.reminder_actions.addWidget(self.cancel_reminder_button,0,Qt.AlignmentFlag.AlignLeft)
        self.add_reminder_button=_button("\u0414\u043e\u0431\u0430\u0432\u0438\u0442\u044c \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0435",self.add_reminder,"accent")
        self.add_reminder_button.setAccessibleName(self.add_reminder_button.text())
        self.add_reminder_button.setVisible(bool(self.add_reminder_ui))
        self.reminder_actions.addWidget(self.add_reminder_button,0,Qt.AlignmentFlag.AlignLeft)
        self.reminder_actions.addStretch(1)
        detail_box.addLayout(self.reminder_actions)
        self.reminder_list.currentRowChanged.connect(self._select_reminder)
        self.alarm_list.currentRowChanged.connect(self._select_alarm)
        self.voice_hint=_label("Голосовые команды JARVIS также доступны. "
            "Например: «напоминай каждые 30 минут выпить воды».")
        self._reminders_hint=self.voice_hint.text()
        root.addWidget(self.voice_hint)
        self._sync()

    def enable_reference_view(self):
        from .qt_sections import ReferenceDivider
        self._external_toolbar=True
        self.setObjectName("card");self.setProperty("constructorBody",True);self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.schedule_root.setContentsMargins(1,5,1,5)
        self.header.setContentsMargins(11,0,11,0);self.voice_hint.setContentsMargins(11,0,11,0)
        self._body_dividers=[]
        for body in (self.alarm_body,self.reminder_body):
            for index in (0,1):body.itemAt(index).widget().setObjectName("profileField")
            divider=ReferenceDivider(True);body.insertWidget(1,divider,0)
            body.setSpacing(0);self._body_dividers.append(divider)
        for widget in (self.reminder_list,self.alarm_list):
            widget.setItemDelegate(PlanningRowDelegate(widget))
        self._adapt_schedule(self.width())

    def select_section(self,section):
        """Show just one existing card without resetting its exact snapshot."""
        if section not in ("both","reminders","alarms"):raise ValueError(section)
        self._section=section
        self.alarm_card.setVisible(section!="reminders")
        self.reminders_card.setVisible(section!="alarms")
        # Creation is a section-wide action, not an operation on the selected row.
        # Move the same existing button, preserving callback and accessibility.
        for button,actions,owner,callback in ((self.add_reminder_button,self.reminder_actions,"reminders",self.add_reminder_ui),(self.add_alarm_button,self.alarm_actions,"alarms",self.add_alarm_ui)):
            if section=="both":
                if self.header_row.indexOf(button)>=0:
                    self.header_row.removeWidget(button);actions.insertWidget(1,button,0,Qt.AlignmentFlag.AlignLeft)
                button.setVisible(bool(callback))
            else:
                if actions.indexOf(button)>=0:
                    actions.removeWidget(button);self.header_row.addWidget(button)
                button.setVisible(section==owner and bool(callback))
        if section=="reminders":
            heading=("Напоминания","Создавайте, просматривайте и отменяйте напоминания.")
        elif section=="alarms":
            heading=("Будильники","Управляйте одноразовым или ежедневным будильником.")
        else:heading=self._combined_heading
        for label,text in zip(self.schedule_heading,heading):label.setText(text)
        self.status.setAccessibleDescription(heading[1]);self.refresh_button.setToolTip(heading[1])
        self.voice_hint.setText("Голосовая команда: «поставь будильник на 07:30»." if section=="alarms" else self._reminders_hint)
        self._adapt_schedule(self.width())

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._adapt_schedule(event.size().width())

    def _adapt_schedule(self,width):
        # Layout only: same list, exact callbacks, selected snapshot and text.
        compact=width<600
        combined=self._section=="both"
        wide=width>=740 and combined
        side=width>=(510 if getattr(self,"_external_toolbar",False) else 590) and not combined
        from .qt_sections import reference_short_height
        short_height=getattr(self,"_external_toolbar",False) and reference_short_height(self)
        self.schedule_root.setSpacing(4 if short_height else 7 if compact else 8)
        self.cards.setSpacing(8)
        self.schedule_header_box.setContentsMargins(0,0,0,0)
        self.schedule_header_box.setSpacing(4)
        for box in self.schedule_boxes:
            inset=7 if short_height else 10 if compact else 12
            box.setContentsMargins(inset,inset,inset,inset)
            box.setSpacing(6)
        title,caption=self.schedule_heading
        title.setVisible(not getattr(self,"_external_toolbar",False));caption.setVisible(not compact and combined)
        self.alarm_caption.hide();self.reminder_caption.hide()
        # Prefer readable explicit primary labels; shorten only when the
        # inspector itself is narrow, retaining the full accessible name.
        short=side or compact
        self.cancel_alarm_button.setText("\u041e\u0442\u043c\u0435\u043d\u0438\u0442\u044c" if short else self.cancel_alarm_button.accessibleName())
        self.add_alarm_button.setText("\u041f\u043e\u0441\u0442\u0430\u0432\u0438\u0442\u044c" if compact else self.add_alarm_button.accessibleName())
        self.add_alarm_button.setToolTip(self.add_alarm_button.accessibleName())
        self.cancel_reminder_button.setText("\u041e\u0442\u043c\u0435\u043d\u0438\u0442\u044c" if short else self.cancel_reminder_button.accessibleName())
        self.add_reminder_button.setText("\u0414\u043e\u0431\u0430\u0432\u0438\u0442\u044c" if compact else self.add_reminder_button.accessibleName())
        self.add_reminder_button.setToolTip(self.add_reminder_button.accessibleName())
        self.refresh_button.setText("\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u044c")
        direction=QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        if self.cards.direction()!=direction:self.cards.setDirection(direction)
        body_direction=QBoxLayout.Direction.LeftToRight if side else QBoxLayout.Direction.TopToBottom
        for body in (self.alarm_body,self.reminder_body):
            if body.direction()!=body_direction:body.setDirection(body_direction)
        for divider in getattr(self,"_body_dividers",()):
            divider.orient(side)
        available=(width-8)*2//5-24 if side else ((width-8)//2-24 if wide else width-24)
        for layout,buttons in ((self.alarm_actions,(self.cancel_alarm_button,self.add_alarm_button)),(self.reminder_actions,(self.cancel_reminder_button,self.add_reminder_button))):
            shown=[b for b in buttons if not b.isHidden()]
            need=sum(max(b.minimumWidth(),b.sizeHint().width()) for b in shown)+6
            layout.setDirection(QBoxLayout.Direction.LeftToRight if available>=need else QBoxLayout.Direction.TopToBottom)
        if getattr(self,"_external_toolbar",False):
            for widget in (self.reminder_list,self.alarm_list):
                widget.setMinimumHeight(84);widget.setMaximumHeight(16777215 if side else 180)
                widget.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
            dial_height=90 if short_height else 108 if width<700 or self.height()<350 else 148
            self.reminder_dial.setFixedHeight(dial_height);self.alarm_dial.setFixedHeight(dial_height)
        self.cards.invalidate();self.updateGeometry()

    def minimumSizeHint(self):
        result=super().minimumSizeHint();result.setWidth(0);return result

    def _selected(self):
        index=self.reminder_list.currentRow()
        return self._rows[index] if 0<=index<len(self._rows) else None

    def _safe_reminder(self,row):
        if not isinstance(row,dict) or not _REQUIRED_REMINDER.issubset(row):return False
        identifier=row.get("id")
        return bool(((_conditional_valid(row)) if row.get("kind")=="conditional" else isinstance(identifier,str) and 0<len(identifier)<=16)
            and row.get("enabled") is True and isinstance(row.get("message"),str)
            and row["message"].strip() and _reminder_timing(row)
            and _local_time(row["next_at"]) and _local_time(row["created_at"])
            and sum(other.get("id")==identifier for other in self._rows)==1)

    def _selected_alarm(self):
        if not self._alarm_collection:return self._alarm
        index=self.alarm_list.currentRow()
        return self._alarm_rows[index] if 0<=index<len(self._alarm_rows) else None

    @staticmethod
    def _valid_alarm_row(a,revision):
        return bool(isinstance(a,dict) and (_REQUIRED_ALARM|{"id","ringing_at"}).issubset(a)
            and isinstance(a["id"],str) and 0<len(a["id"])<=32 and type(a["revision"]) is int and a["revision"]==revision
            and type(a["enabled"]) is bool and type(a["active"]) is bool and type(a["daily"]) is bool
            and (a["active"] or a["enabled"]) and (not a["enabled"] or _alarm_time(a["snooze_at"] or a["at"]))
            and (a["ringing_at"] is None or (a["active"] and _alarm_time(a["ringing_at"]))))

    @classmethod
    def _valid_alarm_collection(cls,a):
        if not isinstance(a,dict) or type(a.get("revision")) is not int or a["revision"]<0 or not isinstance(a.get("alarms"),list):return False
        rows=a["alarms"]
        return (len(rows)<=_MAX_ITEMS and all(cls._valid_alarm_row(r,a["revision"]) for r in rows)
                and len({r["id"] for r in rows})==len(rows))

    def _safe_alarm(self):
        a=self._selected_alarm()
        if self._alarm_collection:
            return bool(self._valid_alarm_collection(self._alarm) and self._valid_alarm_row(a,self._alarm["revision"]))
        return bool(isinstance(a,dict) and _REQUIRED_ALARM.issubset(a)
            and type(a.get("revision")) is int and a["revision"]>=0
            and a.get("enabled") is True and a.get("active") is False
            and isinstance(a.get("daily"),bool)
            and _alarm_time(a.get("snooze_at") or a.get("at")))

    def _safe_alarm_add(self):
        a=self._alarm
        if self._alarm_collection:return bool(self._alarm_valid and self._valid_alarm_collection(a) and len(self._alarm_rows)<_MAX_ITEMS)
        return bool(self._alarm_valid and isinstance(a,dict) and _REQUIRED_ALARM.issubset(a)
            and type(a.get("revision")) is int and a["revision"]>=0 and a.get("enabled") is False
            and a.get("active") is False and a.get("at") is None and a.get("snooze_at") is None
            and type(a.get("daily")) is bool)

    def _sync(self):
        self.refresh_button.setEnabled(not self._busy and bool(self.list_reminders or self.alarm_snapshot))
        self.cancel_reminder_button.setEnabled(not self._busy and self._reminder_fresh and bool(self.cancel_reminder_exact)
            and self._safe_reminder(self._selected()))
        self.add_reminder_button.setEnabled(not self._busy and self._rows_valid and len(self._rows)<_MAX_REMINDER_ROWS and bool(self.add_reminder_ui))
        self.add_alarm_button.setEnabled(not self._busy and bool(self.add_alarm_ui) and self._safe_alarm_add())
        self.cancel_alarm_button.setEnabled(not self._busy and self._alarm_valid and bool(self.cancel_alarm_pending) and self._safe_alarm())

    def _invalidate_snapshot(self,kind):
        # A failed submission/operation leaves the last displayed snapshot
        # unconfirmed. Keep it visible, but require a fresh read before retry.
        if kind=="refresh" or kind.startswith("reminder_"):
            self._rows_valid=False;self._reminder_fresh=False
        if kind=="refresh" or kind.startswith("alarm_"):
            self._alarm_valid=False

    def _launch(self,kind,fn):
        if self._busy:return
        self._busy=True
        self._request+=1
        ident=self._request
        self._sync()
        def work():
            if ident!=self._request:return # superseded before callback started
            try:payload=(kind,fn(),"")
            except Exception as exc:payload=(kind,None,str(exc))
            try:self.result.emit(ident,payload)
            except RuntimeError:pass  # enclosing view may have been destroyed
        try:self.submit(work)
        except Exception as exc:
            # submit may have enqueued work before raising; ignore any late
            # completion and require a new exact snapshot, never retry blindly.
            self._request+=1;self._busy=False
            self._invalidate_snapshot(kind);self._sync()
            self.status.setText("Не удалось подтвердить запуск запроса. Обновите расписание. "+str(exc))

    def refresh(self):
        if self._busy:return
        self.status.setText("Обновляю расписание…")
        self._refresh_after("")

    def _refresh_after(self,message):
        # Independent snapshots: an unavailable alarm must not hide reminders.
        list_fn=self.list_reminders
        alarm_fn=self.alarm_snapshot
        self._launch("refresh",lambda:(_observe(list_fn),_observe(alarm_fn),message))

    def _finish(self,ident,payload):
        if ident!=self._request:return
        kind,value,error=payload
        self._busy=False
        if error:
            self._invalidate_snapshot(kind)
            self.status.setText("Не удалось выполнить действие: "+error+" Обновите расписание.")
            self._sync()
            return
        if kind=="refresh":
            recurring,alarm,message=value
            reminders_valid=self._show_reminders(recurring)
            self._reminder_fresh=bool(reminders_valid)
            self._rows_valid=bool(reminders_valid and isinstance(recurring[1],list)
                and len(self._rows)==len(recurring[1]) and all(self._safe_reminder(row) for row in self._rows))
            alarm_valid=self._show_alarm(alarm)
            self._alarm_valid=bool(alarm_valid and isinstance(alarm[1],dict))
            failed=(not reminders_valid if self._section=="reminders" else not alarm_valid if self._section=="alarms" else not reminders_valid or not alarm_valid)
            self.status.setText((message+" " if message else "")+
                ("Часть расписания недоступна." if failed else "Расписание обновлено."))
            self._sync()
            return
        if kind=="alarm_add":
            state=value.get("snapshot") if isinstance(value,dict) else None
            new_row=value.get("alarm") if isinstance(value,dict) else None
            if isinstance(state,dict) and "alarms" in state:
                good=bool(self._valid_alarm_collection(state) and self._valid_alarm_row(new_row,state["revision"])
                    and new_row in state["alarms"] and new_row["enabled"] and not new_row["active"]
                    and _alarm_time(new_row["at"]) and type(value.get("wake_armed")) is bool)
            else:
                good=bool(isinstance(state,dict) and _REQUIRED_ALARM.issubset(state)
                    and state["enabled"] is True and state["active"] is False
                    and _alarm_time(state["at"]) and type(value.get("wake_armed")) is bool)
            self._alarm_valid=False
            self._alarm_wake_warning=copy.deepcopy(state) if good and not value["wake_armed"] else None
            if good:
                message="\u0411\u0443\u0434\u0438\u043b\u044c\u043d\u0438\u043a \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d."
                if not value["wake_armed"]:
                    message+=" \u041f\u0440\u043e\u0431\u0443\u0436\u0434\u0435\u043d\u0438\u0435 \u041f\u041a \u0438\u0437 \u0441\u043d\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e; \u043d\u0435 \u0437\u0430\u043a\u0440\u044b\u0432\u0430\u0439\u0442\u0435 JARVIS."
            else:message="\u0421\u043e\u0437\u0434\u0430\u043d\u0438\u0435 \u0431\u0443\u0434\u0438\u043b\u044c\u043d\u0438\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e."
            self._refresh_after(message)
            return
        if kind=="reminder_add":
            good=bool(isinstance(value,dict) and _REQUIRED_REMINDER.issubset(value)
                      and value.get("enabled") is True and isinstance(value.get("id"),str)
                      and value["id"] and _reminder_timing(value)
                      and _local_time(value["next_at"]))
            self._rows_valid=False;self._reminder_fresh=False
            message=("\u041d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0435 \u0441\u043e\u0437\u0434\u0430\u043d\u043e." if good else
                     "\u0421\u043e\u0437\u0434\u0430\u043d\u0438\u0435 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e.")
            self._refresh_after(message)
            return
        self._invalidate_snapshot(kind)
        if value is True:
            message="Напоминание отменено." if kind=="reminder_cancel" else "Будильник отменён."
        else:
            message="Запись уже изменилась или недоступна; отмена не выполнена."
        self._refresh_after(message)

    def _show_reminders(self,observation):
        ok,data,error=observation
        selected=self._selected()
        prior=selected.get("id") if selected else None
        self._rows=[]
        self.reminder_list.blockSignals(True);self.reminder_list.clear()
        valid=ok and isinstance(data,list) and len(data)<=_MAX_REMINDER_ROWS
        if not valid:
            self.count.setText("Напоминания недоступны." + (" "+error if error else ""))
        else:
            self._rows=[dict(r) for r in data if isinstance(r,dict) and r.get("enabled") is True]
            malformed=sum(not isinstance(r,dict) or type(r.get("enabled")) is not bool
                          or (r.get("enabled") is True and not _REQUIRED_REMINDER.issubset(r))
                          for r in data)
            self.count.setText(f"Активных записей: {len(self._rows)}")
            for idx,row in enumerate(self._rows):
                text=str(row.get("message") or "Без текста")
                due=_local_time(row.get("next_at")) or "время неизвестно"
                title=f"{due}  •  {'Разовое' if row.get('kind')=='once' else 'Повтор'}  •  {text}"
                item=QListWidgetItem(title[:140]+("…" if len(title)>140 else ""))
                item.setData(Qt.ItemDataRole.UserRole,idx)
                condition=_conditional_caption(row)
                if condition:item.setText(f"{due} · {condition} · {text}"[:140])
                item.setToolTip(f"{text}\n{due}"+("\n"+condition if condition else ""))
                item.setData(Qt.ItemDataRole.AccessibleTextRole,f"{text}, {due}"+(", "+condition if condition else ""))
                if getattr(self,"_external_toolbar",False):
                    short=due.rsplit(" ",1)[-1] if ", " in due else due
                    item.setData(_PLAN_ROW_ROLE,(short+" · "+text,_reminder_timing(row) or "Режим неизвестен","clock"))
                self.reminder_list.addItem(item)
            if self._rows:
                row=next((i for i,r in enumerate(self._rows) if r.get("id")==prior),
                         0 if prior is None else -1)
                self.reminder_list.setCurrentRow(row)
            else:self.count.setText("Активных повторяющихся напоминаний нет." if not malformed
                else "Не удалось подтвердить активные напоминания.")
            valid=not malformed
            if malformed:self.count.setText(self.count.text()+f" Некорректных записей: {malformed}.")
        self.reminder_list.blockSignals(False)
        if getattr(self,"_external_toolbar",False):
            self.reminder_list.setMinimumHeight(84);self.reminder_list.setMaximumHeight(16777215 if self.width()>=590 else 180)
        else:self.reminder_list.setFixedHeight(min(164,max(84,12+36*self.reminder_list.count())))
        self._select_reminder()
        return valid

    def _select_reminder(self,*_):
        row=self._selected()
        when=_local_time(row.get("next_at")) if row else ""
        self.reminder_dial.set_value(when.rsplit(" ",1)[-1] if when and getattr(self,"_external_toolbar",False) else "")
        if row:
            self.selected_detail.setText(
                f"{row.get('message','')}\n\u0421\u043b\u0435\u0434\u0443\u044e\u0449\u0435\u0435: {_local_time(row.get('next_at')) or '\u043d\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u043d\u043e'}"
                f"\n\u0420\u0435\u0436\u0438\u043c: {_reminder_timing(row) or '\u043d\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u0435\u043d'}")
            identity=f"ID: {row.get('id','\u2014')}"
            self.selected_detail.setToolTip(identity)
            self.selected_detail.setAccessibleDescription(identity)
        else:
            self.selected_detail.setText("\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0435 \u0434\u043b\u044f \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u0430 \u043f\u043e\u0434\u0440\u043e\u0431\u043d\u043e\u0441\u0442\u0435\u0439.")
            self.selected_detail.setToolTip("")
            self.selected_detail.setAccessibleDescription("")
        self._sync()

    def _show_alarm(self,observation):
        ok,data,error=observation
        prior=self._selected_alarm()
        prior_id=prior.get("id") if isinstance(prior,dict) else None
        self._alarm=None;self._alarm_rows=[];self._alarm_collection=False
        self.alarm_list.blockSignals(True);self.alarm_list.clear();self.alarm_list.hide()
        self.alarm_list.blockSignals(False)
        self.alarm_note.clear();self.alarm_dial.set_value("")
        if ok and isinstance(data,dict) and "alarms" in data:
            self._alarm_collection=True
            if not self._valid_alarm_collection(data):
                self.alarm_text.setText("Список будильников не подтвержден.")
                self.alarm_note.setText("Обновите расписание перед изменением.")
                return False
            self._alarm=copy.deepcopy(data);self._alarm_rows=self._alarm["alarms"]
            self.alarm_list.blockSignals(True)
            for row in self._alarm_rows:
                when=_alarm_time(row["ringing_at"] if row["active"] else row["snooze_at"] or row["at"]) or "Время неизвестно"
                status="Остановлен без сохранения" if row.get("silenced") else "Звучит" if row["active"] else "Отложен" if row["snooze_at"] else "Ожидает"
                repeat="ежедневно" if row["daily"] else "однократно"
                title=f"{when}  ·  {status}  ·  {repeat}"
                item=QListWidgetItem(title)
                item.setData(Qt.ItemDataRole.UserRole,row["id"])
                item.setToolTip(title);item.setData(Qt.ItemDataRole.AccessibleTextRole,title)
                if getattr(self,"_external_toolbar",False):
                    short=when.rsplit(" ",1)[-1] if ", " in when else when
                    item.setData(_PLAN_ROW_ROLE,(short+" · Будильник",status+" · "+repeat,"clock"))
                self.alarm_list.addItem(item)
            selected=next((i for i,r in enumerate(self._alarm_rows) if r["id"]==prior_id),0 if prior_id is None and self._alarm_rows else -1)
            self.alarm_list.setCurrentRow(selected);self.alarm_list.blockSignals(False)
            if getattr(self,"_external_toolbar",False):
                self.alarm_list.setMinimumHeight(84);self.alarm_list.setMaximumHeight(16777215 if self.width()>=590 else 180)
            else:self.alarm_list.setFixedHeight(min(180,max(84,12+36*len(self._alarm_rows))))
            self.alarm_list.setVisible(bool(self._alarm_rows))
            active=sum(row["active"] and not row.get("silenced",False) for row in self._alarm_rows)
            self.alarm_text.setText(f"Установлено: {len(self._alarm_rows)}  ·  Звучат: {active}" if self._alarm_rows else "Будильники не установлены.")
            if self._alarm_wake_warning is not None and self._alarm_wake_warning!=self._alarm:self._alarm_wake_warning=None
            self._select_alarm()
            return True
        if not ok:
            self.alarm_text.setText("Будильник недоступен.")
            self.alarm_note.setText(error)
        elif isinstance(data,str):
            self.alarm_text.setText(data)
            self.alarm_note.setText("Только просмотр: ядро не предоставило точную отмену.")
        elif isinstance(data,dict) and _REQUIRED_ALARM.issubset(data):
            self._alarm=dict(data)
            a=self._alarm
            if a.get("active") is True:
                self.alarm_text.setText("Будильник сейчас звонит.")
                self.alarm_note.setText("Остановка текущего сигнала не равна отмене будущего ежедневного будильника. Используйте существующую команду.")
            elif a.get("enabled") is True:
                when=_alarm_time(a.get("snooze_at") or a.get("at"))
                self.alarm_text.setText(("Отложен до " if a.get("snooze_at") else "На ") + (when or "неизвестное время"))
                suffix="Ежедневный будильник." if a.get("daily") else "Одно срабатывание."
                if a.get("daily") and a.get("snooze_at"):suffix+=" Регулярное время: "+(_alarm_time(a.get("at")) or "неизвестно")+"."
                self.alarm_note.setText(suffix)
            elif a.get("enabled") is False and a.get("active") is False:
                self.alarm_text.setText("Будильник не установлен.")
                self.alarm_note.setText("Например: «поставь будильник на 07:30».")
            else:self.alarm_text.setText("Состояние будильника неизвестно.")
        else:self.alarm_text.setText("Состояние будильника неизвестно.")

        if self._alarm_wake_warning is not None:
            if self._alarm==self._alarm_wake_warning:
                self.alarm_note.setText(self.alarm_note.text()+" \u041f\u0440\u043e\u0431\u0443\u0436\u0434\u0435\u043d\u0438\u0435 \u041f\u041a \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e; \u043d\u0435 \u0437\u0430\u043a\u0440\u044b\u0432\u0430\u0439\u0442\u0435 JARVIS.")
            elif self._alarm is not None:self._alarm_wake_warning=None
        return bool(ok and (isinstance(data,str) or (
            isinstance(data,dict) and _REQUIRED_ALARM.issubset(data)
            and type(data.get("enabled")) is bool and type(data.get("active")) is bool
            and (data.get("enabled") is False or data.get("active") is True
                 or _alarm_time(data.get("snooze_at") or data.get("at"))))))

    def _select_alarm(self,*_):
        if not self._alarm_collection:return
        row=self._selected_alarm()
        actual=_alarm_time(row["ringing_at"] if row["active"] else row["snooze_at"] or row["at"]) if row else ""
        self.alarm_dial.set_value(actual.rsplit(" ",1)[-1] if actual and getattr(self,"_external_toolbar",False) else "")
        if row:
            raw=row["ringing_at"] if row["active"] else row["snooze_at"] or row["at"]
            when=_alarm_time(raw) or "Время неизвестно"
            text=when+" · "+("Ежедневный" if row["daily"] else "Одно срабатывание")
            if row.get("silenced"):text+=". Сигнал остановлен только в этом сеансе. Изменение расписания не сохранено."
            elif row["active"]:text+=". Сейчас звучит."
            elif row["snooze_at"]:text+=". Отложен."
            if row["daily"] and (row["active"] or row["snooze_at"]) and row["at"]:text+=" Следующее регулярное: "+(_alarm_time(row["at"]) or "неизвестно")+"."
            self.alarm_note.setText(text)
        else:self.alarm_note.setText("Выберите будильник для отмены." if self._alarm_rows else "Нажмите «Поставить будильник», чтобы добавить первый.")
        if self._alarm_wake_warning is not None and self._alarm_wake_warning==self._alarm:
            self.alarm_note.setText(self.alarm_note.text()+" Пробуждение ПК из сна не подтверждено; не закрывайте JARVIS.")
        self._sync()

    def _prompt_reminder(self):
        dialog=QDialog(self)
        dialog.setWindowTitle("\u041d\u043e\u0432\u043e\u0435 \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0435")
        box=QVBoxLayout(dialog);box.setContentsMargins(18,18,18,18);box.setSpacing(10)
        box.addWidget(_label("\u0427\u0442\u043e \u043d\u0430\u043f\u043e\u043c\u043d\u0438\u0442\u044c?","sectionTitle"))
        message=QLineEdit();message.setMaxLength(300);message.setPlaceholderText("\u041d\u0430\u043f\u0440\u0438\u043c\u0435\u0440: \u0432\u044b\u043f\u0438\u0442\u044c \u0432\u043e\u0434\u0443")
        message.setAccessibleName("\u0422\u0435\u043a\u0441\u0442 \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u044f")
        message.setMinimumHeight(42);box.addWidget(message)
        mode=QComboBox();mode.setMinimumHeight(42);mode.setAccessibleName("Тип напоминания")
        mode.addItem("Однократно","once");mode.addItem("Повторять","recurring")
        box.addWidget(mode)
        timing=_label("Напомнить через:","sectionTitle");box.addWidget(timing)
        mode.currentIndexChanged.connect(lambda *_:timing.setText("Напомнить через:" if mode.currentData()=="once" else "Повторять каждые:"))
        row=QHBoxLayout();row.setSpacing(8)
        count=QSpinBox();count.setRange(1,525600);count.setValue(30);count.setMinimumHeight(42)
        count.setAccessibleName("\u0418\u043d\u0442\u0435\u0440\u0432\u0430\u043b")
        units=QComboBox();units.setMinimumHeight(42)
        units.addItem("\u043c\u0438\u043d\u0443\u0442",60);units.addItem("\u0447\u0430\u0441\u043e\u0432",3600);units.addItem("\u0434\u043d\u0435\u0439",86400)
        units.setAccessibleName("\u0415\u0434\u0438\u043d\u0438\u0446\u0430 \u0432\u0440\u0435\u043c\u0435\u043d\u0438")
        units.currentIndexChanged.connect(lambda *_:count.setMaximum(365*86400//int(units.currentData())))
        row.addWidget(count,1);row.addWidget(units,1);box.addLayout(row)
        note=_label("Разовые напоминания работают, пока открыт JARVIS.");box.addWidget(note)
        mode.currentIndexChanged.connect(lambda *_:note.setText("Разовые напоминания работают, пока открыт JARVIS." if mode.currentData()=="once" else "Первое напоминание сработает через указанный интервал."))
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        ok=buttons.button(QDialogButtonBox.StandardButton.Ok);ok.setText("\u0414\u0430\u043b\u0435\u0435");ok.setObjectName("accent");ok.setEnabled(False)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("\u041e\u0442\u043c\u0435\u043d\u0430")
        message.textChanged.connect(lambda text:ok.setEnabled(bool(text.strip())))
        buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);box.addWidget(buttons)
        message.setFocus()
        if dialog.exec()!=QDialog.DialogCode.Accepted:return None
        return " ".join(message.text().split()),count.value()*int(units.currentData()),mode.currentData()

    def add_reminder(self):
        if self._busy or not self.add_reminder_ui or not self._rows_valid or len(self._rows)>=_MAX_REMINDER_ROWS:return
        expected=copy.deepcopy(self._rows)
        data=self._prompt_reminder()
        if data is None:return
        message,interval=data[:2];kind=data[2] if len(data)>2 else "recurring"
        if not isinstance(message,str) or not message or len(message)>300 or not _interval(interval):return
        if kind not in ("once","recurring"):return
        if sum(r.get("kind")!="conditional" and ((r.get("kind")=="once")== (kind=="once")) for r in expected)>=_MAX_ITEMS:return
        description=("Один раз через " if kind=="once" else "Повтор каждые ")+_interval(interval)
        answer=QMessageBox.question(self,"Создать напоминание?",
            f"«{message}»\n{description}.",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        if answer!=QMessageBox.StandardButton.Yes:return
        callback=self.add_reminder_ui
        self._launch("reminder_add",lambda:callback(message,interval,expected,"once") if kind=="once" else callback(message,interval,expected))

    def cancel_reminder(self):
        row=self._selected()
        if self._busy or not self._reminder_fresh or not self.cancel_reminder_exact or not self._safe_reminder(row):return
        expected=copy.deepcopy(row)
        answer=QMessageBox.question(self,"Отменить напоминание?",
            f"Отменить напоминание «{expected['message']}» (ID {expected['id']})?",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        if answer!=QMessageBox.StandardButton.Yes:return
        callback=self.cancel_reminder_exact
        self.status.setText("Проверяю и отменяю выбранную запись…")
        self._launch("reminder_cancel",lambda:callback(expected["id"],expected))

    def _prompt_alarm(self):
        dialog=QDialog(self)
        dialog.setWindowTitle("\u041d\u043e\u0432\u044b\u0439 \u0431\u0443\u0434\u0438\u043b\u044c\u043d\u0438\u043a")
        box=QVBoxLayout(dialog);box.setContentsMargins(18,18,18,18);box.setSpacing(10)
        box.addWidget(_label("\u041a\u043e\u0433\u0434\u0430 \u0440\u0430\u0437\u0431\u0443\u0434\u0438\u0442\u044c?","sectionTitle"))
        now=dt.datetime.now();later=now+dt.timedelta(minutes=10)
        date=QDateEdit(QDate(later.year,later.month,later.day))
        date.setCalendarPopup(True);date.setDisplayFormat("dd.MM.yyyy")
        date.setMinimumDate(QDate(now.year,now.month,now.day));date.setMaximumDate(QDate(now.year,now.month,now.day).addDays(1))
        date.setMinimumHeight(42);date.setAccessibleName("\u0414\u0430\u0442\u0430 \u0431\u0443\u0434\u0438\u043b\u044c\u043d\u0438\u043a\u0430")
        time=QTimeEdit(QTime(later.hour,later.minute));time.setDisplayFormat("HH:mm");time.setMinimumHeight(42)
        time.setAccessibleName("\u0412\u0440\u0435\u043c\u044f \u0431\u0443\u0434\u0438\u043b\u044c\u043d\u0438\u043a\u0430")
        row=QHBoxLayout();row.addWidget(date,1);row.addWidget(time,1);box.addLayout(row)
        daily=QCheckBox("\u041f\u043e\u0432\u0442\u043e\u0440\u044f\u0442\u044c \u043a\u0430\u0436\u0434\u044b\u0439 \u0434\u0435\u043d\u044c")
        box.addWidget(daily)
        box.addWidget(_label("\u0423\u043a\u0430\u0436\u0438\u0442\u0435 \u0434\u0430\u0442\u0443 \u0438 \u0432\u0440\u0435\u043c\u044f \u0432 \u0431\u043b\u0438\u0436\u0430\u0439\u0448\u0438\u0435 24 \u0447\u0430\u0441\u0430. \u041f\u0440\u043e\u0431\u0443\u0436\u0434\u0435\u043d\u0438\u0435 \u041f\u041a \u0437\u0430\u0432\u0438\u0441\u0438\u0442 \u043e\u0442 \u043d\u0430\u0441\u0442\u0440\u043e\u0435\u043a Windows."))
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        ok=buttons.button(QDialogButtonBox.StandardButton.Ok);ok.setText("\u0414\u0430\u043b\u0435\u0435");ok.setObjectName("accent")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("\u041e\u0442\u043c\u0435\u043d\u0430")
        buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);box.addWidget(buttons)
        def target():return dt.datetime.combine(date.date().toPython(),time.time().toPython()).replace(second=0,microsecond=0)
        def valid(*_):
            current=dt.datetime.now();ok.setEnabled(current<target()<=current+dt.timedelta(days=1))
        date.dateChanged.connect(valid);time.timeChanged.connect(valid);valid()
        if dialog.exec()!=QDialog.DialogCode.Accepted:return None
        return target().isoformat(timespec="seconds"),daily.isChecked()

    def add_alarm(self):
        if self._busy or not self.add_alarm_ui or not self._safe_alarm_add():return
        expected=copy.deepcopy(self._alarm)
        data=self._prompt_alarm()
        if data is None:return
        target,daily=data
        try:when=dt.datetime.fromisoformat(target)
        except (ValueError,TypeError,OverflowError):return
        now=dt.datetime.now()
        if when.tzinfo is not None or not now<when<=now+dt.timedelta(days=1) or type(daily) is not bool:return
        recurrence=("\u041a\u0430\u0436\u0434\u044b\u0439 \u0434\u0435\u043d\u044c." if daily else "\u041e\u0434\u043d\u043e \u0441\u0440\u0430\u0431\u0430\u0442\u044b\u0432\u0430\u043d\u0438\u0435.")
        answer=QMessageBox.question(self,"\u041f\u043e\u0441\u0442\u0430\u0432\u0438\u0442\u044c \u0431\u0443\u0434\u0438\u043b\u044c\u043d\u0438\u043a?",
            f"{when:%d.%m.%Y, %H:%M} ({recurrence})",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        if answer!=QMessageBox.StandardButton.Yes:return
        callback=self.add_alarm_ui
        self._launch("alarm_add",lambda:callback(target,daily,expected))

    def cancel_alarm(self):
        if self._busy or not self._alarm_valid or not self.cancel_alarm_pending or not self._safe_alarm():return
        expected=copy.deepcopy(self._selected_alarm())
        when=_alarm_time(expected.get("ringing_at") or expected.get("snooze_at") or expected.get("at")) or "время неизвестно"
        note=" Все будущие ежедневные срабатывания именно этого будильника также отменятся." if expected["daily"] else ""
        if expected["active"]:note+=" Этот звучащий будильник будет остановлен."
        answer=QMessageBox.question(self,"Отменить выбранный будильник?",
            f"Отменить будильник на {when}?{note} Остальные будильники сохранятся.",
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
        if answer!=QMessageBox.StandardButton.Yes:return
        callback=self.cancel_alarm_pending
        self.status.setText("Проверка и отмена выбранного будильника…")
        self._launch("alarm_cancel",lambda:callback(expected))
