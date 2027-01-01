"""Explicit literal-text transformation, no OS clipboard or native input.

The old clipboard/SendInput path cannot attest a selected non-password field,
its owning foreground document, or the clipboard writer. A delayed restoration
can also erase a newer user copy. Until a separate, verified selection adapter
and permission flow exist, the legacy selection commands fail closed.
"""
from __future__ import annotations

import re

MAX_TEXT = 200_000
MAX_REPLACE_TERM = 512

class SelectionUnavailable(RuntimeError):
    """A fixed diagnostic, never includes selected or clipboard contents."""

_UNAVAILABLE = ("Выделение и приложение не подтверждены. Автоматическая обработка выделения пока недоступна. "
                "Напишите «открой обработку текста» в Jar, затем вручную введите или вставьте текст в отдельное окно. "
                "Буфер обмена и приложение не менял.")
_TRANSLATE_UNAVAILABLE = ("Выделение и приложение не подтверждены. Ничего не считывал и не отправлял. "
                          "Для внешнего перевода нужны предварительный просмотр и отдельное согласие "
                          "на передачу текста сервису.")


def read_selection(reader=None) -> str:
    # Signature retained for existing command/workflow callers. Never invoke
    # an externally supplied reader without a verified selected-text source.
    raise SelectionUnavailable(_UNAVAILABLE)


def transform_selection(mode: str, old: str | None = None, new: str | None = None) -> str:
    # No implicit clipboard reads, paste or fallback.
    raise SelectionUnavailable(_UNAVAILABLE)


def translate_selection(target_lang: str = "en", opener=None) -> str:
    # User's request to translate is not specific consent to disclose unknown
    # selected content to a third-party service. No URL is constructed.
    raise SelectionUnavailable(_TRANSLATE_UNAVAILABLE)


def transform_text(text: str, mode: str, old: str | None = None, new: str | None = None) -> str:
    """Pure local helper for explicitly supplied literal text only.

    It never reads an app, clipboard or screen; the caller is responsible
    for obtaining user-provided literal content and for displaying it safely.
    No I/O, paste, translation or speech authority is derived.
    """
    if type(text) is not str or len(text)>MAX_TEXT or type(mode) is not str:
        raise ValueError("Недопустимый формат или объём текста.")
    if mode == "upper":
        value = text.upper()
    elif mode == "lower":
        value = text.lower()
    elif mode == "capitalize":
        value = text[:1].upper() + text[1:]
    elif mode == "title":
        value = text.title()
    elif mode == "spaces":
        value = re.sub(r"[ \t]+", " ", text)
        value = re.sub(r" *\n *", "\n", value).strip()
    elif mode == "replace":
        if type(old) is not str or not old or len(old)>MAX_REPLACE_TERM or (new is not None and (type(new) is not str or len(new)>MAX_REPLACE_TERM)):
            raise ValueError("Недопустимый формат или объём замены.")
        replacement = new or ""
        pattern = re.compile(re.escape(old), re.IGNORECASE)
        # Bound expansion before allocating output; replacements are literal,
        # not regex back-references or instructions.
        if len(replacement)>len(old):
            growth=len(replacement)-len(old)
            size=len(text)
            for _ in pattern.finditer(text):
                size+=growth
                if size>MAX_TEXT:
                    raise ValueError("Результат превышает допустимый объём.")
        value = pattern.sub(lambda _:replacement, text)
    else:
        raise ValueError("Неизвестный режим обработки текста.")
    if len(value)>MAX_TEXT:
        raise ValueError("Результат превышает допустимый объём.")
    return value
