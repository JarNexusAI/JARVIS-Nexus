"""Safe browser-tab inspection, duplicate detection and session save/restore."""
from __future__ import annotations

import json
import os
import time
import urllib.parse
from pathlib import Path

from .paths import data_path

FILE = data_path("browser_session.json")
MAX_TABS = 60
TRACKING_KEYS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "gclid", "fbclid"}


def canonical_url(value: str) -> str | None:
    try:
        parsed = urllib.parse.urlsplit(str(value))
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            return None
        query = [(k, v) for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
                 if k.lower() not in TRACKING_KEYS]
        return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(),
                                        parsed.path or "/", urllib.parse.urlencode(query), ""))
    except (TypeError, ValueError):
        return None


def _native_only(browser_module):
    native = getattr(browser_module, "native_enabled", None)
    extension = getattr(getattr(browser_module,"beta",None),"enabled",None)
    return callable(native) and native() is True and (not callable(extension) or extension() is not True)


def tab_rows(browser_module) -> list[dict]:
    # Native UIA can enumerate titles, but each unselected tab URL is not
    # available. Refuse full-session operations before launching any browser
    # or replacing a previously saved session with just the active tab.
    message = "Без расширения доступен адрес только текущей вкладки; полный список URL недоступен."
    if _native_only(browser_module):
        raise RuntimeError(message)
    rows = list(browser_module.tabs())
    if any(row.get("native") for row in rows):
        raise RuntimeError(message)
    result = []
    for index, row in enumerate(rows,1):
        result.append({"index":index,"id":str(row.get("id","")),
                      "title":str(row.get("title","Без названия"))[:160],
                      "url":str(row.get("url","")),"active":bool(row.get("active",False)),
                      "canonical":canonical_url(row.get("url",""))})
    return result


def duplicate_groups(browser_module) -> list[list[dict]]:
    groups: dict[str, list[dict]] = {}
    for row in tab_rows(browser_module):
        if row["canonical"]:
            groups.setdefault(row["canonical"], []).append(row)
    return [items for items in groups.values() if len(items) > 1]


def close_duplicates(browser_module) -> int:
    rows = tab_rows(browser_module)
    keep_id = next((row["id"] for row in rows if row["active"]), None)
    if not keep_id:
        try:
            keep_id = str(browser_module.current().get("id", ""))
        except Exception:
            keep_id = ""
    closed = 0
    # Preserve the active tab within each duplicate group; if none is marked,
    # preserve the first row. Capture IDs before closing so indices never drift.
    candidates = []
    for group in duplicate_groups(browser_module):
        keep = next((row for row in group if row["id"] == keep_id), group[0])
        candidates.extend(row for row in group if row is not keep and row["id"])
    for row in candidates:
        try:
            browser_module.close(row)
            closed += 1
        except Exception:
            continue
    return closed


def save_session(browser_module, path: Path | None = None) -> int:
    rows = tab_rows(browser_module)
    urls = []
    for row in rows:
        canonical = canonical_url(row["url"])
        if canonical and canonical not in urls:
            urls.append(canonical)
        if len(urls) >= MAX_TABS:
            break
    payload = {"schema_version": 1, "saved_at": int(time.time()), "urls": urls}
    target = Path(path or FILE)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, target)
    return len(urls)


def load_session(path: Path | None = None) -> list[str]:
    target = Path(path or FILE)
    try:
        if not target.is_file() or target.stat().st_size > 64_000:
            return []
        raw = json.loads(target.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []
    urls = raw.get("urls", []) if isinstance(raw, dict) else []
    if not isinstance(urls, list):
        return []
    result = []
    for value in urls[:MAX_TABS]:
        safe = canonical_url(value)
        if safe and safe not in result:
            result.append(safe)
    return result


class RestoreIncomplete(RuntimeError):
    """A sequence stopped without claiming unverified tabs were opened."""
    def __init__(self, opened, total, detail):
        self.opened = int(opened)
        self.total = int(total)
        super().__init__(f"Восстановлено вкладок: {self.opened} из {self.total}. {detail}")


def restore_urls(browser_module, urls) -> int:
    """Restore one explicit snapshot; keep one verified native HWND for the sequence."""
    urls = tuple(urls)
    total = len(urls)
    if not total:
        return 0
    if total > MAX_TABS or any(not canonical_url(url) or canonical_url(url) != url for url in urls):
        raise RestoreIncomplete(0,total,"Некорректный список ссылок; ничего не открывал.")
    opened = 0
    if _native_only(browser_module):
        try:
            hwnd = browser_module._require_window()
            current = browser_module._native_tab(hwnd)
            if (not hwnd or not current or not current.get("native") or current.get("hwnd") != hwnd
                    or not current.get("tab_token") or not current.get("url")):
                raise RuntimeError("Unknown selected tab identity or URL")
        except Exception as exc:
            raise RestoreIncomplete(0,total,"Не удалось определить исходную вкладку браузера. Ни одной вкладки из сессии не восстановлено.") from exc
        for url in urls:
            try:
                result = browser_module.open_existing(hwnd,url,True,expected_tab=current)
                if (not result or not result.get("native") or result.get("hwnd") != hwnd
                        or not result.get("tab_token") or result["tab_token"] == current["tab_token"]
                        or not browser_module._url_matches_requested(url,str(result.get("url","")))):
                    raise RuntimeError("Unconfirmed new tab/URL")
            except Exception as exc:
                raise RestoreIncomplete(opened,total,"Следующий переход не подтверждён; он мог произойти. Остальные не открывал. Проверьте браузер.") from exc
            opened += 1
            current = result
        return opened
    # Non-native legacy backend: count only confirmed returned tabs and stop on
    # first uncertain mutation, rather than blindly retry across other targets.
    for url in urls:
        try:
            if not browser_module.open_url(url,new_tab=True):
                raise RuntimeError("No returned tab")
        except Exception as exc:
            raise RestoreIncomplete(opened,total,"Следующее открытие не подтверждено. Остальные не открывал.") from exc
        opened += 1
    return opened


def restore_session(browser_module, path: Path | None = None) -> int:
    return restore_urls(browser_module,load_session(path))
