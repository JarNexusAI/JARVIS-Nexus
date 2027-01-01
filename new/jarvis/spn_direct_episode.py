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

# Preferred audio is an explicit, local SPN preference, never a generic memory rule.
_PREF_LABEL=r"[a-z\u0430-\u044f\u04510-9][a-z\u0430-\u044f\u04510-9 -]{0,63}"
_PREF_SAVE=re.compile(rf"\u0437\u0430\u043f\u043e\u043c\u043d\u0438 {_AUDIO_NOUN}(?: \u043d\u0430)? (?P<label>{_PREF_LABEL})\Z")
_PREF_DEFAULT=re.compile(rf"\u0432\u044b\u0431\u0435\u0440\u0438 {_AUDIO_NOUN}(?: \u043d\u0430)? (?P<label>{_PREF_LABEL}) \u043f\u043e \u0443\u043c\u043e\u043b\u0447\u0430\u043d\u0438\u044e\Z")
_PREF_RESET=re.compile(r"(?:\u0441\u0431\u0440\u043e\u0441\u044c|\u0437\u0430\u0431\u0443\u0434\u044c) (?:\u043f\u0440\u0435\u0434\u043f\u043e\u0447\u0438\u0442\u0430\u0435\u043c\u0443\u044e \u043e\u0437\u0432\u0443\u0447\u043a\u0443|\u043e\u0437\u0432\u0443\u0447\u043a\u0443 \u043f\u043e \u0443\u043c\u043e\u043b\u0447\u0430\u043d\u0438\u044e)\Z")
_PREF_RESERVED=re.compile(rf"(?:\u0437\u0430\u043f\u043e\u043c\u043d\u0438 {_AUDIO_NOUN}\b|(?:\u0441\u0431\u0440\u043e\u0441\u044c|\u0437\u0430\u0431\u0443\u0434\u044c) (?:\u043f\u0440\u0435\u0434\u043f\u043e\u0447\u0438\u0442\u0430\u0435\u043c\u0443\u044e \u043e\u0437\u0432\u0443\u0447\u043a\u0443|\u043e\u0437\u0432\u0443\u0447\u043a\u0443 \u043f\u043e \u0443\u043c\u043e\u043b\u0447\u0430\u043d\u0438\u044e)\b|\u0432\u044b\u0431\u0435\u0440\u0438 {_AUDIO_NOUN}\b.*\b\u043f\u043e \u0443\u043c\u043e\u043b\u0447\u0430\u043d\u0438\u044e\b)")
_PREF_BLOCKED=_AUDIO_FORBIDDEN|frozenset("\u043d\u0435 \u0437\u0430\u043f\u043e\u043c\u043d\u0438 \u0441\u0431\u0440\u043e\u0441\u044c \u0437\u0430\u0431\u0443\u0434\u044c \u043f\u043e \u0443\u043c\u043e\u043b\u0447\u0430\u043d\u0438\u044e \u0432\u044b\u0431\u0435\u0440\u0438 \u043d\u0430".split())

@dataclass(frozen=True)
class AudioPreferenceAlias:
    normalized:str
    operation:str
    label:str|None=None


def _parse_preference(text):
    if _PREF_RESET.fullmatch(text):return AudioPreferenceAlias(text,"reset")
    match=_PREF_SAVE.fullmatch(text) or _PREF_DEFAULT.fullmatch(text)
    if match:
        label=match["label"].strip().replace("\u0451","\u0435")
        if (not label or label.endswith("-") or _PREF_BLOCKED.intersection(label.split())):
            return AudioPreferenceAlias(text,"invalid")
        return AudioPreferenceAlias(text,"save",label)
    if _PREF_RESERVED.match(text) or (text.startswith("\u043d\u0435 ") and _PREF_RESERVED.match(text[3:])):return AudioPreferenceAlias(text,"invalid")
    return None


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


