"""One immutable assistant identity per active profile. No device or file access."""
from dataclasses import dataclass
import re
import unicodedata

PRESETS = ("Джарвис", "Джар", "Астра", "Алиса", "Ева", "Нова")
DEFAULT = PRESETS[0]
# The visual mascot brand is independent of the personal call word.
HOME_LABEL = "Jar"
LEGACY = ("джарвис", "джарвес", "jarvis", "жарвис", "джарвису", "жарвису", "джарвисом")
STOP = frozenset(("стоп", "стоп стоп", "отмена", "отбой", "дальше я сам", "дальше я сама"))
RESERVED = set("стоп отмена отмени отбой хватит замолчи тихо достаточно остановись прекрати перестань забудь останови stop cancel".split())
TOKEN = re.compile(r"\w+")


def plain(value):
    return " ".join(TOKEN.findall(str(value).casefold().replace("ё", "е")))


def validate(value):
    if not isinstance(value, str) or any(unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("Введите имя без управляющих символов.")
    value = " ".join(value.split())
    if not re.fullmatch(r"[A-Za-zА-Яа-яЁё]+(?:[- '’][A-Za-zА-Яа-яЁё]+)*", value) or len(value)>40:
        raise ValueError("Введите до 40 букв на русском или английском. Допустимы пробел, дефис и апостроф.")
    key = plain(value)
    if RESERVED.intersection(key.split()) or any(s in key for s in ("дальше я сам", "дальше я сама")):
        raise ValueError("Команду остановки нельзя использовать как имя.")
    return value


@dataclass(frozen=True)
class Identity:
    display: str
    alias: str
    forms: tuple

    def __post_init__(self):
        # These are immutable derivatives of the already configured wake forms,
        # not a cache of command text or profile data. The public dataclass
        # fields/constructor/equality/data() are unchanged.
        if type(self.forms) is tuple and all(type(f) is str for f in self.forms):
            parts = tuple(tuple(form.split()) for form in self.forms)
            if all(parts):
                object.__setattr__(self, "_prefix_parts", parts)
                object.__setattr__(self, "_prefix_heads", frozenset(p[0] for p in parts))

    def _split_prefix(self, text):
        stream = TOKEN.finditer(text)
        first = next(stream, None)
        if first is None:
            return None
        word = plain(first.group())
        if word not in self._prefix_heads:
            return None
        tokens = [first]
        words = [word]
        for parts in self._prefix_parts:
            if parts[0] != word:
                continue
            # Only possible prefix candidates get additional tokenization.
            while len(tokens) < len(parts):
                token = next(stream, None)
                if token is None:
                    break
                tokens.append(token)
                words.append(plain(token.group()))
            if tuple(words[:len(parts)]) != parts:
                continue
            tail = text[tokens[len(parts)-1].end():]
            if first.start() and text[first.start()-1] in "/\\@.":
                continue
            if tail.startswith(("/", "\\", "@")) or re.match(r"\.\w", tail):
                continue
            return tail.lstrip(" ,.!?:;—–-«»").strip()
        return None

    def split(self, text, *, prefix_only=False):
        # Keep the original command payload, including punctuation in URLs and times.
        text = str(text)
        if prefix_only and hasattr(self, "_prefix_parts"):
            return self._split_prefix(text)
        tokens = list(TOKEN.finditer(text))
        words = tuple(plain(t.group()) for t in tokens)
        for form in self.forms:
            parts = tuple(form.split())
            if words[:len(parts)] == parts:
                end = tokens[len(parts)-1].end()
                tail = text[end:]
                # A dotted identifier, email, URL or path is not an address.
                if tokens[0].start() and text[tokens[0].start()-1] in "/\\@.":
                    continue
                if tail.startswith(("/", "\\", "@")) or re.match(r"\.\w", tail):
                    continue
                return tail.lstrip(" ,.!?:;—–-«»").strip()
            if not prefix_only and words[-len(parts):] == parts:
                start = tokens[-len(parts)].start()
                if start and text[start-1] in "/\\@.":
                    continue
                return text[:start].rstrip(" ,.!?:;—–-«»")
        return None

    def strip(self, text):
        rest = self.split(text, prefix_only=True)
        return text if rest is None else rest

    def data(self):
        return {"assistant_name": self.display}


def make(name=DEFAULT, alias="", legacy=LEGACY):
    name = validate(name)
    alias = validate(alias) if alias != "" else ""
    forms = [plain(name)]
    if plain(name) == plain(DEFAULT):
        forms.extend(plain(w) for w in (*legacy, *LEGACY) if plain(w))
    elif alias and plain(alias) in {plain(w) for w in (*legacy, *LEGACY)}:
        raise ValueError("Выберите произношение, отличное от прежнего обращения.")
    if alias:
        forms.append(plain(alias))
    return Identity(name, alias, tuple(sorted(set(forms), key=lambda word: (-len(word), word))))


def load(settings, legacy=LEGACY):
    try:
        return make(settings.get("assistant_name", DEFAULT), settings.get("assistant_alias", ""), legacy)
    except ValueError:
        return make(legacy=legacy)


current = make()


def stop_text(value):
    phrase = plain(value)
    if phrase in STOP:
        return phrase
    rest = current.split(value)
    return phrase if rest is None else plain(rest)
