"""Strict, inert one-shot reminder grammar and clarification state."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime,timedelta
import re

PREFIX=re.compile(r"^(?:напомни(?:те|ть)?(?:\s+мне)?|(?:поставь|установи|создай|добавь)(?:\s+мне)?\s+напоминание)(?:\s+мне)?(?:\s*[,;:]\s*|\s+|$)",re.I)
from . import assistant_name as identity
CANCEL=re.compile(r"(?:нет|не надо|отмена|отмени|стоп|отмени (?:последнее )?напоминание)",re.I)
CANCEL_SCHEDULED=re.compile(r"(?:отмени|удали) (?:(последнее) )?напоминание(?: (.+))?",re.I)
MAX_DELAY=366*86400
SMALL={word:i for i,word in enumerate("ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split())}
SMALL.update({"одна":1,"одну":1,"одно":1,"две":2})
TENS={word:n for n,word in zip(range(20,100,10),"двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split())}
UNIT=re.compile(r"\b(секунд\w*|минут\w*|час(?:а|ов)?|день|дня|дней|дни)\b")
PART=r"утра|утром|вечера|вечером|ночи|дня"


def normalize(value):
    return " ".join(str(value).casefold().replace("ё","е").split()).strip(" ,;.!?—–-")


def raw_without_wake(value):
    return identity.current.strip(str(value).strip())


def command_body(value):
    raw=raw_without_wake(value)
    match=PREFIX.match(raw)
    return raw[match.end():].strip(" ,;:") if match else None


def _negative_time(value):
    """Reject explicit negative time amounts, never normalize away their sign."""
    return bool(re.search(r"(?<!\w)[-−–—]\s*\d",str(value)))


def _number(value):
    if _negative_time(value):return None
    text=normalize(value)
    if re.fullmatch(r"[0-9]{1,6}",text):return int(text)
    words=text.split()
    if len(words)==1:return SMALL.get(text,TENS.get(text,100 if text=="сто" else None))
    if len(words)==2 and words[0] in TENS and 0<SMALL.get(words[1],0)<10:return TENS[words[0]]+SMALL[words[1]]
    return None


@dataclass(frozen=True)
class ReminderTime:
    seconds:int|None=None
    hour:int|None=None
    minute:int=0
    day:str=""

    def delay_from(self,now):
        if self.seconds is not None:return self.seconds
        target=now.replace(hour=self.hour,minute=self.minute,second=0,microsecond=0)
        if self.day=="завтра" or (not self.day and target<=now):target+=timedelta(days=1)
        if target<=now:raise ValueError("Это время уже прошло сегодня. Укажите другое время.")
        return max(1,round((target-now).total_seconds()))


@dataclass(frozen=True)
class ReminderDraft:
    message:str=""
    when:ReminderTime|None=None


def _duration(value):
    if _negative_time(value):return None
    value=normalize(value)
    if value=="полчаса":return 1800
    total=0;last=0;seen=set()
    for match in UNIT.finditer(value):
        amount=normalize(value[last:match.start()])
        if last:amount=re.sub(r"^и\s+","",amount)
        n=_number(amount)
        unit=match.group(1)
        factor=1 if unit.startswith("секунд") else 60 if unit.startswith("минут") else 3600 if unit.startswith("час") else 86400
        if n is None or n<1 or factor in seen:return None
        seen.add(factor);total+=n*factor;last=match.end()
    if not seen or value[last:].strip():return None
    return total if 0<total<=MAX_DELAY else None


def _clock(value):
    if _negative_time(value):return None
    text=normalize(value)
    part=""
    match=re.search(r"\s+("+PART+r")$",text)
    if match:part=match.group(1);text=text[:match.start()]
    numeric=re.fullmatch(r"(\d{1,2})[:.](\d{2})",text)
    if numeric:hour,minute=map(int,numeric.groups())
    else:
        marked=re.fullmatch(r"(.+?)\s+час(?:а|ов)?(?:\s+(.+?)(?:\s+минут\w*)?)?",text)
        if marked:hour=_number(marked.group(1));minute=_number(marked.group(2)) if marked.group(2) else 0
        else:
            text=re.sub(r"\s+минут\w*$","",text)
            whole=_number(text)
            if whole is not None and whole<=23:hour,minute=whole,0
            else:
                words=text.split();pairs=[]
                for cut in range(1,len(words)):
                    h=_number(" ".join(words[:cut]));m=_number(" ".join(words[cut:]))
                    if h is not None and m is not None and 0<=h<=23 and 0<=m<=59:pairs.append((h,m))
                if len(set(pairs))!=1:return None
                hour,minute=pairs[0]
    if hour is None or minute is None or not 0<=hour<=23 or not 0<=minute<=59:return None
    if part in ("вечера","вечером","дня") and 1<=hour<=11:hour+=12
    elif part=="ночи" and hour==12:hour=0
    elif part in ("утра","утром") and hour>=13:return None
    return hour,minute


def parse_time(value,*,bare=False):
    if _negative_time(value):return None
    text=normalize(value)
    if not text:return None
    relative=re.fullmatch(r"через (.+)",text)
    if relative:
        seconds=_duration(relative.group(1))
        return ReminderTime(seconds=seconds) if seconds else None
    # A complete unit-bearing duration is itself an unambiguous time.
    seconds=_duration(text)
    if seconds:return ReminderTime(seconds=seconds)
    day=""
    day_match=re.match(r"^(сегодня|завтра)\s+",text)
    if day_match:day=day_match.group(1);text=text[day_match.end():]
    prep=re.match(r"^(в|на|к)\s+",text)
    if prep:text=text[prep.end():]
    # Bare colon/dot clocks are unambiguous at either edge. Spoken or plain
    # numerical hours require a time preposition or a guided time-only answer.
    if not (bare or day or prep or re.fullmatch(r"\d{1,2}[:.]\d{2}(?:\s+(?:"+PART+r"))?",text)):return None
    clock=_clock(text)
    return ReminderTime(hour=clock[0],minute=clock[1],day=day) if clock else None


def _message(value):
    text=" ".join(str(value).split()).strip(" ,;")
    text=re.sub(r"^[-–—]\s+(?!\d)","",text).strip()
    if len(text)>=2 and (text[0],text[-1]) in (("«","»"),("\"","\""),("'","'")):text=text[1:-1].strip()
    if not text or len(text)>300 or any(ord(c)<32 or 127<=ord(c)<160 for c in text):return ""
    return text


def _looks_time(value):
    n=normalize(value)
    return bool(re.match(r"^(?:через|(?:сегодня|завтра)(?:\s|$)|(?:в|на|к)\s+(?:\d|"+"|".join(SMALL)+r"\b))",n) or re.search(r"\b\d{1,2}[:.]\d{2}\b",n))


def split_details(value,*,guided=False):
    """Return (message, when); reject conflicting or malformed time clauses."""
    raw=str(value).strip(" ,;")
    if not raw:return "",None
    # Two explicitly quoted fields are valid in either order only when one
    # is a complete existing time grammar and the other is literal text.
    # Keep the established one-quoted-message path unchanged.
    quoted_token=r"(?:«[^«»]+»|\"[^\"]+\"|'[^']+')"
    pair=re.fullmatch(rf"({quoted_token})(?:\s+|\s*[,;]\s*)({quoted_token})",raw)
    if pair:
        if any(ord(c)<32 or 127<=ord(c)<160 for c in raw):
            raise ValueError("Два поля напоминания должны быть записаны корректно.")
        fields=tuple(_message(x) for x in pair.groups())
        if not all(fields):raise ValueError("Укажите непустой текст и одно время напоминания.")
        times=tuple(parse_time(x) for x in fields)
        if bool(times[0])==bool(times[1]):
            raise ValueError("Укажите в двух кавычках один текст и одно однозначное время напоминания.")
        index=0 if times[0] else 1
        message=fields[1-index]
        # Two time-like whole fields (including malformed numeric clocks)
        # are not safe to interpret as a reminder message by guessing.
        if (parse_time(message,bare=True) is not None
                or re.fullmatch(r"(?:(?:сегодня|завтра)\s+)?(?:(?:в|на|к)\s+)?\d{1,2}[:.]\d{1,2}(?:\s+(?:"+PART+r"))?",normalize(message))
                or (_negative_time(message) and _looks_time(message))):
            raise ValueError("Текст и время в двух кавычках неоднозначны. Уточните сообщение.")
        return message,times[index]
    quote=re.fullmatch(r"(?:«([^«»]+)»|\"([^\"]+)\"|'([^']+)')",raw)
    if quote:return _message(raw),None
    quoted=re.fullmatch(r"(.*?)\s*(«[^«»]+»|\"[^\"]+\"|'[^']+')\s*(.*?)",raw)
    if quoted:
        left,body,right=quoted.groups();left=left.strip(" ,;");right=right.strip(" ,;")
        if left and right:raise ValueError("Укажите время только до или после текста в кавычках.")
        when=parse_time(left or right,bare=guided)
        if (left or right) and not when:raise ValueError("Не понял время рядом с текстом в кавычках.")
        return _message(body),when
    if any(c in raw for c in '«»\"'):raise ValueError("Закройте кавычки вокруг текста напоминания.")
    if when:=parse_time(raw,bare=guided):return "",when
    words=raw.split();prefixes=[];suffixes=[]
    for cut in range(1,len(words)):
        left=" ".join(words[:cut]).strip(" ,;");right=" ".join(words[cut:]).strip(" ,;")
        if left and right:
            if when:=parse_time(left):prefixes.append((cut,_message(right),when))
            if when:=parse_time(right):suffixes.append((len(words)-cut,_message(left),when))
    best_left=max(prefixes,key=lambda x:x[0],default=None);best_right=max(suffixes,key=lambda x:x[0],default=None)
    if best_left and best_right and best_left[1:]!=best_right[1:]:raise ValueError("Нашёл два варианта времени. Заключите текст напоминания в кавычки и укажите одно время.")
    found=best_left or best_right
    if found:
        if not found[1]:raise ValueError("Укажите текст напоминания длиной до 300 символов.")
        # A negative unit immediately beside a parsed positive interval is
        # an invalid compound time, not an implicit reminder payload. Quotes
        # remain the explicit way to include such literal text in a reminder.
        if re.search(r"^[-−–—]\s*\d+\s*(?:секунд|минут|час|день|дня|дней)\w*\b",found[1],re.I):
            raise ValueError("Отрицательная часть интервала недопустима. Укажите одно положительное время.")
        return found[1],found[2]
    # Don't store a clearly malformed time as the reminder message.
    if _looks_time(raw) or re.search(r"\bчерез\s+(?:[-−–—]\s*\d|\d|полчаса|[а-я]+\s+(?:минут|час|секунд))",normalize(raw)):
        raise ValueError("Не понял время. Например: «через 10 минут» или «в 18:30».")
    message=_message(raw)
    if not message:raise ValueError("Укажите текст напоминания длиной до 300 символов.")
    return message,None


def advance(value,draft,*,schedule,now=None):
    """Advance a draft; schedule exactly once only when both fields are valid."""
    guided=draft is not None
    draft=draft or ReminderDraft()
    body=command_body(value)
    raw=raw_without_wake(value) if body is None else body
    if CANCEL.fullmatch(normalize(raw)):return None,"Создание напоминания отменено."
    try:
        if body is None and draft.when and not draft.message and raw.strip():
            # We asked for a message, not for a new schedule. A whole time-only
            # answer may correct the time; otherwise keep the message verbatim.
            correction=parse_time(raw,bare=True)
            if correction:message,when="",correction
            else:message,when=_message(raw),draft.when
            if not correction and not message:raise ValueError("Укажите текст напоминания длиной до 300 символов.")
        else:message,when=split_details(raw,guided=guided)
    except ValueError as exc:return draft,str(exc)+( " Текст напоминания сохранён." if draft.message else "")
    # Clarification consumes only the missing field. An explicit new reminder
    # phrase may replace fields; a bare answer must not silently replace an
    # already-specified time or message.
    if body is None and draft.message and message and message!=draft.message:
        return draft,"Текст уже сохранён. Укажите только время или произнесите полную команду заново."
    draft=ReminderDraft(message or draft.message,when or draft.when)
    if not draft.message:return draft,"О чём напомнить? Скажите текст напоминания."
    if not draft.when:return draft,"Когда напомнить? Например: «через 10 минут» или «в 18:30»."
    now=now or datetime.now()
    try:seconds=draft.when.delay_from(now)
    except ValueError as exc:return ReminderDraft(draft.message),str(exc)
    if not 0<seconds<=MAX_DELAY:return ReminderDraft(draft.message),"Укажите время в пределах ближайших 366 дней."
    try:ok=schedule(seconds,draft.message)
    except (OSError,RuntimeError,ValueError):ok=False
    if not ok:return draft,"Не удалось поставить напоминание. Повторите время или скажите «отмена»."
    target=now+timedelta(seconds=seconds)
    return None,"Напоминание поставлено на "+target.strftime("%d.%m %H:%M"+(":%S" if seconds<60 else ""))+"."
