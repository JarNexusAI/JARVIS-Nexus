"""Native, read-only tutorial for the current Qt workflow editor.

No workflow model, runner, clipboard, filesystem, OS or browser dependency.
Navigation only changes the guide's own step and expanded state.
"""
from __future__ import annotations
from dataclasses import dataclass
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QBoxLayout,QLabel,
    QPushButton,QComboBox,QProgressBar,QSizePolicy)

@dataclass(frozen=True)
class GuideStep:
    title:str
    description:str
    practice:str

GUIDE_STEPS=(
    GuideStep("Создайте сценарий",
        "Сценарий связывает фразу-триггер с цепочкой действий JARVIS. Если редактировали другой сценарий, сначала сохраните нужные изменения. Нажмите «Новый», укажите «Название» и «Фразы через запятую». В поле фраз вводите сам триггер, без обращения к ассистенту.",
        "Учебный пример: название «Учебная пауза», фраза «учебная пауза». Выберите уникальную фразу. Для учебного черновика снимите «Включён», если не хотите запускать его фразой."),
    GuideStep("Добавьте два блока",
        "В «Инспекторе блоков» откройте «Библиотека действий», выберите блок и нажмите «Добавить блок». Карточка появится на схеме. Повторите для следующего блока. «Весь граф» показывает все карточки в рабочей области. «Копировать блок» создаёт отдельный блок без связей; «Упорядочить» раскладывает цепочки и отдельно несвязанные блоки, не меняя связей. «Отменить» и «Вернуть» работают с изменениями схемы. Выделите несколько блоков рамкой или Ctrl+щёлчком и нажмите «Сгруппировать» (Ctrl+G на холсте); «Разгруппировать» убирает рамку. Выберите блок внутри группы и нажмите «Переименовать группу», чтобы назвать её по назначению. «Выбрать всю группу» выделяет её блоки для совместного перемещения без изменения связей. Группы только визуальные и не меняют выполнение.",
        "Для примера выберите «Подождать», затем «Текстовое уведомление». Первый блок делает паузу, второй показывает текст в чате без озвучивания. Инструкция ничего не добавляет и не выполняет сама."),
    GuideStep("Свяжите блоки по порядку",
        "Щёлкни правый выход карточки и затем левый вход нужной карточки. Esc или «Отмена связи» сбрасывает выбранный выход. В инспекторе «Соединить: выход → вход» первый список выбирает источник, второй — получателя связи. Нажмите «Соединить». У обычного узла не более одной входящей и одной исходящей связи; триггер может начать несколько отдельных цепочек. Циклы запрещены. Чтобы исправить связь, выбери её источник и цель и нажми «Удалить выбранную связь», затем соедини заново. Одинаковые названия различаются короткими метками # на карточках и в списках.",
        "Сначала: Триггер → Подождать. Затем: Подождать → Текстовое уведомление. Вторая связь не должна начинаться с Триггера."),
    GuideStep("Настройте параметры",
        "Выбери нужный блок на схеме или в списке <Выбранный блок> в инспекторе. Список, поля и кнопки доступны клавиатурой: Tab, стрелки и пробел. В инспекторе появятся подписанные поля: секунды ожидания, сообщение, условие или команда. Измени значения и нажми «Применить параметры». У параллельного блока есть кнопка «Расширенный JSON»; некорректные параметры не сохраняются. Для проверки или запуска нужно отдельное действие.",
        'В блоке «Подождать» введи 2 в поле «Секунды», в уведомлении введи «Учебный шаг» в поле «Сообщение». Соответствующие данные: {"seconds": 2}\n{"message": "Учебный шаг"}. Это пример параметров, не готовая схема.'),
    GuideStep("Проверьте и сохраните",
        "Проверьте название, триггеры, параметры и связи. Нажмите «Сохранить». Редактор проверит граф и конфликты фраз: выберите уникальную фразу, если она уже используется. «Включён» управляет запуском по фразе; «Продолжать при ошибке» меняет поведение при ошибке, а не проверяет безопасность.",
        "Убедитесь, что цепочка начинается с Триггера и оба блока соединены в нужном порядке. Сохранение не запускает сценарий."),
    GuideStep("Тест — только по подтверждению",
        "«Тест» проверяет не только схему: после отдельного подтверждения он выполняет реальные действия сценария. Проверяйте содержимое и подтверждайте только то, что намерены запустить. «Стоп» запрашивает остановку текущего теста. «Продолжить» доступно для подходящей сохранённой точки продолжения; оно тоже требует подтверждения.",
        "Можно завершить обучение без единого тестового запуска. Все кнопки в этой инструкции только перелистывают подсказки; запуск возможен лишь отдельной кнопкой редактора."),
)


def _label(text="",role="sectionCaption"):
    label=QLabel(text);label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(role);label.setWordWrap(True);label.setMinimumWidth(0);return label


