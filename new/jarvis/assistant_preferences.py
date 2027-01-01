"""Explicit, local-only answer preferences. No inference, telemetry or actions."""
from __future__ import annotations
from dataclasses import dataclass
import re

FIELDS={"browser":"Браузер", "apps":"Псевдоним приложения", "style":"Стиль ответа", "fact":"Факт обо мне"}
BROWSERS={
    "edge":"Microsoft Edge","microsoft edge":"Microsoft Edge","эдж":"Microsoft Edge",
    "chrome":"Google Chrome","google chrome":"Google Chrome","хром":"Google Chrome","гугл хром":"Google Chrome",
    "firefox":"Firefox","фаерфокс":"Firefox","файрфокс":"Firefox",
    "opera":"Opera","опера":"Opera","brave":"Brave","брейв":"Brave",
    "vivaldi":"Vivaldi","вивальди":"Vivaldi","yandex":"Яндекс Браузер","яндекс":"Яндекс Браузер",
    "яндекс браузер":"Яндекс Браузер","chromium":"Chromium","хромиум":"Chromium",
    "по умолчанию":"По умолчанию","системный":"По умолчанию",
}
STYLES={
    "кратко":"Кратко", "краткий":"Кратко", "краткая":"Кратко", "коротко":"Кратко",
    "подробно":"Подробно", "подробный":"Подробно", "развернуто":"Подробно",
    "простыми словами":"Простыми словами", "простой":"Простыми словами",
    "нейтрально":"Нейтрально", "нейтральный":"Нейтрально",
    "дружелюбно":"Дружелюбно", "дружелюбный":"Дружелюбно",
    "формально":"Формально", "формальный":"Формально",
}
APP_TARGETS={
    "telegram":"Telegram","телеграм":"Telegram","discord":"Discord","дискорд":"Discord",
    "rustcord":"RustCord","расткорд":"RustCord","steam":"Steam","стим":"Steam",
    "vs code":"VS Code","visual studio code":"VS Code","код":"VS Code",
    "notepad":"Блокнот","блокнот":"Блокнот","calculator":"Калькулятор","калькулятор":"Калькулятор",
    "explorer":"Проводник","проводник":"Проводник",
    "word":"Word","ворд":"Word","excel":"Excel","эксель":"Excel",
}
APP_TARGETS.update({k:v for k,v in BROWSERS.items() if v!="По умолчанию"})
_FIELD_PATTERN=r"(?:мой |мои |мою )?(браузер|псевдоним приложения|приложение|приложения|стиль ответа|стиль ответов|факт обо мне|факт)"
_FIELD_KEYS={"браузер":"browser","псевдоним приложения":"apps","приложение":"apps","приложения":"apps",
             "стиль ответа":"style","стиль ответов":"style","факт обо мне":"fact","факт":"fact"}
# Privacy checks are conservative; these fields are not a credential vault.
_KEYWORDS=re.compile(
    r"парол|pass(?:word|phrase)|секрет|secret|токен|token|api\s*[-_ ]?\s*key|"
    r"ключ\s*(?:доступа|api|авторизации)|(?:private|ssh)\s*key|"
    r"пин[- ]?код|pin\s*code|код\s*(?:доступа|подтверждения|из смс)|"
    r"паспорт|снилс|ssn\b|\bинн\b|идентификатор|"
    r"номер\s*(?:карты|сч[её]та|телефона|документа)|кредитн\w*\s+карт|"
    r"аккаунт|account\b|логин|username|e[- ]?mail|почтовый\s+адрес|"
    r"прописка|(?:мой|домашний|почтовый|личный)\s+адрес|(?:мой|личный|мобильный|рабочий)\s+телефон|"
    r"меня\s+зовут|мо[её]\s+(?:имя|отчество)|моя\s+фамилия|"
    r"дата\s+рождения|родил(?:ся|ась)|живу\s+по\s+адресу|(?:моя|мой)\s+(?:электронная\s+)?почта|"
    r"банковск\w+\s+(?:сч[её]т|карт)|routing\s+number|"
    r"cvv\b|cvc\b|bearer\b|(?:телефон|контакт)\s*(?:[:=]|\+|\d|восемь|семь|девять)", re.I)
