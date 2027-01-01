"""Explicit Qt text channel for Qwen. The model has no command callback."""
from __future__ import annotations

import re
from PySide6.QtCore import QObject, QTimer, QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QVBoxLayout, QWidget, QMessageBox)

from . import assistant_name
from .qwen_runtime import default_root, local_root, Failure
from .qwen_session import QwenSession

PREFIX = re.compile(r"^(?:/ai|/ии|ии|qwen|спроси нейросеть)(?=$|[ ,:])[, :]*", re.I)
STATUS = {
    "disabled":"Выключено",
    "cold":"Модель выгружена. Загрузится с первым вопросом.",
    "starting":"Подготовка…", "checking":"Проверяю файлы…",
    "loading":"Загружаю модель…", "thinking":"Готовлю ответ…", "ready":"Модель в памяти",
    "busy":"Ещё готовлю предыдущий ответ. Дождитесь его или нажмите «Стоп».",
    "legacy_model":"Выберите папку models/qwen новой версии. Старая Qwen2.5 несовместима.",
    "missing":"Не найдены модель и сервер. Выберите папку с GGUF и llama-runtime.",
    "integrity":"Файлы не совпадают с проверенной версией. Запуск отменён.",
    "memory":"Недостаточно свободной памяти для модели.",
    "timeout":"Время ожидания истекло. Попробуйте задать вопрос короче.",
    "invalid_input":"Введите вопрос до 800 символов без управляющих знаков.",
    "invalid_response":"Не удалось получить полный ответ. Попробуйте уточнить вопрос.",
    "unavailable":"Локальный сервер не ответил.",
    "runtime":"Не удалось запустить или продолжить локальный диалог.",
    "ownership":"Не удалось подтвердить локальный сервер. Вопрос не отправлен.",
    "unverified":"Не удалось подтвердить подключение. Вопрос не отправлен.",
}


class DialogText(str):
    """Tag RAM-only transcript rows so Clear can remove just this conversation."""
    local_qwen = True