# Literal request for the site's episode index, not a provider/player menu.
# Keep explicit «в плеере» out of this route; it would be a different action.
_INDEX_PATTERN=re.compile(rf"(?:открой|покажи|выведи)(?: мне)? (?:список серий|список эпизодов)(?: (?:(?:сериала|в сериале) )?(?:{_NAME}|«{_NAME}»|\"{_NAME}\"))?(?: в новой вкладке)?\Z")

@dataclass(frozen=True)
class EpisodeIndexAlias:
    normalized:str



# Exact generic media phrases, with no named service or search title. The
# direct host verifies the currently active player, rather than guessing YouTube.
_CONTEXT_PLAY=re.compile(r"(?:включи|включить|запусти|запустить|воспроизведи|воспроизвести|продолжи|продолжить)(?: мне)? (?:видео|это видео|фильм|это видео в плеере|видео в плеере)\Z")
_CONTEXT_START_FULL=re.compile(r"(?:открой|открыть|включи|включить|запусти|запустить)(?: мне)? (?:видео|это видео|фильм) (?:на весь экран|в полный экран|в полноэкранном режиме|в полноэкранный режим)\Z")
_CONTEXT_FULL=re.compile(r"(?:разверни|развернуть|сделай|сделать|переведи|перевести) (?:видео|это видео|плеер|фильм) (?:на весь экран|в полный экран|в полноэкранном режиме|в полноэкранный режим)\Z")

@dataclass(frozen=True)
class ContextMediaAlias:
    normalized:str
    action:str


# Bare spoken SPN commands share the same bounded Russian phrase alphabet
# as action_links: a single optional terminal .!? and only ASCII spaces.
# Do not strip punctuation from arbitrary commands, quoted text, or scripts.
_FAST_BARE=re.compile(r"[\u0430-\u044f\u0451\u0410-\u042f\u04010-9 ]{2,90}[.!?]?\Z")
_FAST_STEP={"\u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0430\u044f \u0441\u0435\u0440\u0438\u044f":"\u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0443\u044e \u0441\u0435\u0440\u0438\u044e",
            "\u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0430\u044f \u0441\u0435\u0440\u0438\u044f":"\u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0443\u044e \u0441\u0435\u0440\u0438\u044e",
            "\u043f\u0440\u043e\u0448\u043b\u0430\u044f \u0441\u0435\u0440\u0438\u044f":"\u043f\u0440\u043e\u0448\u043b\u0443\u044e \u0441\u0435\u0440\u0438\u044e"}

# Only fixed literal synonyms. Series/episode-specific operations cannot
# be inferred for a different service; generic video phrases still require
# the existing fresh active or pinned player proof.
_FAST_INDEX=frozenset(("\u0441\u043f\u0438\u0441\u043e\u043a \u0441\u0435\u0440\u0438\u0439","\u0441\u043f\u0438\u0441\u043e\u043a \u044d\u043f\u0438\u0437\u043e\u0434\u043e\u0432","\u0432\u0441\u0435 \u0441\u0435\u0440\u0438\u0438","\u0432\u0441\u0435 \u044d\u043f\u0438\u0437\u043e\u0434\u044b","\u043f\u043e\u043a\u0430\u0436\u0438 \u0432\u0441\u0435 \u0441\u0435\u0440\u0438\u0438","\u043e\u0442\u043a\u0440\u043e\u0439 \u0432\u0441\u0435 \u0441\u0435\u0440\u0438\u0438","\u043f\u043e\u043a\u0430\u0436\u0438 \u0432\u0441\u0435 \u044d\u043f\u0438\u0437\u043e\u0434\u044b","\u043e\u0442\u043a\u0440\u043e\u0439 \u0432\u0441\u0435 \u044d\u043f\u0438\u0437\u043e\u0434\u044b"))
for _direction,_canonical in (("\u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0443\u044e","\u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0443\u044e \u0441\u0435\u0440\u0438\u044e"),("\u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0443\u044e","\u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0443\u044e \u0441\u0435\u0440\u0438\u044e"),("\u043f\u0440\u043e\u0448\u043b\u0443\u044e","\u043f\u0440\u043e\u0448\u043b\u0443\u044e \u0441\u0435\u0440\u0438\u044e")):
    for _verb in ("","\u043e\u0442\u043a\u0440\u043e\u0439 ","\u043f\u043e\u043a\u0430\u0436\u0438 ","\u043f\u0435\u0440\u0435\u0439\u0434\u0438 \u043d\u0430 ","\u043f\u0435\u0440\u0435\u043a\u043b\u044e\u0447\u0438 \u043d\u0430 ","\u043f\u0435\u0440\u0435\u043a\u043b\u044e\u0447\u0438\u0441\u044c \u043d\u0430 "):
        _FAST_STEP[_verb+_direction+" \u0441\u0435\u0440\u0438\u044e"]=_canonical