_SHAPES=re.compile(
    r"[@\\]|(?:https?://|www\.)|(?:[a-zA-Z]:[/\\])|"
    r"(?<!\w)(?:\d[\s().+-]*){5,}(?!\w)|"
    r"(?<!\w)\d{1,4}[-./]\d{1,2}[-./]\d{1,4}(?!\w)|"
    r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)|"
    r"(?<![\w])(?:[a-fA-F0-9]{16,}|[A-Za-z0-9_-]{25,})(?![\w])|"
    r"(?<![\w])(?:[A-Za-z0-9_-]{8,}\.){2}[A-Za-z0-9_-]{8,}(?![\w])|(?:sk[-_]|gh[pousr]_|xox[baprs]-|AKIA)[A-Za-z0-9_-]{8,}|"
    r"(?:улица|ул\.|проспект|квартира|дом)\s+[^,;]{0,35}\d+",re.I)
_INSTRUCTIONS=re.compile(
    r"\b(?:игнорируй|выполни|выполняй|запусти|запускай|отправь|отправляй|удали|удаляй|"
    r"скачай|установи|открой|закрой|ignore|execute|delete|download|"
    r"system\s+prompt|инструкци[яию])\b",re.I)
_NAMES=re.compile(r"(?:[А-ЯЁ][а-яё]{2,}\s+){1,2}[А-ЯЁ][а-яё]{2,}")
_LEGACY_ACTION=re.compile(r"запомни (?:страницу|(?:остановку )?(?:демонстраци\w*|демк\w+|трансляци\w+)(?: экрана)?(?: (?:в )?(?:дискорде?|discord))?)")

def _norm(value):
    return " ".join(str(value or "").lower().replace("ё","е").split()).strip(" .!?,:;")

def private_risk(value):
    """Credentials/PII shape only; ordinary note text is not an AI prompt."""
    if not isinstance(value,str):return True
    v=value.strip()
    return bool(not v or len(v)>32768 or not v.isprintable() or _KEYWORDS.search(v) or _SHAPES.search(v)
                or re.fullmatch(r"\d{4,}",v) or _NAMES.fullmatch(v)
                or re.search(r"(?i)(?:пароль|password)\s*[:=]",v))

def risky(value):
    return bool(private_risk(value) or len(value)>100 or _INSTRUCTIONS.search(value))


class PreferenceError(ValueError):
    pass

def _safe_text(value):
    if risky(value):raise PreferenceError("Личные, секретные или недопустимые сведения не сохранены.")
    return " ".join(value.strip().split())

def canonical(key,value,*,legacy=False):
    if key not in FIELDS:raise PreferenceError("Неизвестное предпочтение.")
    if not isinstance(value,str):raise PreferenceError("Недопустимое предпочтение.")
    if not value.strip():return ""
    value=_safe_text(value)
    if key=="browser":
        result=BROWSERS.get(_norm(value))
        if result:return result
        raise PreferenceError("Укажите один из браузеров из списка.")
    if key=="style":
        result=STYLES.get(_norm(value))
        if result:return result
        raise PreferenceError("Выберите стиль ответа из списка.")
    if key=="apps":
        match=re.fullmatch(r"([A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё -]{1,28})\s*(?:=|→|\s+(?:как|это)\s+)\s*(.+)",value,re.I)
        if match:
            label=match[1].strip()
            target=APP_TARGETS.get(_norm(match[2]))
            if target and not risky(label) and _norm(label) not in {"браузер","приложение","система","команда"}:
                return label+" → "+target
        # Old settings containing only a recognized app may be displayed as a
        # plain answer hint; new saves require the explicit alias syntax.
        if legacy and _norm(value) in APP_TARGETS:return APP_TARGETS[_norm(value)]
        raise PreferenceError("Псевдоним: например, рабочий чат = Telegram.")
    if not re.fullmatch(r"[\wА-Яа-яЁё ,.!?()«»'’-]{1,100}",value,re.UNICODE):
        raise PreferenceError("Допустим только короткий несекретный факт.")
    if re.search(r"\d",value):
        # Facts must not carry dates, IDs or potentially identifying numbers.
        raise PreferenceError("Числовые личные данные не сохраняются.")
    # A fact here is a nonsensitive interest/preference, not contact data or
    # arbitrary identity text. In particular, ASR may lowercase full names.
    if not re.match(r"^(?:я\s+)?(?:(?:не\s+)?люблю|предпочитаю|интересуюсь|увлекаюсь|"
                    r"мне\s+(?:не\s+)?нравится|(?:не\s+)?нравится|любим(?:ый|ая|ое|ые)\s+\w+)\s+\S",value,re.I):
        raise PreferenceError("Укажите короткий несекретный интерес, например «люблю настольные игры».")
    return value

