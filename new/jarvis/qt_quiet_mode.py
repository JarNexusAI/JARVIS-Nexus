"""Compact native quiet-mode settings card. Explicit, exact confirmed changes."""
from __future__ import annotations
import threading
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QBoxLayout,QLabel,QPushButton,QComboBox,QMessageBox)
from shiboken6 import isValid

DURATIONS=((900,"15 \u043c\u0438\u043d"),(1800,"30 \u043c\u0438\u043d"),(3600,"1 \u0447\u0430\u0441"),(7200,"2 \u0447\u0430\u0441\u0430"))
_FIELDS={"initialized","available","active","remaining_seconds","can_disable","can_restore","token","message"}
_REFRESH="\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u044c"
_UNAVAILABLE="\u0421\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u0442\u0438\u0445\u043e\u0433\u043e \u0440\u0435\u0436\u0438\u043c\u0430 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e."


def _label(text,role="secondary"):
    widget=QLabel(text);widget.setObjectName(role);widget.setWordWrap(True)
    widget.setTextFormat(Qt.TextFormat.PlainText);widget.setMinimumWidth(0);return widget


def _button(text,role="pill"):
    widget=QPushButton(text);widget.setObjectName(role);widget.setMinimumHeight(44);widget.setMinimumWidth(0);return widget


def _valid_snapshot(value):
    if type(value) is not dict or set(value)!=_FIELDS:return False
    if any(type(value[k]) is not bool for k in ("initialized","available","active","can_disable","can_restore")):return False
    remaining=value["remaining_seconds"]
    if type(remaining) is not int or remaining<0 or remaining>7*86400+60:return False
    if type(value["message"]) is not str or not value["message"].strip():return False
    if not value["available"]:
        return value["token"] is None and not any(value[x] for x in ("active","can_disable","can_restore")) and remaining==0
    token=value["token"]
    return (value["initialized"] and type(token) is str and len(token)==64
            and all(char in "0123456789abcdef" for char in token)
            and value["active"]==value["can_restore"] and (value["active"] or remaining==0))


