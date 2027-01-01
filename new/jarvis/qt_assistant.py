"""Qt coordinator for local conversation and explicitly approved Core plans."""
import json
import re
import threading
import time

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLineEdit, QMenu, QPushButton, QLabel)

from . import assistant_name as identity, assistant_router as router
from . import assistant_preferences as preference_model
from . import semantic_alias, clock_intent, math_intent
from .qwen_session import PendingPrepared,Turn,model_status_intent,memory_turn_current
from . import performance
from .assistant_knowledge import KnowledgeBase,chat_query,explain_query,format_hits,compact_reference
from .assistant_learning import LearningError
from .core.assistant_plan import literal_steps, normalize, validate, semantic_open_probe
from .core.task_steering import TaskControl, parse_steering, current_status
from .qt_qwen import DialogText, LocalDialog, PREFIX, STATUS

MODES={"auto":"Авто","commands":"Команды","dialog":"Диалог"}
PROFILES={"Экономный":15,"Баланс":90,"Быстрый":600}
DURATIONS=(0,10,20,40)
_API_STATUS={
    "api_config":"Настройки ИИ изменились или недоступны. Подтвердите выбранную модель в настройках.",
    "api_disabled":"Внешний API отключён.",
    "api_missing":"Укажите API-ключ и модель в настройках ИИ.",
    "api_auth":"API не принял ключ или доступ к модели. Проверьте настройки.",
    "api_rate_limit":"Лимит внешней модели исчерпан. Повторите запрос вручную позже.",
    "api_timeout":"Внешняя модель не ответила вовремя. Автоматического повторного запроса нет.",
    "api_unavailable":"Внешняя модель недоступна. Запрос не повторён.",
    "api_invalid_response":"Внешняя модель вернула непригодный ответ.",
    "api_invalid_input":"Запрос превышает допустимые ограничения внешнего API.",
    "api_cancelled":"Запрос к внешней модели отменён.",
    "api_busy":"Предыдущий запрос ещё завершается. Новый не отправлен.",
    "api_local_only":"Для генерации плана Qwen и пояснений по документам выберите локальную модель. Внешний API получает только обычные вопросы.",
}
def _status_text(status):return _API_STATUS.get(status,STATUS.get(status,STATUS["runtime"]))


class KnowledgeText(DialogText):
    """RAM-only query/excerpt rows; never model context, never ordinary history."""


