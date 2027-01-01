"""Native modeless task card; observes one generation, never executes an action."""
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QListWidget,
                               QListWidgetItem,QPushButton,QMessageBox)
from .core.task_steering import Steering

_STATES={"pending":"Ожидает", "active":"Начат, результат не подтверждён",
         "done":"Подтверждён", "cancelled":"Отменён до запуска",
         "skipped":"Пропущен", "not_confirmed":"Не подтверждён",
         "uncertain":"Не подтверждён; мог изменить состояние"}

class TaskCard(QDialog):
    def __init__(self,dialog):
        super().__init__(dialog.ui.window)
        self.dialog=dialog; self.control=getattr(dialog,"control",None); self.token=dialog.token
        self.setAttribute(Qt.WA_DeleteOnClose); self.setWindowTitle("Текущий план Jar")
        self.setAccessibleName("Управление текущим планом Jar")
        self.setMinimumWidth(280); self.resize(420,340)
        layout=QVBoxLayout(self); self.status=QLabel();self.status.setWordWrap(True);layout.addWidget(self.status)
        self.steps=QListWidget();self.steps.setAccessibleName("Шаги плана и состояние");self.steps.setWordWrap(True)
        self.steps.setMinimumHeight(70);layout.addWidget(self.steps,1)
        self.hint=QLabel("Пауза наступает после текущего шага. Отмена не откатывает выполненные действия.")
        self.hint.setWordWrap(True);layout.addWidget(self.hint)
        row=QHBoxLayout();layout.addLayout(row)
        self.pause=QPushButton("&Пауза");self.resume=QPushButton("&Продолжить");self.stop=QPushButton("&Стоп")
        for b in (self.pause,self.resume,self.stop):row.addWidget(b);b.setAutoDefault(False)
        row=QHBoxLayout();layout.addLayout(row)
        self.skip=QPushButton("П&ропустить выбранный");self.close_button=QPushButton("&Закрыть")
        for b in (self.skip,self.close_button):row.addWidget(b);b.setAutoDefault(False)
        self.pause.clicked.connect(lambda:self.steer("pause"));self.resume.clicked.connect(lambda:self.steer("resume"))
        self.stop.clicked.connect(lambda:self.steer("stop"));self.skip.clicked.connect(self.skip_selected)
        self.close_button.clicked.connect(self.close);self.steps.currentRowChanged.connect(self.update_buttons)
        self.timer=QTimer(self);self.timer.setInterval(140);self.timer.timeout.connect(self.refresh);self.timer.start()
        self.view=None;self.refresh()

    def owns(self):
        d=self.dialog
        return bool(self.control is not None and d.control is self.control and d.token is self.token and d.running and not self.token.is_set() and not d.ui.off and not d.ui._shutting_down)

    def refresh(self):
        view=self.control.snapshot() if self.control is not None else None
        if view!=self.view:
            row=self.steps.currentRow();self.view=view;self.steps.clear()
            if view:
                for i,(step,state) in enumerate(zip(view.steps,view.states)):
                    line=f"{i+1}. {step.label} — {_STATES[state]}"
                    if view.values[i]:line+=": "+view.values[i]
                    self.steps.addItem(QListWidgetItem(line))
                if 0<=row<len(view.steps):self.steps.setCurrentRow(row)
        if view is None:self.status.setText("Нет выполняемого плана.")
        elif view.terminal:self.status.setText("План завершён; смотрите состояния шагов.")
        elif not self.owns():self.status.setText("Этот план больше не активен.")
        elif view.paused:self.status.setText("План на паузе. Продолжение требует вашего действия.")
        elif view.paused_requested:self.status.setText("Пауза после текущего шага.")
        else:self.status.setText("План выполняется.")
        self.update_buttons()

    def update_buttons(self,*_):
        v=self.view; live=bool(v and not v.terminal and self.owns())
        pending=bool(live and "pending" in v.states)
        self.pause.setEnabled(pending and not v.paused_requested)
        self.resume.setEnabled(bool(live and v.paused_requested));self.stop.setEnabled(live)
        i=self.steps.currentRow();self.skip.setEnabled(bool(live and 0<=i<len(v.states) and v.states[i]=="pending"))

    def steer(self,kind):
        v=self.view;d=self.dialog
        with d._state_lock:
            if not self.owns() or v is None or v.terminal:return
            # Cancel is generation-bound; resume/pause also bind exact revision.
            d._steer(Steering(kind),v.revision)
        self.refresh()

    def confirm_skip(self,step):
        return QMessageBox.question(self,"Пропустить шаг",f"Отменить до запуска только шаг:\n{step.label}\nПлан будет приостановлен. Зависимые шаги могут быть пропущены.",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes

    def skip_selected(self):
        v=self.view;i=self.steps.currentRow();d=self.dialog
        if not self.owns() or v is None or not 0<=i<len(v.states) or v.states[i]!="pending":return
        step=v.steps[i]
        if not self.confirm_skip(step):return
        with d._state_lock:
            if not self.owns():return
            result,view=self.control.skip_pending(i,v.revision,step)
            if result=="revised":
                d._steer_stamp=(view.revision,view.states);d.display(view.summary());d.refresh()
            else:d.notice("Шаг уже изменился или начат. Ничего не отменено.")
        self.refresh()

    def closeEvent(self,event):
        self.timer.stop();super().closeEvent(event)


def open_task_card(dialog):
    previous=getattr(dialog,"_task_card",None)
    if previous is not None:
        try:previous.close()
        except RuntimeError:pass
    card=TaskCard(dialog);dialog._task_card=card
    card.show();return card
