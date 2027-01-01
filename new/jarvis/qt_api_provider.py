"""Native opt-in model/provider settings. Never expose a stored API secret."""
from __future__ import annotations
import queue
import threading
from PySide6.QtCore import Qt,QTimer,QSignalBlocker
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,QLineEdit,QPushButton,QSizePolicy

PROVIDERS=(("OpenAI","openai"),("OpenRouter","openrouter"),("DeepSeek","deepseek"))
MODES=(("Встроенный ИИ (Qwen)","local"),("API по ключу","api"))
ERRORS={
    "missing_key":"Для этого провайдера нет сохранённого ключа.",
    "missing":"Для выбранного провайдера не хватает ключа или модели.",
    "disabled":"API не включён.",
    "busy":"Предыдущий запрос ещё выполняется.",
    "invalid_input":"Проверьте ключ, провайдера и точный ID модели.",
    "invalid_response":"Провайдер вернул неподтверждённый ответ.",
    "invalid_key":"Ключ не принят. Проверьте его и введите повторно.",
    "auth":"Провайдер не подтвердил ключ. Проверьте его.",
    "unauthorized":"Провайдер не подтвердил ключ. Проверьте его.",
    "invalid_model":"Проверьте точный ID модели.",
    "invalid_provider":"Выберите поддерживаемого провайдера.",
    "invalid_settings":"Проверьте режим, ключ и ID модели.",
    "configuration":"Проверьте режим, ключ и ID модели.",
    "rate_limit":"Провайдер ограничил запросы; повторите позже.",
    "timeout":"Провайдер не ответил вовремя.",
    "network":"Не удалось связаться с провайдером.",
    "unavailable":"Провайдер или хранилище недоступны.",
    "storage":"Не удалось сохранить настройки или ключ.",
    "cancelled":"Запрос списка моделей отменён.",
}
def _fixed_error(exc):
    # Provider text and exception strings can contain credentials. Never use
    # them in UI, logs or tooltips.
    code=getattr(exc,"code",None)
    return ERRORS.get(code,"Операция не подтверждена. Проверьте настройки провайдера.")

def _backend():
    from . import api_ai
    return api_ai

