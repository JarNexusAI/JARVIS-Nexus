"""Desktop Discord navigation helpers; do not read private messages or send/delete content."""
from __future__ import annotations

import re


def _focus():
    from . import apps
    result = apps.discord_show()
    if not result:
        raise RuntimeError("Не удалось открыть или активировать Discord.")
    import time
    time.sleep(0.25)


def _paste(text: str):
    import pyautogui
    import pyperclip
    pyperclip.copy(str(text)[:300])
    pyautogui.hotkey("ctrl", "v")
    pyautogui.press("enter")


def unread_inbox() -> str:
    from . import apps
    if apps._chat_selected_rust():
        return apps._rust_problem("unread inbox shortcut not confirmed")
    _focus()
    import pyautogui
    pyautogui.hotkey("ctrl", "shift", "i")
    return "Открыл раздел входящих Discord. Проверьте вкладки «Непрочитанные» и «Упоминания» в самом приложении."


def search_messages(query: str, sender: bool = False) -> str:
    from . import apps
    if apps._chat_selected_rust():
        return apps.chat_open_search()
    query = " ".join(str(query).split()).strip()[:180]
    if not query:
        raise ValueError("Укажите текст или имя автора для поиска в Discord.")
    if any(ord(c) < 32 for c in query):
        raise ValueError("Запрос содержит недопустимые управляющие символы.")
    _focus()
    import pyautogui
    pyautogui.hotkey("ctrl", "f")
    import time
    time.sleep(0.15)
    _paste(("from:" + query) if sender else query)
    return "Открыл поиск Discord с запросом «" + (("from:" if sender else "") + query) + "». Результаты показывает сам Discord; JARVIS не читает личную переписку из локальных файлов."


def recent_messages() -> str:
    from . import apps
    if apps._chat_selected_rust():
        return apps.chat_open_search()
    _focus()
    import pyautogui
    pyautogui.hotkey("ctrl", "f")
    return "Открыл поиск Discord. Введите запрос или используйте фильтр from:имя для поиска автора."


def validate_sender(value: str) -> str:
    value = " ".join(str(value).split()).strip()
    if not value or len(value) > 80 or not re.fullmatch(r"[\w .@#-]+", value, flags=re.UNICODE):
        raise ValueError("Проверьте имя пользователя Discord.")
    return value
