"""Свои команды: фраза -> список действий."""
import difflib, json, re, time, os, tempfile
import stat
from threading import RLock
from collections import Counter
from pathlib import Path
from .paths import data_path
from .textnorm import strip_punct
import pyautogui, pyperclip
from . import commands

FILE = data_path("commands.json")
_LOCK = RLock()
_CACHE_KEY = None
_CACHE_DATA = ()
_UNSET = object()
EXTRA = r"\b(ну-ка|давай|пожалуйста|please)\b"
TYPES = {"Команда Джарвиса": None, "Открыть сайт": None, "Открыть программу": None,
         "Нажать клавиши": None, "Напечатать текст": None, "Пауза (сек)": None, "Клик мышью": None}

def _sanitize(raw):
    """Return a bounded, inert representation of custom voice workflows."""
    if not isinstance(raw, list):
        return []
    safe = []
    allowed = set(TYPES)
    for item in raw[:500]:
        if not isinstance(item, dict):
            continue
        phrases, steps = item.get("phrases"), item.get("steps")
        if not isinstance(phrases, list) or not isinstance(steps, list):
            continue
        clean_phrases = [str(p).strip()[:200] for p in phrases[:20] if isinstance(p, str) and p.strip()]
        clean_steps = []
        for step in steps[:30]:
            if not isinstance(step, (list, tuple)) or len(step) != 2:
                continue
            kind, arg = step
            if not isinstance(kind, str) or kind not in allowed or not isinstance(arg, str) or len(arg) > 2000:
                continue
            if kind == "Пауза (сек)":
                try:
                    if not 0 <= float(arg.replace(",", ".")) <= 30:
                        continue
                except ValueError:
                    continue
            if kind == "Открыть сайт":
                import urllib.parse
                # Reject explicit non-web schemes before adding an https:// prefix.
                scheme_match = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", arg.strip())
                if scheme_match and scheme_match.group(1).lower() not in ("http", "https"):
                    continue
                candidate = arg if "://" in arg else "https://" + arg
                try:
                    parsed = urllib.parse.urlparse(candidate)
                    valid_port = parsed.port in (None, 80, 443)
                except ValueError:
                    continue
                if (parsed.scheme not in ("http", "https") or not parsed.hostname
                        or parsed.username or parsed.password or not valid_port):
                    continue
                arg = candidate
            if kind == "Клик мышью":
                try:
                    xy = [int(x) for x in arg.split()]
                    if len(xy) != 2 or any(abs(v) > 100000 for v in xy):
                        continue
                except (TypeError, ValueError):
                    continue
            if kind == "Нажать клавиши":
                keys = [x.strip().lower() for x in arg.replace(" ", "").split("+")]
                allowed_keys = set(pyautogui.KEYBOARD_KEYS)
                if not keys or len(keys) > 4 or any(not re.fullmatch(r"[a-z0-9_]{1,20}", k) for k in keys):
                    continue
                if any(k not in allowed_keys and len(k) != 1 for k in keys):
                    continue
                arg = "+".join(keys)
            clean_steps.append((kind, arg))
        if clean_phrases and clean_steps:
            name = " ".join(str(item.get("name") or clean_phrases[0]).split()).strip()[:120] or clean_phrases[0][:120]
            safe.append({"name": name, "phrases": clean_phrases, "steps": clean_steps})
    return safe