class SmartDialog(LocalDialog):
    def __init__(self,ui,session=None):
        super().__init__(ui,session)
        raw_config=ui.act.get("assistant_options",{})
        config=raw_config if type(raw_config) is dict else {}
        self.profile=config.get("profile","Баланс")
        if self.profile not in tuple(PROFILES):self.profile="Баланс"
        self.duration=config.get("duration",10)
        if type(self.duration)!=int or self.duration not in DURATIONS:self.duration=10
        self.session.set_idle(PROFILES[self.profile])
        from . import assistant_policy
        self.plan_policy=assistant_policy.mode(config)
        self.plan_scopes=assistant_policy.scopes(raw_config)
        self.prefs=router.preferences(config.get("preferences"))
        saved=config.get("mode")
        self.selection=(saved if saved in tuple(MODES) else "auto") if self.session.enabled else "commands"
        self.mode=self.selection=="dialog"
        self.pending=self.turn=self.row=None
        self.running=self.speaking=False
        self.control=None
        self._steer_stamp=None
        self._knowledge=None
        self._knowledge_chat=False
        self._reference_pending=None
        self._delivery_pending=None
        self._learning_open=False
        self._semantic_pending=None
        self.progress=""
        self._state_lock=threading.RLock()
        self.token=threading.Event()
        publish=self.ui.act.get("publish_voice_dialog")
        if callable(publish):publish(self,self.token)
        self.deadline=self.follow=self.chat_until=self.items_until=self.app_until=0
        self.items={}
        self.last_app=""
        self.lines=()
        self.timer.setInterval(140)
        visible_signal=getattr(self.ui.window,"visibility_changed",None)
        if visible_signal is not None:visible_signal.connect(self._prepared_visibility)
        self.ui.post(self.refresh)

    @property
    def busy(self):
        return bool(self.session.busy or self.pending or self.running or self.speaking
                    or self.follow>time.monotonic())

    @property
    def badge(self):
        if self.running:
            control=getattr(self,"control",None)
            if control:
                view=control.snapshot()
                if view.paused_requested:return "Пауза плана" if view.paused else "Пауза после шага"
            return self.progress or "Выполняю план"
        if self.speaking:return "Говорю"
        if self.pending:return "Жду подтверждения"
        if self.session.busy:
            if getattr(self.session,"provider_mode","local")=="api":
                return "Внешняя модель отвечает" if self.turn is not None else "Завершается запрос API"
            if isinstance(self.turn,PendingPrepared) and self.session.state in ("starting","checking","loading"):
                return "Модель готовится; вопрос ожидает"
            if self.turn and (self.turn.profile.get("_plan") or self.turn.profile.get("_proposal")):return "Составляю план"
            return super().badge
        if self.follow>time.monotonic():return "Слушаю"
        return "Диалог" if self.mode else ""

    def placeholder(self,fallback):
        if getattr(self.session,"provider_mode","local")=="api" and self.selection!="commands":
            return "Внешний API · вопрос без истории и локальных данных"
        return super().placeholder(fallback)

    def refresh(self):
        provider=getattr(self.session,"provider_mode","local")
        profile_combo=getattr(self,"profile_combo",None)
        if profile_combo is not None:
            try:profile_combo.setEnabled(provider=="local")
            except RuntimeError:pass
        state=(self.selection,self.badge,self.session.state,self.session.enabled,self.busy,provider)
        if state==getattr(self,"_smart_stamp",None) and self._stamp is not None:return
        self._smart_stamp=state
        super().refresh()
        for home in (getattr(self.ui,"native_home",None),getattr(self.ui,"design",None)):
            button=getattr(home,"ai_button",None)
            if button is None:continue
            label={"auto":"ИИ Авто","dialog":"ИИ Чат","commands":"ИИ"}[self.selection]
            button.setAccessibleName("ИИ · "+MODES[self.selection]+(" · внешний API" if provider=="api" else ""))
            if hasattr(button,"label"):
                button.label=label+"    "
                button.color=None if self.selection=="commands" else "#0A84FF"
                button.update()
            else:button.setText(label+" ▾")
        self.ui._sync_orb_cue(self.ui._orb_visual_state())

    def menu(self,button):
        menu=QMenu(button)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.setMinimumWidth(224)
        for key,title in MODES.items():
            if not self.session.enabled and key!="commands":
                title+=" · настроить API" if getattr(self.session,"provider_mode","local")=="api" else " · включить Qwen"
            action=menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(key==self.selection)
            action.triggered.connect(lambda _,v=key:self.select(v))
        menu.addSeparator()
        menu.addAction("Настройки ИИ",self.open_settings)
        menu.addAction("Обучение и база знаний",self.open_learning)
        menu.addAction("Текущий план",self.open_task_card)
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
        return menu

    def open_task_card(self):
        from .qt_task_card import open_task_card
        open_task_card(self)

    def _knowledge_base(self):
        if self._knowledge is None:self._knowledge=KnowledgeBase()
        return self._knowledge

    def _clear_knowledge_rows(self):
        rows=self.ui.chat_log
        kept=[(r,m) for r,m in rows if not isinstance(m,KnowledgeText)]
        if len(kept)!=len(rows):
            self.ui.chat_log=kept
            if not self.ui._shutting_down:self.ui.chat.set_messages(kept)

    def _set_knowledge_chat(self,enabled):
        self._knowledge_chat=bool(enabled and self._knowledge is not None and self._knowledge.documents())
        if not self._knowledge_chat:self._clear_knowledge_rows()

    def _clear_knowledge(self):
        self._knowledge_chat=False
        if self._knowledge is not None:
            self._knowledge.clear_documents()
            self._knowledge=None
        self._clear_knowledge_rows()

    def open_learning(self):
        from .qt_assistant_learning import open_learning_dialog
        if self._learning_open:return
        self._learning_open=True
        try:
            open_learning_dialog(self.ui.window,knowledge=self._knowledge_base(),
                                 chat_enabled=self._knowledge_chat,on_chat_access=self._set_knowledge_chat)
        finally:
            self._learning_open=False

    def _show_knowledge(self,raw):
        # Quotation only. Never call respond(), voice, session.submit() or UI.say().
        if self._learning_open:
            self.notice("Закройте окно базы знаний перед поиском в чате.")
            return False
        query=chat_query(raw)
        if not query:
            self.notice("Укажите запрос: «Найди в базе знаний …».")
            return False
        token=self.token
        kb=self._knowledge_base()
        try:
            hits=kb.search_chat(query,allow_documents=self._knowledge_chat)
            answer=format_hits(hits)
        except LearningError:
            self.notice("Поиск не выполнен. Укажите до 180 символов обычного текста.")
            return False
        if self.token is not token or token.is_set() or self.ui._shutting_down:return False
        if kb is not self._knowledge:return False
        # Replace previous extractive rows; never persist even the query.
        self._clear_knowledge_rows()
        self.ui.chat_log=(self.ui.chat_log+[
            ("user",KnowledgeText("Поиск в базе знаний: "+query)),
            ("jarvis",KnowledgeText("Найденные фрагменты (без выполнения и озвучки):\n\n"+answer))])[-4:]
        self.ui.chat.set_messages(self.ui.chat_log)
        self.ui.chat.scroll_to_bottom()
        return True

    def _show_reference(self,raw,*,generate=True):
        query=explain_query(raw)
        if self._learning_open or not query:
            self.notice("Закройте окно обучения и уточните вопрос по справочнику JARVIS.")
            return False
        token=self.token
        try:
            hits=self._knowledge_base().search_reference(query)
            evidence=format_hits(hits)
        except LearningError:
            self.notice("Уточните вопрос по справочнику (до 180 символов).")
            return False
        if token.is_set() or token is not self.token or self.ui._shutting_down:return False
        self._clear_knowledge_rows()
        self.ui.chat_log=(self.ui.chat_log+[("user",KnowledgeText("Справочник JARVIS: "+query))])[-4:]
        # Immediate full citations; model latency cannot delay the useful answer.
        row=self._finish_reference(evidence)
        turn=None
        compact=compact_reference(hits)
        if (generate and getattr(self.session,"provider_mode","local")=="local" and compact and self.session.enabled
                and not self.session.busy and hasattr(self.session,"submit_reference")):
            turn,status=self.session.submit_reference(query,compact)
        if turn is not None:
            self._reference_pending=(turn,evidence,row)
            self.turn=turn
            self.steps=()
            self.spoken=False
            self.timer.start()
            self.refresh()
        return True

    def _finish_reference(self,evidence,reply=None,*,replace_row=None):
        label=("Сводка Qwen (сгенерирована, не проверена независимо):\n"+reply.text+"\n\n"
               if getattr(reply,"kind",None) in ("answer","clarify") else
               "Ответ по справочнику без генерации (точные фрагменты):\n\n")
        row=KnowledgeText(label+"Источники:\n"+evidence)
        if replace_row is None:
            self.ui.chat_log=(self.ui.chat_log+[("jarvis",row)])[-4:]
        else:
            # Clear, a newer request, or an old transcript rotated out of view
            # must not allow asynchronous generation to recreate the row.
            if not any(m is replace_row for _,m in self.ui.chat_log):return None
            self.ui.chat_log=[(r,row if m is replace_row else m) for r,m in self.ui.chat_log]
        self.ui.chat.set_messages(self.ui.chat_log)
        self.ui.chat.scroll_to_bottom()
        return row

    def select(self,target):
        if self.ui.page!="home" or self.selection==target:return
        if self.ui.command_input.text().strip():
            self.notice("Отправьте или очистите ввод перед сменой режима.")
            return
        if target!="commands" and not self.session.enabled:
            if getattr(self.session,"provider_mode","local")=="api":
                self.notice(_status_text(self.session.state if self.session.state.startswith("api_") else "api_missing"))
                return
            self.configure(True,self.session.folder)
            if not self.session.enabled:return
        self.cancel()
        self.selection=target
        self.mode=target=="dialog"
        if "save_assistant_options" in self.ui.act:self.save_options(self.profile,self.duration,self.prefs)
        self._stamp=None
        self.refresh()
        self.ui.command_input.setFocus()

    def toggle(self):
        if not self.session.enabled:
            if getattr(self.session,"provider_mode","local")=="api":
                self.notice(_status_text(self.session.state if self.session.state.startswith("api_") else "api_missing"))
            else:self.notice("Сначала разрешите локальный ИИ в меню «ИИ».")
            return
        self.select("commands" if self.mode else "dialog")

    def provider_changing(self):
        """Called before settings mutation; revoke any queued external request."""
        with self._state_lock:
            self._cancel()
            self.session.clear()
            self.items={};self.items_until=self.chat_until=self.app_until=0
            self.last_app=""
            self._stamp=None
            self.refresh()

    def provider_changed(self):
        """Explicit selected provider change, including a replacement key."""
        with self._state_lock:
            previous_enabled=self.session.enabled
            previous=self.selection
            self._cancel()
            self.session.refresh_provider()
            self.items={};self.items_until=self.chat_until=self.app_until=0
            self.last_app=""
            self.selection=(previous if previous_enabled else "auto") if self.session.enabled else "commands"
            self.mode=self.selection=="dialog"
            if self.session.enabled and self.selection!=previous and "save_assistant_options" in self.ui.act:
                self.save_options(self.profile,self.duration,self.prefs)
            self._stamp=None
            self.refresh()

    def configure(self,enabled,folder):
        self.clear()
        previous=self.selection if self.session.enabled else "auto"
        super().configure(enabled,folder)
        self.selection=previous if self.session.enabled else "commands"
        self.mode=self.selection=="dialog"
        if self.session.enabled and "save_assistant_options" in self.ui.act:
            self.save_options(self.profile,self.duration,self.prefs)
        self._stamp=None
        self.refresh()

    def save_options(self,profile,duration,prefs,plan_policy=None,plan_scopes=None):
        from . import assistant_policy
        current=getattr(self,"plan_policy",assistant_policy.CONFIRM)
        chosen=current if plan_policy is None else plan_policy
        if type(chosen) is not str or chosen not in assistant_policy.MODES:return False
        existing=getattr(self,"plan_scopes",assistant_policy.ALL_SCOPES)
        selected=existing if plan_scopes is None else plan_scopes
        if not assistant_policy.valid_scopes(selected):return False
        try:
            values=preference_model.validated(prefs)
        except preference_model.PreferenceError as exc:
            self.notice(str(exc))
            return False
        data=dict(profile=profile,duration=duration,preferences=values,mode=self.selection,plan_policy=chosen,plan_scopes=assistant_policy.scope_values(selected))
        if chosen!=current or selected!=existing:
            # Cancellation precedes even a failed persistence attempt. A stale
            # GUI callback cannot dispatch a plan using the old grant.
            self.cancel()
        try:self.ui.act["save_assistant_options"](data)
        except (KeyError,OSError,ValueError):
            self.notice("Не удалось сохранить настройки ИИ.")
            return False
        self.plan_policy=chosen
        self.plan_scopes=selected
        self.profile,self.duration=profile,duration
        self.session.set_idle(PROFILES[profile])
        if not duration:self.follow=0
        if data["preferences"]!=self.prefs:
            self.clear()
            self.prefs=data["preferences"]
        return True

    def add_options(self,layout):
        form=QFormLayout()
        layout.addLayout(form)
        profile,duration=QComboBox(),QComboBox()
        self.profile_combo=profile
        profile.setEnabled(getattr(self.session,"provider_mode","local")=="local")
        profile.addItems(list(PROFILES))
        profile.setCurrentText(self.profile)
        profile.setToolTip("Выгружать Qwen через 15 секунд, 90 секунд или 10 минут простоя.")
        duration.addItems(["Выкл." if not v else f"{v} с" for v in DURATIONS])
        duration.setCurrentIndex(DURATIONS.index(self.duration))
        def changed():
            if not self.save_options(profile.currentText(),DURATIONS[duration.currentIndex()],self.prefs):
                with QSignalBlocker(profile),QSignalBlocker(duration):
                    profile.setCurrentText(self.profile)
                    duration.setCurrentIndex(DURATIONS.index(self.duration))
        profile.currentIndexChanged.connect(changed)
        duration.currentIndexChanged.connect(changed)
        form.addRow("Режим памяти",profile)
        form.addRow("Диалог без имени",duration)
        from . import assistant_policy
        policy=QComboBox()
        policy.setAccessibleName("Политика планов ИИ")
        policy.setToolTip(assistant_policy.DESCRIPTION)
        for mode in assistant_policy.MODES:policy.addItem(assistant_policy.LABELS[mode],mode)
        policy.setCurrentIndex(assistant_policy.MODES.index(getattr(self,"plan_policy",assistant_policy.CONFIRM)))
        def policy_changed():
            if not self.save_options(self.profile,self.duration,self.prefs,policy.currentData()):
                with QSignalBlocker(policy):policy.setCurrentIndex(assistant_policy.MODES.index(self.plan_policy))
        policy.currentIndexChanged.connect(policy_changed)
        form.addRow("Планы ИИ",policy)
        explanation=QLabel(assistant_policy.DESCRIPTION);explanation.setWordWrap(True)
        form.addRow(explanation)
        from PySide6.QtWidgets import QCheckBox,QGridLayout,QWidget
        scope_box=QWidget();scope_grid=QGridLayout(scope_box);scope_grid.setContentsMargins(0,0,0,0)
        toggles={}
        for i,(key,title) in enumerate(assistant_policy.SCOPE_LABELS.items()):
            toggle=QCheckBox(title);toggle.setAccessibleName("Разрешение плана ИИ: "+title)
            toggle.setChecked(key in self.plan_scopes);toggles[key]=toggle
            scope_grid.addWidget(toggle,i,0)
        def scopes_changed():
            selected=frozenset(key for key,toggle in toggles.items() if toggle.isChecked())
            if not self.save_options(self.profile,self.duration,self.prefs,plan_scopes=selected):
                for key,toggle in toggles.items():
                    with QSignalBlocker(toggle):toggle.setChecked(key in self.plan_scopes)
        for toggle in toggles.values():toggle.toggled.connect(scopes_changed)
        form.addRow(QLabel("Разрешения ИИ"))
        form.addRow(scope_box)
        explanation=QLabel(assistant_policy.SCOPE_DESCRIPTION);explanation.setWordWrap(True)
        form.addRow(explanation)
        edit=QPushButton("Настроить память")
        edit.setObjectName("pill")
        edit.clicked.connect(self.edit_memory)
        form.addRow(edit)

    def edit_memory(self):
        dlg=QDialog(self.ui.window)
        dlg.setWindowTitle("Память помощника")
        form=QFormLayout(dlg)
        note=QLabel("Только явные предпочтения для ответов ИИ. Они не меняют системные настройки.\n"
                    "Секреты, аккаунты и личные данные не сохраняются.")
        note.setWordWrap(True)
        form.addRow(note)
        fields={}
        choices={"browser":tuple(dict.fromkeys(preference_model.BROWSERS.values())),
                 "style":tuple(dict.fromkeys(preference_model.STYLES.values()))}
        for key,title in router.FIELDS.items():
            if key in choices:
                field=QComboBox()
                field.addItem("Не задано","")
                for value in choices[key]:field.addItem(value,value)
                field.setCurrentIndex(max(0,field.findData(self.prefs.get(key,""))))
            else:
                field=QLineEdit(self.prefs.get(key,""))
                field.setMaxLength(100)
                field.setPlaceholderText("рабочий чат = Telegram" if key=="apps" else "люблю настольные игры")
            form.addRow(title,field)
            fields[key]=field
        def current():
            return {k:(w.currentData() if isinstance(w,QComboBox) else w.text()) for k,w in fields.items()}
        def clear_fields():
            for w in fields.values():
                if isinstance(w,QComboBox):w.setCurrentIndex(0)
                else:w.clear()
        def commit():
            if self.running or self.session.busy:
                note.setText("Сначала завершите текущую задачу. Предпочтения не изменены.")
                return
            try:values=preference_model.validated(current())
            except preference_model.PreferenceError as exc:
                note.setText(str(exc))
                return
            if self.save_options(self.profile,self.duration,values):dlg.accept()
        buttons=QDialogButtonBox()
        buttons.addButton("Удалить всё",QDialogButtonBox.ResetRole).clicked.connect(clear_fields)
        buttons.addButton("Сохранить",QDialogButtonBox.AcceptRole)
        buttons.addButton("Отмена",QDialogButtonBox.RejectRole)
        buttons.accepted.connect(commit)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        dlg.exec()

    def remember_command(self,text):
        # Context is committed by the native direct-command completion hook.
        # A literal command string alone is not evidence of a window.
        return None

    def semantic_request(self,text):
        raw=identity.current.strip(text)
        return semantic_alias.resolve(raw,self.prefs,reserved=self.ui.act.get("reserved_command",lambda _:False))

    def wants_semantic_input(self,text):
        return bool((self.pending and self._semantic_pending is not None) or self.semantic_request(text) is not None)

    def classify(self,text):
        raw=identity.current.strip(text)
        prefix=PREFIX.match(raw)
        from . import scoped_filename
        if scoped_filename.route_request(raw):
            # Never send a filename query into a model/provider, even with a
            # model prefix or pending conversational plan.
            return ("knowledge_blocked" if prefix or self.pending else "core"),raw
        # Native pending confirmations retain priority over every new request.
        if self.ui.act.get("pending_command",lambda:False)():return "core",raw
        from .core.mixed_plan_intent import classify as mixed_classify,private_input as mixed_private
        if mixed_classify(raw).status!="not_ours" or prefix and mixed_private(raw):
            return ("mixed_blocked" if prefix or self.pending else "core"),raw
        from . import semantic_memory
        if semantic_memory.project_correction_reserved(raw):
            return ("project_blocked" if self.pending or prefix else "core"),raw
        from . import youtube_search_intent
        if youtube_search_intent.new_tab_reserved(raw):
            return ("youtube_tab_blocked" if self.pending or prefix else "core"),raw
        if self.pending and self._semantic_pending is not None:
            return ("confirm" if normalize(raw)==router.CONFIRM else "semantic_pending"),raw
        from .core import task_memory
        from . import freefall_observation,freefall_uia,task_memory_history,task_context
        from . import semantic_memory
        from . import automatic_memory as auto
        if semantic_memory.request(raw) or auto.memory_projects.selector(semantic_memory.clean(raw)):return ("knowledge_blocked" if self.pending else "core"),raw
        if prefix and semantic_memory.request(raw[prefix.end():].strip()):return "knowledge_blocked",raw
        if task_context.direct_media_reservation(raw):return ("knowledge_blocked" if self.pending else "core"),raw
        if prefix and task_context.direct_media_reservation(raw[prefix.end():].strip()):return "knowledge_blocked",raw
        if (task_context.session.intent(raw)=="task_status" or any(probe(raw) for probe in (task_memory.is_request,task_memory_history.is_request,freefall_observation.is_request,freefall_uia.is_request))):
            return ("knowledge_blocked" if self.pending else "core"),raw
        if current_status(raw) and not self.ui.act.get("reserved_command",lambda _:False)(normalize(raw)):
            return ("knowledge_blocked" if self.pending else "live_task_status"),raw
        if not self.pending:
            proposal=re.fullmatch(r"(?:план\s+qwen|составь\s+план\s+(?:через\s+)?qwen)\s*:\s*(.*)",raw,re.IGNORECASE)
            if proposal:return "qwen_proposal",proposal.group(1).strip()
        if prefix:
            body=raw[prefix.end():].strip()
            if clock_intent.intent(body) is not None:return ("knowledge_blocked" if self.pending else "clock"),body
            if getattr(self.session,"provider_mode","local")=="api" and re.match(r"^qwen(?=$|[ ,:])",raw,re.I):
                return "api_local_only",body
            if explain_query(body) is not None:return ("knowledge_blocked" if self.pending else "reference_knowledge"),body
            if chat_query(body) is not None:return ("knowledge_blocked" if self.pending else "knowledge"),body
            if self.semantic_request(body) is not None:return ("semantic_pending" if self.pending else "semantic"),body
            if preference_model.request(body,general=True) is not None:return "memory",body
            return "chat",body
        clean=normalize(raw)
        if self.pending and (clock_intent.intent(raw) is not None or math_intent.intent(raw) is not None
                or self.selection in ("auto","dialog") and (model_status_intent(raw) or performance.latency_status_intent(raw))):
            return "knowledge_blocked",raw
        if explain_query(raw) is not None:return ("knowledge_blocked" if self.pending else "reference_knowledge"),raw
        if chat_query(raw) is not None:return ("knowledge_blocked" if self.pending else "knowledge"),raw
        if self.semantic_request(raw) is not None:return ("semantic_pending" if self.pending else "semantic"),raw
        if not self.pending and preference_model.request(raw) is not None:return "memory",raw
        if self.selection=="commands":return "core",raw
        if clean==router.CONFIRM:return "confirm",raw
        if self.pending:return "revise",raw
        from . import conversation
        if self.selection=="auto" and conversation.context_intent(clean):
            return "core",raw
        reserved=self.ui.act.get("reserved_command",lambda _:False)
        if self.selection in ("auto","dialog"):
            if clock_intent.intent(raw) is not None and not reserved(clean):return "clock",raw
            if math_intent.intent(raw) is not None and not reserved(clean):return "math",raw
            if model_status_intent(raw) and not reserved(clean):return "model_status",raw
            if performance.latency_status_intent(raw) and not reserved(clean):return "latency_status",raw
        return router.route(raw,self.selection,reserved=reserved,
                            continuing=time.monotonic()<self.chat_until),raw

    def offer_voice(self,text,*,addressed,fresh_wake=None,core_handoff=None,capture_guard=None):
        ticket=self.steering_ticket()
        if ticket is not None:
            # Tagged host audio obtains its exact steering ticket before ASR.
            # Do not adopt a newly started plan at this later dialog boundary.
            if capture_guard is not None:return True
            return self.offer_running_voice(text,ticket,addressed=addressed)
        # External requests must be explicitly addressed, never ambient
        # continuation captured by the local conversational listen window.
        if not addressed and getattr(self.session,"provider_mode","local")=="api":return False
        # Runs off the GUI thread. An unaddressed continuation can only be conversation.
        local_preference=bool(addressed and text and preference_model.request(identity.current.strip(text)) is not None)
        local_knowledge=bool(addressed and text and (chat_query(identity.current.strip(text)) is not None or explain_query(identity.current.strip(text)) is not None))
        local_semantic=bool(addressed and text and self.wants_semantic_input(text))
        clock_body=identity.current.strip(text) if addressed and text else ""
        clock_prefix=PREFIX.match(clock_body)
        if clock_prefix:clock_body=clock_body[clock_prefix.end():].strip()
        local_clock=bool(addressed and clock_intent.intent(clock_body) is not None)
        # Only an addressed ordinary arithmetic request, never ambient or an explicit model prompt.
        local_math=bool(addressed and not clock_prefix and self.selection in ("auto","dialog") and math_intent.intent(clock_body) is not None)
        local_status=bool(addressed and not clock_prefix and current_status(clock_body))
        local_model_status=bool(addressed and not clock_prefix and self.selection in ("auto","dialog") and model_status_intent(clock_body))
        local_latency_status=bool(addressed and not clock_prefix and self.selection in ("auto","dialog") and performance.latency_status_intent(clock_body))
        if (not self.session.enabled and not (local_preference or local_knowledge or local_semantic or local_clock or local_math or local_status or local_model_status or local_latency_status)) or not text or (not addressed and time.monotonic()>=self.follow):
            return False
        token=self.token
        route,raw=self.classify(text)
        if not addressed and route not in ("chat","clock"):return True
        if route=="core":
            with self._state_lock:
                # Own the exact cancellation and replacement. A stale offer
                # is consumed rather than falling through to native dispatch.
                if (token is not self.token or token.is_set() or self.running
                        or self.ui.off or self.ui._shutting_down):return True
                if core_handoff is not None and not core_handoff(token):return True
                replacement=threading.Event()
                self._cancel(replacement_token=replacement)
                if self.token is not replacement:return True
                if core_handoff is not None and not core_handoff(token,replacement):return True
            return False
        def admit():
            with self._state_lock:
                if (token is self.token and not token.is_set()
                        and not self.ui.off and not self.ui._shutting_down):
                    # Schedule the fresh wake cue before send() can begin
                    # replying. A revoked recognition receipt cannot cue or send.
                    if capture_guard is not None and not capture_guard():return
                    if addressed and fresh_wake is not None:
                        if not fresh_wake():return
                        if (token is not self.token or token.is_set() or self.running
                                or self.ui.off or self.ui._shutting_down):return
                    if capture_guard is not None and not capture_guard():return
                    self.send(text,spoken=True)
        self.ui.post(admit)
        return True

    def steering_ticket(self):
        with self._state_lock:
            control=getattr(self,"control",None)
            if not self.running or control is None or self.token.is_set():return None
            view=control.snapshot()
            return None if view.terminal else (control,self.token,view.revision,view)

    def offer_running_voice(self,text,ticket,*,addressed=False):
        # Off-GUI thread. Only exact bounded steering is allowed here; it never
        # goes to model or ordinary command dispatch. Resume needs explicit wake.
        if not text:return False
        with self._state_lock:
            if (not self.running or getattr(self,"control",None) is not ticket[0]
                    or self.token is not ticket[1] or self.token.is_set()):return False
            if identity.stop_text(text) in identity.STOP:
                self._cancel()
                return True
        raw=identity.current.split(text)
        parsed=parse_steering(text if raw is None else raw)
        if parsed is None or (parsed.kind in ("resume","status","skip_select","skip_current") and raw is None and not addressed):return False
        if parsed.kind=="stop":
            with self._state_lock:
                if self.running and getattr(self,"control",None) is ticket[0] and self.token is ticket[1] and not self.token.is_set():
                    self._cancel()
                    return True
                return False
        def admit():
            with self._state_lock:
                if (not self.running or getattr(self,"control",None) is not ticket[0]
                        or self.token is not ticket[1] or self.token.is_set()
                        or self.ui.off or self.ui._shutting_down):return
                self._steer(parsed,ticket[2],admitted_view=ticket[3])
        self.ui.post(admit)
        return True

    def _steer(self,parsed,revision=None,*,admitted_view=None):
        control=getattr(self,"control",None)
        if control is None or not self.running:return False
        if parsed is None:
            self.notice("План выполняется. Приостановите его, измените будущий шаг или скажите «стоп».")
            return False
        if parsed.kind=="stop":
            self._cancel();return True
        if parsed.kind=="status":
            from . import task_cancel
            token=self.token
            generation=task_cancel.generation()
            if parsed.edits or token is not control.cancel_event or token.is_set() or not task_cancel.admitted():return False
            view=control.read_status()
            # Unlike revision-bound edits, a read can show the latest snapshot
            # of the SAME still-owned task even if progress advanced in queue.
            if (view is None or not self.running or self.control is not control or self.token is not token
                    or token.is_set() or not task_cancel.current(generation) or not task_cancel.admitted()):return False
            self.display(view.status_summary())
            return True
        if parsed.kind in ("skip_select","skip_current"):
            from . import task_cancel
            token=self.token;generation=task_cancel.generation()
            if token is not control.cancel_event or token.is_set() or not task_cancel.admitted():return False
            view=control.snapshot() if admitted_view is None else admitted_view
            if revision is not None and revision!=view.revision:return False
            result,index=control.select_skip(parsed,view)
            if (not self.running or self.control is not control or self.token is not token or token.is_set()
                    or not task_cancel.current(generation) or not task_cancel.admitted()):return False
            if result=="selected":
                # Reuse the existing non-modal task card and its explicit
                # default-No confirmation. No modal UI under _state_lock.
                from .qt_task_card import open_task_card
                card=open_task_card(self)
                if card.owns() and card.view is not None and control.select_skip(parsed,view)==("selected",index):
                    card.steps.setCurrentRow(index)
                    self.display(f"Выбран шаг {index+1}. Ничего не отменено. Нажмите «Пропустить выбранный» и подтвердите.")
                    return True
                card.close()
                result="stale"
            messages={
                "started":"Этот шаг уже начат или не ожидает запуска. Его нельзя отменить как будущий; выполненное не откатывается.",
                "stale":"Выбранный шаг уже изменился или начат. Ничего не отменено. Повторите запрос.",
                "no_current":"Сейчас нет начатого шага. Укажите номер будущего шага.",
                "no_pending":"Нет ожидающих запуска шагов. Ничего не отменено.",
                "missing":"Шага с таким номером нет в текущем плане.",
                "terminal":"План уже завершён или отменён.",
                "invalid":"Изменение не поддержано полностью. Ничего не изменено."}
            self.display(messages.get(result,messages["invalid"]))
            return True
        result,view=control.steer(parsed,expected_revision=revision)
        if result in ("paused","resumed","revised"):
            # No new synthesis or playback for steering feedback. Both voice
            # and typed input share this exact controller and visible progress.
            self._steer_stamp=(view.revision,view.states)
            self.display(view.summary())
            self.refresh()
            return True
        messages={"terminal":"План уже завершён или отменён.",
                  "stale":"План уже изменился. Повторите запрос.",
                  "last":"Последний шаг уже начат. Можно запросить остановку.",
                  "not_paused":"План уже выполняется.",
                  "ambiguous":"Не найден единственный ещё не начатый шаг. Уточните изменение.",
                  "invalid":"Изменение не поддержано полностью. Ничего не изменено."}
        self.notice(messages.get(result,messages["invalid"]))
        return True

    def _prepared_visibility(self):
        # Existing window signal fires synchronously on hide/minimise.
        # Ordinary voice/mic-off behavior remains unchanged.
        with self._state_lock:
            hidden=not self.ui.window.isVisible() or self.ui.window.isMinimized()
            if hidden:self._delivery_pending=None
            if isinstance(self.turn,PendingPrepared) and hidden:
                self.cancel()

    def _queue_preparing_question(self, raw):
        # No voiced/ambient, visual, document, plan or action queue. Called
        # only after ordinary chat classification and before generic busy gate.
        if (self.turn is not None or self.pending or self.running or self.speaking or
                getattr(self,"_reference_pending",None) is not None or
                not self.ui.window.isVisible() or self.ui.window.isMinimized() or
                self.ui._shutting_down or not self.ui.act["can_ask_qwen"]()):
            return False
        guide=self.ui.window_guide
        if getattr(guide,"listening",False):return False
        receipt,status=self.session.queue_after_prepare(raw,preferences=self.prefs.copy(),typed=True)
        if receipt is None:
            if status=="not_preparing":
                self.notice("Подготовка изменилась. Повторите отправку.")
            else:self.notice(_status_text(status))
            return False
        # Rotate only GUI response ownership. Calling session.cancel() here
        # would abort the user's explicitly requested model preparation.
        previous=self.token;previous.set();self.token=threading.Event()
        publish=getattr(self.ui,"act",{}).get("publish_voice_dialog")
        if callable(publish):publish(self,self.token,previous)
        self.row=None;self.follow=self.deadline=0;self.steps=();self.spoken=False
        self.turn=receipt
        self.ui.chat_log=(self.ui.chat_log+[("user",DialogText(raw))])[-4:]
        self.ui.chat.set_messages(self.ui.chat_log);self.ui.chat.scroll_to_bottom()
        self.timer.start(140);self.refresh()
        return True

    def send(self,text,*,spoken=False):
        with self._state_lock:
            return self._send(text,spoken=spoken)

    def _send(self,text,*,spoken=False):
        if identity.stop_text(text) in identity.STOP:
            self.ui.stop_home()
            return True
        if self.running and getattr(self,"control",None) is not None:
            raw=identity.current.split(text)
            return self._steer(parse_steering(text if raw is None else raw))
        kind,raw=self.classify(text)
        if kind=="chat" and identity.stop_text(raw) in identity.STOP:
            self.ui.stop_home()
            return True
        if kind=="core":
            self.cancel()
            return None
        if kind=="live_task_status":
            from . import task_cancel
            if not task_cancel.admitted():return False
            token=self.token;generation=task_cancel.generation()
            self.ui.say("jarvis",DialogText("Сейчас нет выполняющегося подтверждённого плана."),
                        guard=lambda:self.token is token and not token.is_set() and not self.running
                        and not self.ui._shutting_down and task_cancel.current(generation))
            return True
        if kind=="latency_status":
            from . import assistant_policy,task_cancel
            if (self.pending or "read" not in getattr(self,"plan_scopes",assistant_policy.ALL_SCOPES)
                    or not self.ui.act["can_ask_qwen"]() or self.running or self.session.busy):
                self.notice("Замеры отклика недоступны до завершения текущей задачи или при текущих разрешениях.")
                return False
            if not task_cancel.admitted() or not performance.latency_status_intent(raw):return False
            token=self.token;generation=task_cancel.generation()
            answer=performance.latency_status_answer()
            if (token is not self.token or token.is_set() or not task_cancel.current(generation)
                    or not task_cancel.admitted() or self.ui._shutting_down or self.ui.off):return False
            # RAM-only metric snapshot, no inference, model history, TTS, IO or
            # cancellation of a warm model. Do not log the answer persistently.
            self.row=None
            self.ui.chat_log=(self.ui.chat_log+[("user",DialogText(raw))])[-4:]
            self.display(answer)
            return True
        if kind=="model_status":
            from . import assistant_policy,task_cancel
            if (self.pending or "read" not in getattr(self,"plan_scopes",assistant_policy.ALL_SCOPES)
                    or not self.ui.act["can_ask_qwen"]() or self.running or self.session.busy):
                self.notice("Сведения о модели недоступны при текущих разрешениях или занятой задаче. Ничего не запущено.")
                return False
            if not task_cancel.admitted() or not model_status_intent(raw):return False
            token=self.token;generation=task_cancel.generation();session=self.session
            status=session.applied_model_status()
            if (token is not self.token or token.is_set() or self.session is not session or not task_cancel.current(generation)
                    or not task_cancel.admitted() or self.ui._shutting_down or not session.model_status_current(status)):return False
            # Distinct RAM-only read, no cancel/restart of warm runtime, model
            # history, inference, TTS or provider request.
            self.row=None
            self.ui.chat_log=(self.ui.chat_log+[("user",DialogText(raw))])[-4:]
            self.display(status.message)
            return True
        if kind=="api_local_only" or (kind=="qwen_proposal" and getattr(self.session,"provider_mode","local")=="api"):
            self.notice(_status_text("api_local_only"))
            return False
        if kind=="youtube_tab_blocked":
            self.notice("Новая вкладка доступна только по прямой команде без другого ожидающего плана.")
            return False
        if kind=="project_blocked":
            self.notice("Исправление статуса доступно только прямой командой без другого ожидающего плана.")
            return False
        if kind=="mixed_blocked":
            self.notice("\u0421\u043e\u0441\u0442\u0430\u0432\u043d\u043e\u0439 \u043f\u043b\u0430\u043d \u0442\u0440\u0435\u0431\u0443\u0435\u0442 \u043f\u0440\u044f\u043c\u043e\u0439 \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u043e\u0439 \u043a\u043e\u043c\u0430\u043d\u0434\u044b \u0431\u0435\u0437 \u0434\u0440\u0443\u0433\u043e\u0433\u043e \u043e\u0436\u0438\u0434\u0430\u044e\u0449\u0435\u0433\u043e \u043f\u043b\u0430\u043d\u0430.")
            return False
        if kind in ("knowledge_blocked","semantic_pending"):
            self.notice("Сначала подтвердите план точной фразой «Выполни план» или отмените его словом «Стоп».")
            return False
        if not self.session.enabled and kind not in ("memory","knowledge","reference_knowledge","semantic","clock","math") and not (kind=="confirm" and self._semantic_pending is not None):
            if getattr(self.session,"provider_mode","local")=="api":
                self.notice(_status_text(self.session.state if self.session.state.startswith("api_") else "api_missing"))
            else:self.notice("Разрешите локальный ИИ в меню «ИИ».")
            return False
        if kind=="reference_knowledge" and self.session.busy and not self.running and self.ui.act["can_ask_qwen"]():
            # Explicit new reference interrupts text generation only; the
            # extracted answer is available without starting a second model.
            self.cancel()
            return self._show_reference(raw,generate=False)
        if (kind=="chat" and not spoken and self.session.busy and
                getattr(self.session,"provider_mode","local")=="local" and
                getattr(self.session,"preparing",lambda:False)()):
            return self._queue_preparing_question(raw)
        if not self.ui.act["can_ask_qwen"]() or self.running or self.session.busy:
            self.notice("Сначала завершите текущую команду или нажмите «Стоп».")
            return False
        if kind=="math":
            from . import assistant_policy
            from . import task_cancel
            if self.pending or "read" not in getattr(self,"plan_scopes",assistant_policy.ALL_SCOPES):
                self.notice("Арифметика недоступна при текущих разрешениях или ожидании подтверждения.")
                return False
            calc=math_intent.intent(raw)
            if calc is None or not task_cancel.admitted():return False
            generation=task_cancel.generation()
            result=math_intent.answer(calc)
            if not task_cancel.current(generation) or not task_cancel.admitted():return False
            self.cancel()
            if not task_cancel.current(generation) or not task_cancel.admitted():return False
            self.ui.chat_log=(self.ui.chat_log+[("user",DialogText(raw))])[-4:]
            self.ui.chat.set_messages(self.ui.chat_log)
            self.ui.chat.scroll_to_bottom()
            if not task_cancel.current(generation) or not task_cancel.admitted():return False
            self.respond(result,spoken,ordinary=True)
            return True
        if kind=="clock":
            # This ordinary factual read is never a model response or a plan
            # execution. Keep the AI read-scope and pending gates intact.
            from . import assistant_policy
            clock_kind=clock_intent.intent(raw)
            if self.pending or "read" not in getattr(self,"plan_scopes",assistant_policy.ALL_SCOPES):
                self.notice("Чтение системных часов недоступно при текущих разрешениях или ожидающем подтверждении.")
                return False
            if clock_kind is None:
                self.notice("Не удалось однозначно определить запрос к системным часам.")
                return False
            self.cancel()
            self.ui.chat_log=(self.ui.chat_log+[("user",DialogText(raw))])[-4:]
            self.ui.chat.set_messages(self.ui.chat_log)
            self.ui.chat.scroll_to_bottom()
            from .chat_recent import _ApprovedResponse,approved_response,generated_response
            result=clock_intent.answer(clock_kind)
            result=approved_response(raw,generated_response(result),private=False)
            self.respond(result if type(result) is _ApprovedResponse else str(result),spoken,ordinary=True)
            return True
        if kind=="confirm":
            if not self.pending or time.monotonic()>=self.deadline:
                self.cancel()
                self.notice("Нет действующего плана. Повторите запрос.")
                return True
            self.execute(spoken)
            return True
        if kind=="revise":
            corrected=router.revise(self.pending,raw) if time.monotonic()<self.deadline else ()
            self.cancel()
            if corrected:
                self.preview(corrected,spoken)
                return True
            if normalize(raw) in ("да","нет","ок","подтверждаю","выполни"):
                self.notice("План снят. Для запуска нужен точный ответ «Выполни план».")
                return True
            return self.send(text,spoken=spoken)
        if not raw:
            self.notice("Введите вопрос после «ИИ».")
            return False
        self.cancel()
        if kind=="knowledge":
            return self._show_knowledge(raw)
        if kind=="reference_knowledge":
            return self._show_reference(raw)
        if kind=="semantic":
            resolution=self.semantic_request(raw)
            if resolution is None or resolution.binding is None:
                self.notice(resolution.message if resolution else "Уточните приложение. Ничего не запущено.")
                return True
            binding=resolution.binding
            from . import assistant_policy
            if "windows" not in getattr(self,"plan_scopes",assistant_policy.ALL_SCOPES):
                self.notice("Весь план заблокирован настройками ИИ: Приложения и окна. Ничего не выполнялось.")
                return True
            window=semantic_open_probe(binding.argument)
            if window is None:
                self.notice(f"По псевдониму можно открыть только однозначно подтверждённое уже запущенное окно {binding.target}. Запустите приложение явно.")
                return True
            try:step=semantic_alias.step_for(binding,window)
            except ValueError:
                self.notice("Не удалось подтвердить точную команду. Ничего не запущено.")
                return True
            self._semantic_pending=binding
            self.preview((step,),spoken)
            return True
        if kind=="memory":
            try:
                req=preference_model.request(raw,general=self.selection!="commands" or bool(PREFIX.match(identity.current.strip(text))))
                data,message=preference_model.apply(self.prefs,req)
            except preference_model.PreferenceError:
                self.notice("Не сохранено. Допустимы только короткие несекретные предпочтения.")
                return True
            if self.save_options(self.profile,self.duration,data):
                self.respond(message,spoken)
            return True
        if kind in ("qwen_proposal","qwen_proposal_auto"):
            return self._queue_proposal(raw,spoken,explicit=(kind=="qwen_proposal"))
        steps=()
        if kind in ("plan","reference"):
            if kind=="reference":
                if router.TRAILER.fullmatch(normalize(raw)):
                    steps=router.reference(raw,self.items if time.monotonic()<self.items_until else {})
                else:
                    # No guessed last_app or free-text history can admit actions.
                    steps=()
            else:steps=literal_steps(raw)
            if not steps:
                if kind=="plan":
                    from .core.qwen_proposal import compile_proposal
                    from .core.qwen_multigraph import review_steps
                    if compile_proposal(raw) is not None or review_steps(raw):
                        return self._queue_proposal(raw,spoken)
                hint=None
                if kind=="plan":
                    from . import native_single_intent
                    hint=native_single_intent.clarification(raw)
                self.respond(hint or "Не удалось однозначно определить все шаги. Уточните цель или разделите запрос. Ничего не запущено.",spoken)
                return True
            # Every step was matched against literal user spans and strict allowlist.
            # The model is not needed to classify the same known operations again.
            # Preserve the ordinary chat transcript of the submitted request.
            if kind=="plan":
                self.ui.chat_log=(self.ui.chat_log+[("user",DialogText(raw))])[-4:]
                self.ui.chat.set_messages(self.ui.chat_log)
                self.ui.chat.scroll_to_bottom()
            self.preview(steps,spoken,literal=(kind=="plan"))
            return True
        api_mode=getattr(self.session,"provider_mode","local")=="api"
        prefs=None if api_mode else self.prefs.copy()
        guide=self.ui.window_guide
        if (not api_mode and not steps and getattr(guide,"read",False) is True and guide.listening
                and guide.snapshot and "окн" in normalize(raw)):
            prefs["Доступные кнопки"]=[t.label for t in guide.snapshot.targets]
        from . import automatic_memory as auto
        stamp=auto.ticket()
        note=auto.filtered(raw,prefs) if not steps and not api_mode and kind=="chat" else None
        turn,status=self.session.submit(raw,planning=bool(steps),stream=not steps and not api_mode,preferences=prefs)
        if not turn:
            self.notice(_status_text(status))
            return False
        guide.stop()
        if note:
            token=self.token
            def conflict(message):
                def deliver():
                    if (self.token is token and not token.is_set() and stamp==auto.ticket()
                            and not self.ui._shutting_down):
                        self.notice(message)
                self.ui.post(deliver)
            auto.submit(note,stamp,conflict=conflict)
        self.turn,self.steps,self.spoken=turn,steps,spoken
        self.ui.chat_log=(self.ui.chat_log+[("user",DialogText(raw))])[-4:]
        self.ui.chat.set_messages(self.ui.chat_log)
        self.ui.chat.scroll_to_bottom()
        self.timer.start(140)
        self.refresh()
        return True

    def _queue_proposal(self,raw,spoken,*,explicit=False):
        if explicit and getattr(self.session,"provider_mode","local")=="api":
            self.notice(_status_text("api_local_only"))
            return False
        # Freefall-inspired slow lane: no partially streamed model command is
        # executed. The host compiles candidates and revalidates after inference.
        from .core.qwen_proposal import compile_proposal,suggested_steps
        from .core.assistant_plan import validated_graph
        # The pre-existing whole-plan label validator is also reachable when
        # the user specifically asks Qwen to preview a known multi-step graph.
        # Normal exact commands never pay this model latency.
        from .core.qwen_multigraph import review_steps
        graph=review_steps(raw)
        if len(graph)>1 and validated_graph(graph):
            if not explicit:
                return self._preview_grounded(raw,graph,spoken)
            turn,status=self.session.submit(raw,planning=True,stream=False)
            return self._queue_model_turn(raw,spoken,turn,status,graph)
        spec=compile_proposal(raw,explicit=explicit)
        if spec is None:
            self.respond("Не удалось однозначно выделить блок действия. Уточни задачу. Ничего не выполнено.",spoken)
            return True
        # If the host independently grounded the entire single-step request,
        # cold-starting a model merely to echo that candidate adds latency.
        # The same strict graph and explicit preview/confirmation remain.
        if not explicit and len(spec.candidates)==1:
            steps=suggested_steps(raw,spec.candidates[0].command)
            if validated_graph(steps):return self._preview_grounded(raw,steps,spoken)
        turn,status=self.session.submit_proposal(raw,explicit=explicit)
        return self._queue_model_turn(raw,spoken,turn,status,())

    def _preview_grounded(self,raw,steps,spoken):
        self.ui.window_guide.stop()
        self.ui.chat_log=(self.ui.chat_log+[("user",DialogText(raw))])[-4:]
        self.ui.chat.set_messages(self.ui.chat_log)
        self.ui.chat.scroll_to_bottom()
        self.preview(steps,spoken,literal=False)
        return True

    def _queue_model_turn(self,raw,spoken,turn,status,steps):
        if not turn:
            self.notice(_status_text(status))
            return False
        self.ui.window_guide.stop()
        self.turn,self.steps,self.spoken=turn,steps,spoken
        self.ui.chat_log=(self.ui.chat_log+[("user",DialogText(raw))])[-4:]
        self.ui.chat.set_messages(self.ui.chat_log)
        self.ui.chat.scroll_to_bottom()
        self.timer.start(140)
        self.refresh()
        return True

    def display(self,text):
        if self.ui._shutting_down:return
        # Repeated identical task/status text needs no reconstruction or reflow.
        if self.row is not None and self.row==text and any(msg is self.row for _,msg in self.ui.chat_log):return
        rows=[(role,msg) for role,msg in self.ui.chat_log if msg is not self.row]
        self.row=DialogText(text)
        self.ui.chat_log=(rows+[("jarvis",self.row)])[-4:]
        self.ui.chat.set_messages(self.ui.chat_log)
        self.ui.chat.scroll_to_bottom()

    def respond(self,text,spoken,*,follow=False,ordinary=False):
        self.display(text)
        self._after_display(text,spoken,self.token,follow=follow,ordinary=ordinary)

    def _ordinary_after_display(self,text,spoken,token,*,follow=False,guard=None,private=False):
        """One exact ready clip or immediate guarded UI bubble; never live TTS.

        All ordinary final model responses use this path. Privacy-uncertain
        final replies are chat-only. Explicit guidance/read/confirmation routes
        retain their separate existing voice behavior. The row stays unmodified.
        """
        from . import task_cancel
        from .chat_recent import _ApprovedResponse
        from .privacy_metadata import is_private_response
        restricted=(private is True or type(text) not in (str,_ApprovedResponse)
                    or is_private_response(text))
        generation=task_cancel.generation()
        row=self.row
        def live():
            try:
                rows=self.ui.chat_log
                return bool(token is self.token and not token.is_set()
                            and task_cancel.current(generation) and task_cancel.admitted()
                            and not self.ui._shutting_down and row is not None
                            and self.row is row and rows and rows[-1][0]=="jarvis"
                            and rows[-1][1] is row and row==text
                            and (guard is None or guard()))
            except Exception:
                return False
        if not live():return
        def publish_bubble(*,background_only=False):
            if restricted or not live():return
            bubble=getattr(self.ui,"show_reply_bubble",None)
            if callable(bubble):
                try:bubble(text,guard=live,generation=generation,
                            external=type(text) is _ApprovedResponse,external_notice=True,
                            ordinary_external=True,background_only=background_only)
                except Exception:pass
        def finish(missing):
            with self._state_lock:
                if not live():return
                self.speaking=False
                if missing:publish_bubble()
                if follow and spoken and self.duration and not self.ui.off:
                    self.follow=time.monotonic()+self.duration
                if self.pending:self.deadline=time.monotonic()+60
                self.refresh()
        if restricted:
            finish(False)
            return
        prepare=self.ui.act.get("prepare_recorded_reply")
        play=self.ui.act.get("play_prepared_reply")
        ready=None
        if spoken and callable(prepare) and callable(play):
            try:ready=prepare(text,private=False)
            except Exception:ready=None
        if not live():return
        if ready is None:
            finish(True)
            return
        # Ready audio and the background transcript are complementary.
        # In the full main window the existing ready-clip-only behavior remains.
        publish_bubble(background_only=True)
        self.speaking=True
        self.timer.start(140)
        def worker():
            result=False
            try:
                if live():result=play(ready,request=token) is True
            except Exception:pass
            finally:
                self.ui.post(lambda:finish(not result))
        try:threading.Thread(target=worker,daemon=True,name="AssistantReadySpeech").start()
        except Exception:
            # An uncertain start must not permit a late clip or retry.
            token.set()
            self.speaking=False
            self.refresh()
        else:self.refresh()

    def _ordinary_model_reply(self,turn,text):
        # Unknown/API/memory-derived final replies never get raw desktop text,
        # ready audio or live synthesis; only a separate exact explicit read
        # request is eligible to retain the existing live voice path.
        try:
            from .privacy_metadata import is_private_response,private_response_command
            from .action_center import history_command_text
            raw=getattr(turn,"text",None)
            profile=getattr(turn,"profile",None)
            if (type(text) is not str or is_private_response(text) or type(raw) is not str
                    or not raw or len(raw)>32768 or type(profile) is not dict
                    or getattr(turn,"provider",None)!="local"
                    or getattr(turn,"used_memory",False) is not False
                    or getattr(turn,"is_visual",False) is not False
                    or any(k in profile for k in ("_plan","_reference","_proposal"))):
                return "private"
            if history_command_text(raw)[1] or private_response_command(raw):
                return "private"
            # Explicit action prefix or direct request to speak aloud; merely
            # discussing these words inside a general question is not enough.
            if re.match(r"^(?:(?:пожалуйста|джарвис|jarvis)\s*,?\s+)*(?:прочитай|прочти|озвучь|зачитай|скажи\s+вслух|ответь\s+голосом)\b",raw.strip(),re.I):
                return "explicit"
            return "ordinary"
        except Exception:
            return "private"

    def _after_display(self,text,spoken,token,*,follow=False,guard=None,ordinary=False,private=False):
        if guard is not None and not guard():return
        if ordinary is True:
            self._ordinary_after_display(text,spoken,token,follow=follow,guard=guard,private=private)
            return
        def done():
            with self._state_lock:
                if token is not self.token or token.is_set():return
                self.speaking=False
                if follow and spoken and self.duration and not self.ui.off and (guard is None or guard()):
                    self.follow=time.monotonic()+self.duration
                if self.pending:self.deadline=time.monotonic()+60
                self.refresh()
        if spoken and self.ui.act.get("speak_assistant"):
            self.speaking=True
            self.timer.start(140)
            def worker():
                try:
                    # A queued memory-derived voice job can outlive its
                    # opt-in epoch. No speech admission after revocation.
                    if guard is None or (token is self.token and not token.is_set() and guard()):
                        self.ui.act["speak_assistant"](text,token)
                except Exception:pass
                finally:self.ui.post(done)
            threading.Thread(target=worker,daemon=True,name="AssistantSpeech").start()
        else:done()
        self.refresh()

    def discard_model_delivery(self):
        # Visibility, mode changes, STOP and a later question revoke only this
        # uncommitted presentation. Never retain an undelivered answer in history.
        with self._state_lock:self._delivery_pending=None

    def _delivery_current(self,pending):
        from . import task_cancel
        token,turn,row,generation,deadline=pending
        return (token is self.token and not token.is_set() and not turn.cancel.is_set()
                and memory_turn_current(turn) and task_cancel.current(generation) and task_cancel.admitted()
                and time.monotonic()<deadline and self.row is row
                and any(author=="jarvis" and msg is row for author,msg in self.ui.chat_log)
                and not self.ui._shutting_down and self.ui.page=="home"
                and self.ui.window.isVisible() and not self.ui.window.isMinimized())

    def _legacy_presented(self,row):
        # Existing RoundedChat commits the exact QLabel synchronously. Hidden
        # fallback widgets are not presentation authority for native Home.
        try:
            chat=self.ui.chat
            if not chat.isVisible() or not chat._messages or chat._messages[-1]!=("jarvis",str(row)):return False
            body=chat._rows[-1][2]
            return body.isVisible() and body.text()==str(row)
        except (RuntimeError,AttributeError,IndexError):return False

    def confirm_model_presentation(self,row):
        # Called only by successful existing native chat population, or the
        # actual visible fallback after display. A one-shot exact row receipt.
        with self._state_lock:
            pending=self._delivery_pending
            if pending is None:return False
            if not self._delivery_current(pending):
                self._delivery_pending=None
                return False
            if pending[2] is not row:return False
            native=getattr(self.ui,"native_home",None)
            if native is not None and native.active:
                if not native.has_chat_presentation(row):return False
            elif not self._legacy_presented(row):return False
            # Consume before callback; delivered() revalidates exact session turn.
            self._delivery_pending=None
            self.session.delivered(pending[1])
            return True

    def _respond_model(self,turn,text,spoken,token,*,follow=False):
        from . import task_cancel
        generation=task_cancel.generation()
        memory_owned=getattr(turn,"used_memory",False) is True
        def memory_guard():
            return not memory_owned or self.session.valid(turn)
        if (token is not self.token or token.is_set() or turn.cancel.is_set()
                or self.ui._shutting_down or not task_cancel.admitted() or not memory_guard()):return False
        before_row=self.row;before_log=tuple(self.ui.chat_log)
        try:self.display(text)
        except Exception:
            # Rendering failure is not delivery. Restore only our own RAM
            # branch if still current; do not resurrect anything after STOP.
            self._delivery_pending=None
            if token is self.token and not token.is_set() and task_cancel.current(generation):
                self.row=before_row;self.ui.chat_log=list(before_log)
            return False
        # A synchronous display admitted just before memory revocation may
        # already have been visible. Remove only our exact newly displayed RAM
        # row when still owned; never restore or clear unrelated newer rows.
        if memory_owned and not memory_guard():
            self._delivery_pending=None
            row=self.row
            if (token is self.token and not token.is_set() and task_cancel.current(generation)
                    and not self.ui._shutting_down and row is not None and row is not before_row
                    and any(author=="jarvis" and msg is row for author,msg in self.ui.chat_log)):
                self.ui.chat_log=[(author,msg) for author,msg in self.ui.chat_log if msg is not row]
                self.row=None
                try:self.ui.chat.set_messages(self.ui.chat_log)
                except Exception:pass
            return False
        if (token is not self.token or token.is_set() or turn.cancel.is_set()
                or not task_cancel.current(generation) or self.ui._shutting_down):return False
        row=self.row
        if row is None or row is before_row or row!=text or not any(r=="jarvis" and m is row for r,m in self.ui.chat_log):
            return False
        pending=(token,turn,row,generation,time.monotonic()+2.)
        if self._delivery_current(pending):
            self._delivery_pending=pending
            self.confirm_model_presentation(row)
        # No forced native tick, additional paint, model or memory write
        # before a verified presentation. Preserve existing spoken behavior.
        if token is not self.token or token.is_set() or turn.cancel.is_set() or not task_cancel.current(generation) or not memory_guard():return False
        if memory_owned:self._after_display(text,spoken,token,follow=False,guard=memory_guard,
                                            ordinary=True,private=True)
        else:
            mode=self._ordinary_model_reply(turn,text)
            self._after_display(text,spoken,token,follow=follow,ordinary=mode!="explicit",
                                private=mode!="ordinary")
        return token is self.token and not token.is_set() and task_cancel.current(generation) and memory_guard()

    def _reconcile_cancelled_turn(self):
        # A backend may revoke its own exact model slot (e.g. provider
        # revision change) without invoking the GUI's ordinary STOP callback.
        turn=self.turn
        if type(turn) is not Turn or not turn.cancel.is_set():return
        self.turn=None
        reference=self._reference_pending
        own_reference=reference is not None and reference[0] is turn
        if own_reference:self._reference_pending=None
        if self.running or self.pending or self.speaking:return
        self._delivery_pending=None
        previous=self.token;previous.set();self.token=threading.Event()
        publish=getattr(self.ui,"act",{}).get("publish_voice_dialog")
        if callable(publish):publish(self,self.token,previous)
        self.steps=();self.spoken=False
        self.row=None
        if not self.ui._shutting_down:
            self.display("Дополнительный ответ модели отменён. Показанные источники не изменены."
                         if own_reference and any(m is reference[2] for _,m in self.ui.chat_log)
                         else "Ответ модели отменён. Можно отправить новый запрос.")

    def preview(self,steps,spoken,*,literal=False):
        from . import assistant_policy
        policy=getattr(self,"plan_policy",assistant_policy.CONFIRM)
        if policy==assistant_policy.OBSERVE:
            self.pending=None;self.deadline=0
            text=" · ".join(f"{i}. {step.label}" for i,step in enumerate(steps,1))
            binding=self._semantic_pending
            self._semantic_pending=None
            if binding is not None:text=f"Сохранённый псевдоним: «{binding.label}» → {binding.target}.\n"+text
            self.respond(text+"\nРежим наблюдения: план только показан. Ничего не выполнялось.",spoken)
            return
        allowed=getattr(self,"plan_scopes",assistant_policy.ALL_SCOPES)
        if not assistant_policy.allows(steps,allowed):
            self.pending=None;self.deadline=0;self._semantic_pending=None
            self.respond(assistant_policy.blocked_message(steps,allowed),spoken)
            return
        if literal is True and policy==assistant_policy.READS and assistant_policy.automatic(steps):
            self.pending=steps;self.deadline=time.monotonic()+60
            self.timer.start(140)
            self.execute(spoken,auto=True)
            return
        self.pending=steps
        self.deadline=time.monotonic()+60
        self.timer.start(140)
        text=" · ".join(f"{i}. {s.label}" for i,s in enumerate(steps,1))
        if self._semantic_pending is not None:
            binding=self._semantic_pending
            text=f"Сохранённый псевдоним: «{binding.label}» → {binding.target}.\n"+text
        self.respond(text+f"\nСкажите «{identity.current.display}, выполни план» или введите «Выполни план». Отмена — «Стоп».",spoken)

    def execute(self,spoken,*,auto=False):
        from . import assistant_policy
        steps=self.pending
        policy=getattr(self,"plan_policy",assistant_policy.CONFIRM)
        allowed=getattr(self,"plan_scopes",assistant_policy.ALL_SCOPES)
        if not assistant_policy.admit(policy,steps,auto,allowed):
            self.pending=None;self.deadline=0
            self._semantic_pending=None
            self.notice(assistant_policy.blocked_message(steps,allowed) if not assistant_policy.allows(steps,allowed) else "Политика планов ИИ не разрешает запуск. Ничего не выполнено.")
            return
        if self.token.is_set() or time.monotonic()>=self.deadline:
            self.cancel();self.notice("План отменён или истёк. Ничего не запущено.")
            return
        if steps and any(s.semantic_alias for s in steps):
            if not semantic_alias.still_current(self._semantic_pending,self.prefs,steps):
                self.cancel()
                self.notice("Псевдоним изменился или не подтверждён. Ничего не запущено.")
                return
            step=steps[0]
            if semantic_open_probe(step.arg)!=step.semantic_window:
                self.cancel()
                self.notice("Окно изменилось, закрыто или не подтверждено. Повторите запрос.")
                return
        if self.speaking:
            self.notice("Дождитесь окончания озвучивания плана.")
            return
        token=self.token
        try:control=TaskControl(steps,token)
        except ValueError:
            self.pending=None
            self._semantic_pending=None
            self.notice("План не прошёл проверку. Ничего не выполнено.")
            return
        self.pending=None
        self._semantic_pending=None
        self.running=True
        self.lines=()
        self.control=control
        publish=getattr(self.ui,"act",{}).get("publish_voice_dialog")
        if callable(publish):publish(self,token,token,control=control)
        from . import qt_task_stop, task_cancel
        stop=None
        if auto is False and len(steps)>1:
            stop=qt_task_stop.owner(self.ui)
            status=stop.begin(self,control,approved=True,admission=task_cancel.generation())
            self.display("План выполняется. Ctrl+Alt+J — остановить план." if status=="registered"
                         else "Ctrl+Alt+J недоступно для плана. Используйте кнопку СТОП.")
        self._steer_stamp=None
        self.refresh()
        def progress(index,lines):
            def apply():
                with self._state_lock:
                    if token is not self.token or token.is_set() or self.control is not control:return
                    view=control.snapshot()
                    self.progress=f"Шаг {index+1} из {len(steps)}"
                    self.lines=lines
                    if view.paused_requested:
                        self._steer_stamp=(view.revision,view.states)
                        self.display(view.summary())
                    else:self.display("\n".join((*lines,self.progress+" — "+view.steps[index].label)))
                    self.refresh()
            self.ui.post(apply)
        def finish(lines):
            if stop is not None:stop.finish(control)
            with self._state_lock:
                if token is not self.token or token.is_set() or self.control is not control:return
                view=control.finish_run()
                self.running=False
                self.control=None
                publish=getattr(self.ui,"act",{}).get("publish_voice_dialog")
                if callable(publish):publish(self,token,token)
                self.progress=""
                self.app_until=0
                # Never infer successful application state from display strings.
                # The typed controller records only verified actions.
                self.respond(view.summary() if view.reason or len(lines)<len(view.steps) else
                             "\n".join(lines) or "План не удалось запустить.",spoken)
        def worker():
            try:
                run=self.ui.act["run_assistant_plan"]
                lines=run(steps,token,progress,control,auto=True) if auto else run(steps,token,progress,control)
            except Exception:
                control.abort()
                lines=("План прерван. Проверьте уже выполненные шаги.",)
            self.ui.post(lambda:finish(lines))
        try:threading.Thread(target=worker,daemon=True,name="AssistantPlan").start()
        except Exception:
            # Even a start that threw after uncertain enqueue cannot execute.
            if stop is not None:stop.finish(control)
            control.stop()
            self._cancel()

    def poll(self):
        with self._state_lock:
            if self._delivery_pending is not None:
                if not self._delivery_current(self._delivery_pending):self._delivery_pending=None
                else:self.confirm_model_presentation(self._delivery_pending[2])
            if isinstance(self.turn,PendingPrepared) and not self.session.prepared_receipt_active(self.turn):
                self.turn=None;previous=self.token;previous.set();self.token=threading.Event()
                publish=getattr(self.ui,"act",{}).get("publish_voice_dialog")
                if callable(publish):publish(self,self.token,previous)
                self.notice("Ожидающий вопрос отменён. Повторите его после готовности модели.")
            control=getattr(self,"control",None)
            if self.running and control is not None:
                view=control.snapshot()
                stamp=(view.revision,view.states)
                if view.paused_requested and stamp!=self._steer_stamp:
                    self._steer_stamp=stamp
                    self.display(view.summary())
        # The validator runs outside the lock so a microphone stop never waits
        # for parsing. Recheck ownership before committing any result to Qt.
        with self._state_lock:
            token,steps,spoken=self.token,getattr(self,"steps",()),getattr(self,"spoken",False)
            # Stream chunks are transport data, not chat messages. Keep the
            # thinking/status badge responsive and render only one complete,
            # validated reply from take(); unfinished JSON never reaches Qt.
            result=self.session.take()
            if result is None:self._reconcile_cancelled_turn()
        if result:
            turn,status,reply=result
            proposal=turn.profile.get("_proposal") is True
            proposal_steps=()
            if status=="ok" and proposal:
                try:
                    from .core.qwen_proposal import suggested_steps
                    if reply.kind=="proposal":
                        proposal_steps=suggested_steps(turn.text,reply.text,explicit=turn.profile.get("_proposal_explicit") is True)
                        if not proposal_steps:status="mismatch"
                    elif reply.kind!="clarify":status="mismatch"
                except (TypeError,ValueError,AttributeError):
                    status="mismatch"
            if status=="ok" and steps and not proposal:
                try:
                    if reply.kind!="plan":raise ValueError
                    validate(steps,json.loads(reply.text))
                except (TypeError,ValueError):
                    status="mismatch"
            with self._state_lock:
                if token is not self.token or token.is_set() or self.ui._shutting_down or not self.session.valid(turn):return
                self.turn=None
                reference=self._reference_pending
                if reference is not None and reference[0] is turn:
                    self._reference_pending=None
                    if status=="ok" and getattr(reply,"kind",None) in ("answer","clarify"):
                        self._finish_reference(reference[1],reply,replace_row=reference[2])
                    self.refresh()
                    return
                if status=="mismatch":
                    self.respond("Шаги не совпали с запросом. Уточните команду. Ничего не запущено.",spoken)
                elif status!="ok":
                    self.respond(_status_text(status),spoken)
                elif proposal:
                    if proposal_steps:
                        # Nonliteral proposals ALWAYS use the confirmation path,
                        # including when the user enabled automatic literal reads.
                        self.preview(proposal_steps,spoken,literal=False)
                    else:
                        self.respond("Qwen не смог выбрать блок. Уточни задачу. Ничего не выполнено.",spoken)
                elif steps:
                    self.preview(steps,spoken)
                elif reply.kind in ("answer","clarify"):
                    if getattr(turn,"provider","local")=="api":
                        # External text is never a task suggestion, remembered
                        # context or source of numbered executable references.
                        self.chat_until=self.items_until=0
                        self.items={}
                        self._respond_model(turn,"Внешняя модель (текст; действия не выполнялись):\n"+reply.text,spoken,token,follow=False)
                    elif getattr(turn,"used_memory",False) is True:
                        # Memory-derived content deliberately never enters the
                        # model history. Likewise it cannot seed later numbered
                        # executable references or an unaddressed continuation.
                        self.chat_until=self.items_until=0
                        self.items={}
                        self._respond_model(turn,reply.text,spoken,token,follow=False)
                    else:
                        if self._respond_model(turn,reply.text,spoken,token,follow=True):
                            self.chat_until=time.monotonic()+300
                            self.items=router.numbered(reply.text)
                            self.items_until=self.chat_until
        if self.items and time.monotonic()>=self.items_until:self.items={}
        if self.pending and time.monotonic()>=self.deadline:
            self.cancel()
            self.notice("Время подтверждения истекло. План отменён.")
        self.refresh()
        if not self.busy and self.session.state!="ready" and not self.items:self.timer.stop()
        else:
            interval=140 if self.busy else 1000
            if self.timer.interval()!=interval:self.timer.setInterval(interval)

    def cancel(self):
        with self._state_lock:
            return self._cancel()

    def _cancel(self,*,replacement_token=None):
        # May run on the live microphone thread. Qt updates go through post().
        active=self.busy
        control=getattr(self,"control",None)
        stopped_view=control.stop() if self.running and control is not None else None
        stop=getattr(self.ui,"_stop_owner",None)
        if stop is not None and control is not None:stop.release.emit(control)
        self.control=None
        self._semantic_pending=None
        self._reference_pending=None
        self._delivery_pending=None
        self._steer_stamp=None
        previous=self.token;previous.set()
        self.token=replacement_token if replacement_token is not None else threading.Event()
        publish=getattr(self.ui,"act",{}).get("publish_voice_dialog")
        if callable(publish):publish(self,self.token,previous)
        self.session.cancel()
        row=self.row
        if row is not None and (self.pending or self.running or self.turn):
            text=(stopped_view.summary() if stopped_view is not None else
                  "\n".join((*self.lines,"Запрошена остановка. Проверьте текущий шаг.")) if self.running
                  else "План отменён." if self.pending else "Ответ остановлен.")
            def replace():
                if self.ui._shutting_down or not any(m is row for _,m in self.ui.chat_log):return
                self.ui.chat_log=[(r,DialogText(text) if m is row else m) for r,m in self.ui.chat_log]
                self.ui.chat.set_messages(self.ui.chat_log)
            self.ui.post(replace)
        self.turn=self.pending=self.row=None
        self.running=self.speaking=False
        self.follow=self.deadline=0
        self.progress=""
        if active:self.ui.post(self.refresh)
        return active

    def clear(self):
        self.cancel()
        from .core import task_memory
        task_memory.session.revoke()
        self._clear_knowledge()
        self.app_until=self.items_until=self.chat_until=0
        self.items={}
        self.last_app=""
        super().clear()

    def shutdown(self):
        self.cancel()
        from .core import task_memory
        task_memory.session.revoke()
        self._clear_knowledge()
        super().shutdown()
