"""Native event-rule management. Explicit confirmed mutations, never runs an action."""
from __future__ import annotations
import copy,threading
from PySide6.QtCore import Qt,Signal
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QBoxLayout,QLabel,QPushButton,QComboBox,
    QLineEdit,QListWidget,QListWidgetItem,QMessageBox,QAbstractItemView,QSizePolicy,QGridLayout)
from shiboken6 import isValid
from .qt_schedule import SelectionDial,PlanningRowDelegate,_PLAN_ROW_ROLE

EVENTS=(
    ("process_start","\u0417\u0430\u043f\u0443\u0441\u043a \u043f\u0440\u043e\u0446\u0435\u0441\u0441\u0430"),
    ("process_stop","\u041e\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0430 \u043f\u0440\u043e\u0446\u0435\u0441\u0441\u0430"),
    ("battery_below","\u0417\u0430\u0440\u044f\u0434 \u043d\u0438\u0436\u0435"),
    ("daily_time","\u0415\u0436\u0435\u0434\u043d\u0435\u0432\u043d\u043e"),
)
EVENT_LABELS=dict(EVENTS)

def _label(text,role="secondary"):
    w=QLabel(text);w.setObjectName(role);w.setWordWrap(True);w.setTextFormat(Qt.TextFormat.PlainText);w.setMinimumWidth(0);return w

def _card(title,hint=""):
    w=QWidget();w.setObjectName("card");w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True);w.setMinimumWidth(0)
    l=QVBoxLayout(w);l.setContentsMargins(12,12,12,12);l.setSpacing(7)
    l.addWidget(_label(title,"sectionTitle"))
    if hint:l.addWidget(_label(hint))
    return w,l

def _button(text,role="pill"):
    b=QPushButton(text);b.setObjectName(role);b.setMinimumHeight(44);return b

