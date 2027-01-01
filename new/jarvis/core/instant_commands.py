"""Freefall-inspired instant block grammar, native to Jarvis.

Only source-owned literal Russian phrases and existing bounded typed operations.
No foreign parser, model, key chord, coordinate or URL execution.
"""
from dataclasses import dataclass
from types import MappingProxyType
import re
import unicodedata

@dataclass(frozen=True)
class Block:
    id:str
    origin:str
    op:str
    arg:str
    phrases:tuple[str,...]
    compound_phrases:tuple[str,...]=()

@dataclass(frozen=True)
class Intent:
    op:str
    arg:str=""

# Explicit one-step commands are new protected forms. Existing standalone
# legacy phrases in compound_phrases are deliberately NOT re-routed alone.
BLOCKS=(
 Block("tab.blank","instant:new_tab","browser_tab","new",(
   "открой пустую вкладку в связанном браузере","открой новую вкладку в связанном браузере",
   "создай новую вкладку в связанном браузере","создай пустую вкладку в подключенном браузере"),
   ("новая вкладка","открой новую вкладку","создай пустую вкладку")),
 Block("tab.count","instant:tabs / verified readback","browser_tab","count",(
   "сколько вкладок в связанном браузере","сколько вкладок открыто в связанном браузере",
   "посчитай вкладки в связанном браузере","посчитай вкладки в подключенном браузере"),
   ("сколько вкладок открыто","посчитай открытые вкладки")),
 Block("open.telegram","instant:open app","open","telegram",(
   "открой клиент телеграм","открой клиент telegram","запусти клиент телеграм","запусти клиент telegram")),
 Block("open.discord","instant:open app","open","discord",(
   "открой клиент дискорд","открой клиент discord","запусти клиент дискорд","запусти клиент discord")),
 Block("state.telegram","verified readback","app_state","telegram",(
   "проверь процесс телеграм","проверь процесс telegram")),
 Block("state.discord","verified readback","app_state","discord",(
   "проверь процесс дискорд","проверь процесс discord")),
 Block("state.steam","verified readback","app_state","steam",(
   "проверь процесс стим","проверь процесс steam")),
 Block("clock.time","verified readback","time","",(
   "назови текущее время","назови время сейчас")),
 Block("clock.date","verified readback","date","",(
   "назови сегодняшнюю дату","назови дату сегодня")),
)
# Compound-only media aliases rely on the existing plan-owned MediaSession.
# A new unsupported standalone spelling is clarified, never sent as a key.
_COMPOUND_MEDIA=MappingProxyType({
 "пауза текущего видео":Intent("media_pause","current"),
 "приостанови текущий плеер":Intent("media_pause","current"),
 "возобнови текущее видео":Intent("media_play","current"),
 "продолжи текущий плеер":Intent("media_play","current"),
 "весь экран текущего видео":Intent("media_fullscreen","current"),
})
_SINGLE=MappingProxyType({p:Intent(b.op,b.arg) for b in BLOCKS for p in b.phrases})
_COMPOUND=MappingProxyType({**{p:Intent(b.op,b.arg) for b in BLOCKS for p in b.compound_phrases},**_COMPOUND_MEDIA})
# The existing plan independently validates these values with _query/Step.
_SITE=r"(?:youtube|ютуб|ютубе|ютюб|ютюбе)"
_SEARCH=re.compile(rf"(?:поиск на {_SITE}\s*:\s*|ищи на {_SITE} по запросу )(.+)")
_SEARCH_HEAD=re.compile(rf"(?:поиск на {_SITE}\s*:|ищи на {_SITE} по запросу)(?:\s|$)")
_VOLUME=re.compile(r"задай системную громкость (?:на |до )?(0|[1-9][0-9]?|100)(?: ?%| процентов| процента| процент)?")
_VOLUME_HEAD=re.compile(r"задай системную громкость\b")
# An explicit linked-browser request shaped like an operation stays in the
# typed path even when unsupported. It must not fall back to legacy keys.
_LINKED_HEAD=re.compile(r"^(?:открой|создай|переключись|перейди|посчитай|сколько|покажи|найди|"
 r"прокрути|пролистай|листай|увеличь|уменьши|обнови|перезагрузи|нажми|щелкни|"
 r"кликни|введи|напечатай|скопируй|перетащи|закрой|вернись|верни|вперед|назад|"
 r"следующая|предыдущая|новая|пустая|переключи|отмени)\b")
_LINKED=re.compile(r"\bв (?:связанном|подключенном) браузере\b")
_POLITE=re.compile(r"^(?:(?:пожалуйста|слушай|можешь|можно)[, ]+)+")
# Added only to separator lookahead (not generic free-text operand splitting).
COMPOUND_HEAD=r"новая вкладка|пустая вкладка|сколько вкладок|назови|задай|пауза текущего видео|приостанови|возобнови|весь экран текущего видео|поиск на|ищи|переключись"

def clean(text):
    if type(text) is not str or not 1<=len(text)<=800 or any(c in text for c in "\r\n\t"):return ""
    s=unicodedata.normalize("NFC"," ".join(text.casefold().replace("ё","е").split())).strip(" ,.!?;")
    return _POLITE.sub("",s).strip(" ,.!?;")

def match(text,*,compound=False):
    s=clean(text)
    if not s:return None
    if hit:=_SINGLE.get(s):return hit
    if compound and (hit:=_COMPOUND.get(s)):return hit
    if m:=_SEARCH.fullmatch(s):
        return Intent("search",m[1]) if 1<=len(m[1])<=142 and m[1].isprintable() else None
    if m:=_VOLUME.fullmatch(s):return Intent("volume",m[1])
    return None

def typed_only(text):
    """Only new exact blocks and their shaped invalid forms, no old key aliases."""
    s=clean(text)
    if not s:return False
    body=s.removeprefix("не ")
    return bool(body in _SINGLE or body in _COMPOUND_MEDIA or _SEARCH.fullmatch(body) or _SEARCH_HEAD.match(body)
                or _VOLUME_HEAD.match(body) or (_LINKED_HEAD.match(body) and _LINKED.search(body)))

TAB_LABELS=MappingProxyType({
 "new":"Открыть пустую вкладку в связанном браузере",
 "count":"Посчитать вкладки в связанном окне",
})
