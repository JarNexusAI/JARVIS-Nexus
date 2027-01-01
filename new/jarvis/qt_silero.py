"""Existing Settings voice-card controls, explicit selection only."""
import threading
from PySide6.QtCore import Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox, QSizePolicy, QCheckBox
from . import silero_tts, voice
from .eugene_assets import EUGENE_TOKEN, EUGENE_NAME

class SileroPanel(QWidget):
    found = Signal(object, bool)
    prepared = Signal(str)
    def __init__(self, *, read=voice.speech_profile, save=voice.set_speech_profile,
                 scan=None, open_release=None, begin_prepare=voice.begin_silero_prepare,
                 prepare=voice.prepare_silero, abandon=voice.abandon_silero_prepare):
        super().__init__()
        self.read,self.save=read,save
        self.begin_prepare,self.prepare,self.abandon=begin_prepare,prepare,abandon
        self._prepare_ticket=None
        self.scan=scan or (lambda:silero_tts.installed(voice.RESOURCE_ROOT))
        self.open_release=open_release or (lambda:QDesktopServices.openUrl(QUrl(silero_tts.RELEASE_URL)))
        self._voices=[]
        self._scanning=False
        layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0); layout.setSpacing(5)
        label=QLabel("Синтез речи"); label.setObjectName("fieldCaption"); layout.addWidget(label)
        # Stack the mode field above voice/save. A long combo label must not
        # expand the entire Settings page beyond a narrow supported window.
        self.backend=QComboBox(); self.backend.addItem("Eugene (Silero, локально)","silero")
        self.backend.setAccessibleName("Режим синтеза речи")
        self.speaker=QComboBox(); self.speaker.setAccessibleName("Голос Silero")
        for widget in (self.backend,self.speaker):
            widget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            widget.setMinimumContentsLength(10)
            widget.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
            widget.setMinimumWidth(0)
        layout.addWidget(self.backend)
        self.terms=QCheckBox("Принимаю некоммерческие условия")
        self.terms.setToolTip("Личное некоммерческое использование; CC BY-NC-SA 4.0.")
        layout.addWidget(self.terms)
        self.license_button=QPushButton("Условия лицензии Silero")
        self.license_button.clicked.connect(lambda *_:QDesktopServices.openUrl(QUrl(silero_tts.LICENSE_URL)))
        layout.addWidget(self.license_button)
        self.text_only=QPushButton("Только текст (отключить озвучку)")
        self.text_only.clicked.connect(self.disable_voice);layout.addWidget(self.text_only)
        row=QHBoxLayout(); row.setSpacing(6); layout.addLayout(row)
        row.addWidget(self.speaker,1)
        self.apply=QPushButton("Сохранить"); self.apply.setObjectName("pill"); row.addWidget(self.apply)
        links=QHBoxLayout(); links.setSpacing(6); layout.addLayout(links)
        self.check=QPushButton("Проверить голоса"); self.install=QPushButton("Silero: установить")
        for button in (self.check,self.install): button.setObjectName("pill"); links.addWidget(button)
        warm=QHBoxLayout(); warm.setSpacing(6); layout.addLayout(warm)
        self.prewarm=QPushButton("Подготовить готовые фразы"); self.prewarm.setObjectName("pill")
        self.cancel_warm=QPushButton("Отмена"); self.cancel_warm.setObjectName("pill")
        self.prewarm.setToolTip("Без звука. Локально подготавливает известные фразы Jar после установки Eugene. Можно отменить; уже готовые фразы сохранятся.")
        warm.addWidget(self.prewarm,1);warm.addWidget(self.cancel_warm);self.cancel_warm.hide()
        self.message=QLabel(); self.message.setWordWrap(True); self.message.setObjectName("secondary"); layout.addWidget(self.message)
        saved=self.read()
        self.terms.setChecked(saved.get("token")==EUGENE_TOKEN)
        self.backend.setCurrentIndex(max(0,self.backend.findData(saved["backend"])))
        self.speaker.addItem("Сначала проверьте голоса",None)
        self.message.setText("Eugene: официальный русский SAPI5 v5.6, CC BY-NC-SA 4.0. Установите с сайта, затем проверьте голос и подтвердите условия. До этого ответы текстовые.")
        if saved["backend"]=="silero":
            if saved.get("token")==EUGENE_TOKEN:
                self.message.setText("Eugene выбран. Проверьте наличие голоса. Автоматического перехода на другой голос нет.")
            else:
                self.message.setText("До установки и активации Eugene ответы показываются текстом.")
        self.backend.currentIndexChanged.connect(self.update_buttons)
        self.terms.toggled.connect(self.update_buttons)
        self.speaker.currentIndexChanged.connect(self.update_buttons)
        self.check.clicked.connect(self.refresh)
        self.install.clicked.connect(lambda *_:self.open_release())
        self.apply.clicked.connect(self.commit)
        self.found.connect(self.accept_scan)
        self.prewarm.clicked.connect(self.start_prepare)
        self.cancel_warm.clicked.connect(self.cancel_prepare)
        self.prepared.connect(self.finish_prepare)
        self.update_buttons()

    def update_buttons(self,*_):
        silero=self.backend.currentData()=="silero"
        self.speaker.setEnabled(silero and not self._scanning)
        self.apply.setEnabled(self.terms.isChecked() and not self._scanning and silero and self.speaker.currentData()==EUGENE_TOKEN and (EUGENE_TOKEN,EUGENE_NAME) in self._voices)
        self.check.setEnabled(not self._scanning and self._prepare_ticket is None)
        saved=self.read()
        self.prewarm.setEnabled(self.terms.isChecked() and silero and saved.get("backend")=="silero" and saved.get("token")==EUGENE_TOKEN
                                and self.speaker.currentData() in (None,saved.get("token"))
                                and not self._scanning and self._prepare_ticket is None)
        self.cancel_warm.setVisible(self._prepare_ticket is not None)

    def start_prepare(self):
        if not self.prewarm.isEnabled():return
        ticket=self.begin_prepare()
        if ticket is None:
            self.message.setText("Подготовка недоступна: дождитесь окончания речи или сохраните голос.")
            return
        self._prepare_ticket=ticket
        self.message.setText("Готовим фиксированные фразы Jar локально, без звука…");self.update_buttons()
        def work():
            try: result=self.prepare(ticket)
            except Exception: result="unavailable"
            try:self.prepared.emit(result)
            except RuntimeError:pass
        try: threading.Thread(target=work,daemon=True,name="JARVIS-Silero-prepare").start()
        except RuntimeError:
            self.abandon(ticket); self.finish_prepare("unavailable")

    def cancel_prepare(self):
        if self._prepare_ticket is not None:
            self._prepare_ticket.event.set()
            self.message.setText("Отменяем подготовку…")

    def finish_prepare(self,result):
        self._prepare_ticket=None
        self.message.setText({"ready":"Готовые фразы подготовлены и сохранены локально.",
                              "cancelled":"Подготовка отменена. Уже готовые фразы сохранены.",
                              "partial":"Часть фраз подготовлена. Проверьте свободное место; готовые фразы сохранены.",
                              "unavailable":"Не удалось подготовить Silero. Проверьте установленный голос."}.get(result,"Подготовка не подтверждена."))
        self.update_buttons()

    def refresh(self):
        if self._scanning:return
        self._scanning=True; self._voices=[]
        self.message.setText("Проверяем установленные голоса Silero…"); self.update_buttons()
        def work():
            try: result=self.scan(); success=True
            except Exception: result=[]; success=False
            try: self.found.emit(result,success)
            except RuntimeError: pass
        threading.Thread(target=work,daemon=True,name="JARVIS-Silero-voice-scan").start()

    def accept_scan(self,voices,success):
        self._scanning=False
        # The driver may expose five voices, but the application supports only
        # this exact Eugene token. Never accept a display-name lookalike.
        matches=[item for item in (voices or []) if item==(EUGENE_TOKEN,EUGENE_NAME)]
        self._voices=matches if len(matches)==1 else []
        saved=self.read()
        self.speaker.clear(); self.speaker.addItem("Выберите голос",None)
        for token,name in self._voices:self.speaker.addItem(name,token)
        idx=self.speaker.findData(saved.get("token")); self.speaker.setCurrentIndex(max(0,idx))
        if self._voices:
            self.message.setText("Обнаружен Eugene. Выберите Eugene и сохраните.")
        elif success:self.message.setText("Голос Eugene не найден. Установите официальный русский SAPI5 и повторите проверку.")
        else:self.message.setText("Не удалось проверить Silero. Убедитесь, что русская версия SAPI5 установлена.")
        self.update_buttons()

    def disable_voice(self):
        if self._prepare_ticket is not None:self._prepare_ticket.event.set()
        try:self.save({"backend":"silero","token":""})
        except Exception:
            self.message.setText("Не удалось отключить голос.");return
        self.terms.setChecked(False)
        self.message.setText("Озвучка отключена; ответы видны в чате и облаке.")
        self.update_buttons()

    def commit(self):
        if not self.apply.isEnabled() or not self.terms.isChecked():return
        chosen={"backend":self.backend.currentData()}
        if chosen["backend"]=="silero":
            if self.speaker.currentData()!=EUGENE_TOKEN or (EUGENE_TOKEN,EUGENE_NAME) not in self._voices:return
            chosen["token"]=EUGENE_TOKEN
        try:self.save(chosen)
        except Exception:
            self.message.setText("Не удалось сохранить голос. Предыдущие настройки сохранены.")
            return
        self.message.setText("Голос сохранён. Новые ответы используют выбранный режим; активная речь остановлена.")
        self.update_buttons()

