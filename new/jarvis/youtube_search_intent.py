"""One explicit YouTube search, never playback or an arbitrary second action."""
import re
from .core.assistant_capabilities import valid_argument

_START=r"(?:открой|запусти)\s+(?:мне\s+)?(?:youtube|ютуб|ютюб)"
_CONNECT=r"(?:\s*,\s*(?:и\s+)?|\s+и\s+)(?:(?:вбей|введи|напиши)\s+в\s+поиск(?:е)?|найди(?:\s+в\s+поиске)?|выполни\s+поиск)"
_HEAD=re.compile(r"^(?:не\s+)?"+_START+_CONNECT+r"\b",re.I)
_FULL=re.compile(_START+_CONNECT+r"\s+(.+)",re.I)
# Unquoted "open YouTube <query>" means search only. A quoted title or
# explicit video/clip noun retains the existing exact-title command path.
_SHORT=re.compile(r"открой\s+(?:мне\s+)?(?:youtube|ютубе?)\s+(?=\S)(?!(?:видео|ролик)\b|[\"'«“<])(.+)",re.I)
_EXTRA=re.compile(r"\b(?:вбей|введи|напиши|отправь|удали|закрой|включи|выключи|останови|переключи|скачай|нажми|поставь|создай|выполни|сохрани|после|затем|потом|либо|или|если|кроме|не)\b",re.I)

def _text(raw):
    if type(raw) is not str or not 1<=len(raw)<=300 or any(ord(c)<32 or 127<=ord(c)<160 for c in raw):return ""
    return raw.strip().strip(" .!?")

def is_request(raw):
    s=_text(raw)
    return new_tab_reserved(raw) or bool(s and (_HEAD.match(s) or _SHORT.fullmatch(s) or _FIND_ONE.fullmatch(s) and query(s) is not None))

def is_short_search(raw):
    s=_text(raw)
    return bool(s and not new_tab_reserved(raw) and _SHORT.fullmatch(s) and not _FULL.fullmatch(s))

_BY = re.compile(_START+r"\s+(?:по\s+запросу|с\s+запросом)\s+(.+)",re.I)
_PAIR = re.compile(r"(.+?)\s*,?\s+и\s+открой\s+(?:там\s+)?(первое|второе|третье|первый|второй|третий|(?:[1-9]|10)-(?:е|й)|[1-9]|10|один|одно|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять)\s+(видео|ролик(?:а|ов)?)",re.I)

def _ordinal_parts(raw):
    text=_text(raw)
    if not text or not is_request(text):return None
    pair=_PAIR.fullmatch(text)
    if not pair:return None
    first,number,noun=pair.groups()
    m=_BY.fullmatch(first) or _FULL.fullmatch(first) or _FIND_ONE.fullmatch(first)
    if not m:return None
    value=m[1].strip()
    if len(value)>2 and (value[0],value[-1]) in (('"','"'),("'","'"),("«","»"),("“","”")):
        value=value[1:-1].strip()
    if not re.fullmatch(r"[\w -]{1,140}",value) or re.search(r"\b(?:и|а|открой|запусти|найди|покажи)\b",value,re.I):return None
    if query(first)!=value:return None
    return value,number.casefold(),noun.casefold()

def ordinal_request(raw):
    """Exactly one explicit ordinal, never a cardinal video count."""
    parts=_ordinal_parts(raw)
    if not parts:return None
    value,number,noun=parts
    if noun not in ("видео","ролик"):return None
    suffix="-е" if noun=="видео" else "-й"
    if number.endswith(suffix) and number[:-2].isdecimal():return value,int(number[:-2])
    words=("первое","второе","третье") if noun=="видео" else ("первый","второй","третий")
    if number not in words:return None
    return value,words.index(number)+1

def ambiguous_ordinal_request(raw):
    # The closed pair exists but does not specify a single valid ordinal.
    return _ordinal_parts(raw) is not None and ordinal_request(raw) is None

