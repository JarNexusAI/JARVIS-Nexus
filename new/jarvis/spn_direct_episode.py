"""Only whole explicit episode-ordinal aliases; no browser, state or inference."""
from dataclasses import dataclass
import re

_NAME=r"(?:сверх[ъь ]?естественн(?:ое|ого|ом)|supernatural)"
_SCOPE=r"(?:в (?:уже )?открытом браузере|в текущем браузере|(?:в|на) (?:уже )?открытой вкладке|(?:в|на) текущей вкладке)"
_VERB=r"(?:открой|включи|запусти|переключи(?:сь)? на|перейди на)"
_PATTERN=re.compile(rf"(?:(?P<verb>{_VERB}) )?(?P<direction>следующий|предыдущий|прошлый) эпизод(?: (?:(?:сериала|в сериале|в) )?(?P<series>{_NAME}))?(?: (?P<scope>{_SCOPE}))?\Z")
# Exact named video-fullscreen request; ASR may render «открой» as «открою».
_FULLSCREEN_PATTERN=re.compile(rf"(?P<verb>открой|открою|включи|запусти|покажи|разверни|раскрой)(?: мне)? (?:сериал )?(?:{_NAME}|«{_NAME}»|\"{_NAME}\") (?:на весь экран|в полный экран|в полноэкранном режиме|в полноэкранный режим|на полный экран|полноэкранный режим)(?: (?P<scope>{_SCOPE}))?\Z")
REFUSED="Эта команда сериала доступна только как явная команда пользователя Jar. Ничего не открыто."
DIRECT_REQUIRED="Для выбора эпизода требуется подключённое расширение JARVIS. Ничего не открывал."
COLLISION="Эта фраза совпадает с сохранённой командой. Уточните запрос или явно запустите сохранённую команду. Ничего не открывал."

@dataclass(frozen=True)
class EpisodeAlias:
    normalized:str
    canonical:str
    active_only:bool


# Audio aliases share the literal host admission, but never navigate.
_AUDIO_VERB=r"(?:смени|поменяй|измени|переключи|выбери|включи|поставь)"
_AUDIO_NOUN=r"(?:озвучку|аудиодорожку)"
_AUDIO_SCOPE=rf"(?:(?: сериала| в сериале)(?: {_NAME})?| {_NAME})?"
_AUDIO_HEAD=rf"{_AUDIO_VERB}(?: мне)? {_AUDIO_NOUN}{_AUDIO_SCOPE}"
_AUDIO_NEXT=re.compile(rf"(?:{_AUDIO_HEAD}(?: на (?:другую|следующую))?|(?:{_AUDIO_VERB} )?(?:следующ(?:ая|ую)|друг(?:ая|ую)) (?:озвучк(?:а|у)|аудиодорожк(?:а|у)){_AUDIO_SCOPE})(?: {_SCOPE})?\Z")
_AUDIO_NAMED=re.compile(rf"{_AUDIO_HEAD} на (?P<label>[a-zа-яё0-9][a-zа-яё0-9 -]{{0,63}}?)(?: {_SCOPE})?\Z")
_AUDIO_FORBIDDEN=frozenset("и или затем потом если открой включи выключи поставь смени поменяй субтитры".split())

@dataclass(frozen=True)
class AudioAlias:
    normalized:str
    value:str
    active_only:bool=True

def _parse_audio(text):
    if _AUDIO_NEXT.fullmatch(text) and not (re.match(r"(?:\u0432\u043a\u043b\u044e\u0447\u0438|\u043f\u043e\u0441\u0442\u0430\u0432\u044c|\u0432\u044b\u0431\u0435\u0440\u0438) (?:\u043c\u043d\u0435 )?"+_AUDIO_NOUN+r"\b",text) and not re.search(r"\b\u043d\u0430 (?:\u0434\u0440\u0443\u0433\u0443\u044e|\u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0443\u044e)\b",text)):
        return AudioAlias(text,"next")
    named=_AUDIO_NAMED.fullmatch(text)
    if named:
        label=named["label"].strip().replace("ё","е")
        if _AUDIO_FORBIDDEN.intersection(label.split()) or label.endswith("-"):return None
        # Fixed ASR transliterations of two studio names verified in this player.
        label={"лостфильм":"lostfilm","лост фильм":"lostfilm","лостфилм":"lostfilm","лост филм":"lostfilm",
               "новафильм":"novafilm","нова фильм":"novafilm","новафилм":"novafilm","нова филм":"novafilm"}.get(label,label)
        return AudioAlias(text,"name:"+label)
    return None

def parse(raw):
    if (type(raw) is not str or not 1<=len(raw)<=180 or
            any(ord(ch)<32 or 127<=ord(ch)<160 or 0x202a<=ord(ch)<=0x202e or 0x2066<=ord(ch)<=0x2069 for ch in raw)):
        return None
    text=" ".join(raw.casefold().split()).strip(" .!?")
    fullscreen=_FULLSCREEN_PATTERN.fullmatch(text)
    if fullscreen:
        return EpisodeAlias(text,"открой сверхъестественное на весь экран"+(" "+fullscreen["scope"] if fullscreen["scope"] else ""),False)
    m=_PATTERN.fullmatch(text)
    if m is None:return _parse_audio(text)
    direction={"следующий":"следующую","предыдущий":"предыдущую","прошлый":"прошлую"}[m["direction"]]
    # All output tokens are fixed grammar, not raw URL, query or content.
    canonical=" ".join(x for x in (m["verb"],direction+" серию",
                                  "сверхъестественное" if m["series"] else None,m["scope"]) if x)
    return EpisodeAlias(text,canonical,not(m["series"] or m["scope"]))
