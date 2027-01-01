"""Local profile shortcut and explicitly copied invitation draft."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton,
                                QVBoxLayout, QWidget, QSizePolicy, QPlainTextEdit)


INVITE_TEXT = "Привет! Я пользуюсь голосовым помощником JARVIS для Windows. Если интересно попробовать, напиши мне — расскажу, как получить приложение."


class SidebarProfile(QWidget):
    def __init__(self, parent=None, *, name="", open_profile, invite):
        super().__init__(parent)
        self.setObjectName("sidebarProfile")
        self.setMinimumWidth(0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.name_label = QLabel()
        self.name_label.setObjectName("sidebarProfileName")
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.name_label.hide()
        self.profile_button = QPushButton("Настройки профиля")
        self.profile_button.setObjectName("sidebarProfileSettings")
        self.profile_button.setAccessibleName("Настройки профиля")
        self.profile_button.setFixedHeight(34)
        self.profile_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.profile_button.clicked.connect(lambda _checked=False: open_profile())
        layout.addWidget(self.profile_button)
        self.invite_button = QPushButton("Пригласить друзей")
        self.invite_button.setObjectName("sidebarInvite")
        self.invite_button.setAccessibleName("Пригласить друзей")
        self.invite_button.setFixedHeight(34)
        self.invite_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.invite_button.clicked.connect(lambda _checked=False: invite())
        layout.addWidget(self.invite_button)
        self.set_name(name)

    def set_name(self, name):
        self._display_name = name.strip() if isinstance(name, str) and name.strip() else "Пользователь"
        self.name_label.setAccessibleName(self._display_name)
        self.name_label.setToolTip(self._display_name)
        self._fit_name()

    def _fit_name(self):
        self.profile_button.setText("●   "+self.profile_button.fontMetrics().elidedText(self._display_name,Qt.TextElideMode.ElideRight,max(40,self.width()-56))+"   ›")
        self.profile_button.setToolTip(self._display_name+" · Настройки профиля")
        self.invite_button.setText("+  Пригласить друзей")
        self.name_label.setText(self.name_label.fontMetrics().elidedText(
            self._display_name, Qt.TextElideMode.ElideRight, max(1, self.name_label.contentsRect().width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_name()

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_name()


def create_invite_dialog(parent, copy_text):
    """Only a local draft; injected copy callback runs on explicit button click."""
    modal = QDialog(parent)
    modal.setWindowTitle("Пригласить друзей")
    modal.setWindowModality(Qt.WindowModality.WindowModal)
    modal.setMinimumWidth(280)
    modal.resize(420, 250)
    layout = QVBoxLayout(modal)
    heading = QLabel("Поделитесь JARVIS с друзьями")
    heading.setObjectName("sectionTitle")
    heading.setWordWrap(True)
    layout.addWidget(heading)
    hint = QLabel("Это черновик приглашения. Готовой ссылки пока нет. Отправьте текст самостоятельно; приложение ничего не отправляет.")
    hint.setObjectName("secondary")
    hint.setWordWrap(True)
    layout.addWidget(hint)
    draft = QPlainTextEdit(INVITE_TEXT)
    draft.setObjectName("inviteDraft")
    draft.setAccessibleName("Текст приглашения")
    draft.setReadOnly(True)
    draft.setMinimumHeight(75)
    layout.addWidget(draft, 1)
    message = QLabel("")
    message.setObjectName("secondary")
    message.setWordWrap(True)
    layout.addWidget(message)
    buttons = QHBoxLayout()
    copy = QPushButton("Копировать текст")
    copy.setObjectName("copyInvite")
    copy.setAccessibleName("Копировать текст приглашения")
    close = QPushButton("Закрыть")
    close.setObjectName("closeInvite")
    close.setAutoDefault(False)
    copy.setAutoDefault(False)
    def copy_clicked():
        try:
            if copy_text(INVITE_TEXT) is False:
                raise RuntimeError("copy unavailable")
        except (OSError, RuntimeError, ValueError):
            message.setText("Не удалось скопировать. Вы можете выделить и скопировать текст вручную.")
        else:
            message.setText("Текст скопирован")
    copy.clicked.connect(copy_clicked)
    close.clicked.connect(modal.reject)
    buttons.addWidget(copy)
    buttons.addWidget(close)
    layout.addLayout(buttons)
    close.setFocus()
    return modal