class LocalDialog(QObject):
    def __init__(self, ui, session=None):
        super().__init__(ui.window)
        self.ui = ui
        self.session = session or QwenSession(ui.act.get("qwen_settings"))
        self.mode = False  # Every launch opens in deterministic command mode.
        self.panel = None
        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.poll)
        self.shortcut = QShortcut(QKeySequence("Ctrl+J"),ui.window)
        self.shortcut.activated.connect(self.toggle)
        self._stamp = None
        self._view_id = 0
        ui.app.aboutToQuit.connect(self.shutdown)

    @property
    def busy(self):
        return self.session.busy

    @property
    def badge(self):
        if self.busy:
            return {"checking":"Проверка Qwen", "loading":"Загрузка Qwen"}.get(self.session.state,"Qwen думает…")
        return "Чат с Qwen" if self.mode else ""

    def placeholder(self, fallback):
        if self.mode:
            return "Сообщение Qwen · Ctrl+J — к командам"
        return fallback

    def refresh(self):
        stamp = (self.session.state,self.mode,self.busy,self.session.enabled)
        if self._stamp == stamp:
            return
        self._stamp = stamp
        if self.panel:
            self.panel.refresh()
        for home in (getattr(self.ui,"native_home",None),getattr(self.ui,"design",None)):
            button=getattr(home,"ai_button",None)
            if button is None:
                continue
            button.setAccessibleName("ИИ · " + ("Qwen3.5 2B" if self.mode else "Команды JARVIS"))
            if hasattr(button,"label"):
                button.label="ИИ Qwen    " if self.mode else "ИИ    "
                button.color="#0A84FF" if self.mode else None
                button.update()
            else:
                button.setText("Qwen ▾" if self.mode else "ИИ ▾")
        self.ui.command_input.setPlaceholderText(self.placeholder("Введите команду или задайте вопрос"))
        self.ui._sync_orb_cue(self.ui._orb_visual_state())

    def menu(self, button):
        menu = QMenu(button)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.setMinimumWidth(222)
        for conversational, label in ((False,"Команды JARVIS"),
                (True,"Qwen3.5 · 2B" if self.session.enabled else "Включить Qwen3.5 · 2B")):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(self.mode == conversational)
            action.triggered.connect(lambda _,target=conversational:self.choose_mode(target))
        menu.addSeparator()
        menu.addAction("Настройки ИИ",self.open_settings)
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
        return menu

    def open_settings(self):
        self.ui.go_page("settings")
        if self.ui.page=="settings":
            self.ui.select_settings(4)

    def choose_mode(self, target):
        if self.mode == target or self.ui.page!="home":
            return
        if target and not self.session.enabled:
            self.configure(True,self.session.folder)
            if not self.session.enabled:
                return
        self.toggle()

    def toggle(self):
        if self.ui.page!="home":
            return
        if not self.session.enabled:
            self.notice("Включите Qwen в настройках на вкладке «Система».")
            return
        if self.ui.command_input.text().strip():
            self.notice("Закончите или очистите ввод перед переключением режима.")
            return
        self.mode = not self.mode
        if not self.mode:
            self.cancel()
        self.refresh()
        self.ui.command_input.setFocus()

    def configure(self, enabled, folder):
        # Revocation takes effect even with a read-only or corrupted settings file.
        if not enabled:
            self.session.configure(False,self.session.folder)
            self.clear_rows()
            self.mode = False
            self._stamp = None
            self.refresh()
        try:
            if folder and (enabled or folder != self.session.folder):
                local_root(folder)
            self.ui.act["on_qwen_settings"]({"enabled":bool(enabled),"folder":folder})
        except (Failure, OSError, ValueError):
            if self.panel:self.panel.refresh()
            message = ("Не удалось сохранить настройки. Проверьте локальную папку и профиль."
                       if enabled else "Qwen выключена до выхода. Сохранить настройку не удалось.")
            if self.panel:self.panel.status.setText(message)
            if not self.panel or (enabled and self.ui.page == 'home'):
                self.notice(message)
            return
        self.session.configure(enabled,folder)
        if enabled:
            self.clear_rows()
        self.mode = False
        self._stamp = None
        self.refresh()

    def notice(self, text):
        # Guarded messages bypass disk history and are rendered as plain text.
        self.ui.say("jarvis",text,guard=lambda: not self.ui._shutting_down)

    def send(self, text):
        """None delegates to the ordinary command path. Never retry failed actions."""
        raw = text if PREFIX.match(text) else assistant_name.current.strip(text)
        prefix = PREFIX.match(raw)
        if assistant_name.stop_text(text) in assistant_name.STOP:
            return None
        if not self.mode and not prefix:
            return None
        question = raw[prefix.end():].strip() if prefix else text
        if assistant_name.plain(question) in assistant_name.STOP:
            self.ui.stop_home()
            return True
        if not self.session.enabled:
            self.notice("Включите Qwen в настройках на вкладке «Система».")
            return False
        if not self.ui.act["can_ask_qwen"]():
            self.notice("Сначала завершите команду или отмените ожидание кнопкой «Стоп».")
            return False
        if not question:
            self.notice("Напишите вопрос после «ИИ,» или нажмите Ctrl+J для диалога.")
            return False
        turn,status = self.session.submit(question)
        if turn is None:
            self.notice(STATUS.get(status,STATUS["runtime"]))
            return False
        self.ui.window_guide.stop()
        view_id = self._view_id
        self.ui.say("user",DialogText(question),guard=lambda: view_id == self._view_id and not self.ui._shutting_down)
        self.timer.start()
        self.refresh()
        return True

    def poll(self):
        result = self.session.take()
        if result:
            turn,status,reply = result
            if status=="ok":
                heading = "Qwen · Уточнение" if reply.kind=="clarify" else "Qwen · Только текст"
                text = heading + "\n" + reply.text
            else:
                text = "Qwen · " + STATUS.get(status, STATUS["runtime"])
            self.ui.say("jarvis",DialogText(text),guard=lambda:self.session.valid(turn),
                        on_display=lambda:self.session.delivered(turn))
        self.refresh()
        if not self.busy and self.session.state!="ready":
            self.timer.stop()

    def cancel(self):
        # Can be called from the live stop monitor. Never touch Qt there.
        if self.session.cancel():
            self.ui.post(self.refresh)
            return True
        return False

    def clear_rows(self):
        self._view_id += 1
        self.ui.chat_log = [(role,msg) for role,msg in self.ui.chat_log
                            if not isinstance(msg,DialogText)]
        self.ui.chat.set_messages(self.ui.chat_log)

    def clear(self):
        self.session.clear()
        self.clear_rows()
        self.refresh()
        if self.panel:
            self.panel.status.setText("Память диалога очищена.")

    def shutdown(self):
        self.timer.stop()
        self.session.shutdown()