def _fingerprint(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 1_000_000:
        raise OSError("Unsupported custom command file")
    return (path, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)


def _snapshot():
    """Read and validate only changed files; hold immutable nested data."""
    global _CACHE_KEY, _CACHE_DATA
    with _LOCK:
        path = FILE
        try:
            key = _fingerprint(path)
            if key == _CACHE_KEY:
                return _CACHE_DATA
            raw = json.loads(path.read_text("utf-8"))
            if _fingerprint(path) != key:
                _CACHE_KEY, _CACHE_DATA = None, ()
                return ()
        except (OSError, UnicodeError, json.JSONDecodeError):
            _CACHE_KEY, _CACHE_DATA = None, ()
            return ()
        if not isinstance(raw, list):
            _CACHE_KEY, _CACHE_DATA = None, ()
            return ()
        valid = _sanitize(raw)
        _CACHE_DATA = tuple((item["name"], tuple(item["phrases"]), tuple(item["steps"]),
                             tuple(clean(phrase) for phrase in item["phrases"])) for item in valid)
        _CACHE_KEY = key
        return _CACHE_DATA


def load():
    """Return only well-formed custom commands, with no shared mutable containers."""
    return [{"name": name, "phrases": list(phrases), "steps": list(steps)} for name, phrases, steps, _ in _snapshot()]


def store(items, *, expected_bytes=_UNSET, return_bytes=False):
    """Validate and atomically store only bounded, inert user-defined workflows."""
    global _CACHE_KEY, _CACHE_DATA
    with _LOCK:
        if not isinstance(items, list):
            raise ValueError("Список пользовательских команд должен быть списком")
        clean_items = _strict_records(items)
        if expected_bytes is _UNSET:
            _,expected_bytes=_edit_snapshot()
        raw = json.dumps(clean_items, ensure_ascii=False, indent=1)
        if len(raw.encode("utf-8")) > 1_000_000:
            raise ValueError("Файл пользовательских команд превышает 1 МБ")
        FILE.parent.mkdir(parents=True, exist_ok=True)
        # Unique sibling avoids collisions with unrelated writers. Check editor's
        # exact input bytes one final time before replace (not cross-process CAS).
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",newline="\n",prefix=FILE.name+".",suffix=".tmp",dir=FILE.parent,delete=False) as stream:
                temp=Path(stream.name);stream.write(raw);stream.flush();os.fsync(stream.fileno())
            if expected_bytes is not _UNSET:
                current=_edit_file_bytes()
                if current!=expected_bytes:raise ValueError("\u0424\u0430\u0439\u043b \u043a\u043e\u043c\u0430\u043d\u0434 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0441\u043f\u0438\u0441\u043e\u043a.")
            os.replace(temp,FILE)
        finally:
            if temp is not None:
                try:temp.unlink(missing_ok=True)
                except OSError:pass
        _CACHE_KEY, _CACHE_DATA = None, ()
        if return_bytes:return raw.encode("utf-8")

def validate_item(name, phrases, steps):
    """Strict editor validation: never silently discard an invalid step."""
    name=" ".join(str(name or "").split()).strip()
    if not name or len(name)>120:raise ValueError("\u041d\u0430\u0437\u0432\u0430\u043d\u0438\u0435: 1\u2013120 \u0441\u0438\u043c\u0432\u043e\u043b\u043e\u0432.")
    if not isinstance(phrases,list) or not 1<=len(phrases)<=20 or any(not isinstance(p,str) or not p.strip() or len(p.strip())>200 for p in phrases):
        raise ValueError("\u041d\u0443\u0436\u043d\u043e 1\u201320 \u0444\u0440\u0430\u0437 \u0434\u043e 200 \u0441\u0438\u043c\u0432\u043e\u043b\u043e\u0432.")
    if not isinstance(steps,list) or not 1<=len(steps)<=30 or any(not isinstance(step,(list,tuple)) or len(step)!=2 or not isinstance(step[1],str) or not step[1].strip() for step in steps):
        raise ValueError("\u0414\u043e\u0431\u0430\u0432\u044c\u0442\u0435 1\u201330 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0439 \u0441\u043e \u0437\u043d\u0430\u0447\u0435\u043d\u0438\u044f\u043c\u0438.")
    data=_sanitize([{"name":name,"phrases":phrases,"steps":steps}])
    if len(data)!=1 or len(data[0]["phrases"])!=len(phrases) or len(data[0]["steps"])!=len(steps) or any(len(step[1])>2000 for step in data[0]["steps"]):
        raise ValueError("\u041e\u0434\u043d\u043e \u0438\u043b\u0438 \u043d\u0435\u0441\u043a\u043e\u043b\u044c\u043a\u043e \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0439 \u043d\u0435\u0434\u043e\u043f\u0443\u0441\u0442\u0438\u043c\u044b.")
    return data[0]


_INVALID_EDIT_FILE="Файл команд содержит неподдерживаемые или повреждённые записи; исходник сохранён."

def _unique_json_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError(_INVALID_EDIT_FILE)
        result[key]=value
    return result

def _reject_constant(_):
    raise ValueError(_INVALID_EDIT_FILE)

def _strict_records(raw):
    # The legacy writer allowed missing/empty names (first phrase fallback).
    # Keep known benign normalizations but never silently discard fields/rows.
    if not isinstance(raw,list) or len(raw)>500:
        raise ValueError(_INVALID_EDIT_FILE)
    for item in raw:
        if not isinstance(item,dict) or not {"phrases","steps"} <= set(item) <= {"name","phrases","steps"}:
            raise ValueError(_INVALID_EDIT_FILE)
        name=item.get("name")
        if name is not None and (not isinstance(name,str) or len(" ".join(name.split()))>120):
            raise ValueError(_INVALID_EDIT_FILE)
        phrases=item["phrases"];steps=item["steps"]
        if (not isinstance(phrases,list) or not 1<=len(phrases)<=20 or
            any(not isinstance(p,str) or not p.strip() or len(p.strip())>200 for p in phrases)):
            raise ValueError(_INVALID_EDIT_FILE)
        if (not isinstance(steps,list) or not 1<=len(steps)<=30 or
            any(not isinstance(step,(tuple,list)) or len(step)!=2 or
                not isinstance(step[0],str) or step[0] not in TYPES or
                not isinstance(step[1],str) or not step[1].strip() or len(step[1])>2000 for step in steps)):
            raise ValueError(_INVALID_EDIT_FILE)
    valid=_sanitize(raw)
    if len(valid)!=len(raw) or any(len(a["phrases"])!=len(b["phrases"]) or
        len(a["steps"])!=len(b["steps"]) or any(len(step[1])>2000 for step in a["steps"])
        for a,b in zip(valid,raw)):
        raise ValueError(_INVALID_EDIT_FILE)
    if len({x["name"].casefold() for x in valid})!=len(valid):
        raise ValueError(_INVALID_EDIT_FILE)
    return valid

def _edit_file_bytes():
    try:
        before=_fingerprint(FILE)
    except FileNotFoundError:return None
    try:
        with FILE.open("rb") as stream:raw=stream.read(1_000_001)
        if len(raw)>1_000_000 or _fingerprint(FILE)!=before:
            raise ValueError(_INVALID_EDIT_FILE)
    except FileNotFoundError as exc:
        raise ValueError(_INVALID_EDIT_FILE) from exc
    return raw

def _edit_snapshot():
    """Read original valid bytes; unsupported content is never rewritten."""
    raw=_edit_file_bytes()
    if raw is None:return [],None
    try:
        original=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_json_object,
                            parse_constant=_reject_constant)
        valid=_strict_records(original)
    except (UnicodeError,ValueError,TypeError,RecursionError,OverflowError) as exc:
        raise ValueError(_INVALID_EDIT_FILE) from exc
    return valid,raw