class QuietModePanel(QWidget):
    _completed=Signal(object)
    def __init__(self,read_state=None,disable_exact=None,restore_exact=None,submit=None,parent=None):
        super().__init__(parent)
        self.setObjectName("card");self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True);self.setMinimumWidth(0)
        self.read_state=read_state;self.disable_exact=disable_exact;self.restore_exact=restore_exact
        self.submit=submit or self._thread;self._snapshot=None;self._busy=False;self._confirming=False;self._serial=0
        self._completed.connect(self._finish,Qt.ConnectionType.QueuedConnection)
        outer=QVBoxLayout(self);outer.setContentsMargins(16,14,16,14);outer.setSpacing(8)
        outer.addWidget(_label("\u0422\u0438\u0445\u0438\u0439 \u0440\u0435\u0436\u0438\u043c Windows","sectionTitle"))
        outer.addWidget(_label("\u0412\u0440\u0435\u043c\u0435\u043d\u043d\u043e \u0441\u043a\u0440\u044b\u0432\u0430\u0435\u0442 \u0432\u0441\u043f\u043b\u044b\u0432\u0430\u044e\u0449\u0438\u0435 \u0443\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u044f \u0434\u043b\u044f \u0432\u0441\u0435\u0439 \u0443\u0447\u0451\u0442\u043d\u043e\u0439 \u0437\u0430\u043f\u0438\u0441\u0438. \u041d\u0435 \u0432\u043b\u0438\u044f\u0435\u0442 \u043d\u0430 \u0431\u0443\u0434\u0438\u043b\u044c\u043d\u0438\u043a\u0438 JARVIS."))
        status_row=QHBoxLayout();status_row.setSpacing(8)
        self.status=_label("\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435.","sectionCaption");status_row.addWidget(self.status,1)
        self.refresh_button=_button(_REFRESH);self.refresh_button.clicked.connect(self.refresh);status_row.addWidget(self.refresh_button)
        outer.addLayout(status_row)
        self.controls=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.controls.setSpacing(8)
        self.duration=QComboBox();self.duration.setMinimumHeight(44);self.duration.setMinimumWidth(0)
        self.duration.setAccessibleName("\u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0438\u0442\u0435\u043b\u044c\u043d\u043e\u0441\u0442\u044c \u0442\u0438\u0445\u043e\u0433\u043e \u0440\u0435\u0436\u0438\u043c\u0430")
        for seconds,title in DURATIONS:self.duration.addItem(title,seconds)
        self.duration.setCurrentIndex(2);self.controls.addWidget(self.duration,1)
        self.disable_button=_button("\u0412\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0442\u0438\u0445\u0438\u0439 \u0440\u0435\u0436\u0438\u043c","accent")
        self.disable_button.clicked.connect(self.disable);self.controls.addWidget(self.disable_button,2)
        self.restore_button=_button("\u0412\u043e\u0441\u0441\u0442\u0430\u043d\u043e\u0432\u0438\u0442\u044c \u0443\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u044f")
        self.restore_button.clicked.connect(self.restore);self.controls.addWidget(self.restore_button,2)
        outer.addLayout(self.controls)
        self.notice=_label("","sectionCaption");self.notice.hide();outer.addWidget(self.notice)
        self._sync()

    @staticmethod
    def _thread(job):threading.Thread(target=job,daemon=True,name="JARVIS-quiet-panel").start()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.controls.setDirection(QBoxLayout.Direction.LeftToRight if event.size().width()>=700 else QBoxLayout.Direction.TopToBottom)

    def _sync(self):
        snapshot=self._snapshot or {}
        idle=not self._busy and not self._confirming
        self.refresh_button.setEnabled(idle and callable(self.read_state))
        self.disable_button.setEnabled(idle and callable(self.disable_exact) and snapshot.get("can_disable",False))
        self.duration.setEnabled(self.disable_button.isEnabled())
        self.restore_button.setEnabled(idle and callable(self.restore_exact) and snapshot.get("can_restore",False))
        text="\u041f\u0440\u043e\u0434\u043b\u0438\u0442\u044c \u0442\u0438\u0445\u0438\u0439 \u0440\u0435\u0436\u0438\u043c" if snapshot.get("active") else "\u0412\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0442\u0438\u0445\u0438\u0439 \u0440\u0435\u0436\u0438\u043c"
        self.disable_button.setText(text)

    def _set_snapshot(self,snapshot):
        self._snapshot=dict(snapshot)
        text=snapshot["message"]
        if snapshot["active"]:
            seconds=snapshot["remaining_seconds"]
            if seconds:
                minutes=(seconds+59)//60
                text+=f" \u041e\u0441\u0442\u0430\u043b\u043e\u0441\u044c ~{minutes} \u043c\u0438\u043d."
            else:
                text+=" \u0421\u0440\u043e\u043a \u0438\u0441\u0442\u0451\u043a; \u043e\u0436\u0438\u0434\u0430\u0435\u0442\u0441\u044f \u0432\u043e\u0441\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u0438\u0435."
        self.status.setText(text)

    def _set_notice(self,text):
        self.notice.setText(str(text or ""));self.notice.setVisible(bool(text))

    def _run(self,kind,operation):
        if self._busy:return
        self._busy=True;self._serial+=1;serial=self._serial;self._sync()
        def work():
            try:result=operation();error=None
            except Exception as exc:result=None;error=str(exc)
            try:self._completed.emit((serial,kind,result,error))
            except RuntimeError:pass
        try:self.submit(work)
        except Exception as exc:self._finish((serial,kind,None,str(exc)))

    def refresh(self):
        if self._busy or self._confirming or not callable(self.read_state):return
        self._snapshot=None;self._set_notice("");self.status.setText("\u041f\u0440\u043e\u0432\u0435\u0440\u043a\u0430...")
        self._run("refresh",self.read_state)

    def _finish(self,packet):
        if not isValid(self):return
        serial,kind,result,error=packet
        if serial!=self._serial:return
        self._busy=False
        snapshot=result if kind=="refresh" else result.get("snapshot") if isinstance(result,dict) else None
        message=None if kind=="refresh" else result.get("message") if isinstance(result,dict) else None
        if error or not _valid_snapshot(snapshot) or (kind!="refresh" and (type(message) is not str or not message.strip())):
            self._snapshot=None;self.status.setText(_UNAVAILABLE)
            self._set_notice(error or "\u041f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d\u043d\u044b\u0439 \u043e\u0442\u0432\u0435\u0442 \u043d\u0435 \u043f\u043e\u043b\u0443\u0447\u0435\u043d. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435.")
        else:
            self._set_snapshot(snapshot);self._set_notice(message)
        self._sync()

    def _confirm(self,title,body):
        if self._confirming:return False
        self._confirming=True;self._sync()
        try:
            return QMessageBox.question(self,title,body,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                                        QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes
        finally:
            self._confirming=False;self._sync()

    def disable(self):
        if not self.disable_button.isEnabled():return
        snapshot=self._snapshot;token=snapshot["token"];seconds=self.duration.currentData();label=self.duration.currentText()
        if seconds not in dict(DURATIONS):return
        title="\u041f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u0435 \u0442\u0438\u0445\u0438\u0439 \u0440\u0435\u0436\u0438\u043c"
        body=("\u041e\u0442\u0441\u0447\u0438\u0442\u044b\u0432\u0430\u0442\u044c \u043d\u043e\u0432\u044b\u0439 \u0441\u0440\u043e\u043a " if snapshot["active"] else "\u0421\u043a\u0440\u044b\u0442\u044c \u0432\u0441\u043f\u043b\u044b\u0432\u0430\u044e\u0449\u0438\u0435 \u0443\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u044f Windows \u043d\u0430 ")+label+"?\n\u042d\u0442\u043e \u0434\u0435\u0439\u0441\u0442\u0432\u0443\u0435\u0442 \u0434\u043b\u044f \u0432\u0441\u0435\u0439 \u0443\u0447\u0451\u0442\u043d\u043e\u0439 \u0437\u0430\u043f\u0438\u0441\u0438."
        if not self._confirm(title,body):return
        operation=self.disable_exact;self._set_notice("");self._run("disable",lambda:operation(seconds,token))

    def restore(self):
        if not self.restore_button.isEnabled():return
        token=self._snapshot["token"]
        if not self._confirm("\u0412\u043e\u0441\u0441\u0442\u0430\u043d\u043e\u0432\u0438\u0442\u044c \u0443\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u044f?",
                             "\u0412\u043e\u0437\u0432\u0440\u0430\u0442\u0438\u0442\u044c \u043f\u0440\u0435\u0436\u043d\u044e\u044e \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0443 Windows \u0441\u0435\u0439\u0447\u0430\u0441?"):return
        operation=self.restore_exact;self._set_notice("");self._run("restore",lambda:operation(token))
