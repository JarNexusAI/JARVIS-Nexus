"""User-entered, local-only manual text preview. No model/clipboard APIs or I/O."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout)
from . import task_cancel, text_tools

COMMAND = "открой обработку текста"
MAX_INPUT = 32_000
OPTIONS = (
    ("preview", "Без изменений (просмотр)"),
    ("upper", "ВЕРХНИЙ регистр"),
    ("lower", "нижний регистр"),
    ("capitalize", "Первая буква заглавная"),
    ("title", "Каждое слово с заглавной"),
    ("spaces", "Убрать лишние пробелы"),
    ("replace", "Заменить фрагмент"),
)
BLOCKED = "Закройте активный режим, задачу или подтверждение, затем повторите команду."
UNAVAILABLE = "Локальное окно обработки текста сейчас недоступно."


def is_request(text):
    return (type(text) is str and len(text)<=40 and not any(ord(c)<32 for c in text) and
            " ".join(text.casefold().split()).rstrip(".!?")==COMMAND)


def _available(ui, serial):
    # This is a local UI mode, never an admitted command/model/workflow action.
    # Every missing/exceptional gate is refusal, including stale generation.
    try:
        parent=ui.window
        dialog=getattr(ui,"local_dialog",None)
        vision=getattr(ui,"_vision_mode",None)
        return (task_cancel.current(serial) and task_cancel.admitted()
                and not ui._shutting_down and parent.isVisible()
                and not parent.isMinimized()
                and not getattr(vision,"active",False)
                and not getattr(dialog,"busy",False)
                and not getattr(dialog,"running",False)
                and not getattr(dialog,"pending",False)
                and ui.act["pending_command"]() is False
                and ui.act["can_ask_qwen"]() is True)
    except Exception:
        return False


class PrivateTextDialog(QDialog):
    def __init__(self,ui,serial):
        super().__init__(ui.window)
        self._owner_ui=ui
        self._serial=serial
        self._closed=False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowTitle("Локальная обработка текста")
        self.resize(560,480)
        self.setMinimumSize(320,320)
        layout=QVBoxLayout(self)
        intro=QLabel("Введите или вставьте текст вручную. Результат вычисляется локально; "
                     "он не отправляется в чат, модель или переводчик и не вставляется в другое приложение. "
                     "Не вводите пароли и другие секреты.")
        intro.setWordWrap(True);layout.addWidget(intro)
        self.source=QPlainTextEdit()
        self.source.setPlaceholderText("Введите нужный текст здесь (до 32 000 символов)")
        self.source.setUndoRedoEnabled(False)
        self.source.setAccessibleName("Исходный текст")
        layout.addWidget(self.source,1)
        self.mode=QComboBox()
        for value,label in OPTIONS:self.mode.addItem(label,value)
        layout.addWidget(self.mode)
        self.old=QLineEdit();self.new=QLineEdit()
        self.old.setMaxLength(text_tools.MAX_REPLACE_TERM);self.new.setMaxLength(text_tools.MAX_REPLACE_TERM)
        self.old.setAccessibleName("Что заменить");self.new.setAccessibleName("На что заменить")
        form=QFormLayout();form.addRow("Что заменить",self.old);form.addRow("На что заменить",self.new)
        layout.addLayout(form)
        self.result=QPlainTextEdit();self.result.setReadOnly(True);self.result.setUndoRedoEnabled(False)
        self.result.setPlaceholderText("Локальный результат — выделите и скопируйте вручную")
        self.result.setAccessibleName("Локальный результат")
        layout.addWidget(self.result,1)
        self.status=QLabel("Нажмите «Предпросмотр».");self.status.setWordWrap(True);layout.addWidget(self.status)
        row=QHBoxLayout();self.preview=QPushButton("Предпросмотр");close=QPushButton("Закрыть")
        row.addWidget(self.preview);row.addWidget(close);layout.addLayout(row)
        self.preview.clicked.connect(self._preview);close.clicked.connect(self.reject)
        self.mode.currentIndexChanged.connect(self._changed)
        self.source.textChanged.connect(self._changed)
        self.old.textChanged.connect(self._changed);self.new.textChanged.connect(self._changed)
        self._timer=QTimer(self);self._timer.setInterval(150);self._timer.timeout.connect(self._check)
        self._parent_widget=ui.window;self._parent_widget.installEventFilter(self)
        self._changed();self._timer.start()

    def _changed(self,*_):
        if self._closed:return
        replace=self.mode.currentData()=="replace"
        self.old.setEnabled(replace);self.new.setEnabled(replace)
        self.result.clear()
        # Bounding the local transform; Qt may accept a larger user paste,
        # but we never silently truncate it or compute a partial result.
        self.preview.setEnabled(1<self.source.document().characterCount()<=MAX_INPUT+1)
        self.status.setText("Нажмите «Предпросмотр»." if self.preview.isEnabled() else
                            "Введите текст объёмом не более 32 000 символов.")

    def _check(self):
        if not self._closed and not _available(self._owner_ui,self._serial):self.reject()

    def _preview(self):
        if self._closed:return
        if not _available(self._owner_ui,self._serial):
            self.reject();return
        value=self.source.toPlainText()
        mode=self.mode.currentData()
        if not value or len(value)>MAX_INPUT or mode not in dict(OPTIONS):
            self.result.clear();self.status.setText("Введите допустимый объём текста.");return
        try:
            result=value if mode=="preview" else text_tools.transform_text(value,mode,self.old.text(),self.new.text())
        except (ValueError,TypeError):
            self.result.clear();self.status.setText("Не удалось преобразовать текст: проверьте объём и параметры.");return
        if not _available(self._owner_ui,self._serial):
            self.reject();return
        self.result.setPlainText(result)
        self.status.setText("Готово. При необходимости выделите и скопируйте результат вручную.")

    def eventFilter(self,watched,event):
        if watched is self._parent_widget and not self._closed:
            if event.type() in (QEvent.Type.Hide,QEvent.Type.Close):
                self.reject()
            elif event.type()==QEvent.Type.WindowStateChange and watched.isMinimized():
                self.reject()
        return False

    def done(self,result):
        if self._closed:return
        self._closed=True
        self._timer.stop()
        try:self._parent_widget.removeEventFilter(self)
        except RuntimeError:pass
        # Disable stale state and clear buffers before allowing Qt to dispose
        # the dialog. No persisted text; this is not secure RAM erasure.
        self.source.clear();self.result.clear();self.old.clear();self.new.clear()
        if getattr(self._owner_ui,"_private_text_dialog",None) is self:
            self._owner_ui._private_text_dialog=None
        super().done(result)


def open_dialog(ui):
    serial=task_cancel.generation()
    def notice(text):
        # Only fixed status messages leave this module, never user content.
        if task_cancel.current(serial):
            ui.say("jarvis",text,guard=lambda:task_cancel.current(serial))
    try:
        if not _available(ui,serial):
            notice(BLOCKED);return False
        if getattr(ui,"_private_text_dialog",None) is not None:
            notice(BLOCKED);return False
        if QApplication.activeModalWidget() is not None:
            notice(BLOCKED);return False
        dialog=PrivateTextDialog(ui,serial)
        if not _available(ui,serial):
            dialog.reject();return False
        ui._private_text_dialog=dialog
        dialog.open()
        return True
    except Exception:
        existing=getattr(ui,"_private_text_dialog",None)
        if existing is not None:
            try:existing.reject()
            except Exception:pass
        notice(UNAVAILABLE)
        return False