class WorkflowGuide(QWidget):
    """Compact collapsed help card, with six local read-only steps."""
    def __init__(self,parent=None):
        super().__init__(parent);self.setMinimumWidth(0);self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred)
        self._index=0;self._inline=False
        root=QVBoxLayout(self);root.setContentsMargins(12,10,12,10);root.setSpacing(8)
        self.header=QBoxLayout(QBoxLayout.Direction.LeftToRight);self.header.setSpacing(8);root.addLayout(self.header)
        title=QVBoxLayout();title.setSpacing(3);self.header.addLayout(title,1)
        title.addWidget(_label("Как создать сценарий","sectionTitle"))
        title.addWidget(_label("6 шагов — только подсказки, без запуска действий."))
        self.toggle=QPushButton("Открыть инструкцию");self.toggle.setObjectName("pill");self.toggle.setCheckable(True)
        self.toggle.setAccessibleName("Инструкция создания сценариев");self.toggle.setMinimumHeight(44);self.toggle.setMinimumWidth(170)
        self.toggle.toggled.connect(self.set_expanded);self.header.addWidget(self.toggle)
        self.body=QWidget();self.body.setMinimumWidth(0);root.addWidget(self.body)
        box=QVBoxLayout(self.body);box.setContentsMargins(0,4,0,0);box.setSpacing(8)
        self.counter=_label("");box.addWidget(self.counter)
        self.progress=QProgressBar();self.progress.setRange(0,len(GUIDE_STEPS));self.progress.setTextVisible(False)
        self.progress.setMaximumHeight(9);self.progress.setAccessibleName("Текущий шаг инструкции");box.addWidget(self.progress)
        self.steps=QComboBox();self.steps.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.steps.setMinimumContentsLength(10);self.steps.setMinimumHeight(44);self.steps.setMinimumWidth(0)
        for i,step in enumerate(GUIDE_STEPS):self.steps.addItem(f"{i+1}. {step.title}",i)
        self.steps.setAccessibleName("Перейти к шагу инструкции");self.steps.currentIndexChanged.connect(self.set_step)
        box.addWidget(self.steps)
        self.heading=_label("","sectionTitle");box.addWidget(self.heading)
        self.description=_label("");self.description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|Qt.TextInteractionFlag.TextSelectableByKeyboard);box.addWidget(self.description)
        example=QWidget();example.setObjectName("card");example.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)
        example.setMinimumWidth(0);example_box=QVBoxLayout(example);example_box.setContentsMargins(10,10,10,10);example_box.setSpacing(4)
        example_box.addWidget(_label("Пример / проверка","sectionTitle"))
        self.practice=_label("");self.practice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|Qt.TextInteractionFlag.TextSelectableByKeyboard)
        example_box.addWidget(self.practice);box.addWidget(example)
        row=QHBoxLayout();row.setSpacing(8)
        self.prev=QPushButton("Назад");self.prev.setObjectName("pill");self.prev.setMinimumHeight(44);self.prev.clicked.connect(self.previous)
        self.next=QPushButton("Далее");self.next.setObjectName("accent");self.next.setMinimumHeight(44);self.next.clicked.connect(self.next_step)
        row.addWidget(self.prev,1);row.addWidget(self.next,1);box.addLayout(row)
        self.set_step(0);self.body.hide()
    def attach_toggle(self,layout):
        """Offer the same instruction button in an editor toolbar without a second collapsed card."""
        if self._inline:return
        self.header.removeWidget(self.toggle);layout.addWidget(self.toggle,0)
        self._inline=True;self.toggle.setVisible(True)
        self.set_expanded(self.toggle.isChecked())

    def resizeEvent(self,event):
        super().resizeEvent(event)
        direction=QBoxLayout.Direction.LeftToRight if self.width()>=490 else QBoxLayout.Direction.TopToBottom
        if self.header.direction()!=direction:self.header.setDirection(direction)
    def minimumSizeHint(self):
        result=super().minimumSizeHint();result.setWidth(0);return result
    def set_expanded(self,expanded):
        expanded=bool(expanded)
        if self.toggle.isChecked()!=expanded:
            self.toggle.blockSignals(True);self.toggle.setChecked(expanded);self.toggle.blockSignals(False)
        self.toggle.setText("Скрыть инструкцию" if expanded else "Открыть инструкцию")
        if self._inline:self.setVisible(expanded)
        self.body.setVisible(expanded);self.updateGeometry()
    @property
    def current_step(self):return self._index
    def set_step(self,index):
        if type(index) is not int or not 0<=index<len(GUIDE_STEPS):return
        self._index=index;step=GUIDE_STEPS[index]
        if self.steps.currentIndex()!=index:
            self.steps.blockSignals(True);self.steps.setCurrentIndex(index);self.steps.blockSignals(False)
        self.counter.setText(f"Шаг {index+1} из {len(GUIDE_STEPS)}")
        self.progress.setValue(index+1)
        self.heading.setText(step.title);self.description.setText(step.description);self.practice.setText(step.practice)
        self.prev.setEnabled(index>0)
        self.next.setText("Закрыть инструкцию" if index==len(GUIDE_STEPS)-1 else "Далее")
    def previous(self):
        if self._index>0:self.set_step(self._index-1)
    def next_step(self):
        if self._index<len(GUIDE_STEPS)-1:self.set_step(self._index+1)
        else:self.set_expanded(False)

