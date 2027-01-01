"""Minimal local Settings entry for the fixed owned cursor-test launcher.

No provider, path, target, coordinates, model text or subprocess code lives
in this widget. The trusted host launcher owns verification and STOP.
"""
from __future__ import annotations
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QSizePolicy,QComboBox,QLineEdit

_STATES={
    "executing":"Проверяем цель и выполняем разрешённое действие…",
    "idle":"Проверка ещё не запускалась.",
    "checking":"Проверяем комплект собственного тестового окна…",
    "awaiting_user":"Ожидается явное подтверждение в отдельном окне, затем действие в тестовом окне.",
    "cancelling":"Запрошена остановка. Ожидаем завершение тестового помощника.",
    "confirmed":"Проверка подтверждена: перемещение курсора в собственном тестовом окне.",
    "refused":"Проверка отклонена; результат не подтверждён.",
    "unconfirmed":"Результат проверки не подтверждён. Автоматического повтора нет.",
    "cancelled":"Проверка отменена до подтверждённого действия.",
    "stopped_unconfirmed":"Остановлено. Результат не подтверждён; действие могло выполниться.",
    "timeout_unconfirmed":"Время ожидания истекло. Результат не подтверждён; повтора нет.",
    "cleanup_unconfirmed":"Завершение тестового помощника не подтверждено. Повторный запуск заблокирован.",
    "unavailable":"Проверка недоступна: проверенный комплект не найден.",
}
_ACTIVE_STATES=frozenset(("checking","awaiting_user","executing","cancelling"))

def _default_launcher():
    # The same lazy host-owned singleton is used by global STOP/shutdown.
    # Do not import, construct or start it while rendering Settings.
    from .desktop_fixture_launcher import get_launcher
    return get_launcher()

