"""Local learning/knowledge settings. Explicit manual input and local file choice."""
from PySide6.QtCore import QSignalBlocker,Qt
from PySide6.QtWidgets import (QDialog,QTabWidget,QWidget,QVBoxLayout,QHBoxLayout,QFormLayout,
    QLabel,QCheckBox,QListWidget,QLineEdit,QComboBox,QPushButton,QPlainTextEdit,QFileDialog,
    QMessageBox,QListWidgetItem,QDialogButtonBox)
from .assistant_learning import FeedbackStore,LearningError,ROUTES,MAX_RECORDS
from .assistant_knowledge import KnowledgeBase,format_hits

ROUTE_LABELS=dict(core="Обычная команда",plan="Составная задача",chat="Диалог",
    clarify="Уточнение",reference="Контекстный запрос",stop="Остановка",memory="Память",other="Другое")
ERRORS=dict(disabled="Сначала включите явный сбор примеров.",
    invalid_text="Введите непустой текст допустимой длины без управляющих символов.",
    sensitive_text="Похожее на секрет или персональные данные не сохраняется. Переформулируйте обезличенно.",
    invalid_value="Недопустимое значение.",invalid_store="Файл обучения повреждён; изменения запрещены.",
    storage_conflict="Данные изменились или недоступны. Изменения запрещены, откройте окно заново.",
    unsafe_path="Недопустимый путь к локальному файлу.",capacity="Достигнут лимит примеров или размера.",
    not_found="Запись уже отсутствует.",duplicate="Такой пример уже есть.",empty="Нет примеров для экспорта.",
    export_failed="Экспорт не выполнен. Укажите новый доступный файл.",
    invalid_document="Нужен обычный локальный TXT/MD в UTF-8 не больше 128 КиБ.",
    document_capacity="Достигнут лимит документов или фрагментов. Выберите меньший файл или очистите список.",
    stale_knowledge="Набор документов изменился. Повторите поиск.")


