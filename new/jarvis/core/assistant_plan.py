"""A model can classify steps. Only literal, independently matched user spans supply arguments."""
from contextvars import ContextVar
from functools import wraps
from dataclasses import dataclass, field, replace
from datetime import datetime
import re
import secrets
import threading
import time
from urllib.parse import quote_plus, urlsplit, parse_qs
from .registry import ActionDefinition, ParameterSpec
from .app_conditions import Condition, State, valid as valid_condition, parse_prefix, guarded, process_state, PROCESS_ALIASES
from .assistant_capabilities import BY_OP, LABELS, APP_LABELS, MAX_STEPS, PRIVATE_SEARCH, valid_argument, plan_schema, plan_system
from . import instant_commands
from .assistant_browser_plan import perform_tab
from .assistant_media_plan import MEDIA_OPS, MediaSession, valid_graph_media, media_label
from .plan_player import PlanPlayer

APPS = {"telegram":("Telegram","Telegram.exe"), "discord":("Discord","Discord.exe"), "steam":("Steam","steam.exe")}
NAMES = {"дискорд":"discord","discord":"discord","телеграм":"telegram","телеграмм":"telegram","telegram":"telegram"}
SMALL = "ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split()
LEVEL_WORDS={word:i for i,word in enumerate(SMALL)}
for tens,word in enumerate("двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split(),2):
    LEVEL_WORDS[word]=tens*10
    LEVEL_WORDS.update({word+" "+SMALL[i]:tens*10+i for i in range(1,10)})
LEVEL_WORDS["сто"]=100
# A bounded deterministic grammar: no arbitrary model-provided action/argument.
VERBS = (r"открой|открыть|запусти|запустить|включи|включить|зайди|перейди|сверни|свернуть|"
         r"закрой|закрыть|выключи|разверни|найди|поищи|поставь|установи|сделай|выставь|"
         r"увеличь|уменьши|измени|скажи|сказать|покажи|показать|сообщи|сообщить|посчитай|напомни|удали|отправь|"
         r"купи|перезагрузи|сохрани|скачай|нажми|напиши|выполни|заблокируй|не|вбей|введи|покажи|убери|зайди|переключи|проверь|установить|выставить|запустить|выключить|свернуть|закрыть|открыть|найти|поискать")
MEDIA_HEAD = r"продолжи|пауза|останови|следующая серия|следующий эпизод"
CONNECTOR = r"(?:(?:и |а )?(?:потом|затем|после этого|после чего|далее)|и|а|теперь)"
JOIN = re.compile(
    rf"(?:[,;.!?]+\s*(?:{CONNECTOR} )?| {CONNECTOR} )(?=(?:{VERBS}|{MEDIA_HEAD}|{instant_commands.COMPOUND_HEAD}|громкость)\b)"
    rf"| (?=(?:{VERBS})\b)"
)
# These are not yet supported by the executable plan. They must never be
# silently discarded or passed to a broad legacy matcher as a partial command.
CONSTRAINT = re.compile(
    r"\b(?:не|кроме|только|но|вместо|если|иначе|когда|пока|после того как|"
    r"до тех пор|одновременно|параллельно|каждый|как только|через|с условием|без|исключая|за исключением|или|либо)\b"
)
ACTION_HEAD = re.compile(rf"^(?:{VERBS}|{MEDIA_HEAD}|{instant_commands.COMPOUND_HEAD})\b")
PREFIX = re.compile(r"^(?:(?:слушай|можешь|можете|мне нужно|нужно|сначала|а теперь|теперь|пожалуйста|давай|будь добр|будь добра|можешь|можно|не мог бы|не могла бы)[, ]+)+")
EXTRA_PREFIX = re.compile(r"\b(?:слушай|можешь|можете|мне нужно|нужно)\b")
PLAN_SCHEMA = plan_schema()
PLAN_SYSTEM = plan_system()

@dataclass(frozen=True)
class Step:
    op: str
    arg: str = ""
    # Zero-based preceding step indices, bound by the independently parsed plan.
    requires: tuple[int, ...] = field(default=(), compare=False)
    condition: Condition | None = None
    semantic_alias: bool = False
    semantic_window: object = field(default=None,repr=False)

    @property
    def label(self):
        action=self._action_label()
        return self.condition.label+", то "+action if self.condition is not None else action

    def _action_label(self):
        if self.op in MEDIA_OPS:return media_label(self.op,self.arg)
        if self.op=="browser_tab":return instant_commands.TAB_LABELS[self.arg]
        if self.op in ("open","minimize","close"):
            return LABELS[self.op]+" "+APPS[self.arg][0]+(" (уже запущенное окно по псевдониму)" if self.semantic_alias else "")
        if self.op=="app_state":
            return LABELS[self.op]+" "+APP_LABELS[self.arg]
        if self.op=="search":
            return "Найти на YouTube «"+self.arg+"»"
        if self.op=="volume":
            return "Громкость "+self.arg+"%"
        return LABELS[self.op]


def normalize(text):
    return " ".join(text.casefold().replace("ё","е").split()).strip(" ,.!?;")


def _clean_part(text):
    return PREFIX.sub("",text).strip(" ,.!?;")


_QUOTE_MARKS=re.compile(r"[\"'«»“”]")
_QUOTE_PAIRS={'"':'"',"'":"'",'«':'»','“':'”'}


def _outside_quotes(text):
    if type(text) is str:
        # Most commands contain no quotes: one C-level regex search.
        # For quoted commands, only inspect quote markers and replace the
        # exact original span by spaces, preserving offsets and nesting rules.
        quote=None;start=0;pos=0;parts=[]
        for found in _QUOTE_MARKS.finditer(text):
            c=found.group();i=found.start()
            if quote is not None:
                if c==quote:
                    parts.append(text[pos:start]);parts.append(" "*(i-start+1));pos=i+1;quote=None
            elif c in _QUOTE_PAIRS:
                quote=_QUOTE_PAIRS[c];start=i
            else:return None
        if quote is not None:return None
        if not parts:return text
        parts.append(text[pos:]);return "".join(parts)
    # Keep historical behavior for non-str inputs (not used by command route).
    # Expose only unquoted spans to separators/constraint checks. Quoted text is
    # literal user search data, not an action or a negation.
    quote=None
    mask=[]
    pairs={'"':'"',"'":"'",'«':'»','“':'”'}
    for c in text:
        if quote:
            mask.append(" ")
            if c==quote:quote=None
        elif c in pairs:
            quote=pairs[c];mask.append(" ")
        elif c in ("»","”"):
            return None
        else:mask.append(c)
    return None if quote else "".join(mask)



def _segments(text):
    clean=_clean_part(normalize(text))
    outside=_outside_quotes(clean)
    if outside is None:return []
    # Use the original offsets for literal queries. Don't split on words inside quotes.
    result=[]
    pos=0;sequential=False
    for m in JOIN.finditer(outside):
        part=clean[pos:m.start()].strip(" ,.!?;")
        if not part:
            continue
        result.append((part,sequential))
        sequential=bool(re.search(r"\b(?:потом|затем|после этого|после чего|далее)\b",m.group()))
        pos=m.end()
    tail=clean[pos:].strip(" ,.!?;")
    if tail:result.append((tail,sequential))
    return result


def split(text):
    return [part for part,_ in _segments(text)]


def constrained(text):
    if type(text) is not str or not text.strip():return False
    outside=_outside_quotes(normalize(text))
    if outside is None:return True
    # Strip a polite idiom 'не мог бы ...' but never strip a true negative.
    outside=_clean_part(outside)
    return bool(CONSTRAINT.search(outside))


def action_like(text):
    clean=_clean_part(normalize(text))
    return bool(ACTION_HEAD.match(clean) or re.match(r"^(?:громкость|если|когда|пока|после того как|сначала|через|одновременно|параллельно)\b",clean))


def compound_hint(text):
    # New single typed phrases also need the protected plan route. The host
    # uses this predicate before broad legacy or fuzzy macro matching.
    if requires_plan(text):return True
    return _compound_hint_static(text)


def _compound_hint_static(text):
    if not action_like(text):return False
    outside=_outside_quotes(_clean_part(normalize(text)))
    if outside is None:return True
    # Search query conjunctions need not denote an action. A separate recognized
    # verb is already handled by _segments; exact legacy/custom triggers win.
    if re.match(r"^(?:найди|поищи|открой (?:в|на) (?:ютубе?|youtube|ютюбе?))\b",outside):return False
    return bool(re.search(r"\b(?:и|затем|потом|после этого|далее)\b",outside))



def _query(text):
    text=text.strip()
    pairs={'"':'"',"'":"'",'«':'»','“':'”'}
    quoted=bool(text and text[0] in pairs and text[-1]==pairs[text[0]])
    if quoted:text=text[1:-1].strip()
    # Unquoted command-like words/constraints are ambiguous, never a search operand.
    if not 1<=len(text)<=140:return None
    if not re.fullmatch(r"[\w -]+",text,flags=re.UNICODE) or PRIVATE_SEARCH.search(text):return None
    if not quoted and (CONSTRAINT.search(text) or re.search(rf"\b(?:{VERBS})\b",text)):return None
    return text


def _percent(value):
    if re.fullmatch(r"[0-9]{1,3}",value):n=int(value)
    else:n=LEVEL_WORDS.get(value)
    return None if n is None or not 0<=n<=100 else str(n)


def _legacy_match(part,last_app="",youtube=False):
    part=_clean_part(re.sub(r"^(?:повтори|теперь) ","",normalize(part)))
    if constrained(part):return None
    if part in ("скажи время","сколько времени","который час","покажи время","какое сейчас время",
                "сколько сейчас времени","сообщи время","какой сейчас час","сказать время","показать время","сообщить время"):
        return Step("time")
    if part in ("скажи дату","покажи дату","какой сегодня день","какое сегодня число",
                "какая сегодня дата","сообщи дату","сказать дату","показать дату","сообщить дату"):
        return Step("date")
    if re.fullmatch(r"(?:открой|открыть|запусти|запустить|включи|включить|зайди на|перейди на) (?:ютуб|youtube|ютюб)",part):
        return Step("youtube")
    if part in ("сверни","свернуть","закрой","закрыть","разверни") and last_app in APPS:
        return Step("minimize" if part.startswith("свер") else "close" if part.startswith("закр") else "open",last_app)
    app=re.fullmatch(r"(открой|открыть|запусти|запустить|сверни|свернуть|закрой|закрыть|разверни) (?:мой )?(дискорд|дискорда|discord|телеграмм?|телеграмма|telegram|его|ее)",part)
    if app:
        target=NAMES.get(app[2],{"дискорда":"discord","телеграмма":"telegram"}.get(app[2],last_app if app[2] in ("его","ее") else ""))
        if target in APPS:
            op="minimize" if app[1] in ("сверни","свернуть") else "close" if app[1] in ("закрой","закрыть") else "open"
            return Step(op,target)
    level=re.fullmatch(r"(?:(?:поставь|сделай|установи|выставь|измени|увеличь|уменьши) )?громкость (?:(?:на|до|в) )?([0-9]{1,3}|[а-я]+(?: [а-я]+)?)(?: ?%| процент(?:ов|а)?)?",part)
    if level:
        # Relative 'увеличь/уменьши на' is intentionally unsupported.
        if part.startswith(("увеличь","уменьши")) and " до " not in part:return None
        # The second optional number word can greedily include the unit itself.
        value=_percent(re.sub(r" процент(?:ов|а)?$","",level[1]))
        if value is not None:return Step("volume",value)
    # "открой в ютубе ..." is an explicit search, not a request for arbitrary links.
    direct=re.fullmatch(r"(?:открой|поищи|найди) (?:в|на) (?:ютубе?|youtube|ютюбе?) (.+)",part)
    search=re.fullmatch(r"(?:найди|поищи) (?:на (?:ютубе?|youtube|ютюбе?) )?(.+)",part)
    if direct or (search and youtube):
        query=_query(direct[1] if direct else search[1])
        if query is not None:return Step("search",query)
    return None



# Strict additional literal forms. No open-ended app matching, site inference,
# relative volume guessing, or generic shell dispatch.
_NUM=r"([0-9]{1,3}|[а-я]+(?: [а-я]+)?)"
_UNIT=r"(?: ?%| процент(?:ов|а)?)?"
_LEVEL_NEW=re.compile(
    rf"(?:(?:сделай|поставь|установи|установить|выставь|выставить|переключи|измени|изменить) (?:уровень звука|звук|громкость)|"
    rf"(?:нужна громкость|громкость мне|громкость ровно|пусть громкость будет|громкость должна быть|уровень звука)) "
    rf"(?:(?:до|на|в) )?{_NUM}{_UNIT}"
)
_APP_WORDS={"telegram":"telegram","телеграм":"telegram","телеграмм":"telegram","телеграмма":"telegram",
            "discord":"discord","дискорд":"discord","дискорда":"discord"}
_APP_NEW=re.compile(r"(включи|включить|зайди в|убери окно|сверни окно|свернуть окно|выключи|выключить|закрой окно|закрыть окно) ("+"|".join(_APP_WORDS)+")")
_QUERY_NEW=(
 re.compile(r"(?:вбей|введи|напиши) (?:в поиске|в поиск) (?:ютуба|youtube|ютьюба) (?:запрос )?(.+)"),
 re.compile(r"(?:найди|поищи|покажи) (?:в|на) (?:ютубе?|youtube|ютьюбе?) запрос (.+)"),
 re.compile(r"(?:найти|поискать) (?:в|на) (?:ютубе?|youtube|ютьюбе?) (?:запрос )?(.+)"),
 re.compile(r"открой поиск (?:ютуба?|youtube|ютьюба?) (?:по запросу )?(.+)"),
 re.compile(r"покажи результаты (?:ютуба?|youtube|ютьюба?) по запросу (.+)"),
)
_STATE_NAMES="|".join(map(re.escape,PROCESS_ALIASES))
_STATE_QUERY=re.compile(rf"(?:проверь(?:,)? )?(?:запущен ли|работает ли) ({_STATE_NAMES})|({_STATE_NAMES}) (?:запущен|работает)")
_STEAM_ABSENT_OPEN=re.compile(r"(?:открой|открыть|запусти|запустить|включи) (?:steam|стим)")

def _instant_step(part,compound=False):
    intent=instant_commands.match(part,compound=compound)
    if intent is None:return None
    arg=_query(intent.arg) if intent.op=="search" else intent.arg
    return Step(intent.op,arg) if valid_argument(intent.op,arg) else None


def _extended_match(part,last_app="",youtube=False):
    clean=_clean_part(normalize(part))
    if constrained(clean):return None
    if (step:=_instant_step(clean)) is not None:return step
    state=_STATE_QUERY.fullmatch(clean)
    if state:return Step("app_state",PROCESS_ALIASES[state[1] or state[2]])
    m=_LEVEL_NEW.fullmatch(clean)
    if m:
        val=_percent(re.sub(r" процент(?:ов|а)?$","",m[1]))
        if val is not None:return Step("volume",val)
    m=_APP_NEW.fullmatch(clean)
    if m:
        op="minimize" if m[1] in ("убери окно","сверни окно","свернуть окно") else "close" if m[1] in ("выключи","выключить","закрой окно","закрыть окно") else "open"
        return Step(op,_APP_WORDS[m[2]])
    for rule in _QUERY_NEW:
        m=rule.fullmatch(clean)
        if m:
            query=_query(m[1])
            return Step("search",query) if query is not None else None
    # Without an explicit YouTube target, "найди ролики" stays with the
    # existing ordinary search path; only a preceding literal YouTube step binds it.
    if youtube:
        m=re.fullmatch(r"найди ролики про (.+)",clean)
        if m:
            query=_query(m[1]);return Step("search",query) if query is not None else None
    if clean in ("который час","скажи текущее время","скажи пожалуйста время","подскажи время"):return Step("time")
    if clean in ("скажи сегодняшнюю дату","подскажи дату"):return Step("date")
    return None

def match(part,last_app="",youtube=False):
    if constrained(part):return None
    # Explicit YouTube operand template "запрос ..." wins over the old generic
    # search regex so the marker itself is not sent as the query.
    extended=_extended_match(part,last_app,youtube)
    if extended is not None:return extended
    return _legacy_match(part,last_app,youtube)


_EXTENDED_HEAD=re.compile(
    r"^(?:(?:сделай|поставь|установи|установить|выставь|выставить|переключи|измени|изменить) (?:звук|уровень звука|громкость)"
    r"|нужна громкость|громкость мне|громкость ровно|пусть громкость|громкость должна быть|уровень звука"
    r"|(?:вбей|введи|напиши) (?:в поиске|в поиск)|открой поиск|покажи результаты (?:ютуба?|youtube|ютьюба?)"
    r"|(?:найди|найти|поищи|поискать|покажи) (?:в|на) (?:ютубе?|youtube|ютьюбе?) запрос"
    r"|(?:найти|поискать) (?:в|на) (?:ютубе?|youtube|ютьюбе?)"
    r"|(?:проверь(?:,)? )?(?:запущен ли|работает ли))\b"
)

_CHOICE=re.compile(r"\b(?:или|либо)\b")
_PER_APP_VOLUME=re.compile(r"(?:поставь|установи|сделай) громкость (?:для |в )?(.+?) на (\d{1,3})(?: процентов?)?")
def legacy_per_app_volume(text):
    # Existing extended.py fullmatch, not master-volume syntax. Keep it only
    # for one explicit app without constraints or secondary action verbs.
    if constrained(text):return False
    m=_PER_APP_VOLUME.fullmatch(normalize(text))
    return bool(m and 0<=int(m[2])<=100 and not re.search(rf"\b(?:{VERBS})\b",m[1]))

def unquoted_choice(text):
    if type(text) is not str:return False
    raw=normalize(text);outside=_outside_quotes(raw)
    return bool(_CHOICE.search(raw if outside is None else outside))

_CHOICE_DATA=(
 re.compile(r"(?:открой|найди|поищи|покажи|выведи)(?: мне)? (?:в|на) (?:ютубе?|youtube) (.+)"),
 re.compile(r"(?:найди|поищи|покажи|выведи)(?: мне)? (?:видео|ролик|ролики) (.+)"),
 re.compile(r"(?:найди|поищи|покажи|выведи)(?: мне)? (?:видео |ролики? )?(?:на )?(?:ютубе?|youtube) (.+)"),
 re.compile(r"(?:загугли|найди в интернете|что такое|кто такой) (.+)"),
 re.compile(r"(?:выбери между|что лучше) (.+)"),
 re.compile(r"запомни(?:,)? (?:факт|что) (.+)"),
)
def legacy_choice_data(text):
    """Only existing explicit data-only search/preference/reminder grammars.
    A secondary unquoted action verb cannot be hidden in an unquoted query.
    """
    if not unquoted_choice(text):return False
    clean=normalize(text)
    if _outside_quotes(clean) is None:return False
    if clean=="да или нет":return True
    from .. import reminder_command
    if reminder_command.command_body(text) is not None:return True
    for rule in _CHOICE_DATA:
        m=rule.fullmatch(clean)
        if m:
            query=m[1];outside=_outside_quotes(query)
            return bool(outside is not None and 1<=len(query)<=400 and query.isprintable()
                        and not PRIVATE_SEARCH.search(query) and not re.search(rf"\b(?:{VERBS})\b",outside))
    return False

def requires_plan(text):
    """Protect only new, literal single-step forms from broad legacy dispatch."""
    if type(text) is not str or not text.strip() or len(text)>800 or any(c in text for c in "\r\n\t"):return False
    if legacy_per_app_volume(text) or legacy_choice_data(text):return False
    return _requires_literal_plan(text)


def _requires_literal_plan(text):
    if instant_commands.typed_only(text):return True
    raw=normalize(text);clean=_clean_part(raw)
    parts=_segments(text)
    if len(parts)>1 and any(instant_commands.match(part,compound=True) or instant_commands.typed_only(part) for part,_ in parts):return True
    if len(parts)!=1:
        # Even malformed/compound extended heads must not be executed by a
        # broad legacy matcher as a partial request.
        return bool(_EXTENDED_HEAD.match(clean))
    part=parts[0][0];new=_extended_match(part)
    old=_legacy_match(part)
    if EXTRA_PREFIX.search(raw[:max(0,len(raw)-len(clean))]) and (match(part) is not None or action_like(clean)):return True
    if new is not None and (old is None or new!=old):return True
    return old is None and bool(_EXTENDED_HEAD.match(clean))


# Exact player language for compound plans; single legacy commands unchanged.
# "включи следующую серию" is intentionally not navigation-only: it asks for
# playback too and needs an explicit second play step.
_SERIES=r"(?:сверхъестественного|сверхъестественное|supernatural)"
_MEDIA_RULES=(
 ("spn_next","spn",r"(?:следующая серия|следующий эпизод|открой следующую серию|открой следующий эпизод|перейди к следующей серии)(?: (?:сериала )?"+_SERIES+r")?"),
 ("media_pause","spn",r"(?:поставь серию на паузу|поставь на паузу серию|пауза серии|приостанови серию|останови воспроизведение серии)(?: "+_SERIES+r")?|поставь на паузу "+_SERIES),
 ("media_pause","youtube",r"поставь видео (?:на ютубе|на youtube) на паузу|поставь на паузу (?:ютуб|youtube)|пауза (?:ютуба|youtube)"),
 ("media_pause","current",r"поставь (?:видео|ролик) на паузу|поставь на паузу (?:видео|ролик)|пауза (?:видео|ролика)|приостанови видео|останови воспроизведение видео"),
 ("media_play","spn",r"(?:продолжи серию|продолжи воспроизведение серии|включи текущую серию|включи серию)(?: "+_SERIES+r")?"),
 ("media_play","youtube",r"продолжи видео (?:на ютубе|на youtube)|продолжи воспроизведение (?:на ютубе|на youtube)"),
 ("media_play","current",r"продолжи (?:видео|ролик|воспроизведение видео)|включи текущее видео"),
 ("media_fullscreen","spn",r"(?:разверни серию (?:на весь экран|на полный экран|в полный экран)|сделай серию на весь экран|включи полноэкранный режим серии)(?: "+_SERIES+r")?"),
 ("media_fullscreen","youtube",r"разверни видео (?:на ютубе|на youtube) (?:на весь экран|в полный экран)"),
 ("media_fullscreen","current",r"разверни (?:видео|ролик) (?:на весь экран|на полный экран|в полный экран)|сделай видео на весь экран|включи полный экран видео|полноэкранный режим видео|переведи видео в полноэкранный режим"),
)
_MEDIA_PATTERNS=tuple((op,arg,re.compile(pattern)) for op,arg,pattern in _MEDIA_RULES)
def _episode_edges(text):
    """Literal adjacent anaphora only. A series change does not imply play."""
    value=_clean_part(normalize(text))
    chunks=re.split(r",? (?:и(?: потом| затем)?|затем|потом) ",value)
    if not 2<=len(chunks)<=3:return ()
    head=_compound_media_match(chunks[0])
    if not head or head.arg!="spn" or head.op not in ("spn_next","media_play"):return ()
    chain=[head]
    for clause in chunks[1:]:
        prev=chain[-1].op
        if prev=="spn_next" and clause in ("включи ее","продолжи","включи видео","запусти ее","включи серию","продолжи серию"):
            op="media_play"
        elif prev in ("spn_next","media_play") and clause in ("на весь экран","разверни на весь экран","разверни ее на весь экран","включи полноэкранный режим"):
            op="media_fullscreen"
        else:return ()
        chain.append(Step(op,"spn",(len(chain)-1,)))
    return tuple(chain) if validated_graph(tuple(chain)) else ()


def _compound_media_match(part):
    clean=_clean_part(normalize(part))
    if constrained(clean):return None
    # Only this function is invoked for multi-step plans. The existing
    # verified MediaSession binds the current video after plan approval.
    if clean in ("пауза","поставь на паузу"):
        return Step("media_pause","current")
    for op,arg,pattern in _MEDIA_PATTERNS:
        if pattern.fullmatch(clean):return Step(op,arg)
    return None

CONDITIONAL_OPS=frozenset(("volume","time","date","minimize"))

def _valid_step(step):
    if type(step) is not Step or not valid_argument(step.op,step.arg):return False
    if type(step.semantic_alias) is not bool:return False
    if step.semantic_alias:
        if step.op!="open" or step.arg not in {"telegram","discord"} or step.condition is not None or step.requires:return False
        if not _valid_semantic_window(step.arg,step.semantic_window):return False
    elif step.semantic_window is not None:return False
    if step.condition is not None:
        if not valid_condition(step.condition):return False
        if step.op=="open" and step.arg=="steam":
            return step.condition==Condition("steam",False)
        if step.op not in CONDITIONAL_OPS:return False
    return True


def _linked_windows(steps):
    # A plan-owned opening is the sole source of a dependent window identity.
    # Never reconstruct dependencies from model text or from previous tasks.
    last={}
    positions=set()
    for i,step in enumerate(steps):
        if step.arg not in ("telegram","discord") or step.op not in ("open","app_state","minimize","close"):continue
        prior=last.get(step.arg)
        if prior is not None:
            if prior not in step.requires:return None
            positions.update((prior,i))
        if step.op=="close":last.pop(step.arg,None)
        elif prior is not None or step.op=="open":last[step.arg]=i
    return frozenset(positions)


def validated_graph(steps):
    if type(steps) not in (tuple,list) or not 1<=len(steps)<=MAX_STEPS:return False
    if len(steps)!=1 and any(type(s) is Step and (s.condition is not None or s.semantic_alias) for s in steps):return False
    for i,step in enumerate(steps):
        if type(step) is Step and step.op=="open" and step.arg=="steam" and step.condition!=Condition("steam",False):return False
        if (not _valid_step(step) or type(step.requires) is not tuple
                or any(type(j) is not int or not 0<=j<i for j in step.requires)
                or tuple(sorted(set(step.requires)))!=step.requires):
            return False
    tabs=[s for s in steps if s.op=="browser_tab"]
    if tabs and (len(tabs)>1 or any(s.op in MEDIA_OPS or s.op in ("youtube","search") for s in steps)):
        return False
    return _linked_windows(steps) is not None and valid_graph_media(steps)


_APP_STATE_REFERENCE=re.compile(
    r"(?:проверь|скажи|узнай),? (?:запущен[ао]? ли|работает ли|открыл(?:ось|ся|ась) ли) (?:он|она|оно|это приложение|эта программа)"
    r"|проверь (?:его состояние|ее состояние|состояние этого приложения)")
_APP_WINDOW_REFERENCE=re.compile(r"(?:сверни|разверни|закрой|свернуть|закрыть)(?: (?:его|ее))?")

def literal_steps(text,last_app=""):
    if type(text) is not str or len(text)>800 or any(c in text for c in "\r\n\t"):
        return ()
    condition=parse_prefix(_clean_part(normalize(text)))
    if condition is not None:
        guard,body=condition
        # Only one independently verified action; no partial compounds, pronouns or generic dispatch.
        if constrained(body) or len(_segments(body))!=1:return ()
        if guard==Condition("steam",False) and _STEAM_ABSENT_OPEN.fullmatch(_clean_part(body)):
            step=Step("open","steam")
        else:
            step=match(body)
            if step is None or step.op not in CONDITIONAL_OPS:return ()
        typed=Step(step.op,step.arg,(),guard)
        return (typed,) if validated_graph((typed,)) else ()
    if constrained(text):return ()
    if "сери" in text.casefold() or "эпизод" in text.casefold():
        episode=_episode_edges(text)
        if episode:return episode
    parts=_segments(text)
    if not parts or len(parts)>MAX_STEPS:return ()
    steps=[];last_by_app={};last_youtube=None;last_media=None
    opened=set()
    for part,sequential in parts:
        clean=_clean_part(part)
        if _APP_STATE_REFERENCE.fullmatch(clean):
            if len(opened)!=1 or last_app not in opened:return ()
            step=Step("app_state",last_app)
        else:
            if len(opened)>1 and _APP_WINDOW_REFERENCE.fullmatch(clean):return ()
            step=((_instant_step(part,compound=True) or _compound_media_match(part)) if len(parts)>1 else None) or match(part,last_app,last_youtube is not None)
        if step is None:return ()
        deps=set()
        if sequential and steps:deps.add(len(steps)-1)
        if step.op in ("open","minimize","close"):
            if step.arg in last_by_app:deps.add(last_by_app[step.arg])
            last_by_app[step.arg]=len(steps)
            last_app=step.arg if step.op!="close" else ""
            if step.op=="open":opened.add(step.arg)
            elif step.op=="close":opened.discard(step.arg)
        elif step.op=="app_state" and step.arg in opened:
            deps.add(last_by_app[step.arg])
            last_by_app[step.arg]=len(steps)
        if step.op in ("youtube","search"):
            if last_youtube is not None:deps.add(last_youtube)
            last_youtube=len(steps)
        if step.op in MEDIA_OPS:
            if last_media is not None:deps.add(last_media)
            last_media=len(steps)
        steps.append(Step(step.op,step.arg,tuple(sorted(deps))))
    output=tuple(steps)
    return output if validated_graph(output) else ()


def validate(steps,proposal):
    if (not validated_graph(steps) or type(proposal) is not dict or set(proposal)!={"steps"}
            or type(proposal["steps"]) is not list or proposal["steps"] != [s.op for s in steps]):
        raise ValueError("Состав или порядок действий не подтверждён.")
    return tuple(steps)


def _valid_semantic_window(arg,window):
    from ..verified_context import WindowIdentity
    import math
    if arg not in {"telegram","discord"} or type(window) is not WindowIdentity:return False
    return (type(window.hwnd) is int and window.hwnd>0 and type(window.pid) is int and window.pid>0
            and type(window.birth) in (int,float) and math.isfinite(window.birth) and window.birth>0
            and window.exe==APPS[arg][1].casefold() and type(window.window_class) is str
            and 1<=len(window.window_class)<=256)


def semantic_open_probe(arg):
    """Read-only exact already-running window proof. Never launch or focus."""
    if arg not in {"telegram","discord"}:return None
    from .. import apps,verified_context
    try:
        expected=APPS[arg][1].casefold()
        backend=verified_context.NativeBackend()
        handles=list(apps.windows(expected))
        if len(handles)!=1:return None
        target=backend.snapshot(handles[0])
        if (not _valid_semantic_window(arg,target) or target.pid==backend.own_pid
                or list(apps.windows(expected))!=handles or backend.snapshot(target.hwnd)!=target
                or backend.iconic(target.hwnd) is None):return None
        return target
    except Exception:return None


def _perform_semantic_open(step,stopped):
    """Same registered assistant.open, but only the preview-pinned existing HWND."""
    from .. import apps,conversation,verified_context
    if stopped() or not _valid_semantic_window(step.arg,step.semantic_window):return False
    pinned=step.semantic_window
    expected=APPS[step.arg][1].casefold()
    backend=verified_context.NativeBackend()
    ticket=conversation.begin("semantic open")
    try:
        if pinned.pid==backend.own_pid or list(apps.windows(expected))!=[pinned.hwnd]:return False
        if backend.snapshot(pinned.hwnd)!=pinned or backend.iconic(pinned.hwnd) is None:return False
        if stopped():return False
        if backend.foreground()!=pinned or backend.iconic(pinned.hwnd) is not False:
            # One exact targeted restore; no new process, catalog or keyboard fallback.
            if stopped() or list(apps.windows(expected))!=[pinned.hwnd] or backend.snapshot(pinned.hwnd)!=pinned:return False
            if stopped():return False
            backend.show(pinned.hwnd,"restore")
        for _ in range(25):
            if stopped():return False
            if list(apps.windows(expected))!=[pinned.hwnd] or backend.snapshot(pinned.hwnd)!=pinned:return False
            if backend.foreground()==pinned and backend.iconic(pinned.hwnd) is False:
                if stopped():return False
                bound=conversation.commit_verified(ticket,pinned,stopped=stopped)
                if stopped():
                    conversation.revoke_verified(ticket)
                    return False
                return bound
            time.sleep(.1)
    except Exception:return False
    return False


class _WindowChain:
    """Only in RAM during one confirmed run. No window name, path, or title."""
    def __init__(self,admission):
        from .. import verified_context
        self.admission=admission
        self.native=verified_context.NativeBackend()
        self.targets={}
        # A shortcut launch supplies no PID/birth receipt. Its visible
        # process can answer a state question, never a mutation.
        self.observed_only=set()

    def active(self,stopped):
        from .. import task_cancel
        return task_cancel.current(self.admission) and not stopped()

    def exact(self,app,hwnd,stopped,*,foreground=False,iconic=None,allow_new=False):
        if not self.active(stopped) or type(hwnd) is not int or hwnd<=0:return False
        old=self.targets.get(app)
        if old is None and not allow_new:return False
        if old is not None and (old[0].hwnd!=hwnd or time.monotonic()>=old[1]):return False
        seen=semantic_open_probe(app)
        if seen is None or seen.hwnd!=hwnd or old is not None and seen!=old[0]:return False
        if iconic is not None and self.native.iconic(hwnd) is not iconic:return False
        if foreground and self.native.foreground()!=seen:return False
        if self.native.snapshot(hwnd)!=seen or not self.active(stopped):return False
        if old is None:self.targets[app]=(seen,time.monotonic()+120)
        return time.monotonic()<self.targets[app][1]

    def state(self,app,rows,stopped):
        pinned=self.targets.get(app)
        if pinned is None:return False
        target=pinned[0]
        if not any(pid==target.pid and name.casefold()==target.exe for pid,name in rows):return False
        return self.exact(app,target.hwnd,stopped)


def perform(step, stopped, *, windows=None):
    """No shell or generic command dispatcher. Verify observable postconditions."""
    # Media requires the approved plan-owned session; never dispatch unbound.
    if not _valid_step(step) or step.condition is not None or stopped():return False
    if step.op in MEDIA_OPS:return False
    if step.op=="browser_tab":return perform_tab(step.arg,stopped)
    if step.semantic_alias:return _perform_semantic_open(step,stopped)
    if step.op=="time":return datetime.now().strftime("%H:%M")
    if step.op=="date":return datetime.now().strftime("%d.%m.%Y")
    if step.op=="app_state":
        from .. import apps
        try:
            rows=apps._chat_process_snapshot()
            state=process_state(rows,Condition(step.arg,True))
            if windows is not None and (state is not State.RUNNING or not windows.state(step.arg,rows,stopped)):return False
        except Exception:state=State.UNKNOWN
        if stopped() or state is State.UNKNOWN:return False
        return APP_LABELS[step.arg]+(": запущен" if state is State.RUNNING else ": не запущен")
    if step.op=="open" and step.arg=="steam":
        from .steam_launch import launch_if_absent
        return launch_if_absent(stopped)

    if step.op=="volume":
        from .. import audio
        if stopped():return False
        audio.set_master_volume(int(step.arg))
        if stopped():return False
        measured=audio.get_master_volume()
        return not stopped() and abs(measured-int(step.arg))<=1
    if step.op in ("youtube","search"):
        from .. import browser
        url="https://www.youtube.com/"
        if step.op=="search":url+="results?search_query="+quote_plus(step.arg)
        if stopped():return False
        opened=browser.open_url(url,new_tab=step.op=="youtube")
        if stopped():return False
        active=browser.current()
        if stopped():return False
        if isinstance(opened,dict) and opened.get("extension") is True:
            # The worker verifies the committed search URL for this operation,
            # then redacts it on normal reads. Recheck the exact active tab.
            if (not active.get("extension") or not active.get("active")
                    or any(active[k]!=opened[k] for k in ("windowId","tabId"))
                    or opened.get("url")!=url):return False
            if step.op=="search":
                # The worker may redact the current search URL after the exact
                # navigation result was committed. Memory capture independently
                # binds the original result to the exact active document.
                current_url=active.get("url")
                if current_url is None or current_url==url:
                    try:
                        from .. import youtube
                        if stopped():return False
                        youtube.remember_search_context(opened,step.arg,browser,stopped=stopped)
                    except Exception:
                        pass # a memory capture failure cannot undo verified navigation
                    return not stopped()
                return False
        current=urlsplit(active["url"])
        if current.scheme!="https" or current.hostname not in {"www.youtube.com","youtube.com"}:return False
        return (current.path=="/" if step.op=="youtube" else current.path=="/results"
                and parse_qs(current.query).get("search_query")==[step.arg])
    from .. import apps
    label,exe=APPS[step.arg]
    # apps.windows compares the lowercased observed executable basename exactly.
    exe=exe.casefold()
    handles=apps.windows(exe)
    if step.op=="open" and not handles:
        if windows is not None:
            if step.arg in windows.targets or not windows.active(stopped):return False
            windows.observed_only.add(step.arg)
        if stopped():return False
        # Never let a planned app target fall back to a fuzzy catalog hit.
        if apps.launch_exact_cached((label.lower(),)) is not True:return False
    else:
        if len(handles)!=1:return False
        h=handles[0]
        pid=apps._chat_pid(h)
        if not pid or apps.windows(exe)!=handles or apps._chat_pid(h)!=pid or stopped():return False
        if windows is not None:
            if step.arg in windows.observed_only:return False
            if not windows.exact(step.arg,h,stopped,foreground=step.op!="open",allow_new=step.op=="open"):return False
            if windows.targets[step.arg][0].pid!=pid or not windows.active(stopped):return False
        if step.op=="close":
            if not apps.U.PostMessageW(h,0x0010,0,0):return False
        else:
            apps.U.ShowWindow(h,6 if step.op=="minimize" else 9)
    for _ in range(25):
        if stopped():return False
        now=apps.windows(exe)
        if stopped():return False
        if step.op=="close" and not now:
            if windows is None:return True
            if apps.U.IsWindow(h) or not windows.active(stopped):return False
            windows.targets.pop(step.arg,None)
            return True
        if step.op=="open" and any(not apps.U.IsIconic(h) for h in now):
            if windows is None:return True
            if len(now)!=1:return False
            if windows.exact(step.arg,now[0],stopped,foreground=True,iconic=False,allow_new=True):return True
            if step.arg in windows.targets and windows.native.snapshot(now[0])!=windows.targets[step.arg][0]:return False
        if step.op=="minimize" and h in now and apps._chat_pid(h)==pid and apps.U.IsIconic(h):
            return windows is None or windows.exact(step.arg,h,stopped,iconic=True)
        time.sleep(.1)
    return False


class PlanExecutor:
    """Called only after the user confirms the displayed immutable plan."""
    def __init__(self, services, perform_step=perform, *, media_factory=MediaSession):
        self.executor=services.get("executor")
        self.permissions=services.get("permissions")
        self.perform=perform_step
        self.media_factory=media_factory
        self.active={}
        self.lock=threading.Lock()
        for op,title in LABELS.items():
            services.get("actions").register(ActionDefinition(
                id="assistant."+op,title=title,handler=self._handler(op),
                parameters={"ticket":ParameterSpec("string"),"argument":ParameterSpec("string",enum=BY_OP[op].values)},
                permissions=("assistant."+op,),risk="medium",supports_cancel=True,timeout_seconds=35,description=BY_OP[op].description))

    def _handler(self,op):
        def handler(ticket,argument,*,stop_event):
            with self.lock:
                current=self.active.pop(ticket,None)
            if not current:return False
            step,cancel,media_session,windows=current
            if not _valid_step(step) or step.op!=op or step.arg!=argument:return False
            stopped=lambda:cancel.is_set() or stop_event.is_set()
            if step.op in MEDIA_OPS:
                if media_session is None or stopped():return False
                if type(media_session) in (MediaSession,PlanPlayer):
                    return media_session.execute(step,stopped,cancel_events=(cancel,stop_event))
                # Explicit injected test media factories retain their prior interface.
                return media_session.execute(step,stopped)
            if step.condition is not None:
                # The signed Steam adapter has its own two complete exact-path
                # observations. A basename-only gate could mislabel a spoofed
                # steam.exe as the installed application and silently skip.
                if step.op=="open" and step.arg=="steam" and step.condition==Condition("steam",False):
                    return self.perform(replace(step,condition=None),stopped)
                from .. import apps
                return guarded(step.condition,apps._chat_process_snapshot,lambda:self.perform(replace(step,condition=None),stopped),stopped)
            if windows is not None:return self.perform(step,stopped,windows=windows)
            return self.perform(step,stopped)
        return handler

    def run(self,steps,cancel,progress,control=None,*,ai_scopes=None):
        # Validate the entire bounded graph before issuing any permission ticket.
        steps=tuple(steps) if type(steps) in (tuple,list) else ()
        if not validated_graph(steps):return ("План отклонён: непроверенные действия или зависимости.",)
        # AI-only scope snapshot is passed only by run_assistant_plan. Legacy
        # and independently confirmed scheduled actions retain separate grants.
        if ai_scopes is not None:
            from .. import assistant_policy
            if not assistant_policy.allows(steps,ai_scopes):
                return (assistant_policy.blocked_message(steps,ai_scopes),)
        from .task_steering import TaskControl
        if control is None:control=TaskControl(steps,cancel)
        elif type(control) is not TaskControl or not control.accepts(steps,cancel):
            return ("План отклонён: другой сеанс управления.",)
        from . import task_memory
        # Production perform must prove the exact same instance before each
        # dependent action. Injected test backends retain their old contract.
        linked=_linked_windows(steps) if self.perform is perform else ()
        windows=_WindowChain(control.admission) if linked else None
        ledger=task_memory.session.begin(len(steps),cancel,steps,control=control)
        lines=[]
        media_session=None
        if not cancel.is_set() and any(step.op in MEDIA_OPS for step in steps):
            if self.media_factory is MediaSession and ai_scopes is not None:
                media_session=PlanPlayer(steps,cancel)
            else:
                media_session=self.media_factory(steps)
                media_session.bind(cancel.is_set)  # injected adapters do not produce follow-up authority
        for index,_ in enumerate(steps):
            if cancel.is_set():break
            claim=control.claim(index)
            if claim is None:
                view=control.snapshot()
                if view.terminal:break
                if view.states[index]=="cancelled":
                    ledger.skip(index,view.steps[index],"cancelled")
                    lines.append("- "+view.steps[index].label+" — отменён до запуска.")
                    continue
                control.abort();break
            step=claim.step
            try:progress(index,tuple(lines))
            except Exception:
                control.abort();raise
            if not ledger.dependencies(step.requires):
                if not control.complete(claim,"skipped"):break
                ledger.skip(index,step)
                lines.append("— "+step.label+" пропущено: необходимый предыдущий шаг не подтверждён.")
                continue
            # Exact shortcut launch does not provide a process receipt.
            # Report a skipped dependent mutation before minting a permission.
            if (windows is not None and index in linked and step.op in ("minimize","close","open")
                    and step.arg in windows.observed_only):
                if not control.complete(claim,"skipped"):break
                ledger.skip(index,step)
                lines.append("— "+step.label+" пропущено. Не удалось связать окно с выполненным запуском.")
                continue
            key="assistant."+step.op
            ticket=secrets.token_hex(16)
            args={"ticket":ticket,"argument":step.arg}
            with self.lock:self.active[ticket]=(step,cancel,media_session,windows if index in linked else None)
            try:
                if cancel.is_set():break
                approval=self.permissions.request_approval(key,args,(key,))
                if cancel.is_set():break
                result=self.executor.execute(key,args,approval_token=approval.token)
                if cancel.is_set():break
                evidence=task_memory.assess(index,step,result)
                ok=evidence.confirmed
                data=getattr(result,"data",None)
                data=data if type(data) is dict else {}
                if not control.complete(claim,evidence.status,data.get("value") if ok else None):break
                if not ledger.record(evidence):break
                condition_result=data.get("condition") if step.condition is not None else None
                if evidence.status=="skipped" and condition_result=="skipped":
                    lines.append("— "+step.label+" пропущено: условие не выполнено.")
                    continue
                if evidence.status=="not_confirmed" and condition_result=="unknown":
                    lines.append("× "+step.label+": состояние приложения не подтверждено, действие не выполнено.")
                    continue
                if step.op in MEDIA_OPS and evidence.status=="not_confirmed" and data.get("media_status") in {"manual","target","stale","cancel","unconfirmed","last","navigation"}:
                    message=data.get("message")
                    if type(message) is str and 1<=len(message)<=420 and message.isprintable():
                        lines.append("× "+step.label+" — "+message)
                        continue
                value=data.get("value")
                detail=" — "+value if ok and type(value) is str else ""
                lines.append(("✓ "+step.label+detail) if ok else "× "+step.label+" — не подтверждено")
                if evidence.status=="timeout":
                    lines.append("Операция истекла. Оставшиеся шаги отменены.")
                    break
            except Exception:
                control.abort();raise
            finally:
                with self.lock:self.active.pop(ticket,None)
        view=control.finish_run()
        published=ledger.finish(view)
        if published and type(media_session) is PlanPlayer and not cancel.is_set():
            media_session.retain(view)
        if view.reason=="pause_timeout":
            lines.append("Время ожидания продолжения истекло. Оставшиеся шаги отменены.")
        return tuple(lines)


# A synchronous route repeats a few expensive source-only parse operations.
# Cache just those explicit immutable results, not small leaf predicates or
# anything dependent on users, providers, active targets, permissions or
# execution. Memo is bounded and cleared even if a reserved probe raises.
_ROUTE_PARSE_MEMO=ContextVar("jarvis_route_parse_memo",default=None)
_ROUTE_PARSE_MISS=object()
_ROUTE_PARSE_MAX=64


def routing_parse_scope(fn):
    @wraps(fn)
    def scoped(*args,**kwargs):
        mode=args[1] if len(args)>1 else kwargs.get("mode")
        if mode is not None and mode not in ("auto","dialog"):
            return fn(*args,**kwargs)
        memo={}
        token=_ROUTE_PARSE_MEMO.set(memo)
        try:
            return fn(*args,**kwargs)
        finally:
            memo.clear()
            _ROUTE_PARSE_MEMO.reset(token)
    return scoped


_segments_source=_segments
_literal_steps_source=literal_steps
_requires_literal_plan_source=_requires_literal_plan
_compound_hint_static_source=_compound_hint_static


def _memo_segments(text):
    memo=_ROUTE_PARSE_MEMO.get()
    if memo is None or type(text) is not str or len(text)>800:
        return _segments_source(text)
    key=("segments",text)
    value=memo.get(key,_ROUTE_PARSE_MISS)
    if value is not _ROUTE_PARSE_MISS:return list(value)
    value=_segments_source(text)
    if len(memo)<_ROUTE_PARSE_MAX:memo[key]=tuple(value)
    return value


def _memo_literal_steps(text,last_app=""):
    memo=_ROUTE_PARSE_MEMO.get()
    if memo is None or type(text) is not str or len(text)>800 or type(last_app) is not str or len(last_app)>40:
        return _literal_steps_source(text,last_app)
    key=("literal",text,last_app)
    value=memo.get(key,_ROUTE_PARSE_MISS)
    if value is not _ROUTE_PARSE_MISS:return value
    value=_literal_steps_source(text,last_app)
    if len(memo)<_ROUTE_PARSE_MAX:memo[key]=value
    return value


def _memo_requires_literal_plan(text):
    memo=_ROUTE_PARSE_MEMO.get()
    if memo is None or type(text) is not str or len(text)>800:
        return _requires_literal_plan_source(text)
    key=("requires",text)
    value=memo.get(key,_ROUTE_PARSE_MISS)
    if value is not _ROUTE_PARSE_MISS:return value
    value=_requires_literal_plan_source(text)
    if len(memo)<_ROUTE_PARSE_MAX:memo[key]=value
    return value


def _memo_compound_hint_static(text):
    memo=_ROUTE_PARSE_MEMO.get()
    if memo is None or type(text) is not str or len(text)>800:
        return _compound_hint_static_source(text)
    key=("hint",text)
    value=memo.get(key,_ROUTE_PARSE_MISS)
    if value is not _ROUTE_PARSE_MISS:return value
    value=_compound_hint_static_source(text)
    if len(memo)<_ROUTE_PARSE_MAX:memo[key]=value
    return value

_segments=_memo_segments
literal_steps=_memo_literal_steps
_requires_literal_plan=_memo_requires_literal_plan
_compound_hint_static=_memo_compound_hint_static
