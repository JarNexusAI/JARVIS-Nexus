"""Inert Slice A grammar: source literal only, NO authority, route or storage."""
from __future__ import annotations
from dataclasses import dataclass, field
import re
from ..reminder_command import ReminderDraft, ReminderTime, parse_time

MAX_TEXT = 800
MAX_MESSAGE = 300

# Existing assistant_plan exact read forms (not arbitrary question inference).
_READ_FORMS = {
    "time": (
        "скажи время", "сколько времени", "который час", "покажи время",
        "какое сейчас время", "сколько сейчас времени", "сообщи время",
        "какой сейчас час", "сказать время", "показать время", "сообщить время",
        "скажи текущее время", "скажи пожалуйста время", "подскажи время",
    ),
    "date": (
        "скажи дату", "покажи дату", "какой сегодня день", "какое сегодня число",
        "какая сегодня дата", "сообщи дату", "сказать дату", "показать дату",
        "сообщить дату", "скажи сегодняшнюю дату", "подскажи дату",
    ),
}
_READ = {text: op for op, forms in _READ_FORMS.items() for text in forms}
_READ_HINT = re.compile(
    r"\b(?:" + "|".join(r"\s+".join(map(re.escape, text.split())) for text in _READ)
    + r"|(?:назови|узнай|проверь|покажи|скажи|сообщи)\s+(?:текущее\s+|сегодняшнюю\s+)?(?:время|дату))\b", re.I,
)
_REMINDER_HEAD = re.compile(
    r"^(?:(?:поставь|установи|создай|добавь)(?:\s+мне)?\s+напоминание(?:\s+мне)?|"
    r"напомни(?:\s+мне)?)\s+", re.I,
)
# A bare mention of a reminder is not a second action.
_REMINDER_HINT = re.compile(
    r"\b(?:(?:поставь|установи|создай|добавь|назначь|отмени|удали|ставь)\s+"
    r"(?:мне\s+)?напоминани[еяй]|напомни(?:те|ть)?)\b", re.I,
)
# Explicit sequence binds the second step; a plain coordinator is independent.
_JOIN = re.compile(
    r"(?:\s*[,;]\s*|\s+)(?:(?P<sequence>(?:(?:и|а)\s+)?"
    r"(?:потом|затем|после\s+этого|далее))|(?:и(?:\s+также)?|а\s+также))\s+",re.I,
)
_QUOTES = {'"': '"', "'": "'", "«": "»", "“": "”"}
_CLOSE_ONLY = frozenset(("»", "”"))
_REL_AMOUNT = r"(?:[0-9]{1,6}|[а-яё]+(?:\s+[а-яё]+)?)"
_REL_UNIT = r"(?:секунда|секунду|секунды|секунд|минута|минуту|минуты|минут|час|часа|часов|день|дня|дней)"
_REL_PART = rf"{_REL_AMOUNT}\s+{_REL_UNIT}"
_RELATIVE = re.compile(rf"через\s+(?:полчаса|{_REL_PART}(?:\s+(?:и\s+)?{_REL_PART}){{0,3}})",re.I)
_ABSOLUTE = re.compile(r"(?:(?:сегодня|завтра)\s+)?(?:в|на|к)\s+[0-9]{1,2}:[0-9]{2}",re.I)


@dataclass(frozen=True, slots=True)
class MixedStep:
    op: str
    requires: tuple[int, ...] = ()
    reminder: ReminderDraft | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class MixedPlan:
    steps: tuple[MixedStep, MixedStep] = field(repr=False)


@dataclass(frozen=True, slots=True)
class MixedIntent:
    # not_ours | invalid | supported. "supported" is grammar only.
    status: str
    plan: MixedPlan | None = field(default=None, repr=False)


def _scan(text: str):
    """Mask quoted spans, preserving indices. Mask is NOT whitespace."""
    mask = list(text)
    spans = []
    closer = start = None
    for i, ch in enumerate(text):
        if closer is not None:
            mask[i] = "\0"
            if ch == closer:
                spans.append((start, i + 1))
                closer = start = None
        elif ch in _QUOTES:
            closer, start = _QUOTES[ch], i
            mask[i] = "\0"
        elif ch in _CLOSE_ONLY:
            return None
    return ("".join(mask), tuple(spans)) if closer is None else None


