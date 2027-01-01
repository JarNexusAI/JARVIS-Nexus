"""Exact user-opted semantic aliases; fixed capability enum, never free-text execution."""
from __future__ import annotations
from dataclasses import dataclass
from difflib import SequenceMatcher
import re
from . import assistant_preferences as preference_model

# Only existing typed assistant.open arguments. No browser/default/URL operation.
CAPABILITIES={"Telegram":"telegram","Discord":"discord"}
_BROWSER_LABELS=frozenset(("мой браузер","предпочитаемый браузер","предпочтительный браузер"))
_GENERIC_LABELS=frozenset(("рабочий чат",))
# Preserve literal app and system routes; never let stored text hijack them.
_RESERVED_LABELS=frozenset((*preference_model.APP_TARGETS.keys(),*preference_model.BROWSERS.keys(),
    "настройки","параметры","проводник","рабочий стол","конструктор","планирование",
    "справку","калькулятор","будильник","напоминания","правила","себя","джарвис",
    "джарвиса","jarvis","окно","приложение","программу","ютуб","youtube",
    "браузер","гугл","google","диспетчер задач","почту","громкость","звук"))
_OPEN=re.compile(r"^(?:открой|открыть|запусти|запустить) (.+)$")
_ACTION=re.compile(r"^(?:не )?(?:открой|открыть|открывай|запусти|запустить|запускай|"
                   r"закрой|закрыть|закрывай|сверни|свернуть|сворачивай|разверни|"
                   r"включи|выключи|переключись|покажи|удали)(?:\s|$)")
_SEARCH=re.compile(r"^открой (?:в|на) (?:ютубе?|youtube|ютюбе?)\b")
_PREFIX=re.compile(r"^(?:/ai|/ии|ии|qwen|спроси нейросеть)(?=$|[ ,:])[, :]*",re.I)

def norm(value):
    return " ".join(str(value or "").casefold().replace("ё","е").split()).strip(" ,.!?;:")

def _raw(text):
    if not isinstance(text,str):return ""
    value=text.strip()
    prefix=_PREFIX.match(value)
    if prefix:value=value[prefix.end():]
    return norm(value)

@dataclass(frozen=True)
class Binding:
    label: str
    target: str
    argument: str
    stored: str

@dataclass(frozen=True)
class Resolution:
    binding: Binding | None
    message: str=""

def _stored_alias(values):
    if not isinstance(values,dict):return None
    raw=values.get("apps")
    if not isinstance(raw,str):return None
    try:canonical=preference_model.canonical("apps",raw)
    except preference_model.PreferenceError:return None
    if canonical!=raw or canonical.count(" → ")!=1:return None
    label,target=canonical.split(" → ",1)
    key=norm(label)
    if key in _RESERVED_LABELS or key in _BROWSER_LABELS:return None
    return key,label,target,canonical

def _mentions(text,label):
    return bool(re.search(r"(?<![\w])"+re.escape(label)+r"(?![\w])",text))

def resolve(text,values,*,reserved=None):
    """None is not a semantic alias request. A Resolution never executes."""
    clean=_raw(text)
    if not clean or not _ACTION.match(clean) or _SEARCH.match(clean):return None
    stored=_stored_alias(values)
    labels=set(_GENERIC_LABELS)|set(_BROWSER_LABELS)
    if stored:labels.add(stored[0])
    matches={label for label in labels if _mentions(clean,label)}
    open_match=_OPEN.fullmatch(clean)
    if not matches:
        # A near-name is only a reason to refuse, never a target substitution.
        if open_match and open_match[1] not in _RESERVED_LABELS and len(open_match[1])>=5:
            if any(SequenceMatcher(None,open_match[1],label).ratio()>=.86 for label in labels):
                return Resolution(None,"Название не совпадает с сохранённым псевдонимом точно. Уточните приложение.")
        return None
    if not open_match or open_match[1] not in matches:
        return Resolution(None,"Псевдоним можно использовать только в отдельной команде открытия. Уточните действие; ничего не запущено.")
    label=open_match[1]
    if label in _BROWSER_LABELS:
        browser=preference_model.sanitize(values).get("browser")
        if browser:
            return Resolution(None,f"Предпочтение браузера: {browser}. Точной безопасной команды открытия этого браузера в плане пока нет. Назовите приложение явно.")
        return Resolution(None,"Браузер не выбран в предпочтениях. Назовите нужное приложение явно.")
    if not stored or label!=stored[0]:
        return Resolution(None,"Для этого псевдонима нет сохранённого однозначного приложения. Укажите приложение явно.")
    _,display,target,canonical=stored
    if callable(reserved) and reserved(clean):
        return Resolution(None,"Псевдоним совпадает с другой командой. Уточните приложение явно.")
    arg=CAPABILITIES.get(target)
    from .core.assistant_plan import APPS
    if arg not in APPS or APPS[arg][0]!=target:
        return Resolution(None,"Для этого приложения нет точной зарегистрированной команды в плане. Назовите приложение явно.")
    return Resolution(Binding(display,target,arg,canonical))

def step_for(binding,window):
    from .core.assistant_plan import Step,validated_graph
    if not isinstance(binding,Binding) or CAPABILITIES.get(binding.target)!=binding.argument:
        raise ValueError("Некорректный псевдоним.")
    step=Step("open",binding.argument,semantic_alias=True,semantic_window=window)
    if not validated_graph((step,)):raise ValueError("Некорректный план.")
    return step

def still_current(binding,values,steps):
    if not isinstance(binding,Binding):return False
    stored=_stored_alias(values)
    if not stored or stored[1:]!=(binding.label,binding.target,binding.stored):return False
    try:return type(steps) is tuple and len(steps)==1 and steps==(step_for(binding,steps[0].semantic_window),)
    except ValueError:return False