class ApiProviderControls(QWidget):
    def __init__(self,dialog,parent=None,*,backend=None):
        super().__init__(parent)
        self.dialog=dialog;self._backend=backend
        self._saved={};self._fetch=None;self._worker=None;self._generation=0;self._cancel_slot=[None]
        self._lifetime=threading.Event()
        def destroyed(*_args,token=self._lifetime,slot=self._cancel_slot):
            token.set()
            if slot[0] is not None:slot[0].set()
        self.destroyed.connect(destroyed)
        layout=QVBoxLayout(self);layout.setContentsMargins(0,0,0,0);layout.setSpacing(6)
        heading=QLabel("Источник ответов ИИ");heading.setObjectName("sectionTitle");layout.addWidget(heading)
        self.mode=QComboBox();self.mode.setAccessibleName("Источник ответов ИИ")
        self.provider=QComboBox();self.provider.setAccessibleName("Провайдер API")
        for label,value in MODES:self.mode.addItem(label,value)
        for label,value in PROVIDERS:self.provider.addItem(label,value)
        for combo in (self.mode,self.provider):
            combo.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
        row=QHBoxLayout();row.addWidget(self.mode,2);row.addWidget(self.provider,1);layout.addLayout(row)
        self.model=QComboBox();self.model.setEditable(True);self.model.setInsertPolicy(QComboBox.NoInsert)
        self.model.setAccessibleName("ID модели API")
        self.model.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon);self.model.setMinimumContentsLength(10)
        self.model.lineEdit().setPlaceholderText("Точный ID модели")
        self.model.lineEdit().setMaxLength(200)
        self.fetch=QPushButton("Список моделей");self.fetch.setObjectName("pill")
        self.fetch.setAccessibleName("Получить список моделей провайдера")
        self.fetch.setToolTip("Явный сетевой запрос списка моделей к выбранному провайдеру с его сохранённым ключом; не запускает ответ модели.")
        row=QHBoxLayout();row.addWidget(self.model,1);row.addWidget(self.fetch);layout.addLayout(row)
        self.key=QLineEdit();self.key.setEchoMode(QLineEdit.Password)
        self.key.setAccessibleName("Новый API-ключ")
        self.key.setPlaceholderText("API-ключ (не отображается)")
        self.key.setMaxLength(1024)
        self.key.setToolTip("Пустое поле сохраняет прежний ключ. Введённый ключ очищается после попытки сохранения.")
        layout.addWidget(self.key)
        self.saved_label=QLabel();self.saved_label.setObjectName("sectionCaption");self.saved_label.setWordWrap(True);self.saved_label.setTextFormat(Qt.PlainText);self.saved_label.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);layout.addWidget(self.saved_label)
        row=QHBoxLayout()
        self.save=QPushButton("Сохранить выбор");self.clear_key=QPushButton("Удалить ключ")
        for b in (self.save,self.clear_key):b.setObjectName("pill");row.addWidget(b)
        self.clear_key.setToolTip("Удаляет ключ только выбранного провайдера и переключает на встроенный ИИ.")
        layout.addLayout(row)
        self.hint=QLabel("API отправляет вопросы и недавний контекст выбранному сервису; возможна оплата по его тарифу. "
                         "Локальные документы и управляющие планы не отправляются. Для списка моделей сначала сохраните ключ "
                         "в режиме встроенного ИИ, затем выберите API и модель.")
        self.hint.setObjectName("secondary");self.hint.setWordWrap(True);self.hint.setTextFormat(Qt.PlainText);self.hint.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);layout.addWidget(self.hint)
        self.status=QLabel();self.status.setObjectName("sectionCaption");self.status.setWordWrap(True);self.status.setTextFormat(Qt.PlainText);self.status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);layout.addWidget(self.status)
        self.timer=QTimer(self);self.timer.setInterval(120);self.timer.timeout.connect(self._poll)
        self.provider.currentIndexChanged.connect(self._provider_selected)
        self.mode.currentIndexChanged.connect(self._mode_selected)
        self.fetch.clicked.connect(self.fetch_models)
        self.save.clicked.connect(self._save)
        self.clear_key.clicked.connect(self._delete)
        self._load()

    def _service(self):return self._backend if self._backend is not None else _backend()

    @staticmethod
    def _public(settings):
        if type(settings) is not dict:raise ValueError("invalid settings")
        mode=settings.get("mode");provider=settings.get("provider");model=settings.get("model")
        if mode not in ("local","api") or provider not in {p for _,p in PROVIDERS} or not isinstance(model,str) or len(model)>200 or type(settings.get("has_key")) is not bool:raise ValueError("invalid settings")
        return dict(mode=mode,provider=provider,model=model,has_key=settings["has_key"])

    def _apply(self,settings):
        self._saved=self._public(settings)
        with QSignalBlocker(self.mode),QSignalBlocker(self.provider),QSignalBlocker(self.model):
            self.mode.setCurrentIndex(self.mode.findData(self._saved["mode"]))
            self.provider.setCurrentIndex(self.provider.findData(self._saved["provider"]))
            self.model.clear();self.model.setEditText(self._saved["model"])
        self.key.setText("")
        self._render_saved()

    def _load(self):
        try:self._apply(self._service().get_settings())
        except Exception:
            self.status.setText("Настройки API недоступны. Встроенный ИИ сохранён.")
            self._saved={}
            self._render_saved()

    def _render_saved(self):
        saved=self._saved
        if not saved:self.saved_label.setText("Сохранённый выбор не подтверждён.");return
        name=next((label for label,value in PROVIDERS if value==saved["provider"]),"API")
        if saved["mode"]=="api":
            text=f"Активен API: {name} · {saved['model']}" if saved["has_key"] else "API выбран, ключ отсутствует. Ответы недоступны."
        else:text="Активен встроенный ИИ (Qwen)."
        if self.provider.currentData()==saved["provider"]:
            text+=" Ключ сохранён." if saved["has_key"] else " Ключ не сохранён."
        else:text+=" Выбран другой провайдер; изменения не сохранены."
        self.saved_label.setText(text)

    def _cancel_fetch(self):
        self._generation+=1
        work=self._fetch;self._fetch=None
        if work:work[2].set()
        self.timer.stop()
        self.fetch.setText("Список моделей")

    def _mode_selected(self,_index):
        self._cancel_fetch()
        self.status.setText("Выбор ещё не сохранён.")
        self._render_saved()

    def _provider_selected(self,_index):
        self._cancel_fetch()
        # Never carry a freshly typed key or fetched list to another provider.
        self.key.setText("")
        with QSignalBlocker(self.model):
            self.model.clear()
            self.model.setEditText(self._saved.get("model","") if self.provider.currentData()==self._saved.get("provider") else "")
        self.status.setText("Выбор ещё не сохранён.")
        self._render_saved()

    def _changed(self):
        callback=getattr(self.dialog,"provider_changed",None)
        if callable(callback):callback()
        else:
            self.dialog.session.refresh_provider()
            if hasattr(self.dialog,"clear_rows"):self.dialog.clear_rows()
            self.dialog.mode=False
            self.dialog.refresh()

    def _commit(self,*,delete=False):
        self._cancel_fetch()
        provider=self.provider.currentData();mode="local" if delete else self.mode.currentData()
        model=(self._saved.get("model","") if provider==self._saved.get("provider") else "") if delete else self.model.currentText().strip()
        key=None if delete else (self.key.text() or None)
        self.key.setText("")
        try:
            before=getattr(self.dialog,"provider_changing",None)
            if callable(before):before()
            result=self._service().configure(mode,provider,model,key=key,clear_key=delete)
            self._apply(result)
        except Exception as exc:
            # A storage error can occur after a durable setting change.
            # Re-read only safe fields and invalidate any old turn again.
            try:self._load();self._changed()
            except Exception:pass
            self.status.setText(_fixed_error(exc));return
        finally:key=None
        try:self._changed()
        except Exception:
            self.status.setText("Выбор сохранён, но сеанс не обновлён. Перезапустите JARVIS перед запросом.")
            return
        self.status.setText("Ключ выбранного провайдера удалён. Встроенный ИИ выбран." if delete else "Выбор сохранён.")

    def _save(self):self._commit()
    def _delete(self):self._commit(delete=True)

    def fetch_models(self):
        if self._fetch is not None:
            self._cancel_fetch();self.status.setText("Запрос списка моделей отменён.");return
        if self._worker is not None and self._worker.is_alive():
            self.status.setText("Предыдущий сетевой запрос ещё завершает отмену. Повторите чуть позже.");return
        if self.key.text():
            self.status.setText("Сначала явно сохраните введённый ключ; сеть не запущена.");return
        try:service=self._service()
        except Exception:
            self.status.setText("Настройки API недоступны.");return
        provider=self.provider.currentData()
        self._generation+=1;generation=self._generation
        cancel=threading.Event();result=queue.Queue(maxsize=1);lifetime=self._lifetime
        self._fetch=(generation,provider,cancel,result)
        # One bounded worker per panel, one lifecycle cancellation slot.
        self._cancel_slot[0]=cancel
        self.fetch.setText("Отменить")
        self.status.setText("Получаем список моделей…")
        def worker():
            try:
                models=service.list_models(provider,cancel=cancel)
                if type(models) not in (tuple,list) or len(models)>10000:raise ValueError("invalid models")
                clean=tuple(dict.fromkeys(x for x in models if type(x) is str and 0<len(x)<=200 and not any(ord(c)<32 for c in x)))
                item=(True,clean)
            except Exception as exc:item=(False,_fixed_error(exc))
            if not cancel.is_set() and not lifetime.is_set():
                try:result.put_nowait(item)
                except queue.Full:pass
        try:
            self._worker=threading.Thread(target=worker,name="JARVIS-API-model-list",daemon=True)
            self._worker.start()
        except (RuntimeError,OSError):
            self._cancel_fetch();self.status.setText("Не удалось запустить запрос списка моделей.");return
        self.timer.start()

    def _poll(self):
        work=self._fetch
        if work is None:return
        generation,provider,cancel,result=work
        try:ok,value=result.get_nowait()
        except queue.Empty:return
        self._cancel_fetch()
        if generation!=self._generation-1 or provider!=self.provider.currentData() or self._lifetime.is_set():return
        if not ok:self.status.setText(value);return
        current=self.model.currentText()
        with QSignalBlocker(self.model):
            self.model.clear();self.model.addItems(list(value));self.model.setEditText(current)
        self.status.setText(f"Моделей в списке: {len(value)}. Выберите ID или введите свой." if value else "Список пуст. Можно ввести точный ID вручную.")

    def hideEvent(self,event):
        active=self._fetch is not None
        self._cancel_fetch();self.key.setText("")
        if active:self.status.setText("Запрос списка моделей отменён при закрытии настроек.")
        super().hideEvent(event)

    def closeEvent(self,event):
        self._cancel_fetch();self.key.setText("");super().closeEvent(event)