def editor_snapshot():
    """Strict normalized rows and exact original bytes, or None if absent."""
    with _LOCK:return _edit_snapshot()


def save_item(name,phrases,steps,*,original_name=None,expected_snapshot=None,expected_bytes=_UNSET,return_snapshot=False):
    with _LOCK:
        row=validate_item(name,phrases,steps);items,raw=_edit_snapshot()
        if expected_bytes is not _UNSET and raw!=expected_bytes:
            raise ValueError("Файл команд изменился. Обновите список; черновик сохранён.")
        if expected_snapshot is not None and items!=expected_snapshot:
            raise ValueError("\u0421\u043f\u0438\u0441\u043e\u043a \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0435\u0433\u043e.")
        matches=[i for i,x in enumerate(items) if original_name is not None and x["name"].casefold()==str(original_name).casefold()]
        if original_name is not None and len(matches)!=1:raise ValueError("\u0418\u0441\u0445\u043e\u0434\u043d\u0430\u044f \u043a\u043e\u043c\u0430\u043d\u0434\u0430 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0430\u0441\u044c.")
        replace_index=matches[0] if matches else -1
        if any(i!=replace_index and x["name"].casefold()==row["name"].casefold() for i,x in enumerate(items)):
            raise ValueError("\u041a\u043e\u043c\u0430\u043d\u0434\u0430 \u0441 \u0442\u0430\u043a\u0438\u043c \u0438\u043c\u0435\u043d\u0435\u043c \u0443\u0436\u0435 \u0435\u0441\u0442\u044c.")
        if replace_index>=0:items[replace_index]=row
        else:
            if len(items)>=500:raise ValueError("\u0414\u043e\u0441\u0442\u0438\u0433\u043d\u0443\u0442 \u043b\u0438\u043c\u0438\u0442 500 \u043a\u043e\u043c\u0430\u043d\u0434.")
            items.append(row)
        committed=store(items,expected_bytes=raw,return_bytes=True)
        return (row,items,committed) if return_snapshot else row


