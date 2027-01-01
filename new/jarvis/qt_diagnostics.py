"""Compact, injected, on-demand diagnostic metric card."""
from __future__ import annotations

import datetime as dt
from collections import deque
import threading
import time
from PySide6.QtCore import Qt,Signal,QTimer,QPointF
from PySide6.QtGui import QPainter,QPainterPath,QColor,QPen
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QBoxLayout,QGridLayout,QLabel,QPushButton,QSizePolicy,QProgressBar

from .resource_snapshot import normalize_resource_snapshot,UI_BACKENDS,ASR_BACKENDS

_UNKNOWN="\u2014"

def _label(text="",role="sectionCaption"):
    label=QLabel(text);label.setObjectName(role);label.setWordWrap(True);label.setMinimumWidth(0)
    label.setTextFormat(Qt.TextFormat.PlainText);return label

def _card():
    card=QWidget();card.setObjectName("card");card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
    card.setMinimumWidth(0);card.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
    box=QVBoxLayout(card);box.setContentsMargins(14,12,14,12);box.setSpacing(6);return card,box

def _submit(job):
    threading.Thread(target=job,name="JARVIS-resource-snapshot",daemon=True).start()

class CpuSnapshotHistory(QWidget):
    """Bounded in-memory history of successful manual snapshots, no polling."""
    def __init__(self,parent=None):
        super().__init__(parent);self.setObjectName("profileField");self.setMinimumWidth(0);self.setFixedHeight(30)
        self.samples=deque(maxlen=12)
    def record(self,stamp,value):
        if type(stamp) not in (int,float) or type(value) not in (int,float):return False
        if stamp<=0 or value<0 or (self.samples and stamp<=self.samples[-1][0]):return False
        # The panel's normalized source already rejects NaN/inf; keep this
        # helper defensive when directly used by a passive test.
        import math
        try:
            if not math.isfinite(stamp) or not math.isfinite(value):return False
        except (OverflowError,TypeError,ValueError):return False
        self.samples.append((stamp,value));self.update();return True
    @property
    def scale(self):
        return max(100.,*(value for _,value in self.samples)) if self.samples else 100.
    def paintEvent(self,event):
        from . import qt_colors
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        width=max(1,self.width()-12);height=max(1,self.height()-10)
        base=QColor(qt_colors.glass_role("edge"));p.setPen(QPen(base,1));p.drawLine(QPointF(6,height+5),QPointF(width+6,height+5))
        if not self.samples:return
        color=QColor(qt_colors.glass_role("graph_primary"));p.setPen(QPen(color,1.6))
        maximum=self.scale;n=len(self.samples)
        points=[QPointF(6+(width*i/max(1,n-1) if n>1 else width/2),5+height*(1-value/maximum)) for i,(_,value) in enumerate(self.samples)]
        if n>1:
            trace=QPainterPath(points[0])
            for pos in points[1:]:trace.lineTo(pos)
            p.drawPath(trace)
        p.setBrush(color);p.drawEllipse(points[-1],2.5,2.5)