class DesktopFixturePanel(QWidget):
    def __init__(self,parent=None,*,launcher_factory=None):
        super().__init__(parent);self.setObjectName("card")
        self._factory=launcher_factory if callable(launcher_factory) else _default_launcher
        self._launcher=None;self._slot=[None];self._active=False;self._closed=False;self._fault=False
        self._generation=-1;self._last_state="idle";self._can_start=True
        def destroy(*_,slot=self._slot):
            launcher=slot[0]
            if launcher is not None:
                try:launcher.cancel()
                except Exception:pass
        self.destroyed.connect(destroy)
        layout=QVBoxLayout(self);layout.setContentsMargins(14,12,14,12);layout.setSpacing(7)
        title=QLabel("Управление тестовым окном");title.setObjectName("sectionTitle");layout.addWidget(title)
        self.info=QLabel("Только собственное тестовое окно. После нажатия появится отдельное разрешение; "
                         "другие приложения не управляются. Никаких автоматических запусков.")
        self.info.setObjectName("secondary");self.info.setWordWrap(True);self.info.setTextFormat(Qt.PlainText)
        self.info.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);layout.addWidget(self.info)
        from .desktop_actions import LABELS
        self._overlay=None
        self.verb=QComboBox()
        self.verb.addItem("Переместить курсор","")
        for key,label in LABELS.items():self.verb.addItem(label,key)
        self.example=QLineEdit()
        self.example.setMaxLength(48)
        self.example.setInputMethodHints(Qt.ImhNoPredictiveText | Qt.ImhSensitiveData)
        self.example.setPlaceholderText("Пример без личных данных")
        self.example.hide()
        layout.addWidget(self.verb);layout.addWidget(self.example)
        row=QHBoxLayout()
        self.start_button=QPushButton("Проверить управление курсором");self.stop_button=QPushButton("СТОП")
        self.start_button.setAccessibleName("Явно запустить проверку управления курсором в собственном тестовом окне")
        self.stop_button.setAccessibleName("Остановить проверку управления курсором")
        for button in (self.start_button,self.stop_button):
            button.setObjectName("pill");button.setAutoDefault(False);button.setDefault(False)
            button.setSizePolicy(QSizePolicy.Expanding if button is self.start_button else QSizePolicy.Fixed,QSizePolicy.Fixed)
            row.addWidget(button)
        layout.addLayout(row)
        self.status=QLabel(_STATES["idle"]);self.status.setObjectName("sectionCaption");self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText);self.status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);layout.addWidget(self.status)
        self._timer=QTimer(self);self._timer.setInterval(200);self._timer.timeout.connect(self._poll)
        self.verb.currentIndexChanged.connect(self._choice)
        self.start_button.clicked.connect(self._start)
        self.stop_button.clicked.connect(self._cancel)
        self._buttons()

    def _choice(self):
        self.example.clear()
        self.example.setVisible(self.verb.currentData()=="type")
        self.start_button.setText("Проверить действие" if self.verb.currentData() else "Проверить управление курсором")

    def _dismiss(self):
        if self._overlay is not None:self._overlay.dismiss(self._generation)

    def _buttons(self):
        self.start_button.setEnabled(not self._closed and not self._fault and not self._active and self._can_start)
        self.verb.setEnabled(self.start_button.isEnabled())
        self.example.setEnabled(self.start_button.isEnabled())
        self.stop_button.setEnabled(not self._closed and self._active and self._last_state!="cancelling")

    def _failed_snapshot(self):
        # Unknown controller state cannot grant a new test or success.
        self._dismiss()
        self._fault=True;self._can_start=False
        launcher=self._launcher
        if launcher is not None:
            try:launcher.cancel()
            except Exception:pass
        self._active=False;self._timer.stop()
        self.status.setText("Состояние проверки не подтверждено. Запрошена остановка; новый запуск заблокирован.")
        self._buttons()

    def _snapshot(self):
        launcher=self._launcher
        if launcher is None:return
        try:
            s=launcher.snapshot();generation=s.generation;state=s.state;active=s.active;can_start=s.can_start
            if (type(generation) is not int or generation<0 or state not in _STATES or type(active) is not bool
                    or type(can_start) is not bool or (active and can_start)
                    or (active!=(state in _ACTIVE_STATES)) or (state=="cleanup_unconfirmed" and can_start)):
                raise ValueError("invalid status")
            if generation<self._generation:return
        except Exception:self._failed_snapshot();return
        self._generation=generation;self._active=active;self._can_start=can_start;self._last_state=state
        self._fault=False
        text=_STATES[state]
        if getattr(s,"action","") and state=="confirmed":
            from .desktop_actions import LABELS
            text="Подтверждено — "+LABELS[s.action]
        if active and self.isVisible() and not self._closed and state!="cancelling":
            try:
                if self._overlay is None:
                    from .qt_desktop_overlay import DesktopOverlay
                    self._overlay=DesktopOverlay(self,on_stop=self._cancel)
                target=getattr(s,"target",None)
                self._overlay.present(generation,{"checking":"thinking","awaiting_user":"permission"}.get(state,"executing"),
                                      target,physical=True,hint=bool(target))
            except Exception:self._failed_snapshot();return
        else:self._dismiss()
        if self.status.text()!=text:self.status.setText(text)
        if active and self.isVisible() and not self._closed:
            if not self._timer.isActive():self._timer.start()
        else:self._timer.stop()
        self._buttons()

    def _start(self):
        # This slot is connected only to the explicit local Settings button.
        if self._closed or self._fault or self._active or not self._can_start:return
        try:
            if self._launcher is None:
                self._launcher=self._factory();self._slot[0]=self._launcher
            action=self.verb.currentData()
            if action:
                from .desktop_actions import valid
                value=self.example.text()
                if not valid(action,value):
                    self.status.setText("Введите простой пример из букв, цифр и пробелов.")
                    return
                accepted=self._launcher.start_confirmed(user_confirmed=True,action=action,text=value) is True
                self.example.clear()
            else:accepted=self._launcher.start_confirmed(user_confirmed=True) is True
        except Exception:
            self._can_start=False;self.status.setText(_STATES["unavailable"]);self._buttons();return
        # accepted is scheduling, not a successful cursor action.
        self._snapshot()
        if not accepted and self._last_state=="idle":
            self.status.setText("Запуск не принят. Проверка не выполняется.")

    def _poll(self):
        if self._active and not self._closed:self._snapshot()
        else:self._timer.stop()

    def _cancel(self):
        if self._launcher is None or not self._active:return
        try:self._launcher.cancel()
        except Exception:self._failed_snapshot();return
        self._snapshot()

    def hideEvent(self,event):
        # A hidden Settings card cannot quietly keep an armed test.
        self.example.clear()
        if self._active:self._cancel()
        self._timer.stop()
        super().hideEvent(event)

    def showEvent(self,event):
        super().showEvent(event)
        # Reopen is read-only. Never constructs or starts a launcher.
        if self._launcher is not None and not self._closed:self._snapshot()

    def closeEvent(self,event):
        if self._active:self._cancel()
        self._timer.stop()
        super().closeEvent(event)

    def shutdown(self):
        # Host app shutdown owns the shared launcher, not ordinary tab hides.
        self._dismiss()
        self._closed=True;self._timer.stop()
        if self._launcher is not None:
            try:self._launcher.shutdown()
            except Exception:pass
        self._buttons()
