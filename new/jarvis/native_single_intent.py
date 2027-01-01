"""Finite explicit polite native commands; no model, discovery, or execution.

Only already supported fixed targets and exact action forms are mapped.
This is not a general language parser: no unknown app/path, suffix,
alternative, condition, or compound can become a native instruction.
"""
import re
from types import MappingProxyType

_TARGETS=MappingProxyType({
 "калькулятор":"калькулятор","calculator":"калькулятор",
 "блокнот":"блокнот","notepad":"блокнот",
 "проводник":"проводник","explorer":"проводник",
 "браузер":"браузер","браузер джарвиса":"браузер",
 "ютуб":"ютуб","youtube":"youtube","гугл":"гугл","google":"google",
 "телеграм":"telegram","telegram":"telegram","дискорд":"discord","discord":"discord",
 "стим":"steam","steam":"steam",
})
_POLITE=re.compile(r"^(?:пожалуйста,?\s+|будь добр,?\s+)")
_SUFFIX=re.compile(r"(?:,?\s+пожалуйста|,?\s+будь добр)$")
_MODAL=r"(?:можешь(?: мне)?|мне нужно|мне надо|хочу)"
_OPEN=re.compile(_MODAL+r" (открыть|запустить) (?:приложение |программу )?(.+)")
_OPEN_GROUP=re.compile(r"давай (откроем|запустим) (?:приложение |программу )?(.+)")
_VOLUME=re.compile(r"(?:сделай|"+_MODAL+r" сделать|давай сделаем) (?:звук|громкость) (тише|громче)")
_MEDIA=MappingProxyType({
 "включить сериал сверхъестественное":"включи сериал сверхъестественное",
 "открыть сериал сверхъестественное":"включи сериал сверхъестественное",
 "включить следующую серию":"включи следующую серию",
 "поставить видео на паузу":"поставь видео на паузу",
 "продолжить видео":"продолжи видео",
 "развернуть видео на весь экран":"разверни видео на весь экран",
})
_MEDIA_HEAD=re.compile(_MODAL+r" (.+)")
def _clean(text):
    if type(text) is not str or not 1<=len(text)<=180 or not text.isprintable():return ""
    clean=" ".join(text.casefold().replace("ё","е").split())
    clean=clean.strip(" .!?")
    clean=_POLITE.sub("",clean,count=1)
    return _SUFFIX.sub("",clean,count=1).strip()

def canonical(text):
    """Exact canonical invocation for one supported explicit native action."""
    t=_clean(text)
    if not t:return None
    m=_OPEN.fullmatch(t) or _OPEN_GROUP.fullmatch(t)
    if m:
        target=_TARGETS.get(m[2])
        return "открой "+target if target is not None else None
    if m:=_VOLUME.fullmatch(t):return m[1]
    if m:=_MEDIA_HEAD.fullmatch(t):return _MEDIA.get(m[1])
    return None

def recover(text):
    """Only a rejected/unsupported single native phrase, never an approved plan."""
    direct=canonical(text)
    if direct is None:return None
    from .core.assistant_plan import literal_steps
    from .core.qwen_proposal import compile_proposal
    if literal_steps(text) or compile_proposal(text) is not None:return None
    return direct

def clarification(text):
    """Fixed missing-target hints, only for exact incomplete action phrases."""
    t=_clean(text)
    if re.fullmatch(r"(?:открой|запусти|"+_MODAL+r" (?:открыть|запустить))(?: приложение| программу| сайт)?",t):
        return "Уточните точное название приложения или сайта. Ничего не запущено."
    if re.fullmatch(r"(?:найди|поищи|"+_MODAL+r" (?:найти|поискать))(?: (?:на|в) (?:ютубе?|youtube))?",t):
        return "Укажите, что именно найти. Ничего не запущено."
    if re.fullmatch(r"(?:сделай|поставь|измени|"+_MODAL+r" (?:сделать|поставить|изменить)) (?:звук|громкость)",t):
        return "Укажите громкость в процентах или скажите «тише» либо «громче». Ничего не изменено."
    return None