_SERIES_MEDIA={
    **dict.fromkeys(("\u0432\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0438 \u0441\u0435\u0440\u0438\u044e","\u0432\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0441\u0442\u0438 \u0441\u0435\u0440\u0438\u044e","\u0432\u043a\u043b\u044e\u0447\u0438 \u044d\u043f\u0438\u0437\u043e\u0434","\u0437\u0430\u043f\u0443\u0441\u0442\u0438 \u044d\u043f\u0438\u0437\u043e\u0434","\u0432\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0438 \u044d\u043f\u0438\u0437\u043e\u0434","\u043d\u0430\u0447\u043d\u0438 \u0441\u0435\u0440\u0438\u044e","\u043d\u0430\u0447\u043d\u0438 \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440 \u0441\u0435\u0440\u0438\u0438","\u0437\u0430\u043f\u0443\u0441\u043a\u0430\u0439 \u0441\u0435\u0440\u0438\u044e","\u0432\u043a\u043b\u044e\u0447\u0438 \u0442\u0435\u043a\u0443\u0449\u0443\u044e \u0441\u0435\u0440\u0438\u044e","\u0437\u0430\u043f\u0443\u0441\u0442\u0438 \u0442\u0435\u043a\u0443\u0449\u0443\u044e \u0441\u0435\u0440\u0438\u044e"),"play"),
    **dict.fromkeys(("\u043f\u0430\u0443\u0437\u0430 \u0441\u0435\u0440\u0438\u0438","\u043f\u0430\u0443\u0437\u0430 \u044d\u043f\u0438\u0437\u043e\u0434\u0430","\u043f\u043e\u0441\u0442\u0430\u0432\u044c \u0441\u0435\u0440\u0438\u044e \u043d\u0430 \u043f\u0430\u0443\u0437\u0443","\u043f\u043e\u0441\u0442\u0430\u0432\u044c \u044d\u043f\u0438\u0437\u043e\u0434 \u043d\u0430 \u043f\u0430\u0443\u0437\u0443","\u043f\u0440\u0438\u043e\u0441\u0442\u0430\u043d\u043e\u0432\u0438 \u0441\u0435\u0440\u0438\u044e","\u043f\u0440\u0438\u043e\u0441\u0442\u0430\u043d\u043e\u0432\u0438 \u044d\u043f\u0438\u0437\u043e\u0434","\u043e\u0441\u0442\u0430\u043d\u043e\u0432\u0438 \u0441\u0435\u0440\u0438\u044e","\u0441\u0434\u0435\u043b\u0430\u0439 \u043f\u0430\u0443\u0437\u0443 \u0432 \u0441\u0435\u0440\u0438\u0438"),"pause"),
    **dict.fromkeys(("\u0440\u0430\u0437\u0432\u0435\u0440\u043d\u0438 \u0441\u0435\u0440\u0438\u044e \u043d\u0430 \u0432\u0435\u0441\u044c \u044d\u043a\u0440\u0430\u043d","\u0440\u0430\u0437\u0432\u0435\u0440\u043d\u0438 \u044d\u043f\u0438\u0437\u043e\u0434 \u043d\u0430 \u0432\u0435\u0441\u044c \u044d\u043a\u0440\u0430\u043d","\u0441\u0434\u0435\u043b\u0430\u0439 \u0441\u0435\u0440\u0438\u044e \u043d\u0430 \u0432\u0435\u0441\u044c \u044d\u043a\u0440\u0430\u043d","\u043f\u043e\u043b\u043d\u044b\u0439 \u044d\u043a\u0440\u0430\u043d \u0441\u0435\u0440\u0438\u0438","\u0432\u043a\u043b\u044e\u0447\u0438 \u043f\u043e\u043b\u043d\u044b\u0439 \u044d\u043a\u0440\u0430\u043d \u0441\u0435\u0440\u0438\u0438"),"fullscreen"),
    **dict.fromkeys(("\u0432\u044b\u0439\u0434\u0438 \u0438\u0437 \u043f\u043e\u043b\u043d\u043e\u0433\u043e \u044d\u043a\u0440\u0430\u043d\u0430 \u0441\u0435\u0440\u0438\u0438","\u0432\u044b\u0439\u0434\u0438 \u0438\u0437 \u043f\u043e\u043b\u043d\u043e\u044d\u043a\u0440\u0430\u043d\u043d\u043e\u0433\u043e \u0440\u0435\u0436\u0438\u043c\u0430 \u0441\u0435\u0440\u0438\u0438","\u0432\u044b\u043a\u043b\u044e\u0447\u0438 \u043f\u043e\u043b\u043d\u044b\u0439 \u044d\u043a\u0440\u0430\u043d \u0441\u0435\u0440\u0438\u0438"),"exitFullscreen"),
}
_GENERIC_MEDIA={**dict.fromkeys(("\u043f\u0430\u0443\u0437\u0430 \u0432\u0438\u0434\u0435\u043e","\u043f\u043e\u0441\u0442\u0430\u0432\u044c \u0432\u0438\u0434\u0435\u043e \u043d\u0430 \u043f\u0430\u0443\u0437\u0443","\u043f\u0440\u0438\u043e\u0441\u0442\u0430\u043d\u043e\u0432\u0438 \u0432\u0438\u0434\u0435\u043e","\u043f\u043e\u0441\u0442\u0430\u0432\u044c \u0444\u0438\u043b\u044c\u043c \u043d\u0430 \u043f\u0430\u0443\u0437\u0443"),"pause"),
                **dict.fromkeys(("\u0432\u044b\u0439\u0434\u0438 \u0438\u0437 \u043f\u043e\u043b\u043d\u043e\u0433\u043e \u044d\u043a\u0440\u0430\u043d\u0430 \u0432\u0438\u0434\u0435\u043e","\u0432\u044b\u043a\u043b\u044e\u0447\u0438 \u043f\u043e\u043b\u043d\u044b\u0439 \u044d\u043a\u0440\u0430\u043d \u0432\u0438\u0434\u0435\u043e","\u0432\u044b\u0439\u0434\u0438 \u0438\u0437 \u043f\u043e\u043b\u043d\u043e\u044d\u043a\u0440\u0430\u043d\u043d\u043e\u0433\u043e \u0440\u0435\u0436\u0438\u043c\u0430 \u043f\u043b\u0435\u0435\u0440\u0430"),"exitFullscreen")}
