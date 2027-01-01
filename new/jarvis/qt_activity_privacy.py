"""Optional local activity consent controls; no OS or statistics module imports."""
from __future__ import annotations

import threading
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout, QLabel, QPushButton,
    QMessageBox, QSizePolicy, QLayout,
)

_KEYS={"enabled","running","stopping","storage_ok","loaded","revision"}

def _state(value):
    if type(value) is not dict or value.keys()!=_KEYS:
        raise ValueError("Incomplete activity state")
    if type(value["revision"]) is not int or value["revision"]<0 or any(
        type(value[key]) is not bool for key in _KEYS-{"revision"}):
        raise ValueError("Invalid activity state")
    if value["running"] and (not value["enabled"] or not value["storage_ok"] or not value["loaded"] or value["stopping"]):
        raise ValueError("Inconsistent activity state")
    if value["stopping"] and (value["enabled"] or value["running"]):
        raise ValueError("Inconsistent stop state")
    return dict(value)

def _label(text,role="sectionCaption"):
    result=QLabel(text)
    result.setWordWrap(True)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setObjectName(role)
    result.setMinimumWidth(0)
    return result

def _submit(job):
    threading.Thread(target=job,daemon=True,name="JARVIS-activity-panel").start()

def _confirm(parent):
    return QMessageBox.question(
        parent,"\u0412\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0441\u0442\u0430\u0442\u0438\u0441\u0442\u0438\u043a\u0443 \u0430\u043a\u0442\u0438\u0432\u043d\u043e\u0441\u0442\u0438?",
        "JARVIS \u0431\u0443\u0434\u0435\u0442 \u0445\u0440\u0430\u043d\u0438\u0442\u044c \u043d\u0430 \u044d\u0442\u043e\u043c \u041f\u041a \u0442\u043e\u043b\u044c\u043a\u043e \u043d\u0430\u0437\u0432\u0430\u043d\u0438\u044f \u0438\u0441\u043f\u043e\u043b\u043d\u044f\u0435\u043c\u044b\u0445 \u0444\u0430\u0439\u043b\u043e\u0432 \u0430\u043a\u0442\u0438\u0432\u043d\u044b\u0445 "
        "\u043f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u0439 \u0438 \u0441\u0443\u043c\u043c\u0430\u0440\u043d\u043e\u0435 \u0432\u0440\u0435\u043c\u044f \u0438\u0445 \u0440\u0430\u0431\u043e\u0442\u044b \u043f\u043e \u0434\u043d\u044f\u043c (\u0434\u043e 90 \u0437\u0430\u043f\u0438\u0441\u0430\u043d\u043d\u044b\u0445 \u0434\u043d\u0435\u0439).\n\n"
        "\u0421\u043e\u0434\u0435\u0440\u0436\u0438\u043c\u043e\u0435 \u043e\u043a\u043e\u043d, \u0437\u0430\u0433\u043e\u043b\u043e\u0432\u043a\u0438, \u0430\u0434\u0440\u0435\u0441\u0430 \u0441\u0430\u0439\u0442\u043e\u0432 \u0438 \u0438\u0441\u0442\u043e\u0440\u0438\u044f \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0439 \u043d\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u044f\u044e\u0442\u0441\u044f. "
        "\u0421\u0431\u043e\u0440 \u0432\u044b\u043a\u043b\u044e\u0447\u0435\u043d \u043f\u043e \u0443\u043c\u043e\u043b\u0447\u0430\u043d\u0438\u044e; \u0435\u0433\u043e \u043c\u043e\u0436\u043d\u043e \u043e\u0442\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0432 \u043b\u044e\u0431\u043e\u0435 \u0432\u0440\u0435\u043c\u044f.\n\n"
        "\u0420\u0430\u0437\u0440\u0435\u0448\u0438\u0442\u044c \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u044b\u0439 \u0441\u0431\u043e\u0440?",
        QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes


class ActivityPrivacyPanel(QWidget):
    """Reusable, callback-only control. A status read never starts collection.

    status_callback() -> exact snapshot
    set_enabled_callback(enabled: bool, expected: dict) -> new exact snapshot
    submit(job) -> schedules async job (optional test injection)
    confirm_enable(parent) -> literal True to consent (optional test injection)
    Refreshes while visible; no refresh or action at construction.
    """
    completed=Signal(int,object)

    def __init__(self,status_callback=None,set_enabled_callback=None,*,submit=None,
                 confirm_enable=None,parent=None):
        super().__init__(parent)
        self._read=status_callback
        self._write=set_enabled_callback
        self._submit=submit or _submit
        self._confirm=confirm_enable or _confirm
        self._snapshot=None
        self._generation=0
        self._busy=False
        self._confirming=False
        self._quiet_refresh=False
        self._warning=""
        self._warning_is_read=False
        self.completed.connect(self._finish,Qt.ConnectionType.QueuedConnection)
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        box=QVBoxLayout(self);box.setContentsMargins(14,12,14,12);box.setSpacing(6)
        box.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        header=QBoxLayout(QBoxLayout.Direction.LeftToRight);header.setSpacing(8)
        self.header=header
        self.title=_label("\u041a\u043e\u043d\u0444\u0438\u0434\u0435\u043d\u0446\u0438\u0430\u043b\u044c\u043d\u043e\u0441\u0442\u044c","sectionTitle")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        header.addWidget(self.title,1)
        self.badge=_label("\u041d\u0435 \u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d\u043e","statusPill")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setAccessibleName("\u0421\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u0441\u0431\u043e\u0440\u0430 \u0430\u043a\u0442\u0438\u0432\u043d\u043e\u0441\u0442\u0438")
        self.badge.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Preferred)
        header.addWidget(self.badge,0)
        box.addLayout(header)
        self.caption=_label("\u041b\u043e\u043a\u0430\u043b\u044c\u043d\u043e: \u043d\u0430\u0437\u0432\u0430\u043d\u0438\u044f \u043f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u0439 \u0438 \u0441\u0443\u043c\u043c\u0430\u0440\u043d\u043e\u0435 \u0432\u0440\u0435\u043c\u044f \u0437\u0430 \u0434\u0435\u043d\u044c. "
                           "\u0421\u043e\u0434\u0435\u0440\u0436\u0438\u043c\u043e\u0435 \u043e\u043a\u043e\u043d, \u0441\u0430\u0439\u0442\u044b \u0438 \u0438\u0441\u0442\u043e\u0440\u0438\u044f \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0439 \u043d\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u044f\u044e\u0442\u0441\u044f.")
        box.addWidget(self.caption)
        self.actions=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.actions.setSpacing(8)
        self.toggle_button=QPushButton("\u0412\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0441\u0431\u043e\u0440")
        self.toggle_button.setObjectName("accent")
        self.toggle_button.setMinimumHeight(42)
        self.toggle_button.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        self.toggle_button.clicked.connect(self.toggle)
        self.toggle_button.setAccessibleDescription("\u042f\u0432\u043d\u043e\u0435 \u0443\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u044b\u043c \u0441\u0431\u043e\u0440\u043e\u043c \u0430\u043a\u0442\u0438\u0432\u043d\u043e\u0441\u0442\u0438")
        self.refresh_button=QPushButton("\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u044c")
        self.refresh_button.setObjectName("pill")
        self.refresh_button.setMinimumHeight(42)
        self.refresh_button.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        self.refresh_button.setAccessibleName("\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u044c \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u0441\u0431\u043e\u0440\u0430")
        self.refresh_button.clicked.connect(self.refresh)
        self.actions.addWidget(self.toggle_button,2)
        self.actions.addWidget(self.refresh_button,1)
        box.addLayout(self.actions)
        self.note=_label("\u041f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u044f \u043d\u0435 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0435\u0442 \u0441\u0431\u043e\u0440.")
        self.note.setAccessibleName("\u041f\u043e\u0434\u0440\u043e\u0431\u043d\u043e\u0441\u0442\u0438 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u044f \u0441\u0431\u043e\u0440\u0430")
        box.addWidget(self.note)
        self._timer=QTimer(self);self._timer.setInterval(5000)
        self._timer.timeout.connect(self._automatic_refresh)
        self._sync()

    def minimumSizeHint(self):
        result=super().minimumSizeHint()
        result.setWidth(0)
        return result

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._responsive_layout()

    def _responsive_layout(self):
        if not hasattr(self,"actions"):
            return
        headline_width=self.title.sizeHint().width()+self.badge.sizeHint().width()+36
        header_direction=(QBoxLayout.Direction.LeftToRight if self.width()>=max(500,headline_width) else QBoxLayout.Direction.TopToBottom)
        if self.header.direction()!=header_direction:
            self.header.setDirection(header_direction)
            self.header.invalidate()
        controls_width=max(int(self.toggle_button.sizeHint().width()*1.5),
                           3*self.refresh_button.sizeHint().width())+36
        direction=(QBoxLayout.Direction.LeftToRight if self.width()>=max(400,controls_width)
                   else QBoxLayout.Direction.TopToBottom)
        if self.actions.direction()!=direction:
            self.actions.setDirection(direction)
            self.actions.invalidate()
        self._fit_height()

    def _fit_height(self):
        # Wrapped disclosure/error labels can demand more height at compact
        # widths. Expose it to the containing scroll page rather than clipping
        # or letting fixed-height action buttons overlap.
        layout=self.layout()
        if layout is None or self.width()<=0:
            return
        desired=layout.heightForWidth(self.width())
        if desired<0:
            desired=layout.minimumSize().height()
        if self.minimumHeight()!=desired:
            self.setMinimumHeight(desired)
            self.updateGeometry()

    def showEvent(self,event):
        super().showEvent(event)
        self._automatic_refresh()
        if callable(self._read):
            self._timer.start()

    def hideEvent(self,event):
        self._timer.stop()
        super().hideEvent(event)

    def _automatic_refresh(self):
        if self.isVisible():
            self._request(None,clear_warning=False)

    def refresh(self):
        self._request(None,clear_warning=True)

    def _sync(self):
        value=self._snapshot
        badge="\u041d\u0435 \u043f\u0440\u043e\u0432\u0435\u0440\u0435\u043d\u043e"
        detail="\u041f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u044f \u043d\u0435 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0435\u0442 \u0441\u0431\u043e\u0440."
        eligible=False
        desired=False
        if not callable(self._read):
            badge="\u041d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e"
            detail="\u041d\u0435\u0442 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u044f \u043a \u043c\u043e\u0434\u0443\u043b\u044e \u0441\u0442\u0430\u0442\u0438\u0441\u0442\u0438\u043a\u0438."
        elif value is not None:
            if not value["loaded"]:
                badge="\u041d\u0435 \u0433\u043e\u0442\u043e\u0432\u043e"
                detail="\u041c\u043e\u0434\u0443\u043b\u044c \u0435\u0449\u0451 \u043d\u0435 \u0438\u043d\u0438\u0446\u0438\u0430\u043b\u0438\u0437\u0438\u0440\u043e\u0432\u0430\u043d."
            elif not value["storage_ok"]:
                badge="\u041e\u0448\u0438\u0431\u043a\u0430 \u0445\u0440\u0430\u043d\u0435\u043d\u0438\u044f"
                detail="\u0421\u0431\u043e\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u0421\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u043f\u043e\u0441\u043b\u0435 \u043f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a\u0430 \u043d\u0435 \u0433\u0430\u0440\u0430\u043d\u0442\u0438\u0440\u043e\u0432\u0430\u043d\u043e."
                desired=value["enabled"] or value["running"]
                eligible=desired
            elif value["running"]:
                badge="\u0421\u0431\u043e\u0440 \u0432\u043a\u043b\u044e\u0447\u0451\u043d"
                detail="\u041b\u043e\u043a\u0430\u043b\u044c\u043d\u044b\u0439 \u0441\u0431\u043e\u0440 \u0430\u043a\u0442\u0438\u0432\u0435\u043d. \u041e\u0442\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u044f\u0435\u0442 \u0440\u0430\u043d\u0435\u0435 \u0441\u043e\u0431\u0440\u0430\u043d\u043d\u044b\u0435 \u0434\u0430\u043d\u043d\u044b\u0435."
                eligible=True
                desired=True
            elif value["stopping"]:
                badge="\u0421\u0431\u043e\u0440 \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d"
                detail="\u041d\u043e\u0432\u044b\u0435 \u0434\u0430\u043d\u043d\u044b\u0435 \u043d\u0435 \u0437\u0430\u043f\u0438\u0441\u044b\u0432\u0430\u044e\u0442\u0441\u044f; \u0437\u0430\u0432\u0435\u0440\u0448\u0430\u0435\u0442\u0441\u044f \u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0430\u044f \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430."
            elif value["enabled"]:
                badge="\u0421\u0431\u043e\u0440 \u043d\u0435 \u0437\u0430\u043f\u0443\u0449\u0435\u043d"
                detail="\u0421\u043e\u0433\u043b\u0430\u0441\u0438\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u043e, \u043d\u043e \u0440\u0430\u0431\u043e\u0442\u0430 \u0441\u0431\u043e\u0440\u0449\u0438\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430."
                eligible=True
                desired=True
            else:
                badge="\u0421\u0431\u043e\u0440 \u0432\u044b\u043a\u043b\u044e\u0447\u0435\u043d"
                detail="\u0421\u0431\u043e\u0440 \u043e\u0442\u043a\u043b\u044e\u0447\u0451\u043d. \u0412\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u0435 \u0432\u043e\u0437\u043c\u043e\u0436\u043d\u043e \u0442\u043e\u043b\u044c\u043a\u043e \u0441 \u044f\u0432\u043d\u043e\u0433\u043e \u0441\u043e\u0433\u043b\u0430\u0441\u0438\u044f."
                eligible=True
        if self._busy and not self._quiet_refresh:
            detail="\u041f\u0440\u043e\u0432\u0435\u0440\u044f\u044e \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435..." if self._pending is None else "\u041f\u0440\u0438\u043c\u0435\u043d\u044f\u044e \u0432\u044b\u0431\u0440\u0430\u043d\u043d\u043e\u0435 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0435..."
        elif self._warning:
            detail=self._warning
        elif not callable(self._write) and value is not None:
            detail += " \u0423\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e: \u0442\u043e\u043b\u044c\u043a\u043e \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440."
        text="\u041e\u0442\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0441\u0431\u043e\u0440" if desired else "\u0412\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0441\u0431\u043e\u0440"
        self.toggle_button.setText(text)
        self.toggle_button.setAccessibleName(text)
        role="pill" if desired else "accent"
        if self.toggle_button.objectName()!=role:
            self.toggle_button.setObjectName(role)
            self.toggle_button.style().unpolish(self.toggle_button)
            self.toggle_button.style().polish(self.toggle_button)
        self.badge.setText(badge)
        self.note.setText(detail)
        busy=self._busy or self._confirming
        self.toggle_button.setEnabled(bool(eligible and not busy and callable(self._write)))
        self.refresh_button.setEnabled(bool(not busy and callable(self._read)))
        self._responsive_layout()

    def toggle(self):
        if (not self.toggle_button.isEnabled() or self._snapshot is None or
                self._busy or self._confirming):
            return
        captured=dict(self._snapshot)
        enabled=not (captured["enabled"] or captured["running"])
        if enabled:
            self._confirming=True
            self._sync()
            try:
                confirmed=self._confirm(self) is True
            except Exception:
                confirmed=False
            finally:
                self._confirming=False
                self._sync()
            if not confirmed:
                return
        # Clear disable is immediate; do not put a second confirmation in the
        # way of revoking consent. Backend verifies exact captured snapshot.
        self._request(enabled,expected=captured,clear_warning=True)

    def _request(self,enabled,expected=None,clear_warning=False):
        if self._busy or self._confirming or not callable(self._read):
            return
        if enabled is not None and (type(enabled) is not bool or expected is None or not callable(self._write)):
            return
        self._generation+=1
        generation=self._generation
        self._busy=True
        self._pending=enabled
        self._quiet_refresh=(enabled is None and not clear_warning and self._snapshot is not None)
        if clear_warning:
            self._warning=""
            self._warning_is_read=False
        self._sync()
        read=self._read
        write=self._write
        def work():
            value=None
            error=False
            try:
                value=_state(read() if enabled is None else write(enabled,dict(expected)))
                if enabled is True and (not value["running"] or not value["enabled"] or not value["storage_ok"]):
                    error=True
                if enabled is False and (value["running"] or value["enabled"] or not value["storage_ok"]):
                    error=True
            except Exception:
                error=True
                # On a mutation failure re-read authoritative state on the
                # same worker. Never assume stop succeeded from an exception.
                if enabled is not None:
                    try:
                        value=_state(read())
                    except Exception:
                        value=None
            try:
                self.completed.emit(generation,(enabled,value,error))
            except RuntimeError:
                pass # widget already destroyed; no other actions
        try:
            self._submit(work)
        except Exception:
            self._generation+=1
            self._busy=False
            self._snapshot=None
            self._warning="\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0435. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435."
            self._sync()

    def _finish(self,generation,result):
        if generation!=self._generation:
            return
        enabled,value,error=result
        self._busy=False
        self._snapshot=value
        if error:
            self._warning_is_read=(enabled is None)
            if enabled is False and value is not None and value["loaded"] and not value["enabled"] and not value["running"] and not value["storage_ok"]:
                self._warning=("\u0421\u0431\u043e\u0440 \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d \u0432 \u0442\u0435\u043a\u0443\u0449\u0435\u043c \u0441\u0435\u0430\u043d\u0441\u0435. \u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u0432\u044b\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u0435; "
                               "\u043f\u043e\u0441\u043b\u0435 \u043f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a\u0430 \u043e\u043d\u043e \u043d\u0435 \u0433\u0430\u0440\u0430\u043d\u0442\u0438\u0440\u043e\u0432\u0430\u043d\u043e.")
            elif enabled is not None:
                self._warning="\u0414\u0435\u0439\u0441\u0442\u0432\u0438\u0435 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0430\u043a\u0442\u0443\u0430\u043b\u044c\u043d\u043e\u0435 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u0438 \u043f\u0440\u0438 \u043d\u0435\u043e\u0431\u0445\u043e\u0434\u0438\u043c\u043e\u0441\u0442\u0438 \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435."
            else:
                self._warning="\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435. \u0423\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u0432\u0440\u0435\u043c\u0435\u043d\u043d\u043e \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e."
        elif enabled is not None or self._warning_is_read:
            self._warning=""
            self._warning_is_read=False
        self._sync()
