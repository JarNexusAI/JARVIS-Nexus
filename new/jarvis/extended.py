"""Isolated, safety-first additions for JARVIS 0.1.31.

This module deliberately keeps new file and screenshot operations separate from
legacy command routing. Mutating file actions require the existing confirmation
flow, ambiguous lookups are never guessed, and archive extraction rejects path
traversal before writing anything.
"""
from __future__ import annotations

import datetime as _dt
import difflib
import hashlib
import os
import re
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Iterable

from . import apps
from .privacy_metadata import private_response

MAX_SCAN_FILES = 6000
MAX_RESULTS = 12
MAX_HASH_FILES = 1200
MAX_HASH_BYTES = 2 * 1024 * 1024 * 1024
_SKIP_DIRS = {
    "$recycle.bin", "system volume information", "appdata", "windows",
    "program files", "program files (x86)", "programdata", ".git",
    "node_modules", "__pycache__", "steamapps", "packages",
}
_UNDO: list[tuple[str, str, str]] = []
_SCREENSHOT_DIRNAME = "JARVIS Screenshots"


def normalize_utterance(text: str) -> str:
    """Normalize common conversational variants without changing intent words."""
    value = " ".join(str(text).lower().replace("ё", "е").split()).strip(" .!?,")
    rules = (
        (r"^(?:мне нужна(?: программа)?|вызови|подними|запусти мне) (.+)$", r"открой \1"),
        (r"^(?:мне нужен сайт|открой страницу|зайди на сайт|зайди в) (.+)$", r"открой \1"),
        (r"^(?:давай запустим|запускай) (.+)$", r"запусти \1"),
        (r"^хочу поиграть в (.+)$", r"запусти \1"),
        (r"^открой фотошоп$", "открой adobe photoshop"),
        (r"^открой телегу$", "открой telegram"),
        (r"^открой стим$", "открой steam"),
        (r"^открой дискорд$", "открой discord"),
    )
    for pattern, replacement in rules:
        match = re.fullmatch(pattern, value)
        if match:
            return re.sub(pattern, replacement, value)
    return value


def _known_roots() -> list[Path]:
    home = Path.home()
    roots = [home / name for name in ("Desktop", "Downloads", "Documents", "Pictures", "Videos")]
    try:
        from . import commands
        current = commands.current_folder()
        if current:
            roots.insert(0, Path(current))
    except Exception:
        pass
    # Deduplicate and include only existing directories.
    result, seen = [], set()
    for root in roots:
        try:
            resolved = root.expanduser().resolve()
            key = os.path.normcase(str(resolved))
            if key not in seen and resolved.is_dir():
                seen.add(key)
                result.append(resolved)
        except OSError:
            continue
    return result


def _walk_files(roots: Iterable[Path], limit: int = MAX_SCAN_FILES):
    count = 0
    for root in roots:
        for current, dirs, files in os.walk(root, topdown=True, followlinks=False):
            dirs[:] = [d for d in dirs if d.lower() not in _SKIP_DIRS and not d.startswith(".")]
            for name in files:
                path = Path(current) / name
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                except OSError:
                    continue
                yield path
                count += 1
                if count >= limit:
                    return


