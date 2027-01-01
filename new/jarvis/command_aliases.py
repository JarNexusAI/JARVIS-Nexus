"""Persistent, safe aliases for natural-language JARVIS commands."""
from __future__ import annotations

from . import assistant_name as identity
import json
import os
import re
import stat
import tempfile
from threading import RLock
from pathlib import Path

from .paths import data_path
from .textnorm import strip_punct

FILE = data_path("command_aliases.json")
MAX_ALIASES = 200
MAX_PHRASE = 120
MAX_TARGET = 300

_LOCK = RLock()
_CACHE_KEY = None
_CACHE_DATA = ()
_UNSET = object()
_BLOCKED = ("py:", "ps:", "cmd.exe /c", "powershell -", "eval(", "exec(")


def normalize(value: object) -> str:
    text = str(value or "").lower().replace("ё", "е")
    text = identity.current.strip(text)
    return " ".join(strip_punct(text).split()).strip(" .!?;,:-")


def _clean(raw) -> list[dict]:
    """Permissive read view; mutations always use the strict snapshot below."""
    if not isinstance(raw, list):
        return []
    result, seen = [], set()
    for item in raw[:MAX_ALIASES]:
        if not isinstance(item, dict):
            continue
        phrase = " ".join(str(item.get("phrase", "")).split()).strip()[:MAX_PHRASE]
        target = " ".join(str(item.get("target", "")).split()).strip()[:MAX_TARGET]
        key = normalize(phrase)
        if not key or not target or not normalize(target) or key in seen:
            continue
        # Aliases are ordinary JARVIS text commands, never shell/python snippets.
        if any(token in target.lower() for token in _BLOCKED):
            continue
        seen.add(key)
        result.append({"phrase": phrase, "target": target})
    return result


def _fingerprint(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 256_000:
        raise OSError("Unsupported alias file")
    return (path, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)


def _snapshot():
    """Validated immutable data; re-read replaced, removed or modified files."""
    global _CACHE_KEY, _CACHE_DATA
    with _LOCK:
        path = FILE
        try:
            key = (_fingerprint(path), identity.current)
            if key == _CACHE_KEY:
                return _CACHE_DATA
            raw = json.loads(path.read_text("utf-8"))
            if (_fingerprint(path), identity.current) != key:
                _CACHE_KEY, _CACHE_DATA = None, ()
                return ()  # Do not cache bytes from a concurrent file replacement.
        except (OSError, UnicodeError, json.JSONDecodeError):
            _CACHE_KEY, _CACHE_DATA = None, ()
            return ()
        if isinstance(raw, dict):
            raw = raw.get("aliases", [])
        if not isinstance(raw, list):
            _CACHE_KEY, _CACHE_DATA = None, ()
            return ()
        cleaned = _clean(raw)
        _CACHE_DATA = tuple((item["phrase"], item["target"], normalize(item["phrase"])) for item in cleaned)
        _CACHE_KEY = key
        return _CACHE_DATA


def load() -> list[dict]:
    # Public callers receive independent containers, not mutable cached data.
    return [{"phrase": phrase, "target": target} for phrase, target, _ in _snapshot()]


def validate_alias(phrase: str, target: str) -> dict:
    """Strictly validate a new or edited alias; do not silently drop/truncate."""
    if not isinstance(phrase,str) or not isinstance(target,str):
        raise ValueError("Фраза и команда должны быть текстом")
    phrase = " ".join(phrase.split()).strip(" .!?;,:-")
    target = " ".join(target.split()).strip()
    if not phrase or not normalize(phrase) or len(phrase)>MAX_PHRASE:
        raise ValueError("Фраза-псевдоним должна содержать от 1 до 120 символов")
    if not target or not normalize(target) or len(target)>MAX_TARGET:
        raise ValueError("Команда должна содержать от 1 до 300 символов")
    if normalize(phrase)==normalize(target):
        raise ValueError("Фраза и команда не должны совпадать")
    if any(token in target.lower() for token in _BLOCKED):
        raise ValueError("Можно сохранить только обычную текстовую команду JARVIS, без скриптов")
    return {"phrase":phrase,"target":target}


def _strict_items(items):
    """Reject lost records, unsafe input, duplicate normalized keys or unknown fields."""
    if not isinstance(items,list) or len(items)>MAX_ALIASES:
        raise ValueError("Некорректный список псевдонимов")
    rows,seen=[],set()
    for item in items:
        if not isinstance(item,dict) or set(item)!={"phrase","target"}:
            raise ValueError("Некорректная запись псевдонима")
        row=validate_alias(item["phrase"],item["target"])
        key=normalize(row["phrase"])
        if key in seen:raise ValueError("Дублирующаяся пользовательская фраза")
        rows.append(row);seen.add(key)
    return rows


def _unique_json_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError("Duplicate JSON key")
        result[key]=value
    return result


def _edit_snapshot():
    """Read exact valid original bytes; damaged/unknown data cannot be overwritten."""
    try:
        before=_fingerprint(FILE)
    except FileNotFoundError:
        return [],None
    try:
        raw=FILE.read_bytes()
        if _fingerprint(FILE)!=before:
            raise ValueError("Файл псевдонимов изменяется. Обновите список.")
    except FileNotFoundError as exc:
        raise ValueError("Файл псевдонимов изменился. Обновите список.") from exc
    try:
        parsed=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_json_object)
        if isinstance(parsed,dict):
            if not ("aliases" in parsed and set(parsed).issubset({"schema_version","aliases"})):
                raise ValueError("Неизвестный формат псевдонимов")
            version=parsed.get("schema_version",1)
            if type(version) is not int or version!=1:
                raise ValueError("Неизвестная версия формата псевдонимов")
            parsed=parsed["aliases"]
        # Keep legacy lists supported, and fail closed on invalid records.
        items=_strict_items(parsed)
        # Existing recognition truncates the raw phrase before normalize(),
        # while editor validation strips surrounding punctuation first. A
        # legacy over-bound phrase can therefore lose or change its active
        # key on an unrelated save. Never rewrite such a divergent view.
        runtime=_clean(parsed)
        if ([(normalize(row["phrase"]),row["target"]) for row in items] !=
                [(normalize(row["phrase"]),row["target"]) for row in runtime]):
            raise ValueError("Сохранение изменило бы распознавание существующего псевдонима.")
    except (UnicodeError,json.JSONDecodeError,ValueError) as exc:
        raise ValueError("Файл псевдонимов повреждён или содержит недопустимые записи. Исходник сохранён.") from exc
    return items,raw


