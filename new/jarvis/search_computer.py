"""Bounded local filename/content search across accessible user files and fixed drives."""
from __future__ import annotations

import os
import re
from pathlib import Path

SKIP = {"windows", "program files", "program files (x86)", "programdata", "appdata", "users",
        "$recycle.bin", "system volume information", "windowsapps", "steamapps", "recovery", "perflogs",
        "node_modules", ".git", "__pycache__"}
TEXT_EXT = {".txt", ".md", ".csv", ".log", ".json", ".ini", ".cfg", ".xml", ".html", ".htm", ".yaml", ".yml", ".py"}
MAX_VISITED = 25000
MAX_CONTENT_FILES = 2000
MAX_TEXT_BYTES = 2 * 1024 * 1024


def roots() -> list[Path]:
    home = Path.home()
    candidates = [home / x for x in ("Desktop", "Downloads", "Documents", "Pictures", "Videos", "OneDrive")]
    candidates.insert(0, home)
    if os.name == "nt":
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for index in range(26):
            if mask & (1 << index):
                root = Path(chr(65 + index) + ":\\")
                try:
                    if ctypes.windll.kernel32.GetDriveTypeW(str(root)) == 3:
                        candidates.append(root)
                except Exception:
                    continue
    result, seen = [], set()
    for item in candidates:
        try:
            path = item.resolve()
            key = os.path.normcase(str(path))
            if path.is_dir() and key not in seen:
                seen.add(key)
                result.append(path)
        except OSError:
            pass
    return result


def search(query: str, *, content: bool = False, limit: int = 30) -> dict:
    query = " ".join(str(query).split()).strip().strip('"\'')
    if not query or len(query) > 160:
        raise ValueError("Запрос должен содержать от 1 до 160 символов.")
    if any(ord(ch) < 32 for ch in query):
        raise ValueError("Запрос содержит управляющие символы.")
    terms = [part for part in re.split(r"\s+", query.lower().replace("ё", "е")) if part]
    matches, content_matches = [], []
    visited = read_files = 0
    seen_paths: set[str] = set()
    for root in roots():
        for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
            dirs[:] = [name for name in dirs if name.lower() not in SKIP and not name.startswith(".")
                       and not (Path(current) / name).is_symlink()]
            for name in files:
                path = Path(current) / name
                try:
                    key = os.path.normcase(str(path.resolve()))
                except OSError:
                    continue
                if key in seen_paths:
                    continue
                seen_paths.add(key)
                visited += 1
                if visited > MAX_VISITED:
                    return {"matches": matches[:limit], "content_matches": content_matches[:limit],
                            "visited": visited - 1, "truncated": True, "read_files": read_files}
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                except OSError:
                    continue
                label = name.lower().replace("ё", "е")
                if all(term in label for term in terms):
                    matches.append(path)
                    if len(matches) >= limit and (not content or len(content_matches) >= limit):
                        return {"matches": matches[:limit], "content_matches": content_matches[:limit],
                                "visited": visited, "truncated": visited >= MAX_VISITED, "read_files": read_files}
                if content and read_files < MAX_CONTENT_FILES and path.suffix.lower() in TEXT_EXT:
                    try:
                        stat = path.stat()
                        if stat.st_size > MAX_TEXT_BYTES:
                            continue
                        raw = path.read_bytes()
                        if b"\x00" in raw[:4096]:
                            continue
                        text = raw.decode("utf-8-sig", "ignore")
                        read_files += 1
                        low = text.lower().replace("ё", "е")
                        index = low.find(query.lower().replace("ё", "е"))
                        if index >= 0:
                            snippet = re.sub(r"\s+", " ", text[max(0, index-80):index+len(query)+120]).strip()
                            content_matches.append((path, snippet[:220]))
                            if len(content_matches) >= limit:
                                return {"matches": matches[:limit], "content_matches": content_matches,
                                        "visited": visited, "truncated": visited >= MAX_VISITED, "read_files": read_files}
                    except (OSError, UnicodeError):
                        continue
    return {"matches": matches[:limit], "content_matches": content_matches[:limit],
            "visited": visited, "truncated": False, "read_files": read_files}


def format_report(query: str, result: dict, *, content: bool = False) -> str:
    lines = [f"Поиск по компьютеру: «{query}». Проверено файлов и записей: {result['visited']}."]
    if result["matches"]:
        lines.append("Совпадения по имени:")
        lines.extend(f"• {path}" for path in result["matches"])
    if content and result["content_matches"]:
        lines.append("Совпадения в содержимом текстовых документов:")
        lines.extend(f"• {path}\n  {snippet}" for path, snippet in result["content_matches"])
    if not result["matches"] and not (content and result["content_matches"]):
        lines.append("Совпадений не найдено в проверенной области.")
    if result["truncated"]:
        lines.append(f"Поиск ограничен лимитом {MAX_VISITED} записей; это не полный результат всех дисков.")
    if content:
        lines.append(f"Проверено текстовых файлов по содержимому: {result['read_files']}; бинарные и большие файлы пропущены.")
    return "\n".join(lines)
