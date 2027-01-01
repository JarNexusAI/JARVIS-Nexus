"""Explicit browser-extension opt-in UI. No automatic browser installation."""
from __future__ import annotations

import time,threading,re
from pathlib import Path
from . import task_cancel
from PySide6.QtCore import Qt,QTimer,Signal
from PySide6.QtWidgets import (
    QApplication,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QLineEdit,QComboBox,
    QSizePolicy,QMessageBox,
)

MODE_KEY="browser_extension_mode"
PAIR_SECONDS=180
_BROWSER_HELP={"edge":("Microsoft Edge","edge://extensions"),"chrome":("Google Chrome","chrome://extensions"),"opera_gx":("Opera GX","opera://extensions")}
_PREPARED_STATES=("prepared","existing","updated","alternate_prepared","alternate_existing")
_CODE_CHARS=frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")


def _pair_code_valid(code):
    return type(code) is str and len(code)==32 and all(ch in _CODE_CHARS for ch in code)


def _safe_version(value):
    return value if type(value) is str and 0<len(value)<=23 and re.fullmatch(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){1,3}",value) else None


def _caption(text,role="sectionCaption"):
    label=QLabel(text);label.setObjectName(role)
    label.setTextFormat(Qt.TextFormat.PlainText);label.setWordWrap(True)
    label.setMinimumWidth(0)
    return label


def _button(text,callback,role="pill"):
    b=QPushButton(text);b.setObjectName(role);b.setAccessibleName(text)
    b.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    b.setMinimumHeight(36);b.clicked.connect(callback)
    return b