def _query_value(body):
    body=body.strip()
    from .core.assistant_plan import _query
    checked=_query(body.casefold().replace("ё","е"))
    if checked is None:return None
    quoted=len(body)>1 and (body[0],body[-1]) in {('"','"'),("'","'"),("«","»"),("“","”")}
    value=body[1:-1].strip() if quoted else body
    if not valid_argument("search",value) or (not quoted and _EXTRA.search(value)):return None
    return value

# Explicit tab modifiers are never search operands unless quoted as a literal
# query. The reservation is separate from the exact positive execution grammar.
_NEW=r"\bв\s+новой\s+вкладке"
_TAB=r"\b(?:в|на)\s+(?:(?:новой|текущей|этой|той\s+же|другой)\s+вкладке|новом\s+окне)\b"
_FIND=r"(?:найди|поищи)\s+(?:на|в)\s+(?:youtube|ютубе?|ютюбе?)"
_FIND_ONE=re.compile(_FIND+r"\s+(.+)",re.I)
_NT_HEAD=re.compile(r"^(?:(?:не\s+)?(?:"+_START+r"|"+_FIND+r")|не\s+(?:открывай|открывать|запускай|запускать)\s+(?:мне\s+)?(?:youtube|ютуб|ютюб))\b",re.I)
_NT_WRAPPER=re.compile(r"^(?:(?:/ai|/ии|ии|qwen|спроси нейросеть)(?=$|[ ,:])[, :]*|(?:план qwen|составь план (?:через )?qwen)\s*:\s*)",re.I)
_NT_HOME=re.compile(_START+r"\s+"+_NEW,re.I)
_NT_PREFIX=re.compile(_START+r"\s+"+_NEW+r"\s+по\s+запросу\s+(.+)",re.I)
_NT_SUFFIX=re.compile(r"(?:"+_START+r"\s+по\s+запросу|"+_FIND+r")\s+(.+?)\s*[, ]\s*"+_NEW,re.I)


def _outside_tab_quotes(text):
    out=[];closing=None;pairs={'"':'"',"'":"'","«":"»","“":"”"}
    for ch in text:
        if closing is not None:
            if ch==closing:closing=None
            out.append(' ')
        elif ch in pairs:
            closing=pairs[ch];out.append(' ')
        else:out.append(ch)
    return ''.join(out),closing is None


def new_tab_reserved(raw):
    if type(raw) is not str:return False
    text=raw[:512].strip().strip(" .!?")
    for _ in range(3):
        wrapper=_NT_WRAPPER.match(text)
        if wrapper is None:break
        text=text[wrapper.end():]
    if not _NT_HEAD.match(text):return False
    outside,closed=_outside_tab_quotes(text)
    # Malformed unmatched quotation must not turn a tab command into a search.
    return bool(re.search(_TAB,outside,re.I) or not closed and re.search(_TAB,text,re.I))


def new_tab_request(raw):
    """Tuple (query,) with None for homepage; no implicit/current-tab action."""
    text=_text(raw)
    if not text:return None
    outside,closed=_outside_tab_quotes(text)
    if not closed or len(re.findall(_TAB,outside,re.I))!=1:return None
    if _NT_HOME.fullmatch(text):return (None,)
    m=_NT_PREFIX.fullmatch(text) or _NT_SUFFIX.fullmatch(text)
    if m is None:return None
    value=_query_value(m[1])
    return (value,) if value is not None else None


def query(raw):
    if new_tab_reserved(raw):return None
    s=_text(raw)
    direct=_FIND_ONE.fullmatch(s)
    if direct:
        operand=direct[1]
        if not re.fullmatch(r"[\w \-«»]{1,140}",operand) or re.search(r"\b(?:и|а|открой|запусти|найди|покажи|следующее|там|его|второе|первое|третье)\b",operand,re.I):return None
        if ("«" in operand or "»" in operand) and not re.fullmatch(r"«[\w \-]+»",operand):return None
        return _query_value(operand)
    m=_BY.fullmatch(s) or _FULL.fullmatch(s) or _SHORT.fullmatch(s)
    return _query_value(m[1]) if m else None