class ResourceStatusPanel(QWidget):
    """Manual snapshot provider, no polling and no active sample when hidden."""
    result=Signal(int,object)
    def __init__(self,provider=None,submit=None,parent=None,*,clock=time.time):
        super().__init__(parent);self.provider=provider;self.submit=submit or _submit;self.clock=clock
        self._busy=False;self._request=0;self._columns=None;self._last=None
        # One-shot label deadline, never samples the provider or polls resources.
        self._age_timer=QTimer(self);self._age_timer.setSingleShot(True)
        self._age_timer.timeout.connect(lambda:self._update_age(False))
        self.result.connect(self._finish,Qt.ConnectionType.QueuedConnection)
        from .qt_sections import ReferenceDivider
        self.setObjectName("card");self.setProperty("constructorBody",True);self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.setMinimumWidth(0);self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        root=QVBoxLayout(self);root.setContentsMargins(1,1,1,1);root.setSpacing(0)
        header,header_box=_card();header.setObjectName("profileField");root.addWidget(header,2);self.header_box=header_box
        self.header_layout=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.header_layout.setSpacing(6);header_box.addLayout(self.header_layout)
        words=QVBoxLayout();words.setSpacing(4);self.header_layout.addLayout(words,1)
        words.addWidget(_label("\u0420\u0435\u0441\u0443\u0440\u0441\u044b JARVIS","sectionTitle"))
        words.addWidget(_label("\u0422\u0435\u043a\u0443\u0449\u0438\u0439 \u043f\u0440\u043e\u0446\u0435\u0441\u0441 \u0438 \u0441\u0438\u0441\u0442\u0435\u043c\u0430, \u0431\u0435\u0437 \u0441\u043a\u0430\u043d\u0438\u0440\u043e\u0432\u0430\u043d\u0438\u044f \u043f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u0439."))
        self.refresh_button=QPushButton("\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u044c \u0437\u0430\u043c\u0435\u0440")
        self.refresh_button.setObjectName("accent");self.refresh_button.setMinimumHeight(44);self.refresh_button.setMinimumWidth(120)
        self.refresh_button.setStyleSheet('font-size:13px;');self.refresh_button.setAccessibleName(self.refresh_button.text());self.refresh_button.setEnabled(callable(provider))
        self.refresh_button.clicked.connect(self.refresh);self.header_layout.addWidget(self.refresh_button)
        self.status=_label("\u0417\u0430\u043c\u0435\u0440 \u0435\u0449\u0451 \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u0435\u043d." if callable(provider) else "\u041f\u0440\u043e\u0432\u0430\u0439\u0434\u0435\u0440 \u0437\u0430\u043c\u0435\u0440\u0430 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u0435\u043d.")
        words.addWidget(self.status)
        grid_holder=QWidget();grid_holder.setObjectName("profileField");grid_holder.setMinimumWidth(0);header_box.addWidget(grid_holder)
        self.grid_holder=grid_holder
        self.grid=QGridLayout(grid_holder);self.grid.setContentsMargins(0,0,0,0);self.grid.setSpacing(8)
        root.addWidget(ReferenceDivider());system,system_box=_card();system.setObjectName("profileField");root.addWidget(system,1);self.system_box=system_box
        system_box.addWidget(_label("Система","sectionTitle"))
        self.system_grid=QGridLayout();self.system_grid.setContentsMargins(0,0,0,0);self.system_grid.setSpacing(8);system_box.addLayout(self.system_grid)
        self.tiles=[];self.values={};self.metric_rows=[];self.gauges={}
        self.cpu_history=CpuSnapshotHistory()
        self.history_caption=_label("CPU JARVIS · Недостаточно ручных замеров")
        self.history_holder=QWidget();self.history_holder.setObjectName("profileField")
        history_box=QVBoxLayout(self.history_holder);history_box.setContentsMargins(0,0,0,0);history_box.setSpacing(2)
        history_box.addWidget(self.history_caption);history_box.addWidget(self.cpu_history)
        header_box.addWidget(self.history_holder)
        for key,caption,description in (
            ("process_cpu","CPU JARVIS","\u041d\u0430\u0433\u0440\u0443\u0437\u043a\u0430 \u043f\u0440\u043e\u0446\u0435\u0441\u0441\u0430"),
            ("process_ram","RAM JARVIS","\u0424\u0438\u0437\u0438\u0447\u0435\u0441\u043a\u0430\u044f \u043f\u0430\u043c\u044f\u0442\u044c"),
            ("process_threads","\u041f\u043e\u0442\u043e\u043a\u0438","\u041f\u0440\u043e\u0446\u0435\u0441\u0441 JARVIS"),
            ("system_cpu","CPU \u0441\u0438\u0441\u0442\u0435\u043c\u044b","\u041e\u0431\u0449\u0430\u044f \u043d\u0430\u0433\u0440\u0443\u0437\u043a\u0430"),
            ("system_ram","RAM \u0441\u0438\u0441\u0442\u0435\u043c\u044b","\u0414\u043e\u043b\u044f \u0438\u0441\u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u043d\u0438\u044f")):
            panel,box=_card()
            panel.setObjectName("profileField");panel.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed);box.setContentsMargins(0,3,0,3);box.setSpacing(5)
            row=QBoxLayout(QBoxLayout.Direction.LeftToRight);row.setSpacing(6)
            title=_label(caption);title.setToolTip(description);row.addWidget(title,1)
            value=_label(_UNKNOWN,"heroTitle");value.setAccessibleName(caption);value.setAccessibleDescription(description)
            value.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Preferred)
            value.setStyleSheet('font-size:19px;font-weight:600;')
            value.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter);row.addWidget(value)
            box.addLayout(row);desc=_label(description);box.addWidget(desc)
            if key in ("process_cpu","system_cpu","system_ram"):
                gauge=QProgressBar();gauge.setObjectName("microProgress");gauge.setRange(0,1000)
                gauge.setTextVisible(False);gauge.setFixedHeight(5);gauge.setAccessibleName(caption)
                gauge.setToolTip("Доля от 100%; точное число указано выше.")
                gauge.setValue(0);gauge.hide();box.addWidget(gauge);self.gauges[key]=gauge
            box.addStretch(1);self.metric_rows.append((row,desc));self.values[key]=value;self.tiles.append(panel)
        root.addWidget(ReferenceDivider());backend,bb=_card();backend.setObjectName("profileField");root.addWidget(backend);self.backend_box=bb
        self.backend_row=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.backend_row.setSpacing(8);bb.addLayout(self.backend_row)
        self.backend_row.addWidget(_label("\u0412\u044b\u0431\u0440\u0430\u043d\u043d\u044b\u0435 \u0434\u0432\u0438\u0436\u043a\u0438","sectionTitle"))
        self.backend_text=_label("UI: \u2014  \u00b7  ASR: \u2014");self.backend_row.addWidget(self.backend_text,1)
        bb.addWidget(_label("CPU JARVIS: 100% = \u043e\u0434\u043d\u043e \u043b\u043e\u0433\u0438\u0447\u0435\u0441\u043a\u043e\u0435 \u044f\u0434\u0440\u043e. \u0414\u0432\u0438\u0436\u043e\u043a \u2014 \u043d\u0435 \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u0433\u043e\u0442\u043e\u0432\u043d\u043e\u0441\u0442\u0438 \u0438\u043b\u0438 GPU."))
        self._reflow(self.width())

    def _reflow(self,width):
        cols=3 if width>=510 else 2 if width>=350 else 1
        compact=width<900
        from .qt_sections import reference_short_height
        short_height=reference_short_height(self)
        self.history_holder.setVisible(width>=620 and not short_height)
        self.cpu_history.setFixedHeight(58 if width>=790 else 30)
        system_cols=2 if width>=350 else 1
        if self._columns!=cols or getattr(self,"_system_columns",None)!=system_cols:
            self._columns=cols;self._system_columns=system_cols
            for grid,tiles,count in ((self.grid,self.tiles[:3],cols),(self.system_grid,self.tiles[3:],system_cols)):
                for tile in tiles:grid.removeWidget(tile)
                for i in range(3):grid.setColumnStretch(i,1 if i<count else 0)
                for i,tile in enumerate(tiles):grid.addWidget(tile,i//count,i%count,Qt.AlignmentFlag.AlignTop)
                grid.invalidate()
        # Keep every value below its label, including the wider final row.
        for metric,desc in self.metric_rows:
            direction=QBoxLayout.Direction.TopToBottom
            if metric.direction()!=direction:metric.setDirection(direction)
            value=metric.itemAt(1).widget()
            value.setAlignment(Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter)
            desc.hide() # full descriptions remain in value accessibility and title tooltips
        # Only the display density changes; provider state remains untouched.
        inset=6 if short_height else 8
        self.header_box.setContentsMargins(12,inset,12,inset)
        self.backend_box.setContentsMargins(12,inset,12,inset)
        self.system_box.setContentsMargins(12,inset,12,inset)
        self.refresh_button.setText("\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u044c" if compact else self.refresh_button.accessibleName())
        direction=QBoxLayout.Direction.LeftToRight if width>=510 else QBoxLayout.Direction.TopToBottom
        if self.header_layout.direction()!=direction:self.header_layout.setDirection(direction)
        backend_direction=QBoxLayout.Direction.LeftToRight if width>=560 else QBoxLayout.Direction.TopToBottom
        if self.backend_row.direction()!=backend_direction:self.backend_row.setDirection(backend_direction)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._reflow(event.size().width())
    def minimumSizeHint(self):
        result=super().minimumSizeHint();result.setWidth(0);return result
    def refresh(self):
        if self._busy or not callable(self.provider) or not self.isVisible():return False
        self._age_timer.stop();self._busy=True;self._request+=1;ident=self._request
        self.refresh_button.setEnabled(False)
        self.status.setText("\u0418\u0434\u0451\u0442 \u0437\u0430\u043c\u0435\u0440; \u043f\u043e\u043a\u0430\u0437\u0430\u043d\u044b \u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0438\u0435 \u0434\u0430\u043d\u043d\u044b\u0435."
            if self._last is not None else "\u0418\u0434\u0451\u0442 \u0437\u0430\u043c\u0435\u0440...")
        provider=self.provider
        def work():
            if ident!=self._request:return
            try:payload=(True,normalize_resource_snapshot(provider()))
            except Exception:payload=(False,normalize_resource_snapshot(None))
            try:self.result.emit(ident,payload)
            except RuntimeError:pass  # page was destroyed
        try:self.submit(work)
        except Exception:
            self._request+=1
            self._finish(self._request,(False,normalize_resource_snapshot(None)));return False
        return True
    def _finish(self,ident,payload):
        if ident!=self._request:return
        self._age_timer.stop();self._busy=False;self.refresh_button.setEnabled(callable(self.provider))
        ok,raw=payload;self._last=raw if ok else None
        if ok and raw["available"]:
            stamp=raw["sampled_at"]
            # Only fresh, distinct manual samples; future or stale data
            # remains visible in the existing status but cannot invent history.
            try:fresh=stamp is not None and -2<=self.clock()-stamp<=15
            except (TypeError,ValueError,OverflowError):fresh=False
            if fresh and self.cpu_history.record(stamp,raw["process_cpu"]):
                count=len(self.cpu_history.samples)
                if count<2:caption="CPU JARVIS · Один замер, для графика нужен ещё один"
                else:caption=f"CPU JARVIS · Ручные замеры: {count}/12 · Шкала 0–{self.cpu_history.scale:.4g}%"
                self.history_caption.setText(caption)
                self.cpu_history.setAccessibleName(caption)
        for key,label in self.values.items():
            value=raw[key]
            if value is None:text=_UNKNOWN
            elif key=="process_ram":text=f"{value/(1024**2):.1f} \u041c\u0438\u0411"
            elif key=="process_threads":text=str(value)
            else:text=f"{value:.1f}%"
            label.setText(text)
            gauge=self.gauges.get(key)
            if gauge is not None:
                gauge.setVisible(value is not None)
                if value is not None:gauge.setValue(round(max(0.0,min(100.0,value))*10))
        self.backend_text.setText(f"UI: {UI_BACKENDS.get(raw['ui_backend'],_UNKNOWN)}  \u00b7  ASR: {ASR_BACKENDS.get(raw['recognition_backend'],_UNKNOWN)}")
        if not ok:
            self.status.setText("Не удалось получить замер.");return
        self._update_age()

    def showEvent(self,event):
        super().showEvent(event);self._update_age()

    def hideEvent(self,event):
        self._age_timer.stop();super().hideEvent(event)

    def _update_age(self,arm=True):
        self._age_timer.stop()
        if self._busy or self._last is None:return
        raw=self._last;stamp=raw["sampled_at"];prefix=""
        if stamp is not None:
            try:
                now=self.clock()
                if stamp<=now+2:
                    sampled=dt.datetime.fromtimestamp(stamp).strftime("%d.%m, %H:%M:%S")
                    prefix=f"Замер: {sampled}. "
                    age=now-stamp
                    if age>15:prefix+="Данные не свежие. "
                    elif arm and self.isVisible():
                        self._age_timer.start(max(1,int((15-age)*1000)+1))
            except (OSError,ValueError,TypeError,OverflowError):pass
        if not raw["available"]:message="Ресурсы недоступны."
        elif any(raw[key] is None for key in self.values):message="Часть метрик недоступна."
        else:message="Снимок получен."
        if not prefix:prefix="Время замера неизвестно. "
        self.status.setText(prefix+message)
