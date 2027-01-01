"""Exact Russian requests for the local Windows clock; no model or OS mutation."""
from datetime import datetime
import re

_MONTHS="января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
_WEEKDAYS="понедельник вторник среда четверг пятница суббота воскресенье".split()
_POLITE_PREFIX=re.compile(r"^(?:пожалуйста,?\s+|будьте добры,?\s+|будь добр,?\s+)")
_POLITE_SUFFIX=re.compile(r"(?:,?\s+пожалуйста|,?\s+будь добр|,?\s+будьте добры)$")
# Full matches only. No secondary action, time zone, date math, negation,
# duration, timer/reminder, or unrelated question is consumed.
_SAY=r"(?:(?:скажи|подскажи|назови|сообщи|можешь (?:сказать|подсказать|назвать)),?\s+(?:пожалуйста,?\s+)?)"
_TIME=re.compile(r"(?:"+_SAY+r")?(?:"
    r"час|время|текущее время|время сейчас|сейчас время|"
    r"сколько (?:сейчас )?времени|сколько времени сейчас|сейчас сколько времени|"
    r"который (?:сейчас )?час|сейчас который час|"
    r"какой сейчас час|какое сейчас время|какое время сейчас|какой час сейчас|который час сейчас|"
    r"сколько (?:сейчас )?времени на часах|который час на данный момент)")
_DATE=re.compile(r"(?:"+_SAY+r")?(?:"
    r"дату|дата|сегодняшнюю дату|сегодняшняя дата|текущую дату|текущая дата|"
    r"какое сегодня число|сегодня какое число|какая сегодня дата|сегодня какая дата|"
    r"какой сегодня день|сегодня какой день|какое число сегодня|какая дата сегодня|какая сейчас дата|"
    r"сегодняшнее число|какое сегодня число месяца)")
_WEEKDAY=re.compile(r"(?:"+_SAY+r")?(?:"
    r"день недели|текущий день недели|день недели сегодня|"
    r"какой сегодня день недели|сегодня какой день недели|какой сейчас день недели|какой день недели сегодня|какой день недели сейчас)")

# Shared-verb noun pair or two exact interrogatives are one snapshot,
# not independent executable steps. Never consume already-grounded commands
# with a second imperative, conditions, time zones, or unrelated operands.
_PAIR_VERB=r"(?:скажи|подскажи|покажи|сообщи|назови),?\s+(?:пожалуйста,?\s+)?"
_PAIR_TIME=r"(?:текущее )?время"
_PAIR_DATE=r"(?:(?:сегодняшнюю|текущую) )?дату"
_QUESTION_TIME=r"(?:который (?:сейчас )?час|сколько (?:сейчас )?времени|сколько времени сейчас)"
_QUESTION_DATE=r"(?:какое сегодня число|какая сегодня дата|сегодня какое число|сегодня какая дата)"
_PAIR_TD=re.compile(_PAIR_VERB+_PAIR_TIME+r" и "+_PAIR_DATE)
_PAIR_DT=re.compile(_PAIR_VERB+_PAIR_DATE+r" и "+_PAIR_TIME)
_DESIRE_TD=re.compile(_PAIR_TIME+r" и "+_PAIR_DATE)
_DESIRE_DT=re.compile(_PAIR_DATE+r" и "+_PAIR_TIME)
_QUESTION_TD=re.compile(_QUESTION_TIME+r" и "+_QUESTION_DATE)
_QUESTION_DT=re.compile(_QUESTION_DATE+r" и "+_QUESTION_TIME)


def intent(text):
    """Return an exact local clock read kind (single or paired), or None."""
    if type(text) is not str or not 1<=len(text)<=180 or not text.isprintable():
        return None
    t=" ".join(text.casefold().replace("ё","е").split()).strip(" .!?")
    t=_POLITE_PREFIX.sub("",t,count=1)
    t=_POLITE_SUFFIX.sub("",t,count=1).strip()
    # Bare "час" or "дату" are incomplete nouns, not facts; tolerate bare
    # "время", "дата", "день недели" as conventional short read commands.
    if t in {"час","дату","сегодняшнюю дату","текущую дату"}:return None
    # Current local facts do not need a model merely because the request
    # is phrased as a desire to know. Full match still rejects zone/compound.
    desire=re.fullmatch(r"(?:хочу|мне нужно|мне надо) узнать (.+)",t)
    if desire:t=desire[1]
    if _PAIR_TD.fullmatch(t) or _QUESTION_TD.fullmatch(t) or (desire and _DESIRE_TD.fullmatch(t)):return "time_date"
    if _PAIR_DT.fullmatch(t) or _QUESTION_DT.fullmatch(t) or (desire and _DESIRE_DT.fullmatch(t)):return "date_time"
    if _TIME.fullmatch(t):return "time"
    if _WEEKDAY.fullmatch(t):return "weekday"
    if _DATE.fullmatch(t):return "date"
    return None

def answer(kind,now=None):
    """Read the current local Windows wall clock at the time of the answer.

    The optional exact datetime is solely an isolated test seam. Format is
    Russian/24-hour independently of the system UI locale; no network access.
    """
    if kind not in ("time","date","weekday","time_date","date_time"):raise ValueError("clock intent")
    if now is not None and type(now) is not datetime:raise ValueError("clock snapshot")
    try:
        current=datetime.now().astimezone() if now is None else now
        time_text=f"Сейчас {current.hour:02d}:{current.minute:02d}."
        if kind=="time":return time_text
        day=_WEEKDAYS[current.weekday()]
        if kind=="weekday":return f"Сегодня {day}."
        date_text=f"Сегодня {day}, {current.day} {_MONTHS[current.month-1]} {current.year} года."
        if kind=="time_date":return time_text+" "+date_text
        if kind=="date_time":return date_text+" "+time_text
        return date_text
    except (OSError,OverflowError,ValueError):
        return "Не удалось прочитать системные часы."