def _is_protected_path(path: Path) -> bool:
    """Reject destructive writes inside Windows/system/application directories."""
    try:
        candidate = path.expanduser().resolve()
    except OSError:
        return True
    if candidate == Path(candidate.anchor):
        return True
    roots = [Path.home() / "AppData"]
    for key in ("WINDIR", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        value = os.environ.get(key)
        if value:
            roots.append(Path(value))
    for root in roots:
        try:
            protected = root.expanduser().resolve()
            if candidate == protected or protected in candidate.parents:
                return True
        except OSError:
            continue
    return False


def _path_label(path: Path) -> str:
    try:
        return str(path)
    except Exception:
        return path.name


def _find_named(name: str, *, files: bool | None = None, limit: int = 8) -> list[Path]:
    raw = str(name).strip().strip('"\'«»')
    if not raw:
        return []
    direct = Path(os.path.expandvars(os.path.expanduser(raw)))
    if direct.exists():
        if direct.is_symlink():
            return []
        return [direct.resolve()] if files is None or direct.is_file() == files else []
    wanted = raw.lower().replace("ё", "е")
    wanted_stem = Path(raw).stem.lower().replace("ё", "е")
    matches: list[Path] = []
    exact: list[Path] = []
    for path in _walk_files(_known_roots()):
        if files is False:
            continue
        label = path.name.lower().replace("ё", "е")
        stem = path.stem.lower().replace("ё", "е")
        if label == wanted or stem == wanted_stem:
            exact.append(path)
        elif wanted in label:
            matches.append(path)
    if files is not True:
        for root in _known_roots():
            try:
                for current, dirs, _ in os.walk(root, topdown=True, followlinks=False):
                    dirs[:] = [d for d in dirs if d.lower() not in _SKIP_DIRS and not d.startswith(".")]
                    for d in dirs:
                        path = Path(current) / d
                        label = d.lower().replace("ё", "е")
                        if label == wanted or label == wanted_stem or wanted in label:
                            (exact if label in (wanted, wanted_stem) else matches).append(path)
                            if len(exact) + len(matches) >= limit * 3:
                                break
                    if len(exact) + len(matches) >= limit * 3:
                        break
            except OSError:
                continue
    selected = exact or matches
    unique = {}
    for path in selected:
        try:
            unique[os.path.normcase(str(path.resolve()))] = path.resolve()
        except OSError:
            continue
    return sorted(unique.values(), key=lambda p: (len(p.parts), str(p).lower()))[:limit]


def _find_destination(name: str) -> Path | None:
    raw = str(name).strip().strip('"\'«»')
    aliases = {
        "загрузки": Path.home() / "Downloads", "папку загрузки": Path.home() / "Downloads",
        "рабочий стол": Path.home() / "Desktop", "на рабочий стол": Path.home() / "Desktop",
        "документы": Path.home() / "Documents", "картинки": Path.home() / "Pictures",
        "изображения": Path.home() / "Pictures", "видео": Path.home() / "Videos",
    }
    key = raw.lower().replace("ё", "е")
    path = aliases.get(key, Path(os.path.expandvars(os.path.expanduser(raw))))
    if path.is_dir():
        return path.resolve()
    found = _find_named(raw, files=False, limit=3)
    return found[0] if len(found) == 1 and found[0].is_dir() else None


def _resolve_single(name: str, *, files: bool | None = True):
    found = _find_named(name, files=files, limit=8)
    if not found:
        return None, apps.Problem(f"Не нашёл «{name}» в известных пользовательских папках.")
    if len(found) > 1:
        choices = "; ".join(_path_label(p) for p in found[:5])
        return None, apps.Problem(f"Нашлось несколько совпадений: {choices}. Уточните имя или путь.")
    return found[0], None


def _confirm(question: str, callback):
    from . import commands
    return commands.confirm(question + " Подтвердите словом «да» или отмените.", callback)


def _rename(source: Path, new_name: str):
    name = str(new_name).strip().strip('"\'«»')
    if (not name or Path(name).name != name or name in (".", "..")
            or re.search(r'[\\/:*?"<>|]', name) or name.endswith((".", " "))):
        return apps.Problem("Новое имя должно быть допустимым именем файла без пути.")
    if _is_protected_path(source):
        return apps.Problem("Не буду переименовывать файлы Windows, приложений или системных каталогов.")
    target = source.with_name(name)
    if target.exists():
        return apps.Problem(f"Файл «{target.name}» уже существует. Ничего не изменено.")
    try:
        source.rename(target)
        _UNDO.append(("rename", str(source), str(target)))
        del _UNDO[:-20]
        return f"Переименовал «{source.name}» в «{target.name}»."
    except OSError as exc:
        print("JARVIS rename:", exc)
        return apps.Problem("Не удалось переименовать файл. Проверьте права доступа и путь.")


def _copy_or_move(source: Path, destination: Path, move: bool):
    target = destination / source.name
    try:
        source_resolved = source.resolve()
        dest_resolved = destination.resolve()
        if _is_protected_path(destination) or (move and _is_protected_path(source)):
            return apps.Problem("Операция затрагивает системную папку Windows или установленного приложения; отказано.")
        if source.is_dir() and (dest_resolved == source_resolved or source_resolved in dest_resolved.parents):
            return apps.Problem("Нельзя копировать или перемещать папку внутрь самой себя.")
        if target.exists():
            return apps.Problem(f"В папке назначения уже есть «{target.name}». Ничего не перезаписал.")
        if move:
            shutil.move(str(source), str(target))
            _UNDO.append(("move", str(source), str(target)))
            del _UNDO[:-20]
            return f"Переместил «{source.name}» в «{destination}»."
        if source.is_dir():
            shutil.copytree(source, target, symlinks=True)
        else:
            shutil.copy2(source, target)
        return f"Скопировал «{source.name}» в «{destination}»."
    except OSError as exc:
        print("JARVIS copy/move:", exc)
        return apps.Problem("Не удалось выполнить операцию с файлом. Проверьте место и права доступа.")


def _undo_last():
    if not _UNDO:
        return "В этой сессии пока нет обратимого действия, которое можно отменить."
    action, source, target = _UNDO[-1]
    original, changed = Path(source), Path(target)
    if not changed.exists() or original.exists():
        return apps.Problem("Не могу безопасно отменить действие: исходный или изменённый путь уже занят/отсутствует.")
    try:
        original.parent.mkdir(parents=True, exist_ok=True)
        if action in ("rename", "move"):
            shutil.move(str(changed), str(original))
        else:
            return "Для этого типа операции отмена не поддерживается."
        _UNDO.pop()
        return f"Вернул «{changed.name}» обратно."
    except OSError as exc:
        print("JARVIS undo:", exc)
        return apps.Problem("Не удалось безопасно отменить последнее переименование или перемещение.")


def _search_report(paths: list[Path], heading: str) -> str:
    if not paths:
        return heading + ": ничего не найдено в пользовательских папках."
    lines = [heading + f" (показано до {MAX_RESULTS}):"]
    for path in paths[:MAX_RESULTS]:
        try:
            size = path.stat().st_size
            lines.append(f"• {path.name} — {size / (1024 * 1024):.1f} МБ — {path.parent}")
        except OSError:
            lines.append(f"• {path}")
    return "\n".join(lines)


def search_files(*, extension: str | None = None, today: bool = False,
                 min_size: int | None = None, largest: bool = False) -> list[Path]:
    ext = (extension or "").lower()
    if ext and not ext.startswith("."):
        ext = "." + ext
    day = _dt.date.today()
    found = []
    for path in _walk_files(_known_roots()):
        try:
            stat = path.stat()
            if ext and path.suffix.lower() != ext:
                continue
            if today and _dt.datetime.fromtimestamp(stat.st_mtime).date() != day:
                continue
            if min_size is not None and stat.st_size < min_size:
                continue
            found.append((path, stat.st_size, stat.st_mtime))
        except OSError:
            continue
    if largest:
        found.sort(key=lambda item: item[1], reverse=True)
    else:
        found.sort(key=lambda item: item[2], reverse=True)
    return [item[0] for item in found[:MAX_RESULTS]]


def find_duplicates() -> list[list[Path]]:
    """Find byte-identical files in known user folders without deleting anything."""
    by_size: dict[int, list[Path]] = {}
    scanned = 0
    for path in _walk_files(_known_roots(), limit=MAX_HASH_FILES):
        scanned += 1
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > 0:
            by_size.setdefault(size, []).append(path)
    groups: dict[str, list[Path]] = {}
    budget = MAX_HASH_BYTES
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        # First compare a bounded prefix, then hash the whole file only on collisions.
        prefix_buckets: dict[bytes, list[Path]] = {}
        for path in paths:
            try:
                with path.open("rb") as stream:
                    prefix = stream.read(64 * 1024)
                prefix_buckets.setdefault(hashlib.sha256(prefix).digest(), []).append(path)
            except OSError:
                continue
        for candidates in prefix_buckets.values():
            if len(candidates) < 2:
                continue
            for path in candidates:
                if budget < size:
                    break
                try:
                    digest = hashlib.sha256()
                    with path.open("rb") as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(chunk)
                    groups.setdefault(f"{size}:{digest.hexdigest()}", []).append(path)
                    budget -= size
                except OSError:
                    continue
    return [items for items in groups.values() if len(items) > 1][:MAX_RESULTS]


def _duplicates_report(groups: list[list[Path]]) -> str:
    if not groups:
        return "Одинаковые файлы не найдены в проверенных пользовательских папках. Ничего не удалял."
    lines = [f"Найдено групп одинаковых файлов: {len(groups)}. Это только отчёт — удаления не выполнялись."]
    for number, group in enumerate(groups, 1):
        try:
            size = group[0].stat().st_size / (1024 * 1024)
        except OSError:
            size = 0
        lines.append(f"Группа {number} ({len(group)} копии, {size:.1f} МБ):")
        lines.extend(f"  • {path}" for path in group[:6])
    return "\n".join(lines)


def _folder_size(folder: Path) -> int:
    total = 0
    for path in _walk_files([folder], limit=MAX_SCAN_FILES):
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return total


def _safe_zip_members(archive: zipfile.ZipFile, destination: Path) -> list[tuple[zipfile.ZipInfo, Path]]:
    """Validate all archive member paths before extraction; reject traversal/links."""
    root = destination.resolve()
    checked = []
    for info in archive.infolist():
        if info.is_dir():
            continue
        raw = info.filename.replace("\\", "/")
        if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
            raise ValueError("Архив содержит абсолютный путь")
        parts = Path(raw).parts
        if any(part in ("..", "") for part in parts):
            raise ValueError("Архив содержит выход за пределы папки")
        reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
        if any(":" in part or part.endswith((".", " ")) or part.split(".", 1)[0].upper() in reserved for part in parts):
            raise ValueError("Архив содержит имя, небезопасное для Windows")
        mode = (info.external_attr >> 16) & 0xFFFF
        if mode and (mode & 0o170000) == 0o120000:
            raise ValueError("Архив содержит символическую ссылку")
        target = (root / Path(*parts)).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            raise ValueError("Архив пытается записать данные за пределы папки")
        checked.append((info, target))
    return checked


def _extract_zip(archive_path: Path):
    destination = archive_path.parent / (archive_path.stem + "_распаковано")
    if _is_protected_path(destination):
        return apps.Problem("Не буду распаковывать архив в системную папку или папку установленного приложения.")
    if destination.exists():
        return apps.Problem(f"Папка «{destination.name}» уже существует. Выберите другое место.")
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            checked = _safe_zip_members(archive, destination)
            if len(checked) > 10000:
                return apps.Problem("В архиве слишком много файлов (более 10 000).")
            total = sum(info.file_size for info, _ in checked)
            if total > 4 * 1024 * 1024 * 1024:
                return apps.Problem("Размер распакованных данных превышает безопасный лимит 4 ГБ.")
            destination.mkdir(parents=True, exist_ok=False)
            try:
                for info, target in checked:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info, "r") as source, target.open("xb") as output:
                        shutil.copyfileobj(source, output, length=1024 * 1024)
            except Exception:
                shutil.rmtree(destination, ignore_errors=True)
                raise
        return f"Архив распакован в «{destination}»."
    except (OSError, zipfile.BadZipFile, ValueError, RuntimeError) as exc:
        print("JARVIS extract:", exc)
        return apps.Problem("Не удалось безопасно распаковать архив: " + str(exc))


