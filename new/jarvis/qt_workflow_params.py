"""Typed workflow-node parameter forms backed by exact draft JSON.

Editing only: no execution, lookup, filesystem, or persistence. The supplied
backend validator is the source of truth for allowed graph parameter values.
"""
from __future__ import annotations
import json, math, copy, re
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,
    QPlainTextEdit,QComboBox,QPushButton,QSizePolicy)

CHECKS=(("Интернет доступен","internet"),("Программа запущена","process_running"),
        ("Файл существует","file_exists"),("Время после","time_after"))
FIELDS={
    "command":("command","store_as"),"wait":("seconds",),"notify":("message",),
    "condition":("check","value","then_command","else_command"),
    "repeat":("count","command"),"variable":("name","value"),"parallel":("checks","actions"),
}
OPTIONAL={"command":{"store_as"},"condition":{"value","else_command"},"parallel":{"checks","actions"}}
DESCRIPTIONS={
    "command":"Одна команда JARVIS. Если нужно, сохраните её результат в переменную.",
    "wait":"Задержка между шагами: от 0,1 до 3600 секунд.",
    "notify":"Текст уведомления, до 500 символов.",
    "condition":"Проверка условия и одна команда для каждого исхода. Ветка «нет» необязательна.",
    "repeat":"Повтор одной команды от 1 до 20 раз.",
    "variable":"Имя (до 32 букв, цифр и подчёркиваний) и значение переменной.",
    "parallel":"От 2 до 4 независимых проверок или запусков программ. Произвольные команды здесь недоступны.",
}

def _pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError("Повторяющийся ключ JSON.")
        result[key]=value
    return result

def _constant(value):
    raise ValueError("Некорректное число JSON.")

def decode(text):
    try:
        value=json.loads(text,object_pairs_hook=_pairs,parse_constant=_constant)
    except RecursionError as exc:
        raise ValueError("Слишком глубокая вложенность параметров.") from exc
    if not isinstance(value,dict):raise ValueError("Параметры должны быть объектом JSON.")
    return value

def _shape(kind,params):
    """A typed form is used only where all loaded fields can be represented."""
    if kind not in FIELDS or not isinstance(params,dict):return False
    if set(params)-set(FIELDS[kind]) or set(FIELDS[kind])-set(params)-OPTIONAL.get(kind,set()):return False
    if kind=="parallel":
        checks=params.get("checks",[]);actions=params.get("actions",[])
        if not isinstance(checks,list) or not isinstance(actions,list) or not 2<=len(checks)+len(actions)<=4:return False
        return all(isinstance(v,dict) and set(v)<={"check","value"} and v.get("check") in dict(CHECKS).values()
                   and isinstance(v.get("value",""),str) for v in checks) and all(
                   isinstance(v,dict) and set(v)=={"type","program"} and v["type"]=="open_program"
                   and isinstance(v["program"],str) for v in actions)
    if kind=="wait":return type(params.get("seconds")) in (int,float,str)
    if kind=="repeat":
        return type(params.get("count")) in (int,str) and isinstance(params.get("command"),str)
    if kind=="condition" and params.get("check") not in dict(CHECKS).values():return False
    return all(isinstance(params.get(key,""),str) for key in FIELDS[kind])

def _validate_shape(kind,p):
    if kind not in FIELDS or set(p)-set(FIELDS[kind]) or set(FIELDS[kind])-set(p)-OPTIONAL.get(kind,set()):
        raise ValueError("Неподдерживаемые поля параметров. Исправьте их перед применением.")
    if kind=="wait" and (type(p.get("seconds")) not in (int,float) or not 0.1 <= p["seconds"] <= 3600):
        raise ValueError("Введите число секунд от 0,1 до 3600.")
    if kind=="repeat" and type(p.get("count")) is not int:
        raise ValueError("Введите целое число повторов от 1 до 20.")
    if kind in {"command","notify","variable","condition","repeat"}:
        for key in FIELDS[kind]:
            if key=="count":continue
            val=p.get(key,"")
            if not isinstance(val,str) or "\x00" in val:raise ValueError("Некорректный текст параметра.")
            if key=="value" and kind=="condition" and len(val)>260:raise ValueError("Параметр проверки: не более 260 символов.")
    if kind=="parallel":
        if not _shape(kind,p):raise ValueError("Укажите от 2 до 4 корректных проверок или запусков программ.")
        for row in p.get("checks",[]):
            if len(row.get("value",""))>260 or "\x00" in row.get("value",""):raise ValueError("Параметр проверки: не более 260 символов.")