def load_for_edit() -> list[dict]:
    """Strict editor view; unlike recognition's permissive read, surfaces corruption."""
    with _LOCK:
        items,_=_edit_snapshot()
        return items


def store(items, *, expected_bytes=_UNSET, return_bytes=False):
    """Atomic local commit with a final exact-byte conflict check.

    In-process writers serialize; the final check is not a cross-process CAS.
    """
    global _CACHE_KEY, _CACHE_DATA
    with _LOCK:
        clean=_strict_items(items)
        if expected_bytes is _UNSET:
            _,expected_bytes=_edit_snapshot()
        raw=json.dumps({"schema_version":1,"aliases":clean},ensure_ascii=False,indent=2)
        if len(raw.encode("utf-8"))>256_000:
            raise ValueError("Файл псевдонимов слишком большой")
        FILE.parent.mkdir(parents=True,exist_ok=True)
        temp=None
        try:
            with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",newline="\n",
                    prefix=FILE.name+".",suffix=".tmp",dir=FILE.parent,delete=False) as stream:
                temp=Path(stream.name)
                stream.write(raw);stream.flush();os.fsync(stream.fileno())
            try:
                before=_fingerprint(FILE)
                current=FILE.read_bytes()
                if _fingerprint(FILE)!=before:
                    raise ValueError("Alias file changed while reading")
            except FileNotFoundError:
                current=None
            if current!=expected_bytes:
                raise ValueError("Файл псевдонимов изменился. Обновите список.")
            os.replace(temp,FILE)
        finally:
            if temp is not None:
                try:temp.unlink(missing_ok=True)
                except OSError:pass
        _CACHE_KEY, _CACHE_DATA = None, ()
        return (clean,raw.encode("utf-8")) if return_bytes else clean


def editor_snapshot():
    """Strict normalized rows and exact original bytes, or None if absent."""
    with _LOCK:return _edit_snapshot()


def save_alias(phrase: str,target: str,*,original_phrase=None,expected_snapshot=None,expected_bytes=_UNSET,return_snapshot=False):
    """Add or replace a single normalized key without wiping malformed data."""
    with _LOCK:
        row=validate_alias(phrase,target)
        items,raw=_edit_snapshot()
        if expected_bytes is not _UNSET and raw!=expected_bytes:
            raise ValueError("Файл псевдонимов изменился. Обновите список; черновик сохранён.")
        if expected_snapshot is not None and items!=expected_snapshot:
            raise ValueError("Список псевдонимов изменился. Обновите его.")
        key=normalize(row["phrase"])
        matches=[i for i,item in enumerate(items)
                 if original_phrase is not None and normalize(item["phrase"])==normalize(original_phrase)]
        if original_phrase is not None and len(matches)!=1:
            raise ValueError("Исходный псевдоним изменился. Обновите список.")
        replace_index=matches[0] if matches else -1
        if any(i!=replace_index and normalize(item["phrase"])==key for i,item in enumerate(items)):
            raise ValueError("Такая пользовательская фраза уже существует")
        if replace_index>=0:items[replace_index]=row
        else:
            if len(items)>=MAX_ALIASES:
                raise ValueError(f"Достигнут лимит в {MAX_ALIASES} псевдонимов")
            items.append(row)
        committed_rows,committed=store(items,expected_bytes=raw,return_bytes=True)
        return (row,committed_rows,committed) if return_snapshot else row


def add(phrase: str, target: str) -> dict:
    return save_alias(phrase,target)


def delete(phrase: str,*,expected_snapshot=None,expected_bytes=_UNSET) -> bool:
    with _LOCK:
        key=normalize(phrase)
        items,raw=_edit_snapshot()
        if expected_bytes is not _UNSET and raw!=expected_bytes:
            raise ValueError("Файл псевдонимов изменился. Обновите список; черновик сохранён.")
        if expected_snapshot is not None and items!=expected_snapshot:
            raise ValueError("Список псевдонимов изменился. Обновите его.")
        updated=[item for item in items if normalize(item["phrase"])!=key]
        if len(updated)==len(items):
            return False
        store(updated,expected_bytes=raw)
        return True


def resolve(text: str) -> str | None:
    key = normalize(text)
    if not key:
        return None
    for _, target, phrase_key in _snapshot():
        if phrase_key == key:
            return target
    return None


def recognition_hints(max_phrases: int = 20, max_chars: int = 300) -> list[str]:
    result, budget = [], max(0, int(max_chars))
    for phrase, _, _ in _snapshot():
        addition = len(phrase) + (2 if result else 0)
        if len(result) >= max(0, int(max_phrases)) or addition > budget:
            break
        result.append(phrase)
        budget -= addition
    return result

