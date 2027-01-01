"""Compact native wake-name control for Appearance settings."""
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)
from . import assistant_name as identity


class NameEditor(QWidget):
    def __init__(self, save, refresh):
        super().__init__()
        self.save = save
        self.refresh = refresh
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        caption = QLabel("\u0418\u043c\u044f \u043e\u0431\u0440\u0430\u0449\u0435\u043d\u0438\u044f")
        caption.setObjectName("fieldCaption")
        layout.addWidget(caption)
        row = QHBoxLayout()
        row.setSpacing(8)
        layout.addLayout(row)
        self.name = QComboBox()
        self.name.setEditable(True)
        self.name.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.name.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.name.setCompleter(None)
        self.name.setAccessibleName(caption.text())
        self.name.setToolTip("Например: Джарвис или Аска. На главной странице остаётся Jar.")
        self.name.addItems(identity.PRESETS)
        self.alias = QLineEdit()
        self.alias.setPlaceholderText("Произношение")
        self.alias.setAccessibleName("Произносимый псевдоним")
        self.alias.setToolTip("Необязательно. Если имя плохо распознаётся, укажите короткий вариант на русском.")
        for field in (self.name, self.alias):
            field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            field.setMinimumWidth(0)
            row.addWidget(field, 1)
        self.apply = QPushButton("Сохранить")
        self.reset = QPushButton("Сбросить")
        self.reset.setToolTip("Вернуть имя Джарвис")
        for button in (self.apply, self.reset):
            button.setObjectName("pill")
            row.addWidget(button)
        self.message = QLabel()
        self.message.setObjectName("secondary")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.fill(identity.current)
        self.name.currentTextChanged.connect(lambda *_: self.alias.clear())
        self.apply.clicked.connect(self.commit)
        self.name.lineEdit().returnPressed.connect(self.commit)
        self.alias.returnPressed.connect(self.commit)
        self.reset.clicked.connect(lambda: self.commit(reset=True))

    def fill(self, person):
        self.name.setCurrentText(person.display)
        self.name.setToolTip(f"Текущее слово вызова: {person.display}. На главной странице — Jar.")
        self.alias.setText(person.alias)
        self.message.hide()

    def commit(self, *, reset=False):
        try:
            name, alias = (identity.DEFAULT, "") if reset else (self.name.currentText(), self.alias.text())
            person = self.save(name, alias)
        except (ValueError, OSError) as error:
            self.message.setText(str(error) if isinstance(error, ValueError) else "Не удалось сохранить имя.")
            self.message.show()
            return
        self.fill(person)
        self.refresh()