def _candidate(text: str) -> bool:
    return bool(_READ_HINT.search(text) and _REMINDER_HINT.search(text))


def _read(text: str):
    return _READ.get(" ".join(text.casefold().replace("ё", "е").split()))


def _reminder(text: str):
    head = _REMINDER_HEAD.match(text)
    if head is None:
        return None
    body = text[head.end():]
    scanned = _scan(body)
    if scanned is None or len(scanned[1]) != 1:
        return None
    a, b = scanned[1][0]
    message = body[a + 1:b - 1]
    if not 1 <= len(message) <= MAX_MESSAGE or not message.strip() or not message.isprintable():
        return None
    left, right = body[:a].strip(), body[b:].strip()
    if bool(left) == bool(right):
        return None
    time_text = " ".join((left or right).split())
    if not (_RELATIVE.fullmatch(time_text) or _ABSOLUTE.fullmatch(time_text)):
        return None
    when = parse_time(time_text)
    return ReminderDraft(message, when) if type(when) is ReminderTime else None


def _part(text: str):
    clean = text.strip()
    op = _read(clean)
    if op is not None:
        return MixedStep(op)
    draft = _reminder(clean)
    return MixedStep("reminder_create", reminder=draft) if draft is not None else None


def classify(text: str) -> MixedIntent:
    """Strict quote-aware grammar, not complete host preflight.
    Host must also prove raw origin and bound length before any execution.
    A malformed mixed request never yields a partial plan.
    """
    if type(text) is not str:
        return MixedIntent("not_ours")
    # Bound input before ordinary fast skip. Oversize mixed actions fail
    # closed even if the second head is not in the bounded ends.
    if len(text)>MAX_TEXT:
        if len(text)<=32768:return MixedIntent("invalid" if _candidate(text) else "not_ours")
        front=text[:MAX_TEXT]
        return MixedIntent("invalid" if _READ_HINT.search(front) or _REMINDER_HINT.search(front) else "not_ours")
    if "\u043d\u0430\u043f\u043e\u043c" not in text.casefold():return MixedIntent("not_ours")
    scan = _scan(text)
    if scan is None:
        return MixedIntent("invalid" if _candidate(text) else "not_ours")
    outside, _ = scan
    if not _candidate(outside):
        return MixedIntent("not_ours")
    if not text.isprintable():
        return MixedIntent("invalid")
    found = []
    for joint in _JOIN.finditer(outside):
        left = _part(text[:joint.start()])
        right = _part(text[joint.end():].rstrip(" .!?"))
        if left is None or right is None or {left.op, right.op} not in (
            {"time", "reminder_create"}, {"date", "reminder_create"}
        ):
            continue
        found.append(MixedPlan((left, MixedStep(right.op, (0,) if joint["sequence"] else (), right.reminder))))
        if len(found) > 1:
            return MixedIntent("invalid")
    return MixedIntent("supported", found[0]) if len(found) == 1 else MixedIntent("invalid")


def matches_literal(text: str, proposal: MixedPlan) -> bool:
    """Exact typed equality with a fresh parse. Not a permission or ticket."""
    if type(proposal) is not MixedPlan or type(proposal.steps) is not tuple or len(proposal.steps) != 2:
        return False
    for i, step in enumerate(proposal.steps):
        if type(step) is not MixedStep or type(step.op) is not str or type(step.requires) is not tuple:
            return False
        if any(type(j) is not int or not 0 <= j < i for j in step.requires):
            return False
        if step.op == "reminder_create":
            if type(step.reminder) is not ReminderDraft or type(step.reminder.message) is not str:
                return False
            t = step.reminder.when
            if type(t) is not ReminderTime or type(t.day) is not str or type(t.minute) is not int:
                return False
            if (t.seconds is not None and type(t.seconds) is not int
                    or t.hour is not None and type(t.hour) is not int):
                return False
        elif step.op not in ("time", "date") or step.reminder is not None:
            return False
    fresh = classify(text)
    return fresh.status == "supported" and proposal == fresh.plan

def private_input(text):
    """Redaction only: never an execution or origin predicate."""
    if type(text) is not str:return False
    if len(text)>32768:return True
    return _candidate(text)