class EventRulesPanel(QWidget):
    _completed=Signal(object)
    def __init__(self,list_rules=None,set_enabled_exact=None,delete_exact=None,add_rule=None,submit=None,parent=None):
        super().__init__(parent);self.setObjectName("chatCanvas")
        self._layout_mode=None;self.list_rules=list_rules;self.set_enabled_exact=set_enabled_exact;self.delete_exact=delete_exact;self.add_rule=add_rule
        self.submit=submit or self._thread;self._busy=False;self._serial=0;self._rows=[];self._notice="";self._loaded=False
        self._completed.connect(self._finish,Qt.ConnectionType.QueuedConnection)
        outer=QVBoxLayout(self);outer.setContentsMargins(0,0,0,0);outer.setSpacing(10);self.setMinimumWidth(0)
        intro,il=_card("\u041f\u0440\u0430\u0432\u0438\u043b\u0430 \u0430\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0437\u0430\u0446\u0438\u0438",
            "\u0420\u0435\u0430\u043a\u0446\u0438\u044f JARVIS \u043d\u0430 \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u044b\u0435 \u0441\u043e\u0431\u044b\u0442\u0438\u044f. \u041f\u0440\u0430\u0432\u0438\u043b\u043e \u043d\u0435 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0435\u0442\u0441\u044f \u0437\u0434\u0435\u0441\u044c.")
        intro.setObjectName("chatCanvas");outer.addWidget(intro);self._card_layouts=[];self._intro_layout=il
        row=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.intro_row=row;self.status=_label("\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0441\u043f\u0438\u0441\u043e\u043a","sectionCaption");headline=QVBoxLayout();headline.setContentsMargins(0,0,0,0);headline.setSpacing(3);self._intro_caption=il.takeAt(1).widget();self.intro_title=il.takeAt(0).widget();headline.addWidget(self.intro_title);headline.addWidget(self.status);self._intro_caption.hide();self.status.setToolTip(self._intro_caption.text());self.status.setAccessibleDescription(self._intro_caption.text());row.addLayout(headline,1)
        self.refresh_button=_button("\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u044c");self.refresh_button.clicked.connect(self.refresh);row.addWidget(self.refresh_button)
        self.new_button=_button("\u041d\u043e\u0432\u043e\u0435 \u043f\u0440\u0430\u0432\u0438\u043b\u043e","accent");row.addWidget(self.new_button);il.addLayout(row)
        for button in (self.refresh_button,self.new_button):button.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
        self.columns=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.columns.setSpacing(8);outer.addLayout(self.columns,1)
        left,ll=_card("\u0421\u043e\u0431\u044b\u0442\u0438\u044f");self._card_layouts.append(ll)
        self.list=QListWidget();self.list.setMinimumHeight(106);self.list.setMinimumWidth(0);self.list.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        self.list.setAccessibleName("Правила событий");self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection);self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self._sync);ll.addWidget(self.list,1);self.columns.addWidget(left,3)
        right,rl=_card("\u0412\u044b\u0431\u0440\u0430\u043d\u043d\u043e\u0435 \u043f\u0440\u0430\u0432\u0438\u043b\u043e");self._card_layouts.append(rl)
        self.dial=SelectionDial();rl.addWidget(self.dial)
        self.detail=_label("\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0441\u043e\u0431\u044b\u0442\u0438\u0435");self.detail.setAccessibleName("Описание выбранного правила");rl.addWidget(self.detail);self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|Qt.TextInteractionFlag.TextSelectableByKeyboard)
        rl.addStretch(1)
        actions=QHBoxLayout();actions.setSpacing(8)
        self.toggle_button=_button("\u0412\u043a\u043b\u044e\u0447\u0438\u0442\u044c");self.toggle_button.clicked.connect(self.toggle);actions.addWidget(self.toggle_button)
        self.delete_button=_button("\u0423\u0434\u0430\u043b\u0438\u0442\u044c");self.delete_button.clicked.connect(self.delete);actions.addWidget(self.delete_button);actions.addStretch(1);rl.addLayout(actions)
        for button in (self.toggle_button,self.delete_button):button.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Fixed)
        self.columns.addWidget(right,2)
        form,fl=_card("\u041d\u043e\u0432\u043e\u0435 \u043f\u0440\u0430\u0432\u0438\u043b\u043e",
            "\u0414\u043e\u0441\u0442\u0443\u043f\u043d\u044b \u0442\u043e\u043b\u044c\u043a\u043e \u0431\u0435\u0437\u043e\u043f\u0430\u0441\u043d\u044b\u0435 \u043a\u043e\u043c\u0430\u043d\u0434\u044b JARVIS.")
        self._card_layouts.append(fl)
        self.event_box=QComboBox();self.event_box.setAccessibleName("Событие")
        self.event_box.setMinimumWidth(0);self.event_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);self.event_box.setMinimumContentsLength(8)
        for key,title in EVENTS:self.event_box.addItem(title,key)
        self.event_box.setMinimumHeight(44);self.event_box.currentIndexChanged.connect(self._event_changed)
        self.value=QLineEdit();self.value.setMaxLength(120);self.value.setMinimumHeight(44);self.value.setAccessibleName("\u0423\u0441\u043b\u043e\u0432\u0438\u0435")
        self.action=QLineEdit();self.action.setMaxLength(220);self.action.setMinimumHeight(44);self.action.setPlaceholderText("\u041a\u043e\u043c\u0430\u043d\u0434\u0430 JARVIS")
        self.action.setAccessibleName("\u0414\u0435\u0439\u0441\u0442\u0432\u0438\u0435")
        self.form_grid=QGridLayout();self.form_grid.setSpacing(6);fl.addLayout(self.form_grid)
        self.form_fields=[]
        for title,field in (("Событие",self.event_box),("Условие",self.value),("Действие",self.action)):
            label=_label(title);label.setBuddy(field);field.setMinimumWidth(0)
            self.form_fields.append((label,field))
        self.add_button=_button("\u0421\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u043f\u0440\u0430\u0432\u0438\u043b\u043e","accent");self.add_button.clicked.connect(self.add);fl.addWidget(self.add_button,0,Qt.AlignmentFlag.AlignRight)
        # Opening a form should reveal it immediately, not below an offscreen
        # list/detail stack. Existing confirm/snapshot callbacks are unchanged.
        outer.insertWidget(1,form);form.hide()
        self._form=form;self.new_button.setVisible(callable(self.add_rule));self.new_button.clicked.connect(self.toggle_form);self._event_changed();self._sync()
        self._apply_responsive(self.width())
    @staticmethod
    def _thread(job):
        threading.Thread(target=job,daemon=True,name="JARVIS-rule-panel").start()
    def resizeEvent(self,event):
        super().resizeEvent(event)
        self._apply_responsive(event.size().width())
    def _apply_responsive(self,width):
        side=width>=(510 if getattr(self,"_external_toolbar",False) else 590);compact=width<600;cols=3 if width>=760 else 2 if width>=490 else 1
        from .qt_sections import reference_short_height
        short_height=getattr(self,"_external_toolbar",False) and reference_short_height(self)
        mode=(side,compact,cols,width>=460,short_height)
        if self._layout_mode==mode:return
        self._layout_mode=mode
        self.intro_title.setVisible(not getattr(self,"_external_toolbar",False))
        self.columns.setDirection(QBoxLayout.Direction.LeftToRight if side else QBoxLayout.Direction.TopToBottom)
        if hasattr(self,"_body_divider"):self._body_divider.orient(side)
        self.intro_row.setDirection(QBoxLayout.Direction.LeftToRight if width>=460 else QBoxLayout.Direction.TopToBottom)
        self._fit_list_height(side)
        self._intro_layout.setContentsMargins(0,0,0,0);self._intro_layout.setSpacing(4)
        for layout in self._card_layouts:
            inset=7 if short_height else 10 if compact else 12
            layout.setContentsMargins(inset,inset,inset,inset);layout.setSpacing(6)
        for label,field in self.form_fields:
            self.form_grid.removeWidget(label);self.form_grid.removeWidget(field)
        for i in range(3):self.form_grid.setColumnStretch(i,1 if i<cols else 0)
        for i,(label,field) in enumerate(self.form_fields):
            row,col=divmod(i,cols);span=cols if cols==2 and i==2 else 1
            self.form_grid.addWidget(label,row*2,col,1,span)
            self.form_grid.addWidget(field,row*2+1,col,1,span)
        self.updateGeometry()
    def _fit_list_height(self,side=None):
        if side is None:side=self.width()>=(510 if getattr(self,"_external_toolbar",False) else 590)
        if getattr(self,"_external_toolbar",False):
            self.list.setMinimumHeight(106);self.list.setMaximumHeight(16777215 if side else 180)
            self.list.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
            from .qt_sections import reference_short_height
            self.dial.setFixedHeight(90 if reference_short_height(self) else 108 if self.width()<700 or self.height()<350 else 148)
        else:self.list.setFixedHeight(min(180 if side else 144,max(106,12+36*self.list.count())))

    def enable_reference_view(self):
        from .qt_sections import ReferenceDivider
        self._external_toolbar=True;self.intro_title.hide()
        self.setObjectName("card");self.setProperty("constructorBody",True);self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.layout().setContentsMargins(1,5,1,5);self.status.setContentsMargins(11,0,11,0)
        for index in (0,1):self.columns.itemAt(index).widget().setObjectName("profileField")
        self._body_divider=ReferenceDivider(True);self.columns.insertWidget(1,self._body_divider,0)
        self.columns.setSpacing(0);self._layout_mode=None;self._apply_responsive(self.width())
        self.list.setItemDelegate(PlanningRowDelegate(self.list));self._fit_list_height()

    def toggle_form(self):
        if self._busy or not self._loaded or not callable(self.add_rule):return
        self._form.setVisible(not self._form.isVisible())
        self.new_button.setText("\u0421\u043a\u0440\u044b\u0442\u044c \u0444\u043e\u0440\u043c\u0443" if self._form.isVisible() else "\u041d\u043e\u0432\u043e\u0435 \u043f\u0440\u0430\u0432\u0438\u043b\u043e")
    def _event_changed(self,*_):
        event=self.event_box.currentData()
        self.value.setPlaceholderText({"process_start":"chrome","process_stop":"chrome","battery_below":"20","daily_time":"07:30"}.get(event,""))
        self.value.setAccessibleDescription({"process_start":"Имя процесса","process_stop":"Имя процесса","battery_below":"Уровень заряда, проценты","daily_time":"Время, часы и минуты"}.get(event,""))
    def _selected(self):
        i=self.list.currentRow()
        if not 0<=i<len(self._rows):return None
        row=self._rows[i];id=row.get("id")
        if not id or sum(x.get("id")==id for x in self._rows)!=1:return None
        return row
    def _sync(self,*_):
        self.refresh_button.setEnabled(not self._busy and callable(self.list_rules))
        row=self._selected()
        value=str(row.get("value","")) if row else ""
        if row and row.get("event")=="battery_below" and value.isdigit():value+="%"
        self.dial.set_value(value if getattr(self,"_external_toolbar",False) else "")
        self.toggle_button.setEnabled(not self._busy and row is not None and callable(self.set_enabled_exact))
        self.delete_button.setEnabled(not self._busy and row is not None and callable(self.delete_exact))
        self.add_button.setEnabled(not self._busy and self._loaded and callable(self.add_rule));self.new_button.setEnabled(self.add_button.isEnabled())
        for field in (self.event_box,self.value,self.action):field.setEnabled(not self._busy)
        if row is None:
            self.detail.setText("Нет выбранного правила.")
            self.toggle_button.setText("Включить")
            return
        state="Включено" if row["enabled"] else "Выключено"
        event=EVENT_LABELS.get(row.get("event"),str(row.get("event","")))
        self.detail.setText(state+"\nСобытие: "+event+"\nУсловие: "+str(row.get("value",""))+"\nДействие: "+str(row.get("action","")))
        self.toggle_button.setText("\u0412\u044b\u043a\u043b\u044e\u0447\u0438\u0442\u044c" if row.get("enabled") else "\u0412\u043a\u043b\u044e\u0447\u0438\u0442\u044c")
    def _run(self,kind,operation):
        if self._busy:return
        self._busy=True;self._serial+=1;serial=self._serial;self._sync()
        if kind!="refresh":
            self.status.setText({"toggle":"Сохраняю состояние...",
                                 "delete":"Удаляю правило...",
                                 "add":"Сохраняю правило..."}.get(kind,"Сохраняю..."))
        def work():
            if serial!=self._serial:return # superseded before callback started
            try:result=operation();error=None
            except Exception as exc:result=None;error=str(exc)
            try:self._completed.emit((serial,kind,result,error))
            except RuntimeError:pass
        try:self.submit(work)
        except Exception as exc:
            self._serial+=1 # submit may have enqueued work before raising
            self._finish((self._serial,kind,None,str(exc)))
    def refresh(self):
        if self._busy:return
        if not callable(self.list_rules):
            self.status.setText("\u041f\u0440\u0430\u0432\u0438\u043b\u0430 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u044b.");return
        self.status.setText("\u041e\u0431\u043d\u043e\u0432\u043b\u0435\u043d\u0438\u0435...")
        self._run("refresh",self.list_rules)
    @staticmethod
    def _valid_row(row):
        return (isinstance(row,dict) and isinstance(row.get("id"),str) and bool(row["id"])
                and isinstance(row.get("event"),str) and row["event"] in EVENT_LABELS and type(row.get("enabled")) is bool
                and isinstance(row.get("value"),str) and isinstance(row.get("action"),str))

    def _finish(self,packet):
        if not isValid(self):return
        serial,kind,result,error=packet
        if serial!=self._serial:return
        self._busy=False
        if kind=="refresh":
            if (error or not isinstance(result,list) or any(not self._valid_row(item) for item in result)
                    or len({item["id"] for item in result})!=len(result)):
                self._loaded=False;self._rows=[];self.list.clear()
                self.status.setText((self._notice+"  " if self._notice else "")+"Правила не загружены. "+str(error or ""))
                self._notice="";self._sync();return
            old=self._selected();selected_id=old.get("id") if old else None
            self._loaded=True;self._rows=copy.deepcopy(result);self.list.clear()
            for row in self._rows:
                badge="Вкл" if row.get("enabled") else "Выкл"
                title=f"{badge} · {EVENT_LABELS.get(row.get('event'),row.get('event',''))}: {row.get('value','')}"
                item=QListWidgetItem(title);item.setToolTip(title)
                item.setData(Qt.ItemDataRole.AccessibleTextRole,("Включено" if row.get("enabled") else "Выключено")+": "+title.split(" · ",1)[1])
                if getattr(self,"_external_toolbar",False):
                    item.setData(_PLAN_ROW_ROLE,(str(row.get("value",""))+" · "+EVENT_LABELS.get(row.get("event"),str(row.get("event",""))),
                        "Включено" if row.get("enabled") else "Выключено","rule"))
                self.list.addItem(item)
            self._fit_list_height()
            matches=[i for i,row in enumerate(self._rows) if selected_id and row.get("id")==selected_id]
            if len(matches)==1:self.list.setCurrentRow(matches[0])
            count=f"\u041f\u0440\u0430\u0432\u0438\u043b: {len(self._rows)}"
            self.status.setText((self._notice+"  " if self._notice else "")+count);self._notice="";self._sync();return
        saved=not error and (result is True or (isinstance(result,dict) and (
            result.get("saved") is True if "saved" in result else kind=="add" and self._valid_row(result))))
        if saved:self._notice="Сохранено."
        elif error:self._notice="Изменения не подтверждены. "+str(error)
        else:self._notice="Изменения не применены. Данные изменились."
        if saved and isinstance(result,dict) and result.get("status"):self._notice+="  "+str(result["status"])
        if kind=="add" and saved:
            self.value.clear();self.action.clear();self._form.hide();self.new_button.setText("\u041d\u043e\u0432\u043e\u0435 \u043f\u0440\u0430\u0432\u0438\u043b\u043e")
        self.refresh()
    def _confirm(self,title,text):
        return QMessageBox.question(self,title,text,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes
    def toggle(self):
        selected=self._selected()
        if self._busy or selected is None or not callable(self.set_enabled_exact):return
        row=copy.deepcopy(selected);enable=not bool(row.get("enabled"))
        if not self._confirm("\u0418\u0437\u043c\u0435\u043d\u0438\u0442\u044c \u043f\u0440\u0430\u0432\u0438\u043b\u043e?",str(row.get("action",""))):return
        self._run("toggle",lambda:self.set_enabled_exact(row["id"],enable,row))
    def delete(self):
        selected=self._selected()
        if self._busy or selected is None or not callable(self.delete_exact):return
        row=copy.deepcopy(selected)
        if not self._confirm("\u0423\u0434\u0430\u043b\u0438\u0442\u044c \u043f\u0440\u0430\u0432\u0438\u043b\u043e?",str(row.get("action",""))):return
        self._run("delete",lambda:self.delete_exact(row["id"],row))
    def add(self):
        if self._busy or not self._loaded or not callable(self.add_rule):return
        event=self.event_box.currentData();value=self.value.text().strip();action=self.action.text().strip()
        if not value or not action:self.status.setText("\u0417\u0430\u043f\u043e\u043b\u043d\u0438\u0442\u0435 \u0443\u0441\u043b\u043e\u0432\u0438\u0435 \u0438 \u043a\u043e\u043c\u0430\u043d\u0434\u0443.");return
        snapshot=copy.deepcopy(self._rows)
        if not self._confirm("\u0421\u043e\u0437\u0434\u0430\u0442\u044c \u0430\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0447\u0435\u0441\u043a\u043e\u0435 \u043f\u0440\u0430\u0432\u0438\u043b\u043e?",EVENT_LABELS.get(event,event)+": "+value+"\n"+action):return
        self._run("add",lambda:self.add_rule(event,value,action,snapshot))