def perform_new_tab(raw,browser_module,youtube_module,problem,*,owner):
    parsed=new_tab_request(raw)
    if parsed is None:return problem("Уточните: открыть YouTube в новой вкладке или выполнить поиск в ней по запросу. Ничего не открыто.")
    if not callable(owner) or not owner():return problem("Поиск отменён.")
    if not browser_module.extension_mode_enabled():return problem("Для новой вкладки подключите расширение JARVIS. Ничего не открыто.")
    if parsed[0] is None:return youtube_module.open_home_new_tab(browser_module,owner=owner)
    return youtube_module.search_explicit_only(parsed[0],browser_module,deictic_owner=owner,new_tab=True)


def host_search_action(raw):
    """Only the explicitly scoped raw user search, not a short generic title."""
    s=_text(raw)
    return query(raw) if s and (_BY.fullmatch(s) or _FULL.fullmatch(s) or _FIND_ONE.fullmatch(s)) else None

from dataclasses import dataclass

@dataclass(frozen=True,slots=True)
class PlaybackPlan:
    """Only an explicit request to play THIS result can create the final edge."""
    query:str|None
    index:int
    there:bool

_PLAY_ORD=re.compile(
    r"(?:(?P<head>.+?)(?:\s*,?\s+и(?:\s+(?:затем|потом))?|\s*,\s*(?:а\s+)?(?:затем|потом)|\s+а\s+(?:затем|потом))\s+)?"
    r"(?:включи|запусти|воспроизведи)\s+(?:мне\s+)?(?P<there>там\s+)?"
    r"(?P<index>[а-яё]{4,13}|(?:[1-9]|10)-[ей])(?:\s+(?P<noun>видео|ролик))?",re.I)

def playback_request(raw):
    from .youtube_result_intent import deictic_index
    s=_text(raw)
    if not s or not re.search(r"\b(?:включи|запусти|воспроизведи)\b",s,re.I):return None
    m=_PLAY_ORD.fullmatch(s)
    if not m:return None
    there=bool(m["there"])
    noun,word=m["noun"],m["index"].casefold()
    if not noun and not there:return None
    if noun:
        suffix=("ое","ье","-е") if noun.casefold()=="видео" else ("ой","ый","ий","-й")
        if not word.endswith(suffix):return None
    index=deictic_index("открой там "+word)
    if index is None:return None
    head=m["head"]
    if head is None:return PlaybackPlan(None,index,there)
    if new_tab_reserved(raw):return None
    value=host_search_action(head)
    if (not value or not re.fullmatch(r"[\w -]{1,140}",value)
            or re.search(r"\b(?:и|а|открой|включи|запусти|найди|покажи|воспроизведи|потом|затем|если|не)\b",value,re.I)):
        return None
    return PlaybackPlan(value,index,there)

def host_pair(raw):
    media=playback_request(raw)
    if media is not None:return media
    pair=ordinal_request(raw)
    if pair:return pair
    from .youtube_result_intent import deictic_index
    index=deictic_index(raw)
    if index is not None:return (None,index)
    value=host_search_action(raw)
    return (value,None) if value is not None else None

def perform(raw,browser_module,youtube_module,problem,*,explicit=True,deictic_owner=None):
    """Only explicit source-owned query and pre-existing signed manual launch guard."""
    if new_tab_reserved(raw):return problem("Новая вкладка доступна только по прямому запросу пользователя. Ничего не открыто.")
    value=query(raw)
    if value is None:return problem("Уточните один поисковый запрос YouTube. Ничего не открывал.")
    if not explicit:return problem("Новый поиск YouTube доступен по явной команде пользователя.")
    try:
        if deictic_owner is not None and not deictic_owner():return problem("Поиск отменён.")
        manual=browser_module.manual_open_disconnected("найди на YouTube "+value)
        if manual is not None:return manual
        if not browser_module.extension_mode_enabled():
            return problem("Для подтверждённого поиска подключите расширение JARVIS в настройках браузера.")
        if deictic_owner is not None:return youtube_module.search_explicit_only(value,browser_module,deictic_owner=deictic_owner)
        return youtube_module.search_explicit_only(value,browser_module)
    except (RuntimeError,OSError,ValueError,TypeError,KeyError):
        return problem("Не удалось подтвердить поиск YouTube. Проверьте связанное окно или подключение расширения. Автоматический повтор не отправляю.")