def _number(text,integer=False):
    text=text.strip()
    try:
        if integer:
            if not re.fullmatch(r"[0-9]+",text):return text
            return int(text)
        value=float(text.replace(",","."))
        return value if math.isfinite(value) else text
    except (ValueError,OverflowError):return text

class ParameterInspector(QWidget):
    def __init__(self,validator,parent=None):
        super().__init__(parent);self.validator=validator;self.kind=None;self.fields={};self.rows=[]
        self._syncing=False;self._writing=False;self._raw_requested=False
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Maximum)
        self.layout_=QVBoxLayout(self);self.layout_.setContentsMargins(0,0,0,0);self.layout_.setSpacing(6);self.layout_.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.help=QLabel();self.help.setTextFormat(Qt.TextFormat.PlainText);self.help.setWordWrap(True)
        self.help.setObjectName("sectionCaption");self.layout_.addWidget(self.help)
        self.form=QWidget();self.form.setObjectName("workflowParameterForm");self.form.setStyleSheet("QWidget#workflowParameterForm{background:transparent;}");self.form.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Maximum);self.form_layout=QVBoxLayout(self.form)
        self.form_layout.setContentsMargins(0,0,0,0);self.form_layout.setSpacing(6);self.form_layout.setAlignment(Qt.AlignmentFlag.AlignTop);self.layout_.addWidget(self.form)
        self.raw=QPlainTextEdit();self.raw.setObjectName("workflowParams");self.raw.setMinimumHeight(100);self.raw.setMaximumHeight(148)
        self.raw.setTabChangesFocus(True);self.raw.setPlaceholderText("Расширенные параметры (JSON)")
        self.raw.setAccessibleName("Расширенные параметры шага (JSON)");self.layout_.addWidget(self.raw)
        self.raw.textChanged.connect(self._raw_changed)
        self.advanced=QPushButton("Расширенный JSON");self.advanced.setObjectName("pill");self.advanced.clicked.connect(self._toggle_raw)
        self.layout_.addWidget(self.advanced)
        self.bind(None)
    def bind(self,node):
        self._syncing=True
        try:
            self.kind=node.get("kind") if isinstance(node,dict) else None
            params=copy.deepcopy(node.get("params")) if node else None
            self._raw_requested=False
            self.raw.setPlainText(json.dumps(params,ensure_ascii=False,indent=2) if node else "")
            self._display(params)
        finally:self._syncing=False
    def _clear_form(self):
        self.fields={};self.rows=[];self.add_parallel=None
        while self.form_layout.count():
            item=self.form_layout.takeAt(0);widget=item.widget()
            if widget:widget.hide();widget.deleteLater()
    def _display(self,params):
        self._clear_form()
        self.help.setText(DESCRIPTIONS.get(self.kind,"Выберите блок на схеме, чтобы изменить его параметры."))
        self.advanced.setVisible(self.kind=="parallel")
        # Parent may itself be hidden during initialization: use conditions,
        # not QWidget.isVisible(), to decide which editor is active.
        typed=bool(self.kind and not self._raw_requested and _shape(self.kind,params))
        self.form.setVisible(typed);self.raw.setVisible(bool(self.kind and not typed))
        self.advanced.setText("Вернуться к форме" if not typed else "Расширенный JSON")
        if not self.kind:return
        if not typed:
            self.help.setText(DESCRIPTIONS.get(self.kind,"") + (" Расширенный режим JSON." if _shape(self.kind,params) else " Исправьте параметры JSON; непредставимые значения не изменены."))
            return
        k=self.kind
        if k=="command":
            self._text("command","Команда JARVIS",params["command"],True)
            self._text("store_as","Результат в переменную (необязательно)",params.get("store_as",""))
        elif k=="wait":self._text("seconds","Секунды",params["seconds"])
        elif k=="notify":self._text("message","Сообщение",params["message"],True)
        elif k=="variable":
            self._text("name","Имя переменной",params["name"]);self._text("value","Значение",params["value"],True)
        elif k=="repeat":
            self._text("count","Количество повторов",params["count"]);self._text("command","Команда JARVIS",params["command"],True)
        elif k=="condition":
            combo=self._combo("check","Проверка",CHECKS,params["check"])
            self._text("value","Параметр проверки",params.get("value",""))
            self._text("then_command","Если да — команда",params["then_command"],True)
            self._text("else_command","Если нет — команда (необязательно)",params.get("else_command",""),True)
            combo.currentIndexChanged.connect(self._condition_hint);self._condition_hint()
        elif k=="parallel":
            for v in params.get("checks",[]):self._parallel_row(v["check"],v.get("value",""))
            for v in params.get("actions",[]):self._parallel_row("open_program",v["program"])
            self.add_parallel=QPushButton("Добавить ветку");self.add_parallel.setObjectName("pill");self.add_parallel.clicked.connect(self._add_row)
            self.form_layout.addWidget(self.add_parallel);self._sync_row_buttons()
    def _label(self,parent,layout,text,widget):
        label=QLabel(text,parent);label.setTextFormat(Qt.TextFormat.PlainText);label.setWordWrap(True);label.setObjectName("sectionCaption")
        label.setBuddy(widget);widget.setAccessibleName(text);layout.addWidget(label);layout.addWidget(widget)
    def _text(self,key,title,value,multi=False):
        if multi:
            widget=QPlainTextEdit(str(value));widget.setTabChangesFocus(True);widget.setMinimumHeight(52);widget.setMaximumHeight(72)
        else:widget=QLineEdit(str(value))
        widget.setMinimumWidth(0);widget.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        if key in {"seconds","count"}:widget.setInputMethodHints(Qt.InputMethodHint.ImhFormattedNumbersOnly)
        self.fields[key]=widget;self._label(self.form,self.form_layout,title,widget)
        widget.textChanged.connect(self._typed_changed);return widget
    def _combo(self,key,title,choices,current):
        widget=QComboBox();widget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);widget.setMinimumContentsLength(8)
        for text,data in choices:widget.addItem(text,data)
        widget.setCurrentIndex(widget.findData(current));self.fields[key]=widget
        self._label(self.form,self.form_layout,title,widget);widget.currentIndexChanged.connect(self._typed_changed);return widget
    def _condition_hint(self,*_):
        check=self.fields["check"].currentData();field=self.fields["value"]
        field.setEnabled(check!="internet")
        field.setPlaceholderText({"process_running":"Название программы","file_exists":"Путь к файлу","time_after":"ЧЧ:ММ"}.get(check,"Не требуется"))
    def _parallel_row(self,kind,value):
        row=QWidget();row.setObjectName("workflowParamRow");row.setStyleSheet("QWidget#workflowParamRow{background:transparent;}");row.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Maximum);lay=QVBoxLayout(row);lay.setContentsMargins(0,0,0,0);lay.setSpacing(4);lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        heading=QHBoxLayout();combo=QComboBox();combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon);combo.setMinimumContentsLength(8)
        combo.addItem("Выберите действие","")
        for title,code in (*CHECKS,("Открыть программу","open_program")):combo.addItem(title,code)
        combo.setCurrentIndex(max(0,combo.findData(kind)));combo.setAccessibleName("Вид параллельной ветки")
        heading.addWidget(combo,1);remove=QPushButton("Удалить");remove.setObjectName("pill");heading.addWidget(remove)
        lay.addLayout(heading);field=QLineEdit(value);field.setAccessibleName("Параметр параллельной ветки");field.setMinimumWidth(0);lay.addWidget(field)
        record=(row,combo,field,remove);self.rows.append(record)
        self.form_layout.insertWidget(max(0,self.form_layout.count()-(1 if self.add_parallel is not None and self.form_layout.indexOf(self.add_parallel)>=0 else 0)),row)
        combo.currentIndexChanged.connect(lambda *_:self._row_changed(record));field.textChanged.connect(self._typed_changed)
        remove.clicked.connect(lambda *_:self._remove_row(record));self._row_hint(record)
    def _row_hint(self,record):
        _,combo,field,_=record;kind=combo.currentData()
        field.setEnabled(kind not in ("","internet"))
        field.setPlaceholderText({"open_program":"Название программы без пути","process_running":"Название программы","file_exists":"Путь к файлу","time_after":"ЧЧ:ММ"}.get(kind,"Не требуется"))
    def _row_changed(self,record):
        self._row_hint(record);self._typed_changed()
    def _sync_row_buttons(self):
        if self.add_parallel is not None:self.add_parallel.setEnabled(len(self.rows)<4)
        for _,_,_,button in self.rows:button.setEnabled(len(self.rows)>2)
    def _add_row(self):
        if len(self.rows)>=4:return
        self._parallel_row("","");self._sync_row_buttons();self._typed_changed()
    def _remove_row(self,record):
        if len(self.rows)<=2 or record not in self.rows:return
        self.rows.remove(record);self.form_layout.removeWidget(record[0]);record[0].hide();record[0].deleteLater()
        self._sync_row_buttons();self._typed_changed()
    def _typed_changed(self,*_):
        if self._syncing or self._raw_requested:return
        if self.kind=="parallel":
            checks=[];actions=[]
            for _,combo,field,_ in self.rows:
                kind=combo.currentData();value=field.text()
                if kind=="open_program":actions.append({"type":"open_program","program":value})
                else:checks.append({"check":kind,"value":value})
            p={"checks":checks,"actions":actions}
        else:
            p={}
            for key,widget in self.fields.items():
                if isinstance(widget,QComboBox):p[key]=widget.currentData()
                else:
                    text=widget.toPlainText() if isinstance(widget,QPlainTextEdit) else widget.text()
                    p[key]=_number(text,integer=(key=="count")) if key in {"seconds","count"} else text
        self._writing=True
        try:self.raw.setPlainText(json.dumps(p,ensure_ascii=False,indent=2))
        finally:self._writing=False
    def _raw_changed(self):
        if self._syncing or self._writing or self._raw_requested or not self.kind:return
        try:params=decode(self.raw.toPlainText())
        except ValueError:params=None
        self._syncing=True
        try:self._display(params)
        finally:self._syncing=False
    def _toggle_raw(self):
        if self.kind!="parallel":return
        if not self._raw_requested and not self.form.isHidden():self._raw_requested=True
        else:
            try:p=decode(self.raw.toPlainText())
            except ValueError:return
            if not _shape(self.kind,p):return
            self._raw_requested=False
        self._syncing=True
        try:
            try:p=decode(self.raw.toPlainText())
            except ValueError:p=None
            self._display(p)
        finally:self._syncing=False
    def values(self,kind):
        if kind!=self.kind or kind is None:raise ValueError("Выбор блока изменился; откройте параметры снова.")
        p=decode(self.raw.toPlainText());_validate_shape(kind,p)
        # Validate exact backend rules using a synthetic isolated single node;
        # graph-wide topology/origin checks still run on Save/Run as before.
        self.validator({"nodes":[{"id":"inspector","kind":kind,"params":p}],"edges":[{"from":"trigger","to":"inspector"}]})
        return p