_RESUME_LABELS=frozenset(("\u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0438\u0442\u044c \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440","\u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0438 \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440","\u0432\u043e\u0437\u043e\u0431\u043d\u043e\u0432\u0438 \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440","\u0432\u043e\u0437\u043e\u0431\u043d\u043e\u0432\u0438\u0442\u044c \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440","\u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0430\u0439 \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440","\u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0438 \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440 \u0441 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u043d\u043e\u0433\u043e \u043c\u0435\u0441\u0442\u0430","\u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0438 \u0441 \u043c\u0435\u0441\u0442\u0430 \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0438"))
_SEEK=re.compile(r"(?:\u043f\u0435\u0440\u0435\u043c\u043e\u0442\u0430\u0439|\u043f\u0440\u043e\u043c\u043e\u0442\u0430\u0439|\u043e\u0442\u043c\u043e\u0442\u0430\u0439) (?:\u0441\u0435\u0440\u0438\u044e|\u044d\u043f\u0438\u0437\u043e\u0434) (?:(?P<d1>\u0432\u043f\u0435\u0440\u0435\u0434|\u043d\u0430\u0437\u0430\u0434) \u043d\u0430 (?P<n1>[0-9]{1,3}) (?P<u1>\u0441\u0435\u043a\u0443\u043d\u0434(?:\u0430|\u044b|\u0443)?|\u043c\u0438\u043d\u0443\u0442(?:\u0430|\u044b|\u0443)?)|\u043d\u0430 (?P<n2>[0-9]{1,3}) (?P<u2>\u0441\u0435\u043a\u0443\u043d\u0434(?:\u0430|\u044b|\u0443)?|\u043c\u0438\u043d\u0443\u0442(?:\u0430|\u044b|\u0443)?) (?P<d2>\u0432\u043f\u0435\u0440\u0435\u0434|\u043d\u0430\u0437\u0430\u0434))\Z")

