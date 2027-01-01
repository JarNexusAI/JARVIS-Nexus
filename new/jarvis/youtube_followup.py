"""Recognize title-free media follow-ups; no search, URL or action authority."""
from __future__ import annotations
import re

# Existing exact native commands already have their own guarded player route.
_LEGACY_NATIVE=frozenset(("следующее видео","следующий ролик","включи следующее видео",
    "следующий ролик на ютубе","предыдущее видео","предыдущий ролик","включи предыдущее видео"))

_NOUNS={
    "next":r"(?:следующее видео|следующий ролик|следующую песню|следующая песня)",
    "previous":r"(?:предыдущее видео|предыдущий ролик|предыдущую песню|предыдущая песня)",
    "other":r"(?:другое видео|другой ролик|другую песню|другая песня|любую другую песню|еще одну песню|еще песню|другую музыку)",
}
_ACTION=r"(?:(?:включи|запусти|проиграй|поставь|покажи|открой|найди|верни|переключи(?: на)?|перейди на) )?"
_SITE=r"(?:(?:на|в) (?:ютубе?|youtube))"
_LIST=r"(?:из (?:(?:этого|того|текущего) )?списка|в этом списке|в плейлисте)"
_PATTERNS={k:re.compile(rf"{_ACTION}(?:{_SITE} )?{n}(?: {_SITE}| {_LIST})?$") for k,n in _NOUNS.items()}
_RETURN=re.compile(r"(?:вернись|перейди) к (?:предыдущему (?:видео|ролику)|предыдущей песне)(?: "+_SITE+r")?$")
_TRACK=re.compile(rf"{_ACTION}{_SITE} (следующий|предыдущий|другой) трек$|{_ACTION}(следующий|предыдущий|другой) трек {_SITE}$")

def normalize(text):
    return " ".join(re.findall(r"[\w]+",str(text).casefold().replace("ё","е")))

def intent(text,raw_text=None):
    # Quotes protect a genuinely specified title, not an entire quoted
    # command. E.g. «включи другую песню» remains title-free.
    raw=str(text if raw_text is None else raw_text).strip()
    quoted=r'(?:"[^"]+"|«[^»]+»|“[^”]+”)'
    if re.fullmatch(r"(?i)(?:включи|запусти|проиграй|поставь|открой|найди)\s+(?:(?:на|в)\s+(?:ютубе?|youtube)\s+)?(?:видео\s+|ролик\s+)?"+quoted+r"(?:\s+(?:на|в)\s+(?:ютубе?|youtube))?[.!?]?",raw):
        return None
    clean=normalize(text)
    clean=re.sub(r"^(?:пожалуйста|давай|можешь) ","",clean,count=1)
    clean=re.sub(r" пожалуйста$","",clean,count=1)
    if clean in ("\u0432\u0435\u0440\u043d\u0438 \u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0443\u044e","\u0432\u0435\u0440\u043d\u0438 \u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0435\u0435","\u0432\u0435\u0440\u043d\u0438 \u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0438\u0439"):
        return "ambiguous_previous"
    if _RETURN.fullmatch(clean):return "previous"
    track=_TRACK.fullmatch(clean)
    if track:
        return {"следующий":"next","предыдущий":"previous","другой":"other"}[track.group(1) or track.group(2)]
    return next((kind for kind,pattern in _PATTERNS.items() if pattern.fullmatch(clean)),None)

def native_legacy(text):
    return normalize(text) in _LEGACY_NATIVE