def delete_item(name,*,expected_snapshot=None,expected_bytes=_UNSET):
    with _LOCK:
        items,raw=_edit_snapshot()
        if expected_bytes is not _UNSET and raw!=expected_bytes:
            raise ValueError("Файл команд изменился. Обновите список; черновик сохранён.")
        if expected_snapshot is not None and items!=expected_snapshot:raise ValueError("\u0421\u043f\u0438\u0441\u043e\u043a \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0435\u0433\u043e.")
        matches=[i for i,x in enumerate(items) if x["name"].casefold()==str(name).casefold()]
        if len(matches)!=1:return False
        items.pop(matches[0]);store(items,expected_bytes=raw);return True

def clean(s):
    return commands.fix_names(strip_punct(re.sub(EXTRA, " ", s.lower()).replace("ё", "е")).strip(" .!?,"))

def has_exact_phrase(text):
    """A fuzzy match must not take precedence over a multi-step plan."""
    query=clean(text)
    return any(query in phrases for _,_,_,phrases in _snapshot())


def find(text):
    snapshot = _snapshot()
    if not snapshot:
        return None
    query = clean(text)
    query_len = len(query)
    query_counts = None
    for _, _, steps, phrases in snapshot:
        for phrase in phrases:
            if query == phrase:
                return list(steps)
            phrase_len = len(phrase)
            # The exact real_quick_ratio upper bound depends only on lengths.
            # Equality above also covers both empty strings (total zero).
            if 2.0 * min(query_len, phrase_len) / (query_len + phrase_len) < 0.85:
                continue
            # SequenceMatcher.quick_ratio is the exact multiset overlap of
            # Unicode codepoints. Count the query once; short phrase.count
            # scans are native and avoid allocating a matcher for rejected rows.
            # Keep the original bound for unusually long queries, where
            # repeated native scans may not beat SequenceMatcher's histogram.
            if query_len <= 64:
                if query_counts is None:
                    query_counts = Counter(query)
                overlap = sum(min(count, phrase.count(ch)) for ch, count in query_counts.items())
                if 2.0 * overlap / (query_len + phrase_len) < 0.85:
                    continue
            matcher = difflib.SequenceMatcher(None, query, phrase)
            if (query_len <= 64 or matcher.quick_ratio() >= 0.85) and matcher.ratio() >= 0.85:
                return list(steps)

def run(steps, cfg, *, stop_event=None, stop_on_pending=False):
    """Run a quick sequence, never treating saved steps as confirmation replies.

    stop_on_pending is retained for the existing workflow adapter contract;
    an armed confirmation stops EVERY sequence regardless of its value.
    """
    if commands.pending is not None:
        return False
    ok = True
    for kind, arg in steps:
        if (stop_event is not None and stop_event.is_set()) or commands.pending is not None:
            return False
        if kind == "Пауза (сек)":
            try:
                duration = max(0.0, min(3600.0, float(arg.replace(",", "."))))
            except (TypeError, ValueError):
                return False
            if stop_event is not None:
                if stop_event.wait(duration):
                    return False
            else:
                time.sleep(duration)
        elif kind == "Клик мышью":
            pyautogui.click(*map(int, arg.split()))
        elif kind == "Нажать клавиши":  # пример: ctrl+shift+m
            pyautogui.hotkey(*arg.lower().replace(" ", "").split("+"))
        elif kind == "Напечатать текст":
            pyperclip.copy(arg); pyautogui.hotkey("ctrl", "v")
        elif kind == "Открыть сайт":
            import urllib.parse
            url = arg if "://" in arg else "https://" + arg
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                return False
            commands.browser.open_url(url)
        else:
            result = commands.run(("открой " if kind == "Открыть программу" else "") + arg, cfg)
            ok = bool(result) and ok
            if commands.pending is not None:
                created = commands.pending
                if stop_event is not None and stop_event.is_set():
                    # Admission owns the sequence; revoke only the token it just
                    # created, never an unrelated/preexisting confirmation.
                    if commands.pending is created:
                        commands.pending = None
                    return False
                prompt = str(result) if result else "Ожидает подтверждения JARVIS."
                if not stop_on_pending:
                    prompt += " Макрокоманда остановлена; её следующие шаги не выполняются автоматически."
                return prompt
        if stop_event is not None:
            if stop_event.wait(0.3):
                return False
        else:
            time.sleep(0.3)
    return ok