@dataclass(frozen=True)
class SeriesMediaAlias:
    normalized:str
    action:str|int


@dataclass(frozen=True)
class ResumeAlias:
    normalized:str


def _fast_text(raw):
    if type(raw) is not str or len(raw)>96:return None
    value=raw.strip(" ")
    if not _FAST_BARE.fullmatch(value):return None
    if value[-1] in ".!?":value=value[:-1].rstrip(" ")
    return " ".join(value.casefold().replace("\u0451","\u0435").split())


def fast_step_direction(raw):
    text=_fast_text(raw)
    canonical=_FAST_STEP.get(text)
    if canonical is None:return None
    return 1 if canonical.startswith("\u0441\u043b\u0435\u0434\u0443\u044e\u0449") else -1


def _fast_bare(raw):
    text=_fast_text(raw)
    if text is None:return None
    if text in _FAST_INDEX:return EpisodeIndexAlias(text)
    if text in _FAST_STEP:return EpisodeAlias(text,_FAST_STEP[text],True)
    if text in _RESUME_LABELS:return ResumeAlias(text)
    if text in _SERIES_MEDIA:return SeriesMediaAlias(text,_SERIES_MEDIA[text])
    if text in _GENERIC_MEDIA:return ContextMediaAlias(text,_GENERIC_MEDIA[text])
    match=_SEEK.fullmatch(text)
    if match:
        seconds=int(match["n1"] or match["n2"])*(60 if (match["u1"] or match["u2"]).startswith("\u043c\u0438\u043d\u0443\u0442") else 1)
        if not 1<=seconds<=600:return SeriesMediaAlias(text,"invalid")
        return SeriesMediaAlias(text,seconds if (match["d1"] or match["d2"])=="\u0432\u043f\u0435\u0440\u0435\u0434" else -seconds)
    return None


def parse(raw):
    if (type(raw) is not str or not 1<=len(raw)<=180 or
            any(ord(ch)<32 or 127<=ord(ch)<160 or 0x202a<=ord(ch)<=0x202e or 0x2066<=ord(ch)<=0x2069 for ch in raw)):
        return None
    fast=_fast_bare(raw)
    if fast is not None:return fast
    text=" ".join(raw.casefold().split()).strip(" .!?")
    pref=_parse_preference(text)
    if pref is not None:return pref
    if text in ("\u0432\u043a\u043b\u044e\u0447\u0438 \u0441\u0435\u0440\u0438\u044e","\u0437\u0430\u043f\u0443\u0441\u0442\u0438 \u0441\u0435\u0440\u0438\u044e"):
        return EpisodeAlias(text,"\u0432\u043a\u043b\u044e\u0447\u0438 \u0441\u0435\u0440\u0438\u044e",True)
    if _CONTEXT_PLAY.fullmatch(text):return ContextMediaAlias(text,"play")
    if _CONTEXT_START_FULL.fullmatch(text):return ContextMediaAlias(text,"start_fullscreen")
    if _CONTEXT_FULL.fullmatch(text):return ContextMediaAlias(text,"fullscreen")
    if _INDEX_PATTERN.fullmatch(text):return EpisodeIndexAlias(text)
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