def _create_zip(folder: Path):
    if _is_protected_path(folder):
        return apps.Problem("Не буду архивировать системную папку или папку установленного приложения.")
    target = folder.with_suffix(".zip")
    if target.exists():
        return apps.Problem(f"Архив «{target.name}» уже существует. Ничего не перезаписал.")
    try:
        files = list(_walk_files([folder], limit=MAX_SCAN_FILES + 1))
        if len(files) > MAX_SCAN_FILES:
            return apps.Problem(f"В папке больше {MAX_SCAN_FILES} файлов. Сначала разбейте её на части.")
        total_size = sum(file.stat().st_size for file in files)
        if total_size > 4 * 1024 * 1024 * 1024:
            return apps.Problem("Размер папки превышает безопасный лимит архивации 4 ГБ.")
        with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for file in files:
                archive.write(file, file.relative_to(folder.parent))
        return f"Создал архив «{target}» ({len(files)} файлов)."
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print("JARVIS create zip:", exc)
        return apps.Problem("Не удалось создать ZIP-архив. Проверьте свободное место и права доступа.")


def _screenshot(kind: str):
    if os.name != "nt":
        return apps.Problem("Создание скриншотов окна/монитора поддерживается в Windows.")
    try:
        from PIL import ImageGrab
        folder = Path.home() / "Pictures" / _SCREENSHOT_DIRNAME
        folder.mkdir(parents=True, exist_ok=True)
        if kind == "window":
            import ctypes
            from ctypes import wintypes
            class RECT(ctypes.Structure):
                _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                            ("right", wintypes.LONG), ("bottom", wintypes.LONG)]
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetForegroundWindow.argtypes = []
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
            user32.GetWindowRect.restype = wintypes.BOOL
            hwnd = user32.GetForegroundWindow()
            rect = RECT()
            if not hwnd or not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return apps.Problem("Не удалось определить границы активного окна.")
            if rect.right <= rect.left or rect.bottom <= rect.top:
                return apps.Problem("Активное окно свёрнуто или имеет некорректные размеры.")
            image = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom), all_screens=True)
        else:
            image = ImageGrab.grab(all_screens=True)
        target = folder / time.strftime("JARVIS_%Y%m%d_%H%M%S.png")
        suffix = 1
        while target.exists():
            target = folder / time.strftime(f"JARVIS_%Y%m%d_%H%M%S_{suffix}.png")
            suffix += 1
        image.save(target, "PNG")
        return f"Скриншот сохранён: {target}"
    except Exception as exc:
        print("JARVIS screenshot:", exc)
        return apps.Problem("Не удалось сделать скриншот. Проверьте разрешения и доступность дисплея.")


def _open_last_screenshot():
    folder = Path.home() / "Pictures" / _SCREENSHOT_DIRNAME
    try:
        latest = max(folder.glob("*.png"), key=lambda p: p.stat().st_mtime)
    except (OSError, ValueError):
        return apps.Problem("Скриншотов JARVIS пока нет.")
    try:
        os.startfile(str(latest))
        return f"Открываю последний скриншот: {latest.name}."
    except (OSError, AttributeError) as exc:
        print("JARVIS open screenshot:", exc)
        return apps.Problem("Не удалось открыть последний скриншот.")