class BrowserExtensionPanel(QWidget):
    """Bridge and settings functions are injectable; rendering never activates it."""
    install_result=Signal(object)
    native_consent_request=Signal(object)
    native_setup_result=Signal(object)

    def __init__(self, parent=None, *, bridge=None, read_option=None, write_option=None,
                 monotonic=None, extension_dir=None, installer=None, submit=None):
        super().__init__(parent)
        production_bridge=bridge is None
        if bridge is None:
            from . import browser_bridge as bridge
        if read_option is None or write_option is None:
            from . import voice
            read_option=read_option or voice.opt
            write_option=write_option or voice.setopt
        self.bridge=bridge;self.read_option=read_option;self.write_option=write_option
        self.native_service=None;self._native_starting=False;self._native_ticket=None;self._native_cancel=None
        if production_bridge:
            try:
                from .native_pairing_service import get_service
                self.native_service=get_service()
            except Exception:pass
        self.native_consent_request.connect(self._show_native_consent,Qt.ConnectionType.QueuedConnection)
        self.native_setup_result.connect(self._native_setup_done,Qt.ConnectionType.QueuedConnection)
        self.monotonic=monotonic or time.monotonic
        self.extension_dir=Path(extension_dir) if extension_dir else Path(__file__).resolve().parents[1]/"assets"/"browser_extension"
        self._deadline=0.0;self._notice="";self._installing=False;self._install_pair_code=None
        self.install_result.connect(self._installed,Qt.ConnectionType.QueuedConnection)
        self.installer=installer;self.submit=submit or (lambda job:threading.Thread(target=job,daemon=True).start())
        self.install_folder=None;self._install_pairing_allowed=False
        self._prepared_alternate=False;self._prepared_version=None;self._path_invalid=False
        self._install_ticket=None;self._install_generation=None
        self.setObjectName("profileField");self.setMinimumWidth(0)
        box=QVBoxLayout(self);box.setContentsMargins(0,8,0,0);box.setSpacing(7)
        box.addWidget(_caption("Расширение браузера","sectionTitle"))
        box.addWidget(_caption("Для Chrome, Edge и Opera GX используйте расширение из комплекта JARVIS. Подключите его к нужному окну браузера."))
        self.status=_caption("");self.status.setAccessibleName("Состояние расширения браузера")
        box.addWidget(self.status)
        self.prepared_status=_caption("");self.prepared_status.setAccessibleName("Последняя подготовка файлов расширения")
        self.prepared_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.prepared_status.hide();box.addWidget(self.prepared_status)
        self.notice=_caption("");self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse);self.notice.hide();box.addWidget(self.notice)
        self.browser_choice=QComboBox();self.browser_choice.setAccessibleName("Браузер для установки")
        self.browser_choice.addItem("Microsoft Edge","edge");self.browser_choice.addItem("Google Chrome","chrome");self.browser_choice.addItem("Opera GX","opera_gx")
        try:
            preferred=self.read_option("browser",None)
            if preferred in ("Google Chrome","Chrome") or (not preferred and self.read_option("browser_extension_last_browser",None)=="chrome"):
                self.browser_choice.setCurrentIndex(1)
            elif preferred=="Opera GX" or (not preferred and self.read_option("browser_extension_last_browser",None)=="opera_gx"):
                self.browser_choice.setCurrentIndex(2)
        except Exception:pass
        self.install_consent=_caption('Нажимая «Установить / обновить», вы разрешаете JARVIS открыть страницу расширений, включить режим разработчика и загрузить проверенную папку. Перед обновлением закройте Edge, Chrome и Opera GX; старые файлы сохраняются в резервной копии. Если браузер открыт, готовится отдельная папка. Существующую карточку JARVIS не удаляет, не отключает и не загружает повторно. Разрешения и подключение в расширении подтверждаете лично.')
        box.addWidget(self.install_consent)
        self.install_button=_button("\u0423\u0441\u0442\u0430\u043d\u043e\u0432\u0438\u0442\u044c / \u043e\u0431\u043d\u043e\u0432\u0438\u0442\u044c",self.install_extension,"accent")
        install_row=QHBoxLayout();install_row.addWidget(self.browser_choice,1);install_row.addWidget(self.install_button,1)
        box.addLayout(install_row)
        self.install_button.setToolTip(self.install_consent.text())
        self.browser_choice.setToolTip("Выбор относится к установке, а не к привязанному окну. Сохраняется после подготовки проверенных файлов. Основной браузер из настроек имеет приоритет; иначе используется сохранённый выбор, а без него — браузер по умолчанию Windows.")
        self.connect_button=_button("Подключить расширение",self.connect_extension,"accent")
        self.disconnect_button=_button("Отключить",self.disconnect_extension)
        buttons=QHBoxLayout();buttons.setSpacing(6)
        buttons.addWidget(self.connect_button,1);buttons.addWidget(self.disconnect_button,1)
        box.addLayout(buttons)
        self.legacy_pair_button=_button("Подключить по коду (резерв)",self.connect_legacy)
        if self.native_service is not None:box.addWidget(self.legacy_pair_button)
        else:self.legacy_pair_button.hide()
        self.pair_host=QWidget();pairs=QVBoxLayout(self.pair_host);pairs.setContentsMargins(0,0,0,0);pairs.setSpacing(6)
        pairs.addWidget(_caption("В нужном обычном окне браузера откройте вкладку, которой хотите управлять, затем значок JARVIS. Введите код и лично нажмите «Подключить JARVIS» в расширении. Код действует 3 минуты."))
        self.code=QLineEdit();self.code.setReadOnly(True);self.code.setAccessibleName("Одноразовый код подключения")
        self.code.setMinimumWidth(0);self.code.setMinimumHeight(34)
        row=QHBoxLayout();row.setSpacing(6);row.addWidget(self.code,1)
        self.copy_button=_button("Копировать код",self.copy_code);row.addWidget(self.copy_button,0)
        pairs.addLayout(row);self.countdown=_caption("");pairs.addWidget(self.countdown)
        box.addWidget(self.pair_host);self.pair_host.hide()
        self.help_button=_button("Как установить расширение",self.toggle_help)
        box.addWidget(self.help_button)
        self.help_host=QWidget();details=QVBoxLayout(self.help_host)
        details.setContentsMargins(0,0,0,0);details.setSpacing(5)
        self.manager_hint=_caption("");self.manager_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        details.addWidget(self.manager_hint)
        self.browser_choice.currentIndexChanged.connect(self._refresh_manager_hint)
        self._refresh_manager_hint()
        details.addWidget(_caption("2. Только если карточки JARVIS ещё нет: при согласии включите режим разработчика и нажмите «Загрузить распакованное расширение»."))
        details.addWidget(_caption("3. В открывшемся диалоге для новой карточки выберите указанную проверенную папку JARVIS:"))
        self.path_text=QLineEdit(str(self.extension_dir));self.path_text.setReadOnly(True)
        self.path_text.setAccessibleName("Папка расширения JARVIS");self.path_text.setMinimumWidth(0)
        details.addWidget(self.path_text)
        self.copy_path_button=_button("Копировать путь",self.copy_install_path)
        details.addWidget(self.copy_path_button)
        details.addWidget(_caption("4. В нужном обычном окне и вкладке откройте значок JARVIS, введите код и подтвердите лично. Если кода нет или он истёк, нажмите «Подключить расширение»."))
        details.addWidget(_caption("JARVIS попробует выполнить установку через обычный интерфейс браузера. Если браузер требует разрешения или контроль недоступен, завершите шаг вручную."))
        box.addWidget(self.help_host);self.help_host.hide();box.addStretch(1)
        self.poll=QTimer(self);self.poll.setInterval(1000);self.poll.timeout.connect(self.refresh)
        self.refresh()

    def _refresh_manager_hint(self,*_):
        browser,address=_BROWSER_HELP.get(self.browser_choice.currentData(),("выбранном браузере",None))
        self.manager_hint.setText("1. В "+browser+" вручную откройте "+(address or "страницу расширений")+". Если карточка JARVIS уже есть, не загружайте её повторно.")

    def _remember_prepared(self,result,chosen):
        # This is only a summary of the last verified filesystem preparation.
        # Neither a folder nor a manager result attests the active extension.
        state=result.get("package_state")
        if state not in _PREPARED_STATES:return
        if chosen not in _BROWSER_HELP:
            chosen=next((key for key,(_,url) in _BROWSER_HELP.items() if result.get("manager_url")==url),None)
        version=_safe_version(result.get("prepared_version"))
        text="Последняя подготовка: "+(_BROWSER_HELP[chosen][0]+" · " if chosen in _BROWSER_HELP else "")+("проверенные файлы "+version if version else "файлы; версия не сообщена")+". Это не подтверждение активной копии."
        if result.get("reload_required") is True:
            text+=" Обновите существующую карточку JARVIS в менеджере расширений; не загружайте дубликат."
        elif state in ("alternate_prepared","alternate_existing") or result.get("stable_preserved") is True:
            text+=" Отдельная папка, старая не изменена."
            if result.get("assist_stage")=="duplicate":
                text+=" Карточка уже есть: закройте Edge, Chrome и Opera GX обычным способом, повторите «Установить / обновить», затем обновите существующую карточку через интерфейс браузера. Не загружайте дубликат."
            else:
                text+=" Если карточка уже есть, закройте Edge, Chrome и Opera GX обычным способом и повторите обновление; не загружайте дубликат. Если карточки нет, используйте указанную папку."
        elif result.get("assist_stage")=="duplicate" or state=="updated":
            text+=" Обновите существующую карточку в браузере, не загружая дубликат."
        else:
            text+=" Если карточки нет, загрузите указанную папку; если она есть, проверьте и обновите её через браузер."
        text+=" Разрешения подтверждаете лично. Откройте расширение и проверьте связь. При новой привязке нажмите «Подключить браузер». Код — резервный способ."
        self.prepared_status.setText(text);self.prepared_status.show()

    def _prepared_proof(self,result):
        from .browser_extension_install import verified_prepared
        state=result.get("package_state")
        alternate=state in ("alternate_prepared","alternate_existing")
        if (state not in _PREPARED_STATES or type(result.get("stable_preserved")) is not bool
                or result["stable_preserved"] is not alternate):
            return None
        version=verified_prepared(self.extension_dir,result.get("folder"),alternate=alternate)
        return version if version is not None and result.get("prepared_version")==version else None

    def _install_current(self):
        return type(self._install_generation) is int and task_cancel.current(self._install_generation)

    def _revoke_install_code(self):
        code=self._install_pair_code
        if not code:return False
        try:revoked=self.bridge.cancel_install_pairing(code,revoke_peer=True) is True
        except Exception:revoked=False
        self._clear_code()
        return revoked

    def _stop_install_pairing(self,*,may_have_committed=False):
        revoked=self._revoke_install_code()
        text="Автоматическое подключение остановлено."
        if not revoked:text+=" Отмена кода не подтверждена; проверьте состояние соединения."
        if may_have_committed:text+=" Настройка режима могла уже сохраниться. Проверьте её; автоматически не изменяю."
        else:text+=" Прямой режим этим кодом не включался."
        self._message(text)

    def _invalid_prepared(self):
        self.install_folder=None;self._prepared_version=None;self._prepared_alternate=False
        self._path_invalid=True
        self.path_text.clear();self.copy_path_button.setEnabled(False)
        self.prepared_status.setText("Текущие файлы расширения не подтверждены.");self.prepared_status.show()
        code=self._install_pair_code
        if code:
            # Only the exact code/session of this automatic setup. A manual
            # or superseding peer is never disconnected or reconfigured.
            revoked=self._revoke_install_code()
            ending=(" Код этой установки отменён." if revoked else " Не удалось подтвердить отмену кода этой установки. Проверьте состояние подключения.")
            ending+=" Прямой режим этим кодом не включался."
        else:ending=" Код автоматически не выдан."
        self._message("Не удалось подтвердить текущие файлы расширения после подготовки. Страница расширений могла уже открыться. Не загружайте прежнюю папку; повторите установку после проверки файлов."+ending)

    def copy_install_path(self):
        # Only on explicit click; last preparation is historical, not proof
        # of this folder now. No clipboard write if the exact path is stale.
        from .browser_extension_install import package_version,verified_prepared
        if self._path_invalid:return
        if self.install_folder is not None:
            version=verified_prepared(self.extension_dir,self.install_folder,alternate=self._prepared_alternate)
            if version is None or version!=self._prepared_version:
                self._invalid_prepared();return
            folder=self.install_folder
        else:
            if package_version(self.extension_dir) is None:
                self._invalid_prepared();return
            folder=self.extension_dir
        QApplication.clipboard().setText(str(folder))
        self._message("Путь скопирован. Загружайте его только если карточки JARVIS ещё нет.")

    def install_extension(self):
        if self._installing or self._install_pair_code or self._native_starting:return
        self._cancel_native_setup()
        ticket=object();self._install_ticket=ticket
        self._install_generation=task_cancel.generation()
        self._installing=True;self._install_pairing_allowed=True;self.install_button.setEnabled(False);self.browser_choice.setEnabled(False);self.connect_button.setEnabled(False)
        kind=self.browser_choice.currentData()
        self._selected_install_browser=kind if kind in _BROWSER_HELP else None
        self._message("Проверяю браузер и файлы расширения…")
        def job():
            try:
                install=self.installer
                if install is None:
                    from .browser_extension_install import assist_install as install
                result=install(kind,self.extension_dir,consent=True)
                self.install_result.emit((ticket,result))
            except Exception as exc:
                stage=getattr(exc,"stage","unknown")
                self.install_result.emit((ticket,{"error":stage}))
        try:self.submit(job)
        except Exception:self._installed((ticket,None))

    def _installed(self,envelope):
        if (type(envelope) is not tuple or len(envelope)!=2
                or self._install_ticket is None or envelope[0] is not self._install_ticket):
            return
        ticket,result=envelope;self._install_ticket=None
        chosen=getattr(self,"_selected_install_browser",None);self._selected_install_browser=None
        pair_allowed=self._install_pairing_allowed and self._install_current();self._install_pairing_allowed=False
        self._installing=False;self.install_button.setEnabled(True);self.browser_choice.setEnabled(True);self.refresh()
        if not isinstance(result,dict) or not result.get("folder"):
            stage=result.get("error") if isinstance(result,dict) else "unknown"
            errors={
                "browser_running_update":"Обновление ожидает закрытия Edge, Chrome и Opera GX, включая фоновые окна. Старые файлы не заменены. Закройте браузеры обычным способом, затем снова нажмите «Установить / обновить». Ничего принудительно не закрываю.",
                "update_recovery_needed":"\u041e\u0431\u043d\u043e\u0432\u043b\u0435\u043d\u0438\u0435 \u043d\u0435 \u0437\u0430\u0432\u0435\u0440\u0448\u0435\u043d\u043e. \u0420\u0435\u0437\u0435\u0440\u0432\u043d\u0430\u044f \u043a\u043e\u043f\u0438\u044f \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0430; \u043d\u0435 \u0443\u0434\u0430\u043b\u044f\u0439\u0442\u0435 \u0438 \u043d\u0435 \u0437\u0430\u043c\u0435\u043d\u044f\u0439\u0442\u0435 \u043f\u0430\u043f\u043a\u0438 \u0434\u043e \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0438.",
                "unsupported_browser":"Выберите Microsoft Edge, Google Chrome или Opera GX.",
                "browser_discovery":"Не удалось получить список установленных браузеров.",
                "browser_missing":"Выбранный браузер не найден. Выберите установленный Edge, Chrome или Opera GX.",
                "browser_path":"Не найден корректный исполняемый файл выбранного браузера.",
                "browser_signature":"Windows не подтвердила цифровую подпись издателя браузера. Запуск остановлен.",
                "package_integrity":"Файлы расширения в поставке JARVIS отсутствуют или не прошли проверку.",
                "folder_unavailable":"Локальная папка пользователя недоступна.",
                "folder_conflict":"В папке расширения обнаружены другие файлы. JARVIS не заменяет их автоматически.",
                "alternate_folder_conflict":"Отдельная папка версии занята неподтверждёнными файлами. Ничего не заменено; проверьте папку вручную.",
                "desktop_unavailable":"\u041d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d \u0430\u043a\u0442\u0438\u0432\u043d\u044b\u0439 \u0440\u0430\u0431\u043e\u0447\u0438\u0439 \u0441\u0442\u043e\u043b Windows. \u041e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 JARVIS \u043e\u0431\u044b\u0447\u043d\u044b\u043c \u0441\u043f\u043e\u0441\u043e\u0431\u043e\u043c \u0432 \u0441\u0432\u043e\u0451\u043c \u043e\u043a\u043d\u0435 \u0438 \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435. \u0411\u0440\u0430\u0443\u0437\u0435\u0440 \u043d\u0435 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u043b\u0441\u044f.",
                "assist_helper_integrity":"\u041f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u043a\u043e\u043c\u043f\u043e\u043d\u0435\u043d\u0442\u0430 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0438 \u043d\u0435 \u043f\u0440\u043e\u0439\u0434\u0435\u043d\u0430. \u041d\u0435 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0439\u0442\u0435 \u0435\u0433\u043e; \u043f\u0435\u0440\u0435\u0443\u0441\u0442\u0430\u043d\u043e\u0432\u0438\u0442\u0435 JARVIS.",
                "folder_write":"Не удалось создать или записать проверенную папку расширения. Проверьте права доступа.",
            }
            if stage in ("prepared_integrity","package_integrity"):
                self._invalid_prepared()
                if stage=="package_integrity":self._message(errors[stage])
                return
            self._message(errors.get(stage,"Установка не выполнена. Внутренняя ошибка запуска установщика."))
            return
        version=self._prepared_proof(result)
        if version is None:
            self._invalid_prepared();return
        self._prepared_version=version
        self._prepared_alternate=result["stable_preserved"]
        self._path_invalid=False;self.copy_path_button.setEnabled(True)
        if chosen in _BROWSER_HELP and result.get("package_state") in _PREPARED_STATES:
            try:self.write_option("browser_extension_last_browser",chosen)
            except Exception:pass
        self.install_folder=result["folder"];self.path_text.setText(self.install_folder)
        self._remember_prepared(result,chosen)
        self.help_host.show();self.help_button.setText("Скрыть инструкцию");self.help_button.setAccessibleName("Скрыть инструкцию")
        state=result.get("assist_status")
        if result.get("reload_required") is True:
            status="\u0424\u0430\u0439\u043b\u044b \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u044f \u043e\u0431\u043d\u043e\u0432\u043b\u0435\u043d\u044b \u043f\u043e \u0441\u0442\u0430\u0440\u043e\u043c\u0443 \u043f\u0443\u0442\u0438. \u0412 \u0431\u0440\u0430\u0443\u0437\u0435\u0440\u0435 \u043f\u0435\u0440\u0435\u0437\u0430\u0433\u0440\u0443\u0437\u0438\u0442\u0435 \u0443\u0436\u0435 \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u043d\u0443\u044e \u043a\u0430\u0440\u0442\u043e\u0447\u043a\u0443 JARVIS, \u043d\u0435 \u0434\u043e\u0431\u0430\u0432\u043b\u044f\u044f \u043d\u043e\u0432\u0443\u044e."
        elif result.get("loaded") is True and result.get("needs_manual") is False and state=="loaded":
            status="Браузер сообщил о загрузке карточки, но активная версия и путь ещё не подтверждены. Подключите расширение JARVIS."
        elif state=="permission_required":
            status="Браузер ожидает вашего подтверждения разрешений. Проверьте запрос и подтвердите лично, если согласны. После загрузки подключите расширение."
        else:
            status="\u0424\u0430\u0439\u043b\u044b \u0433\u043e\u0442\u043e\u0432\u044b."
            if not result.get("page_open"):
                address=next((url for _,url in _BROWSER_HELP.values() if result.get("manager_url")==url),None)
                status+=" Откройте "+(address or "страницу расширений выбранного браузера")+" вручную."
            else:
                status+=" \u0417\u0430\u043f\u0440\u043e\u0441 \u043d\u0430 \u043e\u0442\u043a\u0440\u044b\u0442\u0438\u0435 \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u044b \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0439 \u043e\u0442\u043f\u0440\u0430\u0432\u043b\u0435\u043d."
            status+=" \u0410\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0447\u0435\u0441\u043a\u0430\u044f \u0437\u0430\u0433\u0440\u0443\u0437\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430."
            stage=result.get("assist_stage")
            next_steps={
                "desktop_unavailable":" \u0410\u043a\u0442\u0438\u0432\u043d\u044b\u0439 \u0440\u0430\u0431\u043e\u0447\u0438\u0439 \u0441\u0442\u043e\u043b \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f \u0438\u043b\u0438 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u0435\u043d. \u0412\u0435\u0440\u043d\u0438\u0442\u0435\u0441\u044c \u0432 \u043e\u043a\u043d\u043e JARVIS \u0438 \u0431\u0440\u0430\u0443\u0437\u0435\u0440\u0430; \u0434\u0430\u043b\u044c\u043d\u0435\u0439\u0448\u0438\u0435 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u044f \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u044f\u043b\u0438\u0441\u044c.",
                "browser_window_unknown":" \u041d\u0435\u0442 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d\u043d\u043e\u0433\u043e \u0430\u043a\u0442\u0438\u0432\u043d\u043e\u0433\u043e \u043e\u043a\u043d\u0430 \u0431\u0440\u0430\u0443\u0437\u0435\u0440\u0430.",
                "foreground_not_browser":" \u0410\u043a\u0442\u0438\u0432\u043d\u043e\u0435 \u043e\u043a\u043d\u043e \u043d\u0435 \u0431\u0440\u0430\u0443\u0437\u0435\u0440. \u041f\u0435\u0440\u0435\u043a\u043b\u044e\u0447\u0438\u0442\u0435\u0441\u044c \u043d\u0430 \u043e\u0442\u043a\u0440\u044b\u0442\u0443\u044e \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u0443 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0439.",
                "foreground_browser_mismatch":" \u0410\u043a\u0442\u0438\u0432\u0435\u043d \u0434\u0440\u0443\u0433\u043e\u0439 \u0431\u0440\u0430\u0443\u0437\u0435\u0440 \u0438\u043b\u0438 \u0435\u0433\u043e \u0444\u0430\u0439\u043b \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0443\u043a\u0430\u0437\u0430\u043d\u043d\u044b\u0439 \u0431\u0440\u0430\u0443\u0437\u0435\u0440.",
                "foreground_not_manager":" \u0410\u043a\u0442\u0438\u0432\u043d\u0430 \u043d\u0435 \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u0430 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0439. \u041e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 \u0435\u0451 \u0432\u0440\u0443\u0447\u043d\u0443\u044e.",
                "selected_tab_unavailable":" \u0410\u043a\u0442\u0438\u0432\u043d\u0430\u044f \u0432\u043a\u043b\u0430\u0434\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430. \u041f\u043e\u0434\u043e\u0436\u0434\u0438\u0442\u0435 \u0437\u0430\u0433\u0440\u0443\u0437\u043a\u0438 \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u044b.",
                "document_unavailable":" \u0411\u0440\u0430\u0443\u0437\u0435\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b \u0430\u0434\u0440\u0435\u0441 \u0430\u043a\u0442\u0438\u0432\u043d\u043e\u0439 \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u044b.",
                "multiple_active_docs":" \u0411\u0440\u0430\u0443\u0437\u0435\u0440 \u043f\u043e\u043a\u0430\u0437\u044b\u0432\u0430\u0435\u0442 \u043d\u0435\u0441\u043a\u043e\u043b\u044c\u043a\u043e \u0434\u043e\u043a\u0443\u043c\u0435\u043d\u0442\u043e\u0432. \u041d\u0435\u043b\u044c\u0437\u044f \u0431\u0435\u0437\u043e\u043f\u0430\u0441\u043d\u043e \u0432\u044b\u0431\u0440\u0430\u0442\u044c \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u0443 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0439.",
                "manager":" \u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u044c \u0430\u043a\u0442\u0438\u0432\u043d\u043e\u0435 \u043e\u043a\u043d\u043e \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u044b \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0439. \u041e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 \u0435\u0451 \u0432 \u0432\u044b\u0431\u0440\u0430\u043d\u043d\u043e\u043c \u0431\u0440\u0430\u0443\u0437\u0435\u0440\u0435.",
                "duplicate":" \u041d\u0430 \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u0435 \u043d\u0430\u0439\u0434\u0435\u043d\u043e \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435 \u0441 \u0442\u0430\u043a\u0438\u043c \u0438\u043c\u0435\u043d\u0435\u043c. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0435\u0433\u043e, \u043d\u0435 \u0437\u0430\u0433\u0440\u0443\u0436\u0430\u0439\u0442\u0435 \u043f\u043e\u0432\u0442\u043e\u0440\u043d\u043e.",
                "enable_dev_mode":" \u041f\u0435\u0440\u0435\u043a\u043b\u044e\u0447\u0430\u0442\u0435\u043b\u044c \u0440\u0435\u0436\u0438\u043c\u0430 \u0440\u0430\u0437\u0440\u0430\u0431\u043e\u0442\u0447\u0438\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0435\u0433\u043e \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435.",
                "load_unpacked":" \u0428\u0430\u0433 \xab\u0417\u0430\u0433\u0440\u0443\u0437\u0438\u0442\u044c \u0440\u0430\u0441\u043f\u0430\u043a\u043e\u0432\u0430\u043d\u043d\u043e\u0435\xbb \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435, \u043d\u0435 \u043e\u0442\u043a\u0440\u044b\u043b\u0441\u044f \u043b\u0438 \u0434\u0438\u0430\u043b\u043e\u0433 \u0432\u044b\u0431\u043e\u0440\u0430 \u043f\u0430\u043f\u043a\u0438.",
                "folder":" \u0414\u0438\u0430\u043b\u043e\u0433 \u0432\u044b\u0431\u043e\u0440\u0430 \u043f\u0430\u043f\u043a\u0438 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u0415\u0441\u043b\u0438 \u043e\u043d \u043e\u0442\u043a\u0440\u044b\u0442, \u0432\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0443\u043a\u0430\u0437\u0430\u043d\u043d\u0443\u044e \u043f\u0430\u043f\u043a\u0443.",
                "selection":" \u0412\u044b\u0431\u043e\u0440 \u043f\u0430\u043f\u043a\u0438 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u043f\u0443\u0442\u044c \u0432 \u0434\u0438\u0430\u043b\u043e\u0433\u0435 \u0438 \u0441\u0442\u0430\u0442\u0443\u0441 \u0437\u0430\u0433\u0440\u0443\u0437\u043a\u0438, \u043f\u0440\u0435\u0436\u0434\u0435 \u0447\u0435\u043c \u043f\u043e\u0432\u0442\u043e\u0440\u044f\u0442\u044c.",
                "verification":" \u0412\u044b\u0431\u043e\u0440 \u043f\u0430\u043f\u043a\u0438 \u043e\u0442\u043f\u0440\u0430\u0432\u043b\u0435\u043d, \u043d\u043e \u0443\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0430 \u0435\u0449\u0451 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u043a\u0430\u0440\u0442\u043e\u0447\u043a\u0443 JARVIS \u0438 \u0432\u043e\u0437\u043c\u043e\u0436\u043d\u044b\u0435 \u0437\u0430\u043f\u0440\u043e\u0441\u044b \u0440\u0430\u0437\u0440\u0435\u0448\u0435\u043d\u0438\u0439.",
                "unknown":" \u0420\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442 \u043f\u043e\u043c\u043e\u0449\u043d\u0438\u043a\u0430 \u043d\u0435 \u0438\u0437\u0432\u0435\u0441\u0442\u0435\u043d. \u041f\u0435\u0440\u0435\u0434 \u043f\u043e\u0432\u0442\u043e\u0440\u043e\u043c \u043f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0434\u0438\u0430\u043b\u043e\u0433\u0438 \u0438 \u043a\u0430\u0440\u0442\u043e\u0447\u043a\u0443 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u044f.",
            }
            status+=next_steps.get(stage,next_steps["unknown"])
            if stage in (None,"manager","enable_dev_mode","load_unpacked","unknown"):
                status+=" \u0415\u0441\u043b\u0438 \u043a\u0430\u0440\u0442\u043e\u0447\u043a\u0438 JARVIS \u0438 \u0434\u0438\u0430\u043b\u043e\u0433\u0430 \u043d\u0435\u0442, \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0438\u0442\u0435 \u043f\u043e \u0438\u043d\u0441\u0442\u0440\u0443\u043a\u0446\u0438\u0438 \u0432\u043d\u0438\u0437\u0443: \xab\u0417\u0430\u0433\u0440\u0443\u0437\u0438\u0442\u044c \u0440\u0430\u0441\u043f\u0430\u043a\u043e\u0432\u0430\u043d\u043d\u043e\u0435\xbb."
            status+=" \u041f\u043e\u0441\u043b\u0435 \u0437\u0430\u0433\u0440\u0443\u0437\u043a\u0438 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0438\u0442\u0435 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435."
        if result.get("package_state")=="updated" and result.get("backup_preserved") is True:
            status+=" \u0424\u0430\u0439\u043b\u044b JARVIS \u043e\u0431\u043d\u043e\u0432\u043b\u0435\u043d\u044b; \u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0430\u044f \u0432\u0435\u0440\u0441\u0438\u044f \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0430 \u043a\u0430\u043a \u0440\u0435\u0437\u0435\u0440\u0432\u043d\u0430\u044f \u043a\u043e\u043f\u0438\u044f. \u0415\u0441\u043b\u0438 \u043a\u0430\u0440\u0442\u043e\u0447\u043a\u0430 JARVIS \u0443\u0436\u0435 \u0435\u0441\u0442\u044c \u0432 \u0431\u0440\u0430\u0443\u0437\u0435\u0440\u0435, \u043f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0435\u0451 \u0438 \u043f\u0440\u0438 \u043d\u0435\u043e\u0431\u0445\u043e\u0434\u0438\u043c\u043e\u0441\u0442\u0438 \u043d\u0430\u0436\u043c\u0438\u0442\u0435 \xab\u041e\u0431\u043d\u043e\u0432\u0438\u0442\u044c\xbb \u0432\u0440\u0443\u0447\u043d\u0443\u044e. \u041d\u0435 \u0437\u0430\u0433\u0440\u0443\u0436\u0430\u0439\u0442\u0435 \u0435\u0451 \u043f\u043e\u0432\u0442\u043e\u0440\u043d\u043e."
        version=_safe_version(result.get("prepared_version"))
        if version:
            status+=" Версия проверенных файлов: "+version+"."
        status+=" Путь активной копии браузера не подтверждён; если уже есть карточка JARVIS, проверьте её папку и обновите её вручную. Не загружайте дубликат. Установка завершится подтверждённым подключением совместимой версии."
        if result.get("reload_required") is True:
            status+=" Файлы обновлены по прежнему пути. Перезагрузите уже установленное расширение JARVIS и откройте его; новую карточку не добавляйте."
        elif result.get("stable_preserved") is True:
            status+=" Браузер не закрыт: подготовлена отдельная папка версии. Старая папка не изменена. Активная копия не подтверждена."
            if result.get("assist_stage")=="duplicate":
                status+=" В браузере уже есть карточка JARVIS. Проверьте её текущую папку и версию вручную; не отключаю и не удаляю ни одну карточку."
        if not pair_allowed:
            status+=" Автоматическое подключение не запущено. Если нужно, подключитесь явно."
        self._message(status)
        if pair_allowed and self.native_service is not None:
            self._message(self._notice+" Нажмите «Подключить браузер»: постоянная связь подтверждается один раз.")
        elif pair_allowed:self._start_install_pairing(result)

    def _start_install_pairing(self,result):
        if not self._install_current():return
        if result.get("stable_preserved") is True and result.get("assist_stage")=="duplicate":return
        # Files and an actually confirmed manager path are prerequisites. A
        # manager admission failure or unknown timeout exposes no new code.
        valid_stages={"duplicate","enable_dev_mode","load_unpacked","folder","selection","verification"}
        if (not result.get("page_open") or result.get("package_state") not in ("prepared","existing","updated","alternate_prepared","alternate_existing")
                or result.get("assist_status") not in ("manual_required","permission_required","timeout","loaded")
                or result.get("assist_stage") not in valid_stages or self._deadline or self._mode() is None):
            return
        if self._connected():
            self._message(self._notice+" "+"\u0421\u0435\u0430\u043d\u0441 \u0443\u0436\u0435 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0451\u043d. \u041d\u0435 \u0437\u0430\u043c\u0435\u043d\u044f\u044e \u0435\u0433\u043e \u0430\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0447\u0435\u0441\u043a\u0438.")
            return
        # Receipt may wait in Qt or the manager may change while rendering.
        # Require exact current prepared path again before issuing any code.
        if (self._prepared_proof(result)!=self._prepared_version or self._prepared_version is None
                or self.install_folder!=result.get("folder")):
            self._invalid_prepared();return
        if not self._install_current():return
        try:
            code=self.bridge.begin_pairing_if_idle()
            if code is None:
                self._message(self._notice+" "+"\u0414\u0440\u0443\u0433\u043e\u0439 \u043a\u043e\u0434 \u0438\u043b\u0438 \u0441\u0435\u0430\u043d\u0441 \u0443\u0436\u0435 \u0430\u043a\u0442\u0438\u0432\u0435\u043d. \u041d\u0435 \u0437\u0430\u043c\u0435\u043d\u044f\u044e \u0435\u0433\u043e.")
                return
            if not _pair_code_valid(code):raise ValueError("unexpected code")
        except Exception:
            self._message(self._notice+" "+'\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043e\u0442\u043a\u0440\u044b\u0442\u044c \u043a\u043e\u0434 \u0430\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0447\u0435\u0441\u043a\u0438. \u041d\u0430\u0436\u043c\u0438\u0442\u0435 \xab\u041f\u043e\u0434\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435\xbb.')
            return
        self._install_pair_code=code
        if not self._install_current():
            self._stop_install_pairing();return
        self.code.setText(code);self._deadline=self.monotonic()+PAIR_SECONDS
        self.pair_host.show();self.poll.start()
        self._message(self._notice+" "+'\u041a\u043e\u0434 \u0433\u043e\u0442\u043e\u0432. \u041e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 \u0437\u043d\u0430\u0447\u043e\u043a JARVIS \u0432 \u0431\u0440\u0430\u0443\u0437\u0435\u0440\u0435 \u0438 \u0432\u0432\u0435\u0434\u0438\u0442\u0435 \u043a\u043e\u0434 \u043b\u0438\u0447\u043d\u043e.')
        self.refresh()

    def _refresh_install_pairing(self):
        code=self._install_pair_code
        if not code:return
        if not self._install_current():
            self._stop_install_pairing();return
        try:state=self.bridge.pairing_status(code)
        except Exception:state="unknown"
        if state=="pending" and self.monotonic()<self._deadline:return
        if state=="unknown" and self.monotonic()<self._deadline:return
        if state in ("pending","unknown"):
            # A peer may authenticate at the deadline; cancel only the exact
            # pending code and re-check before discarding it.
            try:
                self.bridge.cancel_install_pairing(code)
                state=self.bridge.pairing_status(code)
            except Exception:state="unknown"
        if state=="paired":
            # No disk work on ordinary pending polls. Recheck this app-owned
            # prepared package just before the one exact peer commit.
            from .browser_extension_install import verified_prepared
            version=verified_prepared(self.extension_dir,self.install_folder,alternate=self._prepared_alternate)
            if version is None or version!=self._prepared_version:
                self._invalid_prepared();return
            if not self._install_current():
                self._stop_install_pairing();return
            if not self._connected():
                self._clear_code();self._message("Версия активного расширения не подтверждена. Прямой режим не включён этим кодом.");return
            # The bridge keeps its lock across this short local preference
            # commit. A turnover/disconnect cannot authorize a different peer
            # in the gap between a status check and writing the preference.
            def commit_mode():
                if not self._install_current():return False
                mode=self._mode()
                if mode is True:return True
                if mode is not False or not self._install_current():return False
                try:self.write_option(MODE_KEY,True)
                except Exception:pass
                # An exception may follow a durable write. Verify what is
                # actually persisted instead of rolling it back blindly.
                return self._mode() is True
            try:outcome=self.bridge.commit_install_pairing(code,commit_mode)
            except Exception:outcome="unknown"
            if not self._install_current():
                self._stop_install_pairing(may_have_committed=outcome in ("committed","unknown"));return
            if outcome=="committed":
                try:still=self.bridge.pairing_status(code)=="paired"
                except Exception:still=False
                self._clear_code()
                if still:
                    self._message("\u041f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u043e. \u041f\u0440\u044f\u043c\u043e\u0435 \u0443\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u0431\u0440\u0430\u0443\u0437\u0435\u0440\u043e\u043c \u0432\u043a\u043b\u044e\u0447\u0435\u043d\u043e.")
                else:
                    self._message("\u0421\u0435\u0430\u043d\u0441 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u044f \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u044f.")
                return
            if outcome=="failed":
                self._clear_code()
                self._message("\u041f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u0435 \u0431\u044b\u043b\u043e \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e, \u043d\u043e \u043d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u043f\u0440\u044f\u043c\u043e\u0439 \u0440\u0435\u0436\u0438\u043c. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435.")
                return
            if outcome=="unknown":
                # A failed call could have persisted a preference. Do not
                # repeat or claim that it did not happen.
                self._clear_code()
                self._message("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u044c \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442 \u0432\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u044f \u0440\u0435\u0436\u0438\u043c\u0430. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0441\u0442\u0430\u0442\u0443\u0441 \u0438 \u043d\u0435 \u043f\u043e\u0432\u0442\u043e\u0440\u044f\u0439\u0442\u0435 \u0430\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0447\u0435\u0441\u043a\u0438.")
                return
        self._clear_code()
        self._message("\u041a\u043e\u0434 \u043d\u0435\u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0442\u0435\u043b\u0435\u043d \u0438\u043b\u0438 \u0431\u044b\u043b \u0437\u0430\u043c\u0435\u043d\u0451\u043d. \u041f\u0440\u044f\u043c\u043e\u0439 \u0440\u0435\u0436\u0438\u043c \u043d\u0435 \u0432\u043a\u043b\u044e\u0447\u0430\u043b\u0441\u044f \u044d\u0442\u0438\u043c \u043a\u043e\u0434\u043e\u043c. \u041f\u0440\u0438 \u043d\u0435\u043e\u0431\u0445\u043e\u0434\u0438\u043c\u043e\u0441\u0442\u0438 \u043d\u0430\u0436\u043c\u0438\u0442\u0435 \xab\u041f\u043e\u0434\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435\xbb.")

    def _mode(self):
        try:return self.read_option(MODE_KEY,False) is True
        except Exception:return None

    def _version_report(self):
        try:
            data=self.bridge.connection_status()
            if type(data) is not dict:return {}
            # Values are already bounded by the bridge; validate again at
            # display boundary, and never display arbitrary version/error text.
            result={}
            for name in ("expected_version","connected_version","reported_version"):
                value=data.get(name)
                result[name]=value if type(value) is str and 0<len(value)<=23 and all(ch.isascii() and (ch.isdigit() or ch==".") for ch in value) else None
            state=data.get("state")
            result["state"]=state if state in ("connected","legacy","version_mismatch","protocol_mismatch","expected_unavailable","not_connected") else None
            capability=data.get("compatibility")
            result["compatibility"]=capability if capability in ("full","legacy_base") else None
            result["watch_attestation"]=data.get("watch_attestation") is True
            return result
        except Exception:return {}

    def _connected(self):
        report=self._version_report()
        try:return (self.bridge.connected() is True and report.get("state")=="connected"
                    and bool(report.get("expected_version")) and (report["expected_version"]==report.get("connected_version")
                      or report["expected_version"]=="1.0.12" and report.get("connected_version")=="1.0.11"
                      and report.get("compatibility")=="legacy_base" and not report.get("watch_attestation")))
        except Exception:return False

    def _version_text(self):
        report=self._version_report();expected=report.get("expected_version")
        state=report.get("state")
        if not expected:return "Версия комплекта JARVIS не подтверждена; подключение не подтверждено."
        suffix=" Ожидаемая версия: "+expected+"."
        if state=="connected" and expected=="1.0.12" and report.get("connected_version")=="1.0.11" and report.get("compatibility")=="legacy_base" and not report.get("watch_attestation"):
            return "\u0420\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435 1.0.11: \u0431\u0430\u0437\u043e\u0432\u044b\u0435 \u043a\u043e\u043c\u0430\u043d\u0434\u044b \u0434\u043e\u0441\u0442\u0443\u043f\u043d\u044b; \u043d\u043e\u0432\u0430\u044f \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u0434\u043e\u043a\u0443\u043c\u0435\u043d\u0442\u0430 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430."+suffix
        if state=="connected" and report.get("connected_version")==expected:
            return "Совместимая версия расширения "+expected+" подтверждена при подключении. Путь активной копии браузера не подтверждён."
        if state=="legacy":
            return "Старое расширение не сообщило версию. Подключение отклонено; обновите карточку JARVIS."+suffix
        if state in ("version_mismatch","protocol_mismatch"):
            version=report.get("reported_version") or "неизвестна"
            return "Сообщённая версия: "+version+". Подключение отклонено из-за несовместимости. Обновите карточку JARVIS и подключитесь снова."+suffix
        return "Активная версия расширения в браузере не подтверждена."+suffix
    def _clear_code(self):
        self._deadline=0.0;self._install_pair_code=None;self.code.clear();self.pair_host.hide()
        if hasattr(self,"poll") and not self.isVisible():self.poll.stop()

    def _message(self,text):
        self._notice=text
        self.notice.setText(text);self.notice.setVisible(bool(text))

    def refresh(self):
        if self._install_pair_code:self._refresh_install_pairing()
        mode=self._mode();connected=self._connected()
        if not self._install_pair_code and (connected or (self._deadline and self.monotonic()>=self._deadline)):
            if self._deadline and not connected:self._message("Срок кода истёк. Нажмите «Подключить заново».")
            self._clear_code()
        if mode is None:
            text="Не удалось прочитать настройку подключения."
        elif self._install_pair_code:
            text="\u041a\u043e\u0434 \u0433\u043e\u0442\u043e\u0432 \u2022 \u043e\u0436\u0438\u0434\u0430\u0435\u0442 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f \u0432 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0438. \u041d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0430 \u0440\u0435\u0436\u0438\u043c\u0430 \u043f\u043e\u043a\u0430 \u043d\u0435 \u0438\u0437\u043c\u0435\u043d\u0435\u043d\u0430."
        elif mode and connected:
            text="Подключено • прямое управление браузером в привязанном окне. Вкладка проверяется перед командой."
        elif mode:
            text="Ожидает подключения • прямое управление вкладками и плеером недоступно до повторной привязки."
            if self._deadline:text+=" Код готов: подтвердите его в расширении."
        elif connected:
            text="\u0420\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u043e \u2022 \u043f\u0440\u044f\u043c\u043e\u0439 \u0440\u0435\u0436\u0438\u043c \u043d\u0435 \u0430\u043a\u0442\u0438\u0432\u0438\u0440\u043e\u0432\u0430\u043d."
        else:
            text="Не подключено • используется обычный режим JARVIS."
        self.status.setText(text+" "+self._version_text())
        name="Подключить заново" if mode or self._install_pair_code else "Подключить расширение"
        if self.native_service is not None:
            name="Подключить браузер" if not connected else "Переподключить браузер"
        self.connect_button.setText(name);self.connect_button.setAccessibleName(name)
        self.connect_button.setToolTip("Новый код привяжет окно, выбранное вами в расширении. Предыдущий сеанс будет отключён." if mode or connected else "Получите код и подтвердите его в значке JARVIS нужного окна браузера.")
        self.connect_button.setEnabled(mode is not None and not self._installing and not self._native_starting)
        self.install_button.setEnabled(not self._installing and not self._native_starting and not bool(self._install_pair_code))
        self.legacy_pair_button.setEnabled(not self._installing and not self._native_starting)
        self.browser_choice.setEnabled(not self._installing and not self._native_starting and not bool(self._install_pair_code))
        self.disconnect_button.setEnabled(mode is True or connected or bool(self._deadline))
        if self._deadline and not connected:
            self.countdown.setText("Осталось: "+str(max(0,int(self._deadline-self.monotonic())))+" сек.")
            self.pair_host.show()
        self.copy_button.setEnabled(bool(self._deadline and self.code.text()))

    def connect_extension(self):
        if self.native_service is None:return self.connect_legacy()
        if self._installing or self._native_starting or not self.isVisible():return
        self._cancel_native_setup()
        self._clear_code();self._native_starting=True;self.connect_button.setEnabled(False)
        self.install_button.setEnabled(False);self.browser_choice.setEnabled(False);self.legacy_pair_button.setEnabled(False)
        ticket=object();cancel=threading.Event();self._native_ticket=ticket;self._native_cancel=cancel
        generation=task_cancel.generation();kind=self.browser_choice.currentData()
        guard=lambda:not cancel.is_set() and task_cancel.current(generation)
        self._message("Подготавливаю постоянное подключение. После установки расширения нажмите «Подключить» в его окне.")
        def consent(profile,window,tab,replacement):
            if not guard():return False
            event=threading.Event();result={"ok":False};deadline=time.monotonic()+25
            self.native_consent_request.emit((event,result,deadline,generation,kind,replacement,ticket,cancel))
            return event.wait(25) and result["ok"] is True and guard()
        def job():
            try:ok=guard() and self.native_service.begin(kind,consent,guard=guard) is True and guard()
            except Exception:ok=False
            self.native_setup_result.emit((ticket,ok))
        try:self.submit(job)
        except Exception:self._native_setup_done((ticket,False))

    def _show_native_consent(self,payload):
        try:event,result,deadline,generation,kind,replacement,ticket,cancel=payload
        except Exception:return
        try:
            window=self.window()
            if (ticket is not self._native_ticket or cancel.is_set() or time.monotonic()>=deadline or not task_cancel.current(generation) or not self.isVisible() or not window.isVisible() or window.isMinimized()):
                return
            browser=_BROWSER_HELP.get(kind,("Браузер",None))[0]
            text="Разрешить JARVIS постоянное подключение к расширению "+browser+"? Оно будет восстанавливаться автоматически после перезапуска. Управление вкладками остаётся ограниченным."
            if replacement:text+="\nПрежняя доверенная связь будет заменена."
            answer=QMessageBox.question(window,"Подключение JARVIS",text,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
            result["ok"]=(answer==QMessageBox.StandardButton.Yes and ticket is self._native_ticket and not cancel.is_set() and time.monotonic()<deadline and task_cancel.current(generation) and self.isVisible() and window.isVisible() and not window.isMinimized())
        finally:event.set()

    def _cancel_native_setup(self):
        if self._native_cancel is not None:self._native_cancel.set()
        had=self._native_ticket is not None;self._native_ticket=None;self._native_cancel=None;self._native_starting=False
        if had and self.native_service is not None:
            try:self.native_service.cancel_enrollment()
            except Exception:pass

    def _native_setup_done(self,envelope):
        if type(envelope) is not tuple or len(envelope)!=2 or envelope[0] is not self._native_ticket:return
        ok=envelope[1] is True
        self._native_starting=False
        self._message("Откройте расширение JARVIS в браузере и нажмите «Подключить». Если уже привязано, повторная привязка не нужна. Новую связь подтвердите лично." if ok else "Постоянное подключение не подготовлено. Проверьте установку расширения или используйте резервный способ по коду.")
        self.refresh()

    def connect_legacy(self):
        if self._installing or self._native_starting:return
        self._cancel_native_setup()
        self._message("");self._clear_code()
        stage="bridge"
        try:
            code=self.bridge.begin_pairing()
            stage="code"
            if not _pair_code_valid(code):raise ValueError("unexpected code")
            # Explicit opt-in only. A lost session never changes this setting.
            stage="settings"
            self.write_option(MODE_KEY,True)
            if self._mode() is not True:raise RuntimeError("mode not saved")
        except Exception:
            try:self.bridge.stop()
            except Exception:pass
            errors={"bridge":"Не удалось начать подключение: локальный канал JARVIS недоступен. Проверьте, не открыт ли второй экземпляр приложения, закройте его обычным способом и повторите.",
                    "code":"Не удалось начать подключение: код не прошёл проверку. Сгенерируйте новый код вручную.",
                    "settings":"Не удалось начать подключение: сохранение настройки режима не подтверждено. Код не выдан; проверьте текущий статус."}
            self._message(errors[stage]);self.refresh();return
        self.code.setText(code);self._deadline=self.monotonic()+PAIR_SECONDS
        self.pair_host.show();self.refresh()

    def disconnect_extension(self):
        if self.native_service is not None:
            self._cancel_native_setup();self._install_pairing_allowed=False;self._clear_code()
            try:ok=self.native_service.disconnect_explicit() is True
            except Exception:ok=False
            self._message("Связь и сохранённое доверие отозваны." if ok else "Локальное подключение остановлено; сохранённый отзыв не подтверждён. Повторите отключение.")
            self.refresh();return
        # Disconnect revokes the permission to create a code from an installer
        # result already in flight. Physical preparation may still finish.
        self._install_pairing_allowed=False
        self._message("");self._clear_code()
        try:
            self.bridge.disconnect();self.bridge.stop()
            self.write_option(MODE_KEY,False)
            if self._mode() is not False:raise RuntimeError("mode not saved")
        except Exception:
            self._message("Не удалось полностью отключить режим. Проверьте состояние и повторите попытку.")
        self.refresh()

    def copy_code(self):
        if self._deadline and self.monotonic()<self._deadline and not self._connected() and self.code.text():
            QApplication.clipboard().setText(self.code.text())
            self._message("Код скопирован.")
        self.refresh()

    def toggle_help(self):
        self.help_host.setVisible(self.help_host.isHidden())
        label="Скрыть инструкцию" if not self.help_host.isHidden() else "Как установить расширение"
        self.help_button.setText(label);self.help_button.setAccessibleName(label)

    def showEvent(self,event):
        super().showEvent(event);self.refresh();self.poll.start()

    def hideEvent(self,event):
        self._cancel_native_setup()
        # Keep only the bounded 180-second install-pair window while hidden;
        # completion/expiry stops the poll, no permanent hidden timer.
        if not self._install_pair_code:self.poll.stop()
        super().hideEvent(event)