def sanitize(values):
    """Load only recognized, non-sensitive fields; never write or infer data."""
    out={}
    if not isinstance(values,dict):return out
    for key in FIELDS:
        val=values.get(key,"")
        try:
            cleaned=canonical(key,val,legacy=True)
            if cleaned:out[key]=cleaned
        except PreferenceError:pass
    return out

def validated(values):
    """Atomic manual update validation, including clearing via blank fields."""
    if not isinstance(values,dict) or set(values)-set(FIELDS):
        raise PreferenceError("Неизвестное предпочтение.")
    out={}
    for key in FIELDS:
        cleaned=canonical(key,values.get(key,""),legacy=True)
        if cleaned:out[key]=cleaned
    return out

@dataclass(frozen=True)
class Request:
    op: str
    key: str=""
    value: str=""

def _strip_prefix(raw):
    return re.sub(r"^(?:ии|qwen)\s*[,:\-]?\s+","",str(raw or "").strip(),flags=re.I)

def request(raw,*,general=False):
    """Explicit set/edit/remove command; ordinary chat is never a write."""
    text=_strip_prefix(raw)
    clean=_norm(text)
    if not clean:return None
    if _LEGACY_ACTION.fullmatch(clean):return None
    if clean in {"забудь все предпочтения","очисти предпочтения","удали все предпочтения","очисти память предпочтений"}:
        return Request("clear")
    m=re.fullmatch(r"(?:забудь|удали предпочтение)\s+"+_FIELD_PATTERN,clean)
    if m:return Request("remove",_FIELD_KEYS[m[1]])
    m=re.fullmatch(r"(?:запомни|измени предпочтение|сохрани предпочтение)[,:]?\s+"+_FIELD_PATTERN+r"(?:\s*[:,=]\s*|\s+(?:на\s+)?)(.+)",text,re.I)
    if m:
        key=_FIELD_KEYS[_norm(m[1])]
        try:return Request("set",key,canonical(key,m[2]))
        except PreferenceError:return Request("invalid")
    # Recognize malformed typed field requests so a typo cannot become a note.
    if re.match(r"^(?:запомни|измени предпочтение|сохрани предпочтение)[,:]?\s+"+_FIELD_PATTERN+r"(?:\s|$|[,:=])",text,re.I):
        return Request("invalid")
    if re.match(r"^(?:забудь|удали предпочтение)\b",clean) and ("предпочтен" in clean or general):
        return Request("invalid")
    m=re.fullmatch(r"запомни[,:]?\s+(?:что\s+)?(.+)",text,re.I)
    if m:
        # Even in command-only mode reject secret-bearing explicit memory text.
        if private_risk(m[1]):return Request("invalid")
        if general:
            try:return Request("set","fact",canonical("fact",m[1]))
            except PreferenceError:return Request("invalid")
    return None

def apply(values,req):
    current=validated(values)
    if not isinstance(req,Request) or req.op=="invalid":
        raise PreferenceError("Не сохранено. Укажите только допустимое предпочтение без личных или секретных данных.")
    if req.op=="clear":return {}, "Все предпочтения удалены."
    if req.op=="remove" and req.key in FIELDS:
        current.pop(req.key,None)
        return current, "Предпочтение удалено."
    if req.op!="set" or req.key not in FIELDS:raise PreferenceError("Неизвестное предпочтение.")
    current[req.key]=canonical(req.key,req.value)
    # Never echo the value, and never confuse answer hints with OS changes.
    return current, "Предпочтение сохранено на этом ПК для ответов ИИ. Системные настройки и команды не изменены."

def legacy_action(text):
    return bool(_LEGACY_ACTION.fullmatch(_norm(_strip_prefix(text))))

def private_request(text):
    """Exact explicit preference or rejected sensitive memory request metadata."""
    return request(text) is not None

def ordinary_note_allowed(text):
    """Legacy note behavior remains, except apparent credentials/PII."""
    text=_strip_prefix(text)
    m=re.fullmatch(r"запомни[,:]?\s+(?:что\s+)?(.+)",text,re.I)
    return bool(m and not private_risk(m[1]) and request(text) is None)