class QwenPanel(QWidget):
    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog
        dialog.panel = self
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14,12,14,12)
        layout.setSpacing(8)
        title = QLabel("ИИ · Qwen или API")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        from .qt_api_provider import ApiProviderControls
        self.provider_controls=ApiProviderControls(dialog,self)
        layout.addWidget(self.provider_controls)
        self.enabled = QCheckBox("Разрешить локальные ответы")
        layout.addWidget(self.enabled)
        hint = QLabel("Начните вопрос с «ИИ,» или переключите чат сочетанием Ctrl+J. "
                      "Ответы могут содержать ошибки. У модели нет доступа к ПК и интернету. "
                      "В памяти остаются два последних обмена на 5 минут.")
        hint.setObjectName("secondary")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.status = QLabel()
        self.status.setObjectName("sectionCaption")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.choose = QPushButton("Папка модели")
        self.reset = QPushButton("Очистить память")
        self.chat = QPushButton("Открыть чат")
        for b in (self.choose,self.reset,self.chat):
            b.setObjectName("pill")
            row.addWidget(b)
        row.addStretch()
        self.prepare = QPushButton("Подготовить модель")
        self.prepare.setObjectName("pill")
        self.prepare.setToolTip("По нажатию Qwen проверит файлы и займёт оперативную память заранее. "
                                "Без запроса, передачи данных или автозапуска; модель выгрузится по выбранному таймеру.")
        resource_row = QHBoxLayout()
        layout.addLayout(resource_row)
        resource_row.addWidget(self.prepare)
        self.prepare.clicked.connect(self.prepare_model)
        self.resources = QPushButton("Ресурсы и задержка")
        self.resources.setObjectName("pill")
        self.resources.clicked.connect(self.show_resources)
        resource_row.addWidget(self.resources)
        if hasattr(dialog,"add_options"):
            self.enabled.setText("Разрешить локальный ИИ для текста и голоса")
            hint.setText("В режиме «Авто» Core проверяет план и ждёт фразу «Выполни план». "
                         "В «Диалоге» ответы остаются текстом и голосом. Возможны ошибки. "
                         "Два последних обмена хранятся до 5 минут. «Стоп» прерывает ответ.")
            self.reset.setText("Очистить диалог")
            dialog.add_options(layout)
        self.enabled.toggled.connect(lambda value:dialog.configure(value,dialog.session.folder))
        self.choose.clicked.connect(self.select)
        self.reset.clicked.connect(dialog.clear)
        self.chat.clicked.connect(self.open_chat)
        self.refresh()

    def refresh(self):
        s = self.dialog.session
        api_mode=getattr(s,"provider_mode","local")=="api"
        with QSignalBlocker(self.enabled):
            self.enabled.setChecked(getattr(s,"local_enabled",s.enabled))
        self.enabled.setEnabled(not api_mode)
        self.choose.setEnabled(not api_mode)
        self.choose.setToolTip(s.folder or str(default_root()))
        if api_mode:
            api_status={"api_missing":"не хватает ключа или модели", "api_auth":"ключ не подтверждён",
                        "api_timeout":"время ожидания истекло", "api_rate_limit":"ограничение запросов",
                        "api_unavailable":"провайдер недоступен", "api_config":"проверьте настройки",
                        "api_invalid_response":"ответ не подтверждён"}
            self.status.setText("API: "+("ожидаем ответ" if self.dialog.busy else api_status.get(s.state,"готов к диалогу" if s.enabled else "не настроен")))
        else:self.status.setText(STATUS.get(s.state, STATUS["runtime"]))
        self.resources.setEnabled(not api_mode and hasattr(s,"resource_snapshot"))
        self.prepare.setEnabled(not api_mode and s.enabled and not self.dialog.busy and hasattr(s,"prepare"))
        self.prepare.setText("Выгрузить модель" if s.state == "ready" else "Подготовить модель")
        self.reset.setEnabled(s.enabled)
        self.chat.setEnabled(s.enabled)
        self.chat.setText("К командам" if self.dialog.mode else "Открыть чат")

    def show_resources(self):
        s=self.dialog.session
        data=s.resource_snapshot()
        names={"economy":"Экономный","balanced":"Баланс","warm":"Длительное удержание"}
        text=[f"Режим: {names.get(data['profile'],data['profile'])}; выгрузка через {data['idle_seconds']:g} с.",
              f"Потоки CPU: {data['threads']}; контекст: {data['context']} токенов.",
              f"Свободная ОЗУ для запуска: ≥ {data['admission_mib']} МиБ.",
              f"Досрочная выгрузка при доступной ОЗУ < {data['reserve_mib']} МиБ.",
              "Последнее состояние сеанса: "+STATUS.get(data["state"],STATUS["runtime"])]
        if data["elapsed_ms"] is not None:
            text.append(f"Текущая операция: {data['elapsed_ms']} мс (с момента запроса).")
        last=data["last"]
        if last:
            text+=["", "Последняя операция: "+("подготовка" if last["kind"]=="prepare" else "вопрос"),
                   "Результат: "+("готово" if last["status"]=="ok" else STATUS.get(last["status"],last["status"])),
                   "Повторное использование процесса: "+("да" if last["reused"] else "нет"),
                   f"Всего: {last['total_ms']} мс."]
            for key,title in (("starting","Ожидание запуска"),("checking","Проверка файлов"),
                              ("loading","Загрузка и готовность"),("thinking","Ответ модели и опрос")):
                if key+"_ms" in last:text.append(f"{title}: {last[key+'_ms']} мс.")
        text+=["","Замеры только локального сеанса, без микрофона и отрисовки интерфейса. "
                    "Показываются из памяти; сохранять их приложение не будет."]
        QMessageBox.information(self,"Ресурсы Qwen","\n".join(text))

    def prepare_model(self):
        s = self.dialog.session
        if self.dialog.busy or getattr(s,"provider_mode","local")=="api":
            return
        if s.state == "ready":
            s.cancel(unload=True)
        else:
            if not self.dialog.ui.act.get("can_ask_qwen",lambda:False)():
                self.status.setText(STATUS["busy"])
                return
            ok, status = s.prepare()
            if not ok:
                self.status.setText(STATUS.get(status, STATUS["runtime"]))
                return
        self.dialog.timer.setInterval(150)
        self.dialog.timer.start()
        self.dialog.refresh()
        self.refresh()

    def open_chat(self):
        self.dialog.ui.go_page("home")
        self.dialog.toggle()

    def select(self):
        if getattr(self.dialog.session,"provider_mode","local")=="api":return
        folder = QFileDialog.getExistingDirectory(self,"Папка с моделью Qwen и llama-runtime",
            self.dialog.session.folder or str(default_root()))
        if folder:
            self.dialog.configure(self.dialog.session.enabled,folder)