def suggestion_for_command(text: str, cfg: dict | None = None) -> str | None:
    """Suggest a close configured app/site name for a failed open command."""
    value = " ".join(str(text).lower().replace("ё", "е").split()).strip(" .!?,")
    match = re.fullmatch(r"(?:открой|запусти|включи|вызови|подними) (.+)", value)
    if not match:
        return None
    target = match.group(1).strip()
    if len(target) < 3:
        return None
    config = cfg if isinstance(cfg, dict) else {}
    candidates = set()
    for key in ("apps", "sites", "aliases"):
        values = config.get(key, {})
        if isinstance(values, dict):
            candidates.update(str(name).lower() for name in values)
            candidates.update(str(name).lower() for name in values.values())
    matches = difflib.get_close_matches(target, sorted(candidates), n=1, cutoff=0.62)
    if matches and matches[0] != target:
        return matches[0]
    return None


def handle(text: str, cfg: dict | None = None):
    """Return a result for a supported extension command, otherwise None."""
    t = " ".join(str(text).lower().replace("ё", "е").split()).strip(" .!?,")
    if not t:
        return None

    # Local full-computer search. Content scanning is limited to small text documents.
    if x := re.fullmatch(r"(?:найди на компьютере|найди везде|найди все на компьютере) (.+)", t):
        try:
            from . import search_computer
            query = x.group(1).strip()
            result = search_computer.search(query, content=False)
            return private_response(search_computer.format_report(query, result))
        except Exception as exc:
            return private_response(apps.Problem(f"Не удалось выполнить поиск по компьютеру: {exc}"))
    if x := re.fullmatch(r"найди текст (.+?) в (?:файлах|документах|содержимом файлов)", t):
        try:
            from . import search_computer
            query = x.group(1).strip()
            result = search_computer.search(query, content=True)
            return private_response(search_computer.format_report(query, result, content=True))
        except Exception as exc:
            return private_response(apps.Problem(f"Не удалось искать текст в документах: {exc}"))

    # Opt-in foreground-application usage statistics; no tracking until enabled.
    if re.fullmatch(r"(?:включи|начни собирать) статистику активности", t):
        try:
            from . import activity_stats
            return activity_stats.start()
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"(?:выключи|останови сбор) статистики активности", t):
        from . import activity_stats
        return activity_stats.stop()
    if re.fullmatch(r"(?:статус|состояние) статистики активности", t):
        from . import activity_stats
        return activity_stats.status()
    if re.fullmatch(r"(?:покажи|выведи) статистику активности за неделю|сколько я использовал компьютер за неделю", t):
        from . import activity_stats
        return activity_stats.report(7)
    if re.fullmatch(r"(?:покажи|выведи) статистику активности|сколько я сегодня был за компьютером|какие приложения я сегодня использовал", t):
        from . import activity_stats
        return activity_stats.report(1)
    if re.fullmatch(r"сбрось статистику активности", t):
        from . import activity_stats
        activity_stats.reset()
        return "Локальная статистика активности очищена."

    # Windows notification quiet mode is global for the current user, not per-app.
    if re.fullmatch(r"(?:включи|восстанови) уведомления|верни уведомления", t):
        try:
            from . import notifications
            return notifications.manager().enable()
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"(?:отключи|выключи|приглуши) уведомления на (\d+) (минут\w*|час\w*)", t):
        try:
            from . import notifications
            amount = int(x.group(1))
            seconds = amount * (60 if x.group(2).startswith("минут") else 3600)
            return notifications.manager().disable_for(seconds)
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"не беспокой меня(?: пока)?", t):
        try:
            from . import notifications
            return notifications.manager().disable_for(3600)
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"(?:покажи|открой) (?:пропущенные )?уведомления|открой центр уведомлений", t):
        try:
            from . import notifications
            return notifications.open_center()
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"(?:покажи|проверь) статус уведомлений", t):
        try:
            from . import notifications
            return notifications.manager().status()
        except Exception as exc:
            return apps.Problem(str(exc))

    # Local read-only diagnostics and process/autostart reports.
    if re.fullmatch(r"(?:проведи|запусти) (?:полную )?диагностику (?:компьютера|пк)|почему компьютер тормозит|что нагружает компьютер", t):
        try:
            from . import diagnostics
            return diagnostics.full_report()
        except Exception as exc:
            return apps.Problem(f"Диагностика не завершена: {exc}")
    if re.fullmatch(r"(?:покажи|перечисли) процессы|что занимает оперативную память|какие программы нагружают компьютер", t):
        try:
            from . import diagnostics
            return diagnostics.process_report()
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"(?:покажи|перечисли) программы в автозагрузке|что запускается вместе с windows", t):
        try:
            from . import diagnostics
            rows = diagnostics.autostart_entries()
            return "Записи автозагрузки:\n" + "\n".join("• " + row for row in rows[:60]) if rows else "Записей автозагрузки не найдено."
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"проверь состояние (?:ssd|дисков)|проверь здоровье дисков", t):
        try:
            from . import diagnostics
            result = diagnostics._physical_disks()
            return "Состояние физических дисков: " + result if result else "Windows не предоставила сведения о физических дисках через Get-PhysicalDisk."
        except Exception as exc:
            return apps.Problem(str(exc))

    # Safe event automation; only a bounded allowlist of commands can be scheduled.
    if re.fullmatch(r"(?:покажи|список) (?:мои )?(?:правила )?автоматизации", t):
        from . import event_automation
        rows = event_automation.list_rules()
        if not rows:
            return "Правил автоматизации пока нет. Пример: «когда запускается steam, делай включи игровой режим»."
        labels = {"process_start": "при запуске", "process_stop": "при закрытии", "battery_below": "батарея ниже", "daily_time": "каждый день"}
        return "Мои правила автоматизации:\n" + "\n".join(
            f"• {r['id']}: {labels[r['event']]} {r['value']} → {r['action']} ({'включено' if r['enabled'] else 'выключено'})" for r in rows)
    if x := re.fullmatch(r"когда запускается (.+?),? делай (.+)", t):
        try:
            from . import event_automation
            item = event_automation.add("process_start", x.group(1), x.group(2))
            event_automation.start()
            return f"Сохранил автоматизацию {item['id']}: при запуске {item['value']} выполню «{item['action']}»."
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"когда закрывается (.+?),? делай (.+)", t):
        try:
            from . import event_automation
            item = event_automation.add("process_stop", x.group(1), x.group(2))
            event_automation.start()
            return f"Сохранил автоматизацию {item['id']}: при закрытии {item['value']} выполню «{item['action']}»."
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"каждый день в ((?:[01]\d|2[0-3]):[0-5]\d),? делай (.+)", t):
        try:
            from . import event_automation
            item = event_automation.add("daily_time", x.group(1), x.group(2))
            event_automation.start()
            return f"Сохранил ежедневное правило на {item['value']}: «{item['action']}»."
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"когда батарея ниже (\d{1,2})%?,? делай (.+)", t):
        try:
            from . import event_automation
            item = event_automation.add("battery_below", x.group(1), x.group(2))
            event_automation.start()
            return f"Сохранил правило: при заряде ниже {item['value']}% выполню «{item['action']}»."
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"(?:удали|отмени) автоматизацию ([a-f0-9]{4,16})", t):
        from . import event_automation
        return "Удалил правило автоматизации." if event_automation.delete(x.group(1)) else apps.Problem("Не найдено правило с таким ID.")
    if x := re.fullmatch(r"(включи|отключи) автоматизацию ([a-f0-9]{4,16})", t):
        from . import event_automation
        changed = event_automation.set_enabled(x.group(2), x.group(1) == "включи")
        if changed and x.group(1) == "включи":
            event_automation.start()
        return "Изменил состояние правила автоматизации." if changed else apps.Problem("Не найдено правило с таким ID.")

    # Desktop Discord search/inbox navigation; results stay in Discord itself.
    if re.fullmatch(r"(?:покажи|открой) (?:непрочитанные )?(?:сообщения|уведомления) (?:в )?дискорде|покажи непрочитанные сообщения", t):
        try:
            from . import discord_tools
            return discord_tools.unread_inbox()
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"найди сообщение от (.+?)(?: в дискорде)?", t):
        try:
            from . import discord_tools
            return discord_tools.search_messages(discord_tools.validate_sender(x.group(1)), sender=True)
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"найди сообщение со словом (.+?)(?: в дискорде)?", t):
        try:
            from . import discord_tools
            return discord_tools.search_messages(x.group(1))
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"(?:покажи|открой) поиск в дискорде|найди сообщения в дискорде", t):
        try:
            from . import discord_tools
            return discord_tools.recent_messages()
        except Exception as exc:
            return apps.Problem(str(exc))

    # User-defined natural-language command aliases; aliases still go through the
    # original parser and inherit its safety confirmations.
    if x := re.fullmatch(r"(?:запомни|создай|добавь) (?:свою )?команду (.+?) как (.+)", t):
        from . import command_aliases
        try:
            item = command_aliases.add(x.group(1), x.group(2))
            return f"Сохранил фразу «{item['phrase']}» как команду «{item['target']}»."
        except (ValueError, OSError) as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"(?:покажи|список) (?:мои )?(?:пользовательские )?(?:псевдонимы|свои команды)", t):
        from . import command_aliases
        items = command_aliases.load()
        if not items:
            return "Пользовательских псевдонимов пока нет. Скажите: «запомни команду ночная смена как включи игровой режим»."
        return "Мои пользовательские команды:\n" + "\n".join(f"• {i['phrase']} → {i['target']}" for i in items[:50])
    if x := re.fullmatch(r"(?:удали|забудь) (?:псевдоним команды|свою команду|команду) (.+)", t):
        from . import command_aliases
        try:
            if command_aliases.delete(x.group(1)):
                return f"Удалил пользовательскую фразу «{x.group(1)}»."
        except (ValueError, OSError) as exc:
            return apps.Problem(str(exc))
        return apps.Problem("Не нашёл такую пользовательскую фразу.")

    if re.fullmatch(r"(?:отмени последнее действие|верни как было)", t):
        from . import commands
        if commands.pending:
            commands.pending = None
            return "Ожидавшее подтверждения действие отменено."
        return _undo_last()

    # Recurring reminders are persistent and managed by one scheduler worker.
    if re.fullmatch(r"(?:покажи|какие|список) (?:мои )?повторяющиеся напоминания", t):
        from .reminders import manager
        items = manager().list()
        if not items:
            return "Повторяющихся напоминаний пока нет. Например: «напоминай каждые 30 минут выпить воды»."
        lines = []
        for item in items:
            interval = item["interval_seconds"]
            if interval % 86400 == 0:
                value, unit = interval // 86400, "дн."
            elif interval % 3600 == 0:
                value, unit = interval // 3600, "ч"
            else:
                value, unit = interval // 60, "мин"
            lines.append(f"• {item['id']}: каждые {value} {unit} — {item['message']}")
        return "Повторяющиеся напоминания:\n" + "\n".join(lines)
    if re.fullmatch(r"(?:отмени|удали) все повторяющиеся напоминания", t):
        from .reminders import manager
        try:count = manager().cancel_all()
        except OSError:
            return apps.Problem("Не удалось изменить напоминания. Проверьте расписание в центре действий.")
        return f"Отменил повторяющиеся напоминания: {count}."
    if x := re.fullmatch(r"(?:отмени|удали) повторяющееся напоминание (.+)", t):
        from .reminders import manager,ReminderAmbiguous
        try:cancelled = manager().cancel(x.group(1))
        except ReminderAmbiguous:
            return apps.Problem("Найдено несколько повторяющихся напоминаний. Уточните полный текст или номер из списка.")
        except OSError:
            return apps.Problem("Не удалось изменить напоминания. Проверьте расписание в центре действий.")
        if cancelled:
            return f"Отменил повторяющееся напоминание «{x.group(1)}»."
        return apps.Problem("Не нашёл повторяющееся напоминание с таким номером или текстом.")
    if x := re.fullmatch(r"(?:напоминай|напоминайте|повторяй напоминание) каждые (.+)", t):
        from .reminders import manager
        try:
            # Parse the entire duration before capturing the reminder message.
            # The old non-greedy group captured only "30" in "30 минут".
            duration = re.fullmatch(
                r"(полчаса|(\d+)\s*(секунд(?:а|ы|у)?|минут(?:а|ы|у)?|час(?:а|ов)?|дн(?:я|ей|и)?|день)) (?:мне )?(.+)",
                x.group(1))
            if not duration:
                raise ValueError('Пример: «напоминай каждые 30 минут выпить воды».')
            raw_interval,amount,unit,message = duration.groups()
            if raw_interval=="полчаса":
                seconds=1800
            else:
                amount=int(amount)
                factor=1 if unit.startswith("секунд") else 60 if unit.startswith("минут") else 3600 if unit.startswith("час") else 86400
                seconds=amount*factor
            item = manager().add(message, seconds)
            if seconds % 86400 == 0:
                interval_label = f"{seconds // 86400} дн."
            elif seconds % 3600 == 0:
                interval_label = f"{seconds // 3600} ч"
            else:
                interval_label = f"{seconds // 60} мин"
            return f"Добавил повторяющееся напоминание «{item['message']}» каждые {interval_label}. Первое сработает через этот интервал."
        except ValueError as exc:
            return apps.Problem(str(exc))
        except OSError:
            return apps.Problem("Не удалось сохранить напоминание. Проверьте расписание в центре действий.")

    # Per-application session volume (not the system master volume).
    app_volume = re.fullmatch(r"(?:поставь|установи|сделай) громкость (?:для |в )?(.+?) на (\d{1,3})(?: процентов?)?", t)
    if app_volume:
        app_name, level = app_volume.group(1).strip(), int(app_volume.group(2))
        if level > 100:
            return apps.Problem("Громкость приложения должна быть от 0 до 100 процентов.")
        try:
            from . import audio_sessions
            count, names = audio_sessions.set_volume(app_name, level)
            if not count:
                return apps.Problem(f"Не нашёл активную аудиосессию приложения «{app_name}». Запустите приложение и включите в нём звук, затем повторите.")
            return f"Установил громкость {level}% для {', '.join(names)}."
        except Exception as exc:
            return apps.Problem(str(exc))
    app_adjust = re.fullmatch(r"(?:убавь|уменьши|приглуши|сделай тише|прибавь|увеличь|сделай громче) (?:громкость |звук )?(?:только )?(.+)", t)
    if app_adjust and app_adjust.group(1).strip() not in ("звук", "громкость", "все", "всё"):
        app_name = app_adjust.group(1).strip()
        delta = -10 if re.match(r"(убавь|уменьши|приглуши|сделай тише)", t) else 10
        try:
            from . import audio_sessions
            count, level, names = audio_sessions.adjust_volume(app_name, delta)
            if not count:
                return apps.Problem(f"Не нашёл активную аудиосессию «{app_name}».")
            return f"Изменил громкость {', '.join(names)} до примерно {level}%."
        except Exception as exc:
            return apps.Problem(str(exc))
    app_mute = re.fullmatch(r"(выключи звук|заглуши|включи звук|верни звук) (?:в |у |для )?(.+)", t)
    if app_mute:
        enabled = app_mute.group(1) in ("выключи звук", "заглуши")
        try:
            from . import audio_sessions
            count, names = audio_sessions.mute(app_mute.group(2).strip(), enabled)
            if not count:
                return apps.Problem(f"Не нашёл активную аудиосессию «{app_mute.group(2)}».")
            return ("Выключил" if enabled else "Включил") + f" звук для {', '.join(names)}."
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"(?:покажи|перечисли) активные аудиосессии|какие приложения воспроизводят звук", t):
        try:
            from . import audio_sessions
            rows = audio_sessions.list_sessions()
            if not rows:
                return "Активных аудиосессий не найдено."
            return "Активные аудиосессии:\n" + "\n".join(f"• {r['name']} — {r['volume']}%" + (" (без звука)" if r['muted'] else "") for r in rows[:30])
        except Exception as exc:
            return apps.Problem(str(exc))

    # Read-only duplicate scan. The result is a report; no automatic deletion.
    if re.fullmatch(r"(?:найди|покажи) (?:одинаковые|дублирующиеся|повторяющиеся) файлы|найди дубликаты файлов", t):
        return _duplicates_report(find_duplicates())

    # Multi-monitor commands and monitor-specific screenshots.
    if re.fullmatch(r"(?:покажи|перечисли) мониторы|сколько мониторов подключено", t):
        try:
            from . import display
            rows = display.monitors()
            if not rows:
                return "Windows не сообщила о подключённых мониторах."
            return "Подключённые мониторы:\n" + "\n".join(
                f"{i}. {row['device']} — {row['right']-row['left']}×{row['bottom']-row['top']}" + (" (основной)" if row['primary'] else "")
                for i, row in enumerate(rows, 1))
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"(?:перемести|перенеси) (?:текущее )?окно на (?:монитор )?(\d+|первый|второй|третий|четвертый|четвёртый)", t):
        aliases = {"первый": 1, "второй": 2, "третий": 3, "четвертый": 4, "четвёртый": 4}
        number = aliases.get(x.group(1), int(x.group(1)) if x.group(1).isdigit() else 0)
        try:
            from . import display
            return display.move_foreground_to(number)
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"(?:перемести|перенеси) (.+) на (?:монитор )?(\d+|первый|второй|третий|четвертый|четвёртый)", t):
        aliases = {"первый": 1, "второй": 2, "третий": 3, "четвертый": 4, "четвёртый": 4}
        number = aliases.get(x.group(2), int(x.group(2)) if x.group(2).isdigit() else 0)
        try:
            from . import display
            return display.move_foreground_to(number, title_query=x.group(1).strip())
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"(?:сделай )?скриншот (?:всего )?(?:(?:второго|третьего|четвертого|четвёртого|первого)(?: монитора)?|монитора ?\d+|\d+-го монитора)", t):
        token = x.group(0)
        aliases = {"первого": 1, "второго": 2, "третьего": 3, "четвертого": 4, "четвёртого": 4}
        number = next((v for k, v in aliases.items() if k in token), None)
        if number is None:
            match = re.search(r"монитора ?(\d+)|(\d+)-го", token)
            number = int(match.group(1) or match.group(2)) if match else 1
        try:
            from . import display
            path = display.screenshot_monitor(number)
            return f"Скриншот монитора {number} сохранён: {path}"
        except Exception as exc:
            return apps.Problem(str(exc))

    # Browser session actions: only ordinary HTTP(S) pages are saved/restored.
    if re.fullmatch(r"(?:покажи|перечисли) (?:все )?(?:мои )?вкладки|какие вкладки открыты", t):
        try:
            from . import browser, browser_sessions
            if browser.native_enabled():
                return private_response(browser.tab_command("какие вкладки открыты",int))
            rows = browser_sessions.tab_rows(browser)
            return private_response(f"Открыто вкладок: {len(rows)}\n" + "\n".join(f"{r['index']}. {r['title']} — {r['url']}" for r in rows[:30]))
        except Exception as exc:
            return private_response(apps.Problem(f"Не удалось получить список вкладок: {exc}"))
    if re.fullmatch(r"(?:сохрани|запомни) (?:все )?(?:открытые )?вкладки|сохрани текущую сессию браузера", t):
        try:
            from . import browser, browser_sessions
            count = browser_sessions.save_session(browser)
            return f"Сохранил сессию браузера: {count} безопасных HTTP(S)-вкладок."
        except Exception as exc:
            return apps.Problem(f"Не удалось сохранить сессию браузера: {exc}")
    if re.fullmatch(r"(?:восстанови|открой) (?:предыдущую|сохраненную|сохранённую) сессию(?: браузера)?", t):
        try:
            from . import browser_sessions
            urls = tuple(browser_sessions.load_session())
            if not urls:
                return apps.Problem("Сохранённая сессия пуста или отсутствует.")
            from . import commands
            from . import browser
            def restore_confirmed():
                try:
                    count = browser_sessions.restore_urls(browser,urls)
                    return f"Восстановил вкладок: {count}."
                except browser_sessions.RestoreIncomplete as exc:
                    return apps.Problem(str(exc))
                except Exception:
                    return apps.Problem("Не удалось подтвердить восстановление сессии.")
            return commands.confirm(f"Открыть {len(urls)} вкладок из сохранённой сессии?",restore_confirmed)
        except Exception as exc:
            return apps.Problem(f"Не удалось восстановить сессию браузера: {exc}")
    if re.fullmatch(r"(?:покажи|найди) дубликаты вкладок", t):
        try:
            from . import browser, browser_sessions
            groups = browser_sessions.duplicate_groups(browser)
            if not groups:
                return "Дублирующихся вкладок не найдено."
            lines = [f"Групп дубликатов: {len(groups)}"]
            for group in groups[:10]:
                lines.append("• " + group[0]['url'])
                lines.extend(f"  {r['index']}. {r['title']}" for r in group)
            return "\n".join(lines)
        except Exception as exc:
            return apps.Problem(f"Не удалось проверить вкладки: {exc}")
    if re.fullmatch(r"закрой дубликаты вкладок|удали дубли вкладок", t):
        try:
            from . import browser, browser_sessions, commands
            count = sum(len(group)-1 for group in browser_sessions.duplicate_groups(browser))
            if not count:
                return "Дублирующихся вкладок не найдено."
            return commands.confirm(f"Закрыть лишние дубликаты вкладок ({count})? Первая активная вкладка каждой группы останется открытой.",
                                    lambda: f"Закрыл дублирующихся вкладок: {browser_sessions.close_duplicates(browser)}.")
        except Exception as exc:
            return apps.Problem(f"Не удалось закрыть дубликаты: {exc}")
    if x := re.fullmatch(r"найди текст на странице (.+)", t):
        try:
            from . import browser
            text_content = browser.js(browser.current(), "document.body.innerText.slice(0,12000)")
            if text_content is None:
                return private_response(apps.Problem("Текущая вкладка не поддерживает чтение текста через браузерный API."))
            needle = x.group(1).strip()
            index = str(text_content).lower().find(needle.lower())
            return private_response((f"Нашёл «{needle}»: " + str(text_content)[max(0,index-120):index+len(needle)+240].replace("\n", " ")) if index >= 0 else f"Текст «{needle}» на текущей странице не найден.")
        except Exception as exc:
            return private_response(apps.Problem(f"Не удалось прочитать страницу: {exc}"))
    if re.fullmatch(r"прочитай текущую страницу|прочитай всю страницу", t):
        try:
            from . import browser, voice
            page_text = browser.js(browser.current(), "document.body.innerText.slice(0,20000)")
            if not page_text:
                return apps.Problem("Не удалось получить текст текущей страницы.")
            threading.Thread(target=voice.read_long, args=(str(page_text),), daemon=True, name="JARVIS-read-page").start()
            return f"Начал читать страницу. Получено {len(str(page_text))} символов. Скажите «стоп чтение», чтобы остановить."
        except Exception as exc:
            return apps.Problem(f"Не удалось прочитать страницу: {exc}")

    if re.fullmatch(r"(?:перескажи|суммируй|кратко перескажи) (?:мне )?(?:текущую )?(?:страницу|сайт|содержимое страницы)|(?:о чем|про что) эта страница", t):
        try:
            from . import browser, browser_assistant
            tab = browser.current()
            title = str(tab.get("title", ""))[:160]
            page_text = browser.js(tab, "document.body.innerText.slice(0,24000)")
            if not page_text:
                return private_response(apps.Problem("Не удалось получить текст текущей страницы."))
            digest = browser_assistant.summarize_text(page_text, title=title)
            heading = ("Пересказ: " + title + "\n") if title else "Краткий пересказ страницы\n"
            return private_response(heading + digest + "\n\nПересказ составлен локально из текста страницы; содержимое не отправлялось во внешний ИИ-сервис.")
        except Exception as exc:
            return private_response(apps.Problem(f"Не удалось пересказать страницу: {exc}"))

    if x := re.fullmatch(r"(?:переведи|перевести) (?:мне )?(?:текущую )?(?:страницу|сайт)(?: на (русский|английский|немецкий|французский|итальянский|испанский))?", t):
        try:
            from . import browser, browser_assistant
            tab = browser.current()
            page_url = str(tab.get("url", ""))
            language = {"русский": "ru", "английский": "en", "немецкий": "de",
                        "французский": "fr", "итальянский": "it", "испанский": "es"}.get(x.group(1), "ru")
            translate_url = browser_assistant.translation_url(page_url, language)
            browser.open_url(translate_url, new_tab=True)
            return f"Открыл перевод текущей страницы на {x.group(1) or 'русский'} в новой вкладке."
        except Exception as exc:
            return apps.Problem(f"Не удалось открыть перевод страницы: {exc}")

    # Conservative voice editing of selected text. Semantic rewriting is not claimed here.
    if re.fullmatch(r"прочитай выделенный текст|прочитай выделенное", t):
        try:
            from . import text_tools
            return text_tools.read_selection()
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"сделай выделенный текст заглавными|переведи выделенный текст в верхний регистр", t):
        try:
            from . import text_tools
            return text_tools.transform_selection("upper")
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"сделай выделенный текст строчными|переведи выделенный текст в нижний регистр", t):
        try:
            from . import text_tools
            return text_tools.transform_selection("lower")
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"убери лишние пробелы в выделенном тексте", t):
        try:
            from . import text_tools
            return text_tools.transform_selection("spaces")
        except Exception as exc:
            return apps.Problem(str(exc))
    if x := re.fullmatch(r"замени слово (.+?) на (.+?) в выделенном тексте", t):
        try:
            from . import text_tools
            return text_tools.transform_selection("replace", x.group(1), x.group(2))
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"переведи выделенный текст на английский|переведи выделенное на английский", t):
        try:
            from . import text_tools
            return text_tools.translate_selection("en")
        except Exception as exc:
            return apps.Problem(str(exc))
    if re.fullmatch(r"переведи выделенный текст на русский|переведи выделенное на русский", t):
        try:
            from . import text_tools
            return text_tools.translate_selection("ru")
        except Exception as exc:
            return apps.Problem(str(exc))

    if re.fullmatch(r"(?:сделай скриншот|скриншот экрана|сними весь экран|снимок всего экрана)", t):
        return _screenshot("screen")
    if re.fullmatch(r"(?:сделай скриншот|сними) (?:активного )?(?:текущего )?окна", t):
        return _screenshot("window")
    if re.fullmatch(r"(?:покажи|открой) последний скриншот", t):
        return _open_last_screenshot()
    if re.fullmatch(r"(?:открой )?папку со скриншотами", t):
        folder = Path.home() / "Pictures" / _SCREENSHOT_DIRNAME
        try:
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(str(folder))
            return True
        except OSError as exc:
            print("JARVIS screenshot folder:", exc)
            return apps.Problem("Не удалось открыть папку скриншотов.")

    if x := re.fullmatch(r"найди (?:все )?(?:файлы )?(?:с расширением )?([a-z0-9]{1,8})(?: файлы)?", t):
        ext = x[1]
        if ext in {"файл", "файлы", "сегодня", "большие", "дубликаты"}:
            return None
        if ext in {"pdf", "doc", "docx", "txt", "xlsx", "xls", "pptx", "jpg", "jpeg", "png", "mp3", "mp4", "zip", "rar"}:
            return _search_report(search_files(extension=ext), f"Файлы .{ext}")
    if re.fullmatch(r"найди (?:все )?файлы за сегодня|найди файлы которые изменены сегодня", t):
        return _search_report(search_files(today=True), "Файлы, изменённые сегодня")
    if re.fullmatch(r"найди (?:все )?(?:самые )?большие файлы|что занимает место на диске|что занимает место", t):
        return _search_report(search_files(min_size=100 * 1024 * 1024, largest=True), "Крупные файлы (от 100 МБ)")
    if re.fullmatch(r"найди последний измененный документ|открой последний документ", t):
        document_exts = {".doc", ".docx", ".odt", ".pdf", ".txt", ".rtf"}
        docs = []
        for path in _walk_files(_known_roots()):
            if path.suffix.lower() in document_exts:
                try:
                    docs.append((path.stat().st_mtime, path))
                except OSError:
                    pass
        if not docs:
            return apps.Problem("Документы в известных пользовательских папках не найдены.")
        latest = max(docs, key=lambda item: item[0])[1]
        try:
            os.startfile(str(latest))
            return f"Открываю последний изменённый документ: {latest.name}."
        except OSError:
            return apps.Problem("Не удалось открыть документ.")

    if x := re.fullmatch(r"(?:переименуй|переименовать) (файл|папку) (.+?) в (.+)", t):
        source, problem = _resolve_single(x[2], files=(x[1] == "файл"))
        if problem:
            return problem
        new_name = x[3].strip('"\'«»')
        return _confirm(f"Переименовать «{source.name}» в «{new_name}»?", lambda: _rename(source, new_name))

    if x := re.fullmatch(r"(?:перемести|перенеси) (файл|папку) (.+?) в (?:папку )?(.+)", t):
        source, problem = _resolve_single(x[2], files=(x[1] == "файл"))
        if problem:
            return problem
        destination = _find_destination(x[3])
        if destination is None:
            return apps.Problem(f"Не удалось однозначно определить папку назначения «{x[3]}».")
        return _confirm(f"Переместить «{source.name}» в «{destination}»?", lambda: _copy_or_move(source, destination, True))

    if x := re.fullmatch(r"(?:скопируй|копируй) (файл|папку) (.+?) в (?:папку )?(.+)", t):
        source, problem = _resolve_single(x[2], files=(x[1] == "файл"))
        if problem:
            return problem
        destination = _find_destination(x[3])
        if destination is None:
            return apps.Problem(f"Не удалось однозначно определить папку назначения «{x[3]}».")
        return _confirm(f"Скопировать «{source.name}» в «{destination}»?", lambda: _copy_or_move(source, destination, False))

    if x := re.fullmatch(r"распакуй (?:архив )?(.+)", t):
        source, problem = _resolve_single(x[1], files=True)
        if problem:
            return problem
        if source.suffix.lower() != ".zip":
            return apps.Problem("Пока поддерживается безопасная распаковка ZIP-архивов (.zip).")
        return _confirm(f"Распаковать архив «{source.name}» в отдельную новую папку?", lambda: _extract_zip(source))

    if x := re.fullmatch(r"создай архив из папки (.+)", t):
        folder, problem = _resolve_single(x[1], files=False)
        if problem:
            return problem
        if not folder.is_dir():
            return apps.Problem("Указанный объект не является папкой.")
        return _confirm(f"Создать ZIP-архив папки «{folder.name}»?", lambda: _create_zip(folder))

    if x := re.fullmatch(r"покажи размер папки (.+)", t):
        folder, problem = _resolve_single(x[1], files=False)
        if problem:
            return problem
        if not folder.is_dir():
            return apps.Problem("Указанный объект не является папкой.")
        size = _folder_size(folder)
        return f"Папка «{folder.name}» занимает примерно {size / (1024 ** 3):.2f} ГБ ({size / (1024 ** 2):.1f} МБ). Поиск ограничен первыми {MAX_SCAN_FILES} файлами."

    if re.fullmatch(r"очисти папку загрузок от старых файлов|найди старые файлы в загрузках", t):
        downloads = Path.home() / "Downloads"
        cutoff = time.time() - 30 * 86400
        candidates = []
        if downloads.is_dir():
            for path in _walk_files([downloads], limit=MAX_SCAN_FILES):
                try:
                    if path.stat().st_mtime < cutoff:
                        candidates.append(path)
                except OSError:
                    pass
        candidates.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0)
        return _search_report(candidates, "Старые загрузки старше 30 дней — только список, без удаления")

    return None
