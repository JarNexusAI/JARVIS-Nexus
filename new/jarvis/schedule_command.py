"""Conservative deterministic scheduling for native commands, not Qwen."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
import re
from . import reminder_command as rc

_ALARM_HEAD=re.compile(r"^(?:(?:поставь|установи|создай|добавь)\s+(?:мне\s+)?(?:(?P<count>два|три|четыре|пять|[2-5])\s+)?будильник(?:и|а|ов)?|разбуди(?:\s+меня)?|будильник(?:и)?)(?:\s+|$)",re.I)
_ALARM_OP=re.compile(r"^(?:(?:отмени|удали|выключи|останови|отбой|отложи|какой|покажи|проверь|есть\s+ли)\s+(?:(?:все|мой|мои)\s+)*будильник(?:и)?|статус\s+будильника)(?:\s+|$)",re.I)
_CLOCK=r"(?:[01]?\d|2[0-3])[:-][0-5]\d"
_CLOCK_RE=re.compile(_CLOCK)
_CLOCKS=re.compile(rf"{_CLOCK}(?:(?:\s*[,;]\s*|\s+(?:и\s+)?)(?:на\s+|в\s+)?{_CLOCK}){{0,4}}",re.I)
# Only an explicit second scheduling verb, outside quoted literal text.
# "и напомни", "а также напоминание" and "и поставь напоминание".
_SEP=re.compile(r"(?:[\s,;]+(?:а\s+(?:также|ещ[её])|и(?:\s+(?:также|ещ[её]))?|затем|также)\s+|[,;]\s*)(?=(?:(?:поставь|установи|создай|добавь)\s+(?:мне\s+)?(?:напоминание|(?:(?:два|три|четыре|пять|[2-5])\s+)?будильник(?:и|а|ов)?)|напомни(?:те|ть)?|напоминание|будильник(?:и)?)(?:\s|$))",re.I)
@dataclass(frozen=True)
class Batch:
    clocks:tuple=()
    daily:bool=False
    reminder:object=None
    error:str=""

def _raw(text):
    return " ".join(rc.raw_without_wake(text).split()).strip(" .!?")

def is_alarm_request(text):
    raw=_raw(text)
    return bool(_ALARM_HEAD.match(raw) or _ALARM_OP.match(raw))

def is_request(text):
    raw=_raw(text)
    return bool(rc.command_body(raw) is not None or rc.CANCEL_SCHEDULED.fullmatch(rc.normalize(raw))
                or _ALARM_HEAD.match(raw) or _ALARM_OP.match(raw))

def _parts(raw):
    # Mask quotes with spaces, preserving indices and separators outside.
    # A malformed quote is never accepted in a compound schedule.
    masked=list(raw);close=None
    for i,c in enumerate(raw):
        if close:
            masked[i]=" "
            if c==close:close=None
        elif c in '<"\'«':
            masked[i]=" ";close={'<':'>','«':'»'}.get(c,c)
    if close:return None
    outside="".join(masked);parts=[];start=0
    for match in _SEP.finditer(outside):
        if match.start()<=0:continue
        # A second head is meaningful only after an already owned first head.
        chunk=raw[start:match.start()].strip(" ,;")
        if not chunk:continue
        parts.append(chunk);start=match.end()
    parts.append(raw[start:].strip(" ,;"))
    return parts

def parse_batch(text):
    """None means preserve existing single-command grammar. Batch(error) is inert."""
    raw=_raw(text)
    if not is_request(raw):return None
    if len(raw)>800:return Batch(error="Слишком длинный запрос расписания. Ничего не изменено.")
    parts=_parts(raw)
    if not parts:
        return Batch(error="Закройте кавычки в запросе расписания. Ничего не изменено.")
    alarm_head=_ALARM_HEAD.match(raw)
    # Single alarm is left to the existing spoken/relative/daily grammar,
    # unless several numeric clock tokens are present (including invalid ones).
    multiple=bool(alarm_head and (alarm_head.group("count") or len(re.findall(r"\b\d{1,2}[:-]\d{2}\b",raw))>1))
    if len(parts)==1 and not multiple:return None
    if len(parts)>2:return Batch(error="Пока укажите не более одного напоминания и пяти будильников за запрос. Ничего не изменено.")
    clocks=();daily=False;reminder=None
    error="Уточните точные времена (например, 18:30 и 18:45), а для напоминания — текст и время. Ничего не изменено."
    for part in parts:
        head=_ALARM_HEAD.match(part)
        if head:
            if clocks:return Batch(error=error)
            body=part[head.end():].strip()
            body=re.sub(r"^(?:на|в)\s+","",body,flags=re.I)
            suffix=re.search(r"\s+(?:каждый день|ежедневно)$",body,re.I)
            if suffix:daily=True;body=body[:suffix.start()].strip()
            if not _CLOCKS.fullmatch(body):return Batch(error=error)
            clocks=tuple(tuple(map(int,re.split("[:-]",m.group()))) for m in _CLOCK_RE.finditer(body))
            if len(set(clocks))!=len(clocks):return Batch(error="Повторяющиеся времена будильников. Ничего не изменено.")
            count=head.group("count")
            if count:
                expected={"два":2,"три":3,"четыре":4,"пять":5}.get(count.casefold())
                if expected is None:expected=int(count)
                if expected!=len(clocks):return Batch(error="Число будильников не совпадает с числом указанных времён. Ничего не изменено.")
        else:
            rb=rc.command_body(part)
            if rb is None and re.match(r"^напоминание(?:\s|$)",part,re.I):
                rb=part[len("напоминание"):].strip()
            if rb is None or reminder is not None:return Batch(error=error)
            # Quote text when it includes another time/command, to avoid
            # silently turning a hidden action into reminder content.
            if rb.count("«")==rb.count("»")==1 and not any(c in rb for c in '<>"'):
                rb=rb.replace("«","<").replace("»",">")
            try:message,when=rc.split_details(rb)
            except ValueError:return Batch(error=error)
            if not message or not when:return Batch(error=error)
            reminder=rc.ReminderDraft(message,when)
    if not clocks:return Batch(error=error)
    return Batch(clocks,daily,reminder)

def execute(batch,alarms,reminders,*,stop=lambda:False,now=datetime.now):
    """Prevalidate both stores. Cross-store commits are NOT atomic.
    A partial verified commit is explicit, never rolled back or retried.
    """
    if type(batch) is not Batch:return False,"Неоднозначный запрос расписания. Ничего не изменено."
    if batch.error:return False,batch.error
    if stop():return False,"Остановлено. Расписание не изменено."
    try:
        expected=alarms.snapshot_for_ui()
        expected_reminders=None;seconds=None
        if batch.reminder is not None:
            # Manager supplied lazily by caller after parsing. No reminders
            # should be instantiated for alarm-only batches.
            expected_reminders=reminders.list_for_ui()
            if len(expected_reminders)>=100:raise ValueError("Достигнут лимит напоминаний.")
            seconds=batch.reminder.when.delay_from(now())
            if not 0<seconds<=rc.MAX_DELAY:raise ValueError("Недопустимое время напоминания.")
            target=reminders.clock()+seconds
            if any(rc.normalize(r["message"])==rc.normalize(batch.reminder.message)
                   and abs(r["next_at"]-target)<=1 for r in expected_reminders):
                raise ValueError("Такое напоминание уже есть.")
    except (OSError,ValueError,OverflowError,TypeError):
        return False,"Не удалось проверить расписание или время напоминания. Ничего не изменено."
    if stop():return False,"Остановлено. Расписание не изменено."
    try:rows=alarms.schedule_batch(batch.clocks,daily=batch.daily,expected=expected,stop=stop)
    except InterruptedError:return False,"Остановлено до сохранения будильников."
    except ValueError as exc:return False,str(exc)
    except (OSError,RuntimeError):
        return False,"Сохранение будильников не подтверждено. Проверьте расписание; автоматического повтора нет."
    saved="Будильники сохранены: "+", ".join(datetime.fromisoformat(r["at"]).strftime("%d.%m %H:%M") for r in rows)+(" (ежедневно)." if batch.daily else ".")
    if batch.reminder is None:return True,saved
    if stop():return False,saved+" Остановлено: напоминание не создано."
    try:
        row=reminders.add(batch.reminder.message,seconds,expected_reminders,stop=stop)
        if row not in reminders.list_for_ui():
            return False,saved+" Сохранение напоминания не подтверждено. Проверьте расписание."
    except InterruptedError:
        return False,saved+" Остановлено до сохранения напоминания."
    except (OSError,RuntimeError,ValueError):
        return False,saved+" Сохранение напоминания не подтверждено. Проверьте расписание; автоматического повтора нет."
    return True,saved+" Напоминание сохранено на "+datetime.fromtimestamp(row["next_at"]).strftime("%d.%m %H:%M")+"."