class LearningDialog(QDialog):
    def __init__(self,parent,*,store=None,knowledge=None,chat_enabled=False,on_chat_access=None):
        super().__init__(parent)
        self.setWindowTitle("Обучение и база знаний")
        self.setMinimumWidth(520)
        self.store=store
        self._shared=knowledge is not None and callable(on_chat_access)
        self.knowledge=knowledge if knowledge is not None else KnowledgeBase()
        self._chat_access=on_chat_access if self._shared else lambda _:None
        self._chat_enabled=bool(self._shared and chat_enabled and self.knowledge.documents())
        self._closed_knowledge=False
        self.current_id=None
        self._build()
        self._load()

    def _build(self):
        root=QVBoxLayout(self);tabs=QTabWidget();root.addWidget(tabs)
        learn=QWidget();tabs.addTab(learn,"Обучение");lay=QVBoxLayout(learn)
        note=QLabel("Сбор выключен по умолчанию. Добавляйте только собственные обезличенные примеры вручную. "
                     "История чата, экран и микрофон не записываются. Проверка секретов не гарантирует обезличивание. "
                     "Экспорт — локальный JSONL для будущего обучения, веса модели не меняются.")
        note.setWordWrap(True);lay.addWidget(note)
        self.enabled=QCheckBox("Разрешить сохранять мои примеры");self.enabled.toggled.connect(self._set_enabled)
        lay.addWidget(self.enabled)
        self.rows=QListWidget();self.rows.currentItemChanged.connect(self._select);lay.addWidget(self.rows,1)
        form=QFormLayout();lay.addLayout(form)
        self.utterance=QLineEdit();self.utterance.setMaxLength(500);form.addRow("Фраза",self.utterance)
        self.route=QComboBox()
        for value in ROUTES:self.route.addItem(ROUTE_LABELS[value],value)
        form.addRow("Тип запроса",self.route)
        self.intent=QLineEdit();self.intent.setMaxLength(300);form.addRow("Как правильно понять",self.intent)
        buttons=QHBoxLayout();lay.addLayout(buttons)
        self.new_btn=QPushButton("Новый");self.new_btn.clicked.connect(self._new);buttons.addWidget(self.new_btn)
        self.save_btn=QPushButton("Сохранить пример");self.save_btn.clicked.connect(self._save);buttons.addWidget(self.save_btn)
        self.del_btn=QPushButton("Удалить");self.del_btn.clicked.connect(self._delete);buttons.addWidget(self.del_btn)
        more=QHBoxLayout();lay.addLayout(more)
        self.export_btn=QPushButton("Экспорт JSONL");self.export_btn.clicked.connect(self._export);more.addWidget(self.export_btn)
        self.clear_btn=QPushButton("Удалить все");self.clear_btn.clicked.connect(self._clear);more.addWidget(self.clear_btn)
        self.status=QLabel();self.status.setWordWrap(True);lay.addWidget(self.status)

        know=QWidget();tabs.addTab(know,"База знаний");k=QVBoxLayout(know)
        info=QLabel("Локальный поиск точных фрагментов справочника JARVIS и явно выбранных документов. "
                    "Ничего не отправляется нейросети и не выполняется. Если документы выбраны, ищем только в них; "
                    "иначе — в справочнике. Сведения справочника могут быть устаревшими.")
        info.setWordWrap(True);k.addWidget(info)
        row=QHBoxLayout();k.addLayout(row)
        add=QPushButton("Добавить TXT/MD");add.clicked.connect(self._add_doc);row.addWidget(add)
        clear=QPushButton("Очистить документы");clear.clicked.connect(self._clear_docs);row.addWidget(clear)
        self.docs=QLabel("Только справочник приложения.");self.docs.setTextFormat(Qt.TextFormat.PlainText);self.docs.setWordWrap(True);k.addWidget(self.docs)
        self._update_docs_label()
        self.keep_chat=QCheckBox("Разрешить поиск по выбранным документам в чате до закрытия JARVIS")
        self.keep_chat.setChecked(self._chat_enabled)
        self.keep_chat.setEnabled(self._shared)
        self.keep_chat.setToolTip("По умолчанию документы забываются при закрытии окна. Включите явно, чтобы оставить только в оперативной памяти.")
        self.keep_chat.toggled.connect(self._toggle_chat)
        k.addWidget(self.keep_chat)
        row=QHBoxLayout();k.addLayout(row)
        self.query=QLineEdit();self.query.setMaxLength(180);self.query.setPlaceholderText("Найти в базе знаний")
        self.query.returnPressed.connect(self._search);row.addWidget(self.query,1)
        find=QPushButton("Поиск");find.clicked.connect(self._search);row.addWidget(find)
        self.results=QPlainTextEdit();self.results.setReadOnly(True);k.addWidget(self.results,1)
        self.knowledge_status=QLabel();self.knowledge_status.setWordWrap(True);k.addWidget(self.knowledge_status)
        close=QDialogButtonBox(QDialogButtonBox.Close);close.rejected.connect(self.reject);root.addWidget(close)

    def _message(self,error):
        self.status.setText(ERRORS.get(str(error),"Не удалось выполнить операцию."))

    def _load(self,selected=None):
        if self.store is None:
            self.enabled.setEnabled(False);self.new_btn.setEnabled(False);self.save_btn.setEnabled(False)
            self.del_btn.setEnabled(False);self.export_btn.setEnabled(False);self.clear_btn.setEnabled(False)
            self.status.setText("Локальные данные обучения недоступны. Изменения запрещены.");return
        with QSignalBlocker(self.enabled):self.enabled.setChecked(self.store.enabled)
        rows=self.store.snapshot()
        with QSignalBlocker(self.rows):
            self.rows.clear()
            target=None
            for entry in rows:
                item=QListWidgetItem(entry.utterance[:80]);item.setData(Qt.UserRole,entry.id)
                self.rows.addItem(item)
                if entry.id==selected:target=item
            if target:self.rows.setCurrentItem(target)
        self._select(self.rows.currentItem())
        self.save_btn.setEnabled(self.store.enabled)
        self.new_btn.setEnabled(self.store.enabled)
        self.export_btn.setEnabled(bool(rows));self.clear_btn.setEnabled(bool(rows))
        self.status.setText(f"Локальные примеры: {len(rows)} из {MAX_RECORDS}.")

    def _set_enabled(self,value):
        if self.store is None:return
        try:self.store.set_enabled(value)
        except LearningError as exc:
            with QSignalBlocker(self.enabled):self.enabled.setChecked(self.store.enabled)
            self._message(exc);return
        self._load(self.current_id)

    def _select(self,current,*_):
        self.current_id=current.data(Qt.UserRole) if current else None
        row=next((r for r in self.store.snapshot() if r.id==self.current_id),None) if self.store else None
        self.utterance.setText(row.utterance if row else "")
        self.intent.setText(row.expected_intent if row else "")
        self.route.setCurrentIndex(max(0,self.route.findData(row.expected_route)) if row else 0)
        self.del_btn.setEnabled(row is not None)

    def _new(self):
        self.rows.setCurrentItem(None);self._select(None);self.utterance.setFocus()

    def _save(self):
        if not self.store:return
        try:
            values=(self.utterance.text(),self.route.currentData(),self.intent.text())
            row=self.store.edit(self.current_id,*values) if self.current_id else self.store.add(*values)
        except LearningError as exc:self._message(exc);return
        self._load(row.id);self.status.setText("Пример сохранён локально.")

    def _delete(self):
        if not self.store or not self.current_id:return
        if QMessageBox.question(self,"Удалить пример","Удалить выбранный локальный пример?")!=QMessageBox.Yes:return
        try:self.store.delete(self.current_id)
        except LearningError as exc:self._message(exc);return
        self._load()

    def _clear(self):
        if not self.store:return
        if QMessageBox.question(self,"Удалить все примеры","Удалить все локальные обучающие примеры?")!=QMessageBox.Yes:return
        try:self.store.clear()
        except LearningError as exc:self._message(exc);return
        self._load()

    def _export(self):
        if not self.store:return
        path,_=QFileDialog.getSaveFileName(self,"Экспорт в новый локальный файл","jarvis-feedback.jsonl","JSONL (*.jsonl)")
        if not path:return
        try:count=self.store.export(path)
        except LearningError as exc:self._message(exc);return
        self.status.setText(f"Экспортировано примеров: {count}. Модель не обучалась.")

    def _add_doc(self):
        path,_=QFileDialog.getOpenFileName(self,"Выбрать локальный документ","","Текст UTF-8 (*.txt *.md)")
        if not path:return
        try:self.knowledge.add_file(path)
        except LearningError as exc:
            self.knowledge_status.setText(ERRORS.get(str(exc),"Документ не добавлен."));return
        self._update_docs_label()
        self.knowledge_status.setText("Документ добавлен в оперативную память. Для чата нужно явное разрешение.")

    def _update_docs_label(self):
        docs=self.knowledge.documents()
        self.docs.setText("Документы: "+", ".join(title for _,title in docs) if docs else "Только справочник приложения.")

    def _toggle_chat(self,enabled):
        # Enabling is committed only at dialog close. Revocation is immediate.
        if not enabled:self._chat_access(False)

    def _clear_docs(self):
        self.knowledge.clear_documents()
        self.keep_chat.setChecked(False)
        self._chat_access(False)
        self._update_docs_label()
        self.results.clear();self.query.clear()
        self.knowledge_status.setText("Выбранные документы забыты. Исходные файлы не изменены.")

    def _search(self):
        try:hits=self.knowledge.search_chat(self.query.text(),allow_documents=True)
        except LearningError as exc:
            self.knowledge_status.setText(ERRORS.get(str(exc),"Поиск не выполнен."));return
        self.knowledge_status.setText(f"Найдено фрагментов: {len(hits)}.")
        self.results.setPlainText(format_hits(hits))

    def done(self,value):
        if not self._closed_knowledge:
            self._closed_knowledge=True
            keep=bool(self._shared and self.keep_chat.isChecked() and self.knowledge.documents())
            if not keep:self.knowledge.clear_documents()
            self._chat_access(keep)
        self.results.clear();self.query.clear();self.docs.clear();self.knowledge_status.clear()
        self.utterance.clear();self.intent.clear()
        super().done(value)


def open_learning_dialog(parent,*,knowledge=None,chat_enabled=False,on_chat_access=None):
    from .paths import data_path
    try:
        store=FeedbackStore(data_path("assistant_learning.json"))
    except (LearningError,OSError):
        store=None
    dialog=LearningDialog(parent,store=store,knowledge=knowledge,chat_enabled=chat_enabled,on_chat_access=on_chat_access)
    try:return dialog.exec()
    finally:
        # An unexpected destruction/exception cannot retain private files.
        if not dialog._closed_knowledge:
            dialog.knowledge.clear_documents()
            dialog._chat_access(False)
        dialog.deleteLater()
