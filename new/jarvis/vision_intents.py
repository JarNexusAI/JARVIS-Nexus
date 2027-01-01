"""Deterministic, mode-scoped Russian shortcuts for the seven own Jar pages.

This module neither observes UI nor executes anything. It returns only fixed
canonical strings accepted by the existing guarded route handlers. Ambiguous,
negated, compound, uncertain or unknown requests remain unhandled.
"""
from __future__ import annotations
import re

# Canonical labels are the exact lowercase keys accepted by both the static
# screen aliases and the own-navigation handler. Variations are enumerated;
# no transliteration, fuzzy matching or dynamic labels.
_GROUPS={
    "главная":("главная","главную","главной","главный экран","главную страницу","главная страница"),
    "настройки":("настройки","настройках","настроек","настройкам"),
    "планирование":("планирование","планировании","планированию"),
    "сценарии":("сценарии","сценариях","конструктор","конструкторе","конструктору","сценариям"),
    "команды":("команды","командах","команд","командам"),
    "диагностика":("диагностика","диагностику","диагностике"),
    "справка":("справка","справку","справке","сведения","сведениях","справке"),
}
_LABEL={alias:key for key,aliases in _GROUPS.items() for alias in aliases}

# Specific non-overlapping verbs preserve the user's intended action.
# "покажи настройки" is intentionally excluded: it could mean display,
# highlight, or navigate. "где" alone always remains read-only.
_FORMS=(
    ("find",r"(?:где(?: находится| находятся)?|найди) "),
    ("outline",r"(?:покажи,? где(?: находится| находятся)?|подсвети|выдели) "),
    ("navigate",r"(?:открой(?: вкладку)?|перейди в|перейди к|перейди на(?: вкладку| страницу)?) "),
    ("ocr",r"(?:распознай|проверь зрением) "),
)
_QUALIFIED={
    "find":"найди кнопку {} в jar",
    "outline":"подсвети кнопку {} в jar",
    "navigate":"открой {} в jar",
    "ocr":"проверь зрением кнопку {} в jar",
}
# Only common ASCII spaces, Russian letters, ASCII Jar suffix and one
# optional comma in enumerated verbs. Reject Unicode controls and invisible
# text instead of treating it as whitespace or repairing it.
_SAFE=re.compile(r"[А-Яа-яЁёJjAaRr ,.!?]{1,90}\Z")
_PAGE=r"([а-яё ]{1,22})(?: в jar)?"
_PATTERNS=tuple((kind,re.compile(prefix+_PAGE+r"\Z")) for kind,prefix in _FORMS)

def canonicalize(text, *, active=False):
    """Canonical fixed existing route text, or None; never dispatch."""
    if active is not True or type(text) is not str or not _SAFE.fullmatch(text):
        return None
    clean=" ".join(text.casefold().split(" "))
    clean=" ".join(clean.split()).strip()
    mark=clean[-1:] if clean[-1:] in (".","!","?") else ""
    if mark:clean=clean[:-1].rstrip()
    # One punctuation terminator only. A question cannot authorize action.
    for kind,pattern in _PATTERNS:
        match=pattern.fullmatch(clean)
        if match is None:continue
        if mark=="?" and kind in ("navigate","ocr"):return None
        label=_LABEL.get(match.group(1))
        if label is None:return None
        return _QUALIFIED[kind].format(label)
    return None



