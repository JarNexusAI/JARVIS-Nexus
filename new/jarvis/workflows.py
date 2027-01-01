"""Visual user workflows for JARVIS.

A workflow is a bounded graph of reusable JARVIS commands, delays and text-only
notifications. Edges define execution order; canvas positions are presentation
metadata and never affect execution. No Python/eval/shell snippets are stored.
"""
from __future__ import annotations

from . import assistant_name as identity
import copy
import hashlib
from concurrent.futures import ThreadPoolExecutor, wait as wait_futures, FIRST_COMPLETED
from functools import lru_cache
from types import MappingProxyType
import datetime as _dt
import json
import math
import os
import stat
import tempfile
import re
import threading
import time
import uuid
import urllib.request
from pathlib import Path
from typing import Callable, Any

from .paths import data_path
from .textnorm import strip_punct

FILE = data_path("workflows.json")
SCHEMA_VERSION = 3
MAX_WORKFLOWS = 200
MAX_NODES = 100
MAX_EDGES = 200
MAX_FILE_BYTES = 2_000_000

# These cards are presets that call the existing command parser. The parser
# remains the single implementation for real Windows/browser/audio actions.
ACTION_LIBRARY = (
    {"id": "open_program", "category": "Программы", "title": "Открыть программу",
     "description": "Запустить установленную программу через JARVIS.", "kind": "command",
     "command": "открой <название программы>", "color": "#17a891"},
    {"id": "open_site", "category": "Браузер", "title": "Открыть сохранённый сайт",
     "description": "Открыть сайт, заранее добавленный в список сайтов JARVIS.", "kind": "command",
     "command": "открой <название сайта из настроек>", "color": "#48a8d7"},
    {"id": "web_search", "category": "Браузер", "title": "Найти в интернете",
     "description": "Открыть результаты поиска Google через встроенный обработчик JARVIS.", "kind": "command",
     "command": "загугли <поисковый запрос>", "color": "#48a8d7"},
    {"id": "close_program", "category": "Программы", "title": "Закрыть программу",
     "description": "Закрыть приложение по его названию.", "kind": "command",
     "command": "закрой <название программы>", "color": "#17a891"},
    {"id": "game_mode", "category": "Windows", "title": "Игровой режим",
     "description": "Вызвать встроенный игровой режим JARVIS.", "kind": "command",
     "command": "включи игровой режим", "color": "#3985dc"},
    {"id": "show_desktop", "category": "Windows", "title": "Показать рабочий стол",
     "description": "Свернуть окна штатной командой Windows.", "kind": "command",
     "command": "покажи рабочий стол", "color": "#3985dc"},
    {"id": "set_volume", "category": "Звук", "title": "Установить громкость",
     "description": "Изменить системную громкость через существующий обработчик.", "kind": "command",
     "command": "громкость 50", "color": "#9271dc"},
    {"id": "mute", "category": "Звук", "title": "Выключить звук",
     "description": "Вызвать штатную команду выключения звука.", "kind": "command",
     "command": "выключи звук", "color": "#9271dc"},
    {"id": "internet", "category": "Система", "title": "Проверить интернет",
     "description": "Выполнить существующую команду проверки сети.", "kind": "command",
     "command": "проверь интернет", "color": "#4a9dd5"},
    {"id": "command", "category": "Любая команда JARVIS", "title": "Команда JARVIS",
     "description": "Любая текстовая команда, которую JARVIS уже умеет выполнять.", "kind": "command",
     "command": "", "color": "#4a9dd5"},
    {"id": "wait", "category": "Логика", "title": "Подождать",
     "description": "Сделать паузу перед следующим блоком.", "kind": "wait",
     "seconds": 2.0, "color": "#e4b83b"},
    {"id": "notify", "category": "Логика", "title": "Текстовое уведомление",
     "description": "Показать сообщение в чате JARVIS без озвучки.", "kind": "notify",
     "message": "Шаг выполнен.", "color": "#e4b83b"},
    {"id": "if_else", "category": "Логика", "title": "Если / иначе",
     "description": "Проверить интернет, программу, файл или время и выполнить одну из двух команд.",
     "kind": "condition", "check": "internet", "value": "", "then_command": "покажи рабочий стол",
     "else_command": "открой параметры", "color": "#e4b83b"},
    {"id": "repeat", "category": "Логика", "title": "Повторить команду",
     "description": "Выполнить одну команду несколько раз (от 1 до 20).",
     "kind": "repeat", "count": 3, "command": "покажи рабочий стол", "color": "#d49a3a"},
    {"id": "app_volume", "category": "Звук", "title": "Громкость приложения",
     "description": "Установить громкость активной аудиосессии Discord, браузера, Steam и др.",
     "kind": "command", "command": "поставь громкость discord на 50 процентов", "color": "#9271dc"},
    {"id": "list_monitors", "category": "Windows", "title": "Показать мониторы",
     "description": "Получить список подключённых мониторов и разрешений.",
     "kind": "command", "command": "покажи мониторы", "color": "#3985dc"},
    {"id": "move_window_monitor", "category": "Windows", "title": "Переместить окно",
     "description": "Переместить активное окно Windows на выбранный монитор.",
     "kind": "command", "command": "перемести текущее окно на монитор 2", "color": "#3985dc"},
    {"id": "screenshot_monitor", "category": "Windows", "title": "Скриншот монитора",
     "description": "Сохранить PNG-снимок указанного монитора.",
     "kind": "command", "command": "скриншот второго монитора", "color": "#3985dc"},
    {"id": "duplicate_files", "category": "Файлы", "title": "Найти дубликаты",
     "description": "Сравнить файлы в известных пользовательских папках без удаления.",
     "kind": "command", "command": "найди дубликаты файлов", "color": "#e28b42"},
    {"id": "computer_search", "category": "Файлы", "title": "Поиск по компьютеру",
     "description": "Найти файлы по имени на доступных локальных дисках.",
     "kind": "command", "command": "найди на компьютере project", "color": "#e28b42"},
    {"id": "diagnostics", "category": "Система", "title": "Диагностика ПК",
     "description": "Сформировать отчёт о CPU, RAM, дисках, процессах и доступной NVIDIA-статистике.",
     "kind": "command", "command": "проведи диагностику компьютера", "color": "#4a9dd5"},
    {"id": "browser_save", "category": "Браузер", "title": "Сохранить сессию браузера",
     "description": "Сохранить HTTP(S)-вкладки текущего браузера JARVIS.",
     "kind": "command", "command": "сохрани текущую сессию браузера", "color": "#48a8d7"},
    {"id": "browser_restore", "category": "Браузер", "title": "Восстановить сессию",
     "description": "Открыть сохранённые HTTP(S)-вкладки; JARVIS запросит подтверждение.",
     "kind": "command", "command": "восстанови предыдущую сессию браузера", "color": "#48a8d7"},
    {"id": "reminder_repeat", "category": "Таймеры", "title": "Повторяющееся напоминание",
     "description": "Создать локальное периодическое напоминание с интервалом от минуты.",
     "kind": "command", "command": "напоминай каждые 30 минут выпить воды", "color": "#d49a3a"},
    {"id": "quiet_notifications", "category": "Windows", "title": "Тихие уведомления",
     "description": "Временно отключить системные всплывающие уведомления Windows.",
     "kind": "command", "command": "отключи уведомления на 30 минут", "color": "#3985dc"},
    {"id": "activity_stats", "category": "Система", "title": "Статистика активности",
     "description": "Показать локальную статистику приложений; сбор включается отдельно.",
     "kind": "command", "command": "покажи статистику активности", "color": "#4a9dd5"},
    {"id": "discord_inbox", "category": "Discord", "title": "Входящие Discord",
     "description": "Открыть раздел входящих Discord без чтения личной переписки JARVIS.",
     "kind": "command", "command": "покажи непрочитанные сообщения", "color": "#d77bb4"},
    {"id": "read_selection", "category": "Текст", "title": "Прочитать выделение",
     "description": "Временно недоступно: выделение не подтверждено. Для ручного предпросмотра напишите «открой обработку текста».",
     "kind": "command", "command": "прочитай выделенный текст", "color": "#4a9dd5"},
    {"id": "set_variable", "category": "Логика", "title": "Установить переменную",
     "description": "Сохранить текстовое значение для следующих блоков: {{имя}}.",
     "kind": "variable", "name": "режим", "value": "игра", "color": "#b28be8"},
    {"id": "parallel_checks", "category": "Логика", "title": "Параллельные ветви",
     "description": "Одновременно проверить состояние и открыть 2–4 независимые программы.",
     "kind": "parallel", "checks": [],
     "actions": [{"type": "open_program", "program": "Steam"},
                 {"type": "open_program", "program": "Discord"}],
     "color": "#47b9c9"},
)
LIBRARY_BY_ID = {item["id"]: item for item in ACTION_LIBRARY}


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def normalize_phrase(value: object) -> str:
    text = str(value or "").lower().replace("ё", "е")
    text = identity.current.strip(text)
    return " ".join(strip_punct(text).split()).strip(" .!?;,:-")


def new_workflow() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "id": _new_id(),
        "name": "Новая команда",
        "triggers": ["моя команда"],
        "enabled": True,
        "nodes": [],
        "edges": [],
        "groups": [],
        "continue_after_error": False,
        "created_at": int(time.time()),
        "updated_at": int(time.time()),
    }


def _clean_workflow(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    wid = str(raw.get("id", ""))[:48]
    name = str(raw.get("name", "")).strip()[:100]
    triggers = raw.get("triggers")
    nodes = raw.get("nodes")
    edges = raw.get("edges")
    if not wid or not name or not isinstance(triggers, list) or not isinstance(nodes, list) or not isinstance(edges, list):
        return None
    clean_triggers = []
    for phrase in triggers[:20]:
        if isinstance(phrase, str):
            value = " ".join(phrase.split()).strip()[:160]
            if value and normalize_phrase(value) not in {normalize_phrase(x) for x in clean_triggers}:
                clean_triggers.append(value)
    if not clean_triggers or len(nodes) > MAX_NODES or len(edges) > MAX_EDGES:
        return None
    clean_nodes = []
    seen = set()
    for item in nodes:
        if not isinstance(item, dict):
            return None
        node_id = str(item.get("id", ""))[:48]
        kind = str(item.get("kind", ""))
        if not node_id or node_id in seen or kind not in ("command", "wait", "notify", "condition", "repeat", "variable", "parallel"):
            return None
        seen.add(node_id)
        params = item.get("params")
        if not isinstance(params, dict):
            return None
        if kind == "command":
            command = str(params.get("command", "")).strip()[:500]
            if not command or "\x00" in command:
                return None
            store_as = str(params.get("store_as", "")).strip()[:32]
            if store_as and not re.fullmatch(r"[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]{0,31}", store_as):
                return None
            safe_params = {"command": command, "store_as": store_as}
        elif kind == "variable":
            name = str(params.get("name", "")).strip()[:32]
            value = str(params.get("value", ""))[:500]
            if not re.fullmatch(r"[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]{0,31}", name) or not value.strip():
                return None
            safe_params = {"name": name, "value": value}
        elif kind == "parallel":
            checks = params.get("checks", [])
            actions = params.get("actions", [])
            allowed = {"internet", "process_running", "file_exists", "time_after"}
            if not isinstance(checks, list) or not isinstance(actions, list) or not 2 <= len(checks) + len(actions) <= 4:
                return None
            clean_checks = []
            for check_item in checks:
                if not isinstance(check_item, dict):
                    return None
                check = str(check_item.get("check", ""))
                value = str(check_item.get("value", "")).strip()[:260]
                if check not in allowed or (check != "internet" and not value):
                    return None
                if check == "time_after" and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
                    return None
                clean_checks.append({"check": check, "value": value})
            clean_actions = []
            for action_item in actions:
                if not isinstance(action_item, dict) or action_item.get("type") != "open_program":
                    return None
                program = " ".join(str(action_item.get("program", "")).split()).strip()[:80]
                if (not program or re.search(r"[<>\x00/\\|;]", program)
                        or re.search(r"(?:удал|выключ|перезаг|отправ|закрой|закрыть|перемест|скопир)", program, re.I)):
                    return None
                clean_actions.append({"type": "open_program", "program": program})
            safe_params = {"checks": clean_checks, "actions": clean_actions}
        elif kind == "wait":
            try:
                seconds = float(params.get("seconds", 1))
            except (TypeError, ValueError, OverflowError):
                return None
            if not (0.1 <= seconds <= 3600):
                return None
            safe_params = {"seconds": seconds}
        elif kind == "notify":
            message = str(params.get("message", "")).strip()[:500]
            if not message:
                return None
            safe_params = {"message": message}
        elif kind == "condition":
            check = str(params.get("check", "internet"))
            value = str(params.get("value", "")).strip()[:260]
            then_command = str(params.get("then_command", "")).strip()[:500]
            else_command = str(params.get("else_command", "")).strip()[:500]
            if check not in ("internet", "process_running", "file_exists", "time_after") or not then_command:
                return None
            if check != "internet" and not value:
                return None
            if check == "time_after" and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
                return None
            safe_params = {"check": check, "value": value, "then_command": then_command,
                           "else_command": else_command}
        else:  # repeat
            try:
                count = int(params.get("count", 1))
            except (TypeError, ValueError):
                return None
            command = str(params.get("command", "")).strip()[:500]
            if not 1 <= count <= 20 or not command:
                return None
            safe_params = {"count": count, "command": command}
        try:
            x_raw, y_raw = float(item.get("x", 300)), float(item.get("y", 160))
            x = max(-5000, min(20000, x_raw)) if math.isfinite(x_raw) else 300.0
            y = max(-5000, min(20000, y_raw)) if math.isfinite(y_raw) else 160.0
        except (TypeError, ValueError):
            x, y = 300.0, 160.0
        clean_nodes.append({
            "id": node_id,
            "kind": kind,
            "title": str(item.get("title", "Действие"))[:100],
            "action_id": str(item.get("action_id", "command"))[:50],
            "params": safe_params,
            "x": x,
            "y": y,
        })
    clean_edges = []
    for item in edges:
        if not isinstance(item, dict):
            return None
        source = str(item.get("from", ""))[:48]
        target = str(item.get("to", ""))[:48]
        if not source or not target or source == target:
            return None
        clean_edges.append({"from": source, "to": target})
    try:
        created_at = int(raw.get("created_at", time.time()) or time.time())
        updated_at = int(raw.get("updated_at", time.time()) or time.time())
    except (TypeError, ValueError, OverflowError):
        created_at = updated_at = int(time.time())
    result = {
        "schema_version": SCHEMA_VERSION,
        "id": wid,
        "name": name,
        "triggers": clean_triggers,
        "enabled": bool(raw.get("enabled", True)),
        "nodes": clean_nodes,
        "edges": clean_edges,
        "groups": [],
        "continue_after_error": bool(raw.get("continue_after_error", False)),
        "created_at": max(0, created_at),
        "updated_at": max(0, updated_at),
    }
    node_id_set = {node["id"] for node in clean_nodes}
    used_group_nodes = set()
    groups = raw.get("groups", [])
    if isinstance(groups, list):
        for group in groups[:50]:
            if not isinstance(group, dict):
                continue
            group_id = str(group.get("id", ""))[:48] or _new_id()
            group_nodes = []
            for group_node_id in group.get("node_ids", []) if isinstance(group.get("node_ids"), list) else []:
                group_node_id = str(group_node_id)[:48]
                if group_node_id in node_id_set and group_node_id not in used_group_nodes and group_node_id not in group_nodes:
                    group_nodes.append(group_node_id)
            if len(group_nodes) >= 2:
                used_group_nodes.update(group_nodes)
                result["groups"].append({"id": group_id, "name": str(group.get("name", "Группа"))[:60],
                                         "node_ids": group_nodes, "color": str(group.get("color", "#3985dc"))[:16]})
    try:
        validate_graph(result)
    except ValueError:
        return None
    return result


def _parallel_program_name(value):
    """Use one program-name policy before and after variable substitution."""
    program = " ".join(str(value).split()).strip()
    if (not program or len(program) > 80 or re.search(r"[<>\x00/\\|;]", program)
            or re.search(r"(?:удал|выключ|перезаг|отправ|закрой|закрыть|перемест|скопир)", program, re.I)):
        raise ValueError("Укажите название программы без путей и специальных символов.")
    return program


def validate_graph(workflow: dict) -> list[list[str]]:
    """Validate the bounded workflow DAG and return deterministic root chains.

    Ordinary edges remain linear. Groups are visual metadata. A parallel node
    contains 2–4 read-only checks and/or app launches; arbitrary commands are forbidden.
    """
    nodes = workflow.get("nodes")
    edges = workflow.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ValueError("В схеме отсутствуют блоки или связи.")
    if not nodes:
        raise ValueError("Добавьте хотя бы один блок действия.")
    if len(nodes) > MAX_NODES or len(edges) > MAX_EDGES:
        raise ValueError("Схема слишком большая: максимум 100 блоков и 200 связей.")
    if any(not isinstance(node, dict) for node in nodes):
        raise ValueError("Каждый блок должен быть корректным объектом действия.")
    for node in nodes:
        kind = node.get("kind")
        params = node.get("params")
        if kind not in ("command", "wait", "notify", "condition", "repeat", "variable", "parallel") or not isinstance(params, dict):
            raise ValueError("В схеме есть неизвестный или неправильно настроенный блок.")
        if kind == "command":
            command = params.get("command")
            if not isinstance(command, str) or not command.strip() or len(command) > 500 or "\x00" in command:
                raise ValueError("Заполните текст команды JARVIS (до 500 символов).")
            if re.search(r"<[^<>]{1,80}>", command):
                raise ValueError("Замените текст в угловых скобках реальным значением, например названием программы или адресом сайта.")
            store_as = str(params.get("store_as", "")).strip()
            if store_as and not re.fullmatch(r"[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]{0,31}", store_as):
                raise ValueError("Имя переменной результата должно содержать до 32 букв, цифр или подчёркиваний и начинаться с буквы.")
        elif kind == "variable":
            name, value = params.get("name"), params.get("value")
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]{0,31}", name.strip()):
                raise ValueError("Укажите корректное имя переменной.")
            if not isinstance(value, str) or not value.strip() or len(value) > 500:
                raise ValueError("Значение переменной не должно быть пустым и не должно превышать 500 символов.")
        elif kind == "parallel":
            checks = params.get("checks", [])
            actions = params.get("actions", [])
            if (not isinstance(checks, list) or not isinstance(actions, list)
                    or not 2 <= len(checks) + len(actions) <= 4):
                raise ValueError("Параллельный блок должен содержать от 2 до 4 независимых проверок или запусков программ.")
            for item in checks:
                if not isinstance(item, dict) or item.get("check") not in ("internet", "process_running", "file_exists", "time_after"):
                    raise ValueError("Параллельно разрешены только проверки интернета, процесса, файла или времени.")
                value = str(item.get("value", "")).strip()
                if item.get("check") != "internet" and not value:
                    raise ValueError("Заполните параметр каждой параллельной проверки.")
                if item.get("check") == "time_after" and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
                    raise ValueError("Время в параллельном блоке укажите в формате ЧЧ:ММ.")
            for item in actions:
                if not isinstance(item, dict) or item.get("type") != "open_program":
                    raise ValueError("В параллельных действиях пока разрешён только запуск программы.")
                _parallel_program_name(item.get("program", ""))
        elif kind == "wait":
            try:
                seconds = float(params.get("seconds"))
            except (TypeError, ValueError, OverflowError):
                raise ValueError("Укажите длительность ожидания от 0,1 до 3600 секунд.")
            if not math.isfinite(seconds) or not 0.1 <= seconds <= 3600:
                raise ValueError("Длительность ожидания должна быть от 0,1 до 3600 секунд.")
        elif kind == "notify":
            message = params.get("message")
            if not isinstance(message, str) or not message.strip() or len(message) > 500:
                raise ValueError("Заполните текстовое уведомление (до 500 символов).")
        elif kind == "condition":
            check = params.get("check")
            value = params.get("value", "")
            then_command = params.get("then_command")
            else_command = params.get("else_command", "")
            if check not in ("internet", "process_running", "file_exists", "time_after"):
                raise ValueError("Выберите поддерживаемое условие: интернет, программа, файл или время.")
            if check != "internet" and (not isinstance(value, str) or not value.strip()):
                raise ValueError("Для выбранного условия укажите программу, путь или время.")
            if check == "time_after" and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(value)):
                raise ValueError("Время должно быть в формате ЧЧ:ММ, например 21:30.")
            if not isinstance(then_command, str) or not then_command.strip() or len(then_command) > 500:
                raise ValueError("Укажите команду для ветки «Если да» (до 500 символов).")
            if not isinstance(else_command, str) or len(else_command) > 500:
                raise ValueError("Команда ветки «Иначе» должна содержать не более 500 символов.")
            for branch in (then_command, else_command):
                if re.search(r"<[^<>]{1,80}>", branch):
                    raise ValueError("Замените шаблон в угловых скобках в командах условия.")
        elif kind == "repeat":
            try:
                count = int(params.get("count"))
            except (TypeError, ValueError):
                raise ValueError("Количество повторов должно быть целым числом от 1 до 20.")
            command = params.get("command")
            if not 1 <= count <= 20 or not isinstance(command, str) or not command.strip() or len(command) > 500:
                raise ValueError("Укажите команду и количество повторов от 1 до 20.")
            if re.search(r"<[^<>]{1,80}>", command):
                raise ValueError("Замените шаблон в угловых скобках в повторяемой команде.")
    ids = [str(n.get("id", "")) for n in nodes]
    if any(not x for x in ids) or len(set(ids)) != len(ids):
        raise ValueError("У каждого блока должен быть уникальный идентификатор.")
    node_ids = set(ids)
    incoming: dict[str, list[str]] = {node_id: [] for node_id in ids}
    outgoing: dict[str, list[str]] = {node_id: [] for node_id in ids}
    roots: list[str] = []
    unique = set()
    for edge in edges:
        if not isinstance(edge, dict):
            raise ValueError("Некорректная связь.")
        src, dst = str(edge.get("from", "")), str(edge.get("to", ""))
        if dst not in node_ids or (src != "trigger" and src not in node_ids):
            raise ValueError("Связь указывает на отсутствующий блок.")
        key = (src, dst)
        if key in unique:
            raise ValueError("Одна и та же связь добавлена дважды.")
        unique.add(key)
        if src == "trigger":
            roots.append(dst)
        else:
            outgoing[src].append(dst)
            incoming[dst].append(src)
    if not roots:
        raise ValueError("Соедините выход триггера со входом первого блока.")
    if len(set(roots)) != len(roots):
        raise ValueError("Триггер подключён к одному блоку несколько раз.")
    for node_id in ids:
        if len(incoming[node_id]) + (1 if node_id in roots else 0) > 1:
            raise ValueError("У блока может быть только один вход. Удалите лишнюю связь.")
        if len(outgoing[node_id]) > 1:
            raise ValueError("В этой версии у блока может быть только один выход.")
        if node_id in roots and incoming[node_id]:
            raise ValueError("Начальный блок цепочки не может иметь другого входа.")
        if node_id not in roots and not incoming[node_id]:
            raise ValueError("Все блоки должны быть связаны с триггером.")
    chains: list[list[str]] = []
    visited: set[str] = set()
    for root in roots:
        chain = []
        current = root
        local = set()
        while current:
            if current in local:
                raise ValueError("Обнаружен цикл в схеме. Уберите циклическую связь.")
            if current in visited:
                raise ValueError("Одна цепочка подключена к нескольким началам.")
            local.add(current)
            visited.add(current)
            chain.append(current)
            current = outgoing[current][0] if outgoing[current] else None
        chains.append(chain)
    if visited != node_ids:
        raise ValueError("В схеме есть несвязанные блоки или цикл.")
    return chains


# The validated graph snapshot is private; all public graph readers copy their
# results. Routing and hints use immutable indices attached to the same revision.
_EMPTY_SNAPSHOT = ((), MappingProxyType({}), ())


def _file_revision(path: Path) -> tuple[int, int, int, int, int]:
    st = path.stat()
    return st.st_mtime_ns, st.st_size, st.st_ctime_ns, st.st_dev, st.st_ino


@lru_cache(maxsize=4)
def _load_all_cached(path_text: str, modified_ns: int, file_size: int,
                     changed_ns: int, device: int, inode: int, name_key=None):
    """Parse and index workflow data once per stable on-disk revision."""
    if file_size > MAX_FILE_BYTES:
        return _EMPTY_SNAPSHOT
    path = Path(path_text)
    revision = (modified_ns, file_size, changed_ns, device, inode)
    try:
        if _file_revision(path) != revision:
            raise OSError("Workflow revision changed")
        raw = json.loads(path.read_text("utf-8"))
        if _file_revision(path) != revision:
            raise OSError("Workflow revision changed")
    except (UnicodeError, json.JSONDecodeError):
        return _EMPTY_SNAPSHOT
    if isinstance(raw, dict):
        raw = raw.get("workflows", [])
    if not isinstance(raw, list):
        return _EMPTY_SNAPSHOT
    clean = []
    routes = {}
    hints = []
    for item in raw[:MAX_WORKFLOWS]:
        parsed = _clean_workflow(item)
        if not parsed:
            continue
        index = len(clean)
        clean.append(parsed)
        if not parsed["enabled"]:
            continue
        # A repeated trigger within one graph must not count as two matches.
        # Across distinct rows (even duplicate IDs), ambiguity must reject.
        seen = set()
        for phrase in parsed["triggers"]:
            normalized = normalize_phrase(phrase)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            if normalized not in routes:
                routes[normalized] = index
                hints.append(phrase)
            else:
                routes[normalized] = None
    return tuple(clean), MappingProxyType(routes), tuple(hints)


def _snapshot():
    try:
        # The absolute spelling plus stat's volume/inode and timestamps
        # identify the target without an extra canonical-path filesystem call.
        # stat follows symlinks; a retarget changes the identity key, and the
        # cached reader still compares the complete revision before/after read.
        path = FILE.absolute()
        revision = _file_revision(path)
        if not revision[3] or not revision[4]:
            # Filesystems without a reliable volume/inode keep the legacy
            # canonical-path behavior rather than weaken cache identity.
            path = path.resolve()
            revision = _file_revision(path)
        return _load_all_cached(str(path), *revision, identity.current)
    except (OSError, RuntimeError, ValueError):
        return _EMPTY_SNAPSHOT


def load_all() -> list[dict]:
    return copy.deepcopy(list(_snapshot()[0]))


# Editor-only strict mutation API. Runtime lookup intentionally remains lenient.
_EDITOR_LOCK=threading.RLock()
_EDITOR_INVALID="Файл сценариев повреждён или содержит неподдерживаемые данные. Исходник не изменён."
_EDITOR_STALE="Сценарий изменился или удалён. Откройте его заново; черновик не перезаписан."

def _editor_file_bytes():
    try:
        st=FILE.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size>MAX_FILE_BYTES:
        raise ValueError(_EDITOR_INVALID)
    before=_file_revision(FILE)
    with FILE.open("rb") as stream:
        data=stream.read(MAX_FILE_BYTES+1)
    if len(data)>MAX_FILE_BYTES or _file_revision(FILE)!=before:
        raise ValueError(_EDITOR_INVALID)
    return data

def _unique_json_object(pairs):
    obj={}
    for key,value in pairs:
        if key in obj:raise ValueError(_EDITOR_INVALID)
        obj[key]=value
    return obj

def _reject_editor_constant(_):
    raise ValueError(_EDITOR_INVALID)

def _known_legacy_shape(raw,clean):
    """Accept missing compatible defaults, not silently discarded values/keys."""
    if isinstance(raw,dict):
        if not isinstance(clean,dict):return False
        for k,v in raw.items():
            if k=="schema_version" and k in clean:
                if type(v) is not int or not 1<=v<=SCHEMA_VERSION:return False
            elif k not in clean or not _known_legacy_shape(v,clean[k]):return False
        return True
    if isinstance(raw,list):
        return isinstance(clean,list) and len(raw)==len(clean) and all(
            _known_legacy_shape(a,b) for a,b in zip(raw,clean))
    return type(raw) is type(clean) and raw==clean or (
        type(raw) in (float,int) and type(clean) in (float,int) and raw==clean)

def _editor_token(row):
    return hashlib.sha256(json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")).hexdigest()

def _editor_read():
    raw=_editor_file_bytes()
    if raw is None:return {"schema_version":SCHEMA_VERSION,"workflows":[]},[],[],{},None
    try:
        envelope=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_json_object,
                            parse_constant=_reject_editor_constant)
        if isinstance(envelope,list):
            rows=envelope
        elif isinstance(envelope,dict) and set(envelope)<= {"schema_version","workflows"}:
            rows=envelope.get("workflows")
            version=envelope.get("schema_version",SCHEMA_VERSION)
            if type(version) is not int or not 1<=version<=SCHEMA_VERSION:raise ValueError(_EDITOR_INVALID)
        else:raise ValueError(_EDITOR_INVALID)
        if not isinstance(rows,list) or len(rows)>MAX_WORKFLOWS:raise ValueError(_EDITOR_INVALID)
        normalized=[];tokens={}
        for row in rows:
            clean=_clean_workflow(row)
            if clean is None or clean["id"] in tokens or not _known_legacy_shape(row,clean):
                raise ValueError(_EDITOR_INVALID)
            tokens[clean["id"]]=_editor_token(row)
            normalized.append(clean)
    except (UnicodeError,ValueError,TypeError,OverflowError,RecursionError) as exc:
        raise ValueError(_EDITOR_INVALID) from exc
    return envelope,rows,normalized,tokens,raw

def editor_snapshot():
    """Rows plus opaque raw-row tokens; no mutation and no runtime work."""
    with _EDITOR_LOCK:
        _,_,rows,tokens,_=_editor_read()
        return rows,tokens

def _editor_commit(envelope,rows,raw):
    if isinstance(envelope,list):payload=rows
    else:payload={**envelope,"workflows":rows}
    encoded=json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False).encode("utf-8")
    if len(encoded)>MAX_FILE_BYTES:raise ValueError(_EDITOR_INVALID)
    FILE.parent.mkdir(parents=True,exist_ok=True)
    temp=None
    try:
        with tempfile.NamedTemporaryFile("wb",dir=FILE.parent,prefix=FILE.name+".",suffix=".tmp",delete=False) as stream:
            temp=Path(stream.name);stream.write(encoded);stream.flush();os.fsync(stream.fileno())
        # Best-effort external-writer guard, not a cross-process compare-and-swap.
        if _editor_file_bytes()!=raw:raise ValueError(_EDITOR_STALE)
        os.replace(temp,FILE)
    finally:
        if temp is not None:
            try:temp.unlink(missing_ok=True)
            except OSError:pass
    _load_all_cached.cache_clear()

def save_for_editor(workflow,*,expected_token):
    """Expected token of opened row, or None for a new, absent ID."""
    with _EDITOR_LOCK:
        parsed=_clean_workflow(workflow)
        if parsed is None:
            validate_graph(workflow)
            raise ValueError("Не удалось проверить схему.")
        envelope,rows,items,tokens,raw=_editor_read()
        wid=parsed["id"]
        if tokens.get(wid)!=expected_token:raise ValueError(_EDITOR_STALE)
        if any(item["id"]!=wid and any(normalize_phrase(a)==normalize_phrase(b)
            for a in item["triggers"] for b in parsed["triggers"]) for item in items):
            raise ValueError("Такая триггерная фраза уже используется другим своим сценарием.")
        if wid in tokens:
            updated=[parsed if item["id"]==wid else row for item,row in zip(items,rows)]
        else:
            if len(rows)>=MAX_WORKFLOWS:raise ValueError("Достигнут лимит сценариев.")
            updated=rows+[parsed]
        _editor_commit(envelope,updated,raw)
        return parsed

def delete_for_editor(workflow_id,*,expected_token):
    """Delete exactly the raw row that was presented for confirmation."""
    with _EDITOR_LOCK:
        envelope,rows,items,tokens,raw=_editor_read()
        if expected_token is None or tokens.get(workflow_id)!=expected_token:
            raise ValueError(_EDITOR_STALE)
        updated=[row for item,row in zip(items,rows) if item["id"]!=workflow_id]
        _editor_commit(envelope,updated,raw)
        return True

def set_enabled_for_editor(workflow_id,enabled,*,expected_token):
    """Set only the displayed row's enabled state; stale tokens fail closed."""
    with _EDITOR_LOCK:
        envelope,rows,items,tokens,raw=_editor_read()
        if expected_token is None or tokens.get(workflow_id)!=expected_token:
            raise ValueError(_EDITOR_STALE)
        updated=[]
        for item,row in zip(items,rows):
            if item["id"]==workflow_id:
                row={**row,"enabled":bool(enabled),"updated_at":int(time.time())}
            updated.append(row)
        _editor_commit(envelope,updated,raw)
        return True


def save(workflow: dict) -> dict:
    """Legacy save uses the guarded file writer; validation semantics unchanged."""
    with _EDITOR_LOCK:
        parsed=_clean_workflow(workflow)
        if parsed is None:
            validate_graph(workflow)
            raise ValueError("Не удалось проверить схему.")
        _,_,_,tokens,_=_editor_read()
        return save_for_editor(parsed,expected_token=tokens.get(parsed["id"]))


def delete(workflow_id: str) -> bool:
    """Legacy deletion keeps the historical missing-ID result and I/O errors."""
    with _EDITOR_LOCK:
        try:
            _,_,_,tokens,_=_editor_read()
            if workflow_id not in tokens:return False
            return delete_for_editor(workflow_id,expected_token=tokens[workflow_id])
        except ValueError as exc:
            raise OSError(str(exc)) from exc


def set_enabled(workflow_id: str, enabled: bool) -> bool:
    """Change only the chosen fields rather than normalize all persisted rows."""
    with _EDITOR_LOCK:
        try:
            envelope,rows,items,tokens,raw=_editor_read()
            if workflow_id not in tokens:return False
            updated=[]
            for item,row in zip(items,rows):
                if item["id"]==workflow_id:
                    row={**row,"enabled":bool(enabled),"updated_at":int(time.time())}
                updated.append(row)
            _editor_commit(envelope,updated,raw)
            return True
        except ValueError as exc:
            raise OSError(str(exc)) from exc


def trigger_conflicts(phrases: list[str], exclude_id: str | None = None) -> tuple[list[str], list[str]]:
    """Return (custom conflicts, possible built-in conflicts)."""
    existing = []
    for item in load_all():
        if item["id"] != exclude_id:
            existing.extend(item["triggers"])
    # The legacy one-line macro editor remains supported. Avoid trigger
    # collisions between the old and visual builders as well.
    try:
        from . import custom
        for item in custom.load():
            existing.extend(item.get("phrases", []))
    except Exception:
        pass
    custom_conflicts = []
    builtin_conflicts = []
    for phrase in phrases:
        normalized = normalize_phrase(phrase)
        if not normalized:
            continue
        if any(normalized == normalize_phrase(value) for value in existing):
            custom_conflicts.append(phrase)
            continue
        try:
            from . import commands
            value = normalized
            if commands.intent(value) or commands.priority(value) or commands.explain(value) or commands.question(value):
                builtin_conflicts.append(phrase)
        except Exception:
            # Conservative UI: if parser introspection fails, don't block creation.
            pass
    return custom_conflicts, builtin_conflicts


def find_trigger(text: str) -> dict | None:
    normalized = normalize_phrase(text)
    if not normalized:
        return None
    graphs, routes, _ = _snapshot()
    index = routes.get(normalized)
    return copy.deepcopy(graphs[index]) if index is not None else None


def recognition_hints(max_phrases: int = 24, max_chars: int = 420) -> list[str]:
    """Return ordered, unique enabled phrases without copying graph contents."""
    result = []
    limit = max(0, int(max_phrases))
    budget = max(0, int(max_chars))
    for phrase in _snapshot()[2]:
        if len(result) >= limit:
            break
        additional = len(phrase) + (2 if result else 0)
        if additional > budget:
            break
        result.append(phrase)
        budget -= additional
    return result


def evaluate_condition(check: str, value: str = "") -> bool:
    """Evaluate one read-only condition. Unknown/failed checks are false."""
    try:
        if check == "internet":
            request = urllib.request.Request("https://www.msftconnecttest.com/connecttest.txt",
                                             headers={"User-Agent": "JARVIS/1.0"})
            with urllib.request.urlopen(request, timeout=3) as response:
                return 200 <= int(response.status) < 400
        if check == "process_running":
            wanted = Path(str(value).strip().strip('"')).name.lower()
            if wanted.endswith(".exe"):
                wanted = wanted[:-4]
            if not wanted:
                return False
            try:
                import psutil
                for process in psutil.process_iter(["name"]):
                    try:
                        name = str(process.info.get("name") or "").lower()
                        if Path(name).stem == wanted or wanted in Path(name).stem:
                            return True
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                return False
            except ImportError:
                return False
        if check == "file_exists":
            return Path(str(value).strip().strip('"')).expanduser().exists()
        if check == "time_after":
            target = _dt.datetime.strptime(str(value), "%H:%M").time()
            return _dt.datetime.now().time() >= target
    except Exception:
        return False
    return False


class ExecutionResult:
    def __init__(self, ok: bool, message: str, *, paused=False, cancelled=False, failed_node=None,
                 errors=None, variables=None, checkpoint=None, resume_rejected=False, resume_blocked=False):
        self.ok = bool(ok)
        self.message = str(message)
        self.paused = bool(paused)
        self.cancelled = bool(cancelled)
        self.failed_node = failed_node
        self.errors = list(errors or [])
        self.variables = dict(variables or {})
        self.checkpoint = copy.deepcopy(checkpoint) if checkpoint else None
        self.resume_rejected = bool(resume_rejected)
        self.resume_blocked = bool(resume_blocked)


def _interpolate(text: str, variables: dict[str, str]) -> str:
    pattern = re.compile(r"\{\{([A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]{0,31})\}\}")
    def replace(match):
        name = match.group(1)
        if name not in variables:
            raise ValueError(f"Переменная «{name}» ещё не задана.")
        return str(variables[name])[:500]
    return pattern.sub(replace, str(text))


def _workflow_signature(workflow: dict) -> str:
    """Fingerprint executable graph, excluding editor timestamps and window geometry."""
    nodes = []
    for node in workflow.get("nodes", []):
        if isinstance(node, dict):
            nodes.append({"id": str(node.get("id", "")), "kind": node.get("kind"),
                          "params": node.get("params", {})})
    nodes.sort(key=lambda item: item["id"])
    edges = sorted(({"from": str(edge.get("from", "")), "to": str(edge.get("to", ""))}
                    for edge in workflow.get("edges", []) if isinstance(edge, dict)),
                   key=lambda item: (item["from"], item["to"]))
    payload = {
        "id": str(workflow.get("id", "")),
        "nodes": nodes,
        "edges": edges,
        "continue_after_error": bool(workflow.get("continue_after_error", False)),
    }
    # validate_graph preserves trigger-edge insertion order between root
    # chains. Non-root edge order and editor positions remain irrelevant.
    # Include order only where it matters: old single-root signatures stay
    # compatible; old multi-root signatures cannot attest execution order.
    roots = [str(edge.get("to", "")) for edge in workflow.get("edges", [])
             if isinstance(edge, dict) and str(edge.get("from", "")) == "trigger"]
    if len(roots) > 1:
        payload["root_order"] = roots
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _checkpoint_completed_ids(workflow, state):
    """A corrupt completion list must not skip or replay workflow steps."""
    values = state.get("completed_node_ids", [])
    known = {node["id"] for node in workflow.get("nodes", [])}
    if (not isinstance(values, list) or len(values) > MAX_NODES
            or any(type(value) is not str or value not in known for value in values)
            or len(set(values)) != len(values)):
        raise ValueError("Invalid completed node IDs.")
    # A generated checkpoint never marks its failed/pending step complete.
    if state.get("failed_node_id") in values:
        raise ValueError("Failed node marked completed.")
    return list(values)


def _parallel_progress(workflow, state, *, legacy=False):
    """Validate internal progress separately from user-visible variables."""
    completed = set(_checkpoint_completed_ids(workflow, state))
    parallel = {node["id"]: len(node["params"].get("checks", [])) + len(node["params"].get("actions", []))
                for node in workflow.get("nodes", []) if node.get("kind") == "parallel"}
    if legacy:
        # v2 stored flags in the same namespace as arbitrary user variables;
        # even an absent flag may have been truncated by the old variable cap.
        # Only a checkpoint with no unfinished parallel node is safe to migrate.
        if any(node_id not in completed for node_id in parallel):
            raise ValueError("Legacy parallel checkpoint cannot be resumed safely.")
        return {}
    raw = state.get("parallel_progress")
    if not isinstance(raw, dict) or len(raw) > MAX_NODES:
        raise ValueError("Invalid parallel checkpoint.")
    result = {}
    for node_id, flags in raw.items():
        if (node_id not in parallel or node_id in completed or not isinstance(flags, list)
                or len(flags) != parallel[node_id] or any(type(flag) is not bool for flag in flags)):
            raise ValueError("Invalid parallel checkpoint.")
        result[node_id] = list(flags)
    return result


def save_run_checkpoint(workflow: dict, checkpoint: dict | None) -> None:
    """Persist a small, version-bound resume checkpoint; no command text is stored."""
    path = data_path("workflow_run_checkpoint.json")
    if not checkpoint:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return
    if "workflow_signature" in checkpoint and checkpoint["workflow_signature"] != _workflow_signature(workflow):
        return
    try:
        completed = _checkpoint_completed_ids(workflow, checkpoint)
        progress = _parallel_progress(workflow, checkpoint, legacy="parallel_progress" not in checkpoint)
    except (ValueError, TypeError, KeyError):
        return
    safe = {
        "schema_version": 3,
        "parallel_progress": progress,
        "resume_blocked": bool(checkpoint.get("resume_blocked", False)),
        "workflow_id": str(workflow.get("id", ""))[:48],
        "workflow_signature": _workflow_signature(workflow),
        "completed_node_ids": completed,
        "failed_node_id": str(checkpoint.get("failed_node_id", ""))[:48],
        "variables": {str(k)[:32]: str(v)[:500] for k, v in list((checkpoint.get("variables") or {}).items())[:50]
                      if re.fullmatch(r"[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]{0,31}", str(k))},
        "saved_at": int(time.time()),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(safe, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)
    except OSError:
        pass


def load_run_checkpoint(workflow: dict) -> dict | None:
    path = data_path("workflow_run_checkpoint.json")
    try:
        raw = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if (not isinstance(raw, dict) or raw.get("schema_version") not in (2, 3)
            or raw.get("workflow_id") != workflow.get("id")
            or raw.get("workflow_signature") != _workflow_signature(workflow)
            or raw.get("resume_blocked", False) is not False):
        return None
    ids = {node.get("id") for node in workflow.get("nodes", [])}
    try:
        completed = _checkpoint_completed_ids(workflow, raw)
    except (ValueError, TypeError, KeyError):
        return None
    failed = str(raw.get("failed_node_id", ""))
    if failed and failed not in ids:
        failed = ""
    if not completed and not failed:
        return None
    raw_variables = raw.get("variables") if isinstance(raw.get("variables"), dict) else {}
    variables = {str(k)[:32]: str(v)[:500] for k, v in list(raw_variables.items())[:50]
                 if re.fullmatch(r"[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]{0,31}", str(k))}
    state = {"completed_node_ids": completed, "failed_node_id": failed, "variables": variables,
             "workflow_signature": raw["workflow_signature"]}
    if raw["schema_version"] == 3:
        state["parallel_progress"] = raw.get("parallel_progress")
    try:
        state["parallel_progress"] = _parallel_progress(workflow, state, legacy=raw["schema_version"] == 2)
    except (ValueError, TypeError, KeyError):
        return None
    return state


def resume_checkpoint_matches(workflow: dict, expected: dict | None) -> bool:
    """Revalidate the exact confirmed resume state against current strict storage."""
    if not isinstance(expected, dict) or not expected:
        return False
    try:
        with _EDITOR_LOCK:
            rows, _ = editor_snapshot()
            stored = next((row for row in rows if row["id"] == workflow["id"]), None)
            if stored is None or _workflow_signature(stored) != _workflow_signature(workflow):
                return False
            return load_run_checkpoint(stored) == expected
    except (OSError, ValueError, TypeError, KeyError):
        return False


def execute(workflow: dict, command_runner: Callable[[str], Any], *,
            stop_event: threading.Event | None = None,
            status_callback: Callable[[str, str], None] | None = None,
            notify_callback: Callable[[str], None] | None = None,
            pending_check: Callable[[], bool] | None = None,
            resume_state: dict | None = None,
            parallel_action_runner: Callable[[str], Any] | None = None,
            parallel_prepare: Callable[[], Any] | None = None) -> ExecutionResult:
    """Run bounded chains, variables, checkpoints and safe parallel branches without eval/shell code."""
    stop_event = stop_event or threading.Event()
    try:
        chains = validate_graph(workflow)
    except ValueError as exc:
        return ExecutionResult(False, str(exc), resume_rejected=resume_state is not None)
    signature = _workflow_signature(workflow)
    if resume_state is not None and (not isinstance(resume_state, dict)
            or resume_state.get("resume_blocked", False) is not False
            or ("workflow_signature" in resume_state and resume_state["workflow_signature"] != signature)
            or ("workflow_signature" not in resume_state and
                any(resume_state.get(key) for key in ("completed_node_ids", "failed_node_id", "parallel_progress")))):
        return ExecutionResult(False, "\u0422\u043e\u0447\u043a\u0430 \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u044f \u043d\u0435 \u0441\u043e\u043e\u0442\u0432\u0435\u0442\u0441\u0442\u0432\u0443\u0435\u0442 \u0442\u0435\u043a\u0443\u0449\u0435\u0439 \u0441\u0445\u0435\u043c\u0435 \u0438\u043b\u0438 \u043d\u0435\u0431\u0435\u0437\u043e\u043f\u0430\u0441\u043d\u0430. \u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u0435 \u043e\u0442\u043c\u0435\u043d\u0435\u043d\u043e.", resume_rejected=True)
    by_id = {node["id"]: node for node in workflow["nodes"]}
    try:
        completed_ids_order = _checkpoint_completed_ids(workflow, resume_state) if isinstance(resume_state, dict) else []
    except (ValueError, TypeError, KeyError):
        return ExecutionResult(False, "Недостоверный список завершённых шагов. Продолжение отменено.", resume_rejected=True)
    completed_ids = set(completed_ids_order)
    raw_variables = resume_state.get("variables", {}) if isinstance(resume_state, dict) else {}
    variables: dict[str, str] = {str(k): str(v)[:500] for k, v in list(raw_variables.items())[:50]
                                 if re.fullmatch(r"[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_]{0,31}", str(k))} if isinstance(raw_variables, dict) else {}
    try:
        if isinstance(resume_state, dict) and "parallel_progress" in resume_state:
            parallel_progress = _parallel_progress(workflow, {**resume_state, "completed_node_ids": completed_ids_order})
        elif isinstance(resume_state, dict) and (completed_ids_order or resume_state.get("failed_node_id")
                or any(f"parallel_{node_id[:20]}" in variables for node_id, node in by_id.items()
                       if node["kind"] == "parallel")):
            parallel_progress = _parallel_progress(workflow, {"completed_node_ids": completed_ids_order}, legacy=True)
        else:
            parallel_progress = {}
    except (ValueError, TypeError, KeyError):
        return ExecutionResult(False, "\u0422\u043e\u0447\u043a\u0430 \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u044f \u043f\u0430\u0440\u0430\u043b\u043b\u0435\u043b\u044c\u043d\u044b\u0445 \u0432\u0435\u0442\u0432\u0435\u0439 \u043d\u0435\u0434\u043e\u0441\u0442\u043e\u0432\u0435\u0440\u043d\u0430. \u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u0435 \u043e\u0442\u043c\u0435\u043d\u0435\u043d\u043e.", resume_rejected=True)
    errors = []
    total = sum(len(chain) for chain in chains)
    completed = len(completed_ids)

    def checkpoint(failed_node_id="", *, blocked=False):
        state = {"completed_node_ids": list(dict.fromkeys(completed_ids_order)),
                 "failed_node_id": str(failed_node_id or ""),
                 "variables": dict(variables), "parallel_progress": copy.deepcopy(parallel_progress),
                 "workflow_signature": signature}
        if blocked:
            state["resume_blocked"] = True
        return state

    def fail_or_continue(node_id, result: ExecutionResult):
        if status_callback:
            status_callback(node_id, "cancelled" if result.cancelled else "paused" if result.paused else "error")
        if result.paused or result.cancelled or result.resume_blocked or not workflow.get("continue_after_error", False):
            result.checkpoint = checkpoint(node_id, blocked=result.resume_blocked)
            result.variables = dict(variables)
            result.errors = list(errors) + ([result.message] if not (result.paused or result.cancelled) else [])
            return result
        errors.append(result.message)
        return None

    def run_command(node, command_text):
        attempted = False
        try:
            rendered = _interpolate(command_text, variables)
            if stop_event.is_set():
                return ExecutionResult(False, "Выполнение сценария остановлено.", cancelled=True, failed_node=node["id"]), ""
            attempted = True
            result = command_runner(rendered)
        except Exception as exc:
            result = False
            failure = f"{type(exc).__name__}: {exc}"
        else:
            failure = "Команда JARVIS не выполнилась."
        try:
            is_pending = bool(pending_check and pending_check())
        except Exception:
            # A callback may already have acted, but confirmation status
            # cannot be determined. No continuation may repeat that action.
            return ExecutionResult(False, "\u0421\u0442\u0430\u0442\u0443\u0441 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f \u043d\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u0435\u043d. \u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u0435 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e.", cancelled=stop_event.is_set(), failed_node=node["id"], resume_blocked=attempted), ""
        if stop_event.is_set() and (not result or is_pending):
            # A stopped callback without definitive success may already have
            # acted. Never offer automatic continuation at this same step.
            if attempted:
                return ExecutionResult(False, "\u0414\u0435\u0439\u0441\u0442\u0432\u0438\u0435 \u043f\u0440\u0435\u0440\u0432\u0430\u043d\u043e; \u0435\u0433\u043e \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442 \u043d\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u0435\u043d. \u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u0435 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e.", cancelled=True, failed_node=node["id"], resume_blocked=True), ""
            return ExecutionResult(False, "Выполнение сценария остановлено.", cancelled=True, failed_node=node["id"]), ""
        if is_pending:
            return ExecutionResult(False,
                "Сценарий приостановлен: встроенная команда запросила подтверждение. "
                "Подтвердите её обычным ответом «да» или отмените. После подтверждения "
                "можно продолжить с неудачного шага кнопкой «Продолжить»; если схема была изменена, понадобится новый запуск с первого шага.", paused=True, failed_node=node["id"]), ""
        if not result:
            detail = str(result) if isinstance(result, str) and result else failure
            return ExecutionResult(False, f"Шаг «{node.get('title', 'Команда')}» не выполнен: {detail}", failed_node=node["id"]), ""
        output = str(result)[:500] if not isinstance(result, bool) else ("Успешно" if result else "")
        return None, output

    for chain in chains:
        for node_id in chain:
            if node_id in completed_ids:
                continue
            if stop_event.is_set():
                return ExecutionResult(False, "Выполнение сценария остановлено.", cancelled=True,
                                       variables=variables, checkpoint=checkpoint())
            node = by_id[node_id]
            if status_callback:
                status_callback(node_id, "running")
            kind, params = node["kind"], node["params"]
            failure = None
            if kind == "command":
                failure, output = run_command(node, params["command"])
                if not failure:
                    variables["last"] = output
                    # Match validate_graph and saved-graph normalization;
                    # a directly tested draft must behave like a saved one.
                    store_as = str(params.get("store_as", "")).strip()
                    if store_as:
                        variables[store_as] = output
            elif kind == "wait":
                duration = float(params["seconds"])
                if stop_event.wait(duration):
                    failure = ExecutionResult(False, "Выполнение сценария остановлено во время ожидания.", cancelled=True, failed_node=node_id)
            elif kind == "notify":
                try:
                    text = _interpolate(params["message"], variables)
                except ValueError as exc:
                    failure = ExecutionResult(False, str(exc), failed_node=node_id)
                else:
                    if notify_callback:
                        notify_callback(text)
            elif kind == "variable":
                try:
                    name = params["name"].strip()
                    variables[name] = _interpolate(params["value"], variables)[:500]
                    variables["last"] = variables[name]
                except ValueError as exc:
                    failure = ExecutionResult(False, str(exc), failed_node=node_id)
            elif kind == "parallel":
                checks = params.get("checks", [])
                actions = params.get("actions", [])
                tasks = [("check", item) for item in checks] + [("action", item) for item in actions]
                # Persist successful sub-branches so a failed workflow can resume
                # without reopening apps/checking branches that already succeeded.
                branch_done = list(parallel_progress.get(node_id, [False] * len(tasks)))
                results = list(branch_done)
                uncertain_actions = set()
                try:
                    pending_indexes = [i for i, done in enumerate(branch_done) if not done]
                    has_actions = any(tasks[i][0] == "action" for i in pending_indexes)
                    if has_actions and parallel_action_runner is None:
                        failure = ExecutionResult(False, "Параллельный запуск программ недоступен в этом режиме.", failed_node=node_id)
                    else:
                        # Preflight every pending input before *any* check,
                        # launch or catalog preparation. A missing variable in
                        # a later branch must never partially dispatch an earlier one.
                        prepared = {}
                        if not stop_event.is_set():
                            for idx in pending_indexes:
                                task_kind, item = tasks[idx]
                                if task_kind == "check":
                                    prepared[idx] = (evaluate_condition, (item["check"], item.get("value", "")))
                                else:
                                    program = _parallel_program_name(_interpolate(item["program"], variables))
                                    prepared[idx] = (parallel_action_runner, (program,))
                        if (not stop_event.is_set() and has_actions and parallel_prepare is not None
                                and not any(branch_done[i] for i, task in enumerate(tasks) if task[0] == "action")):
                            parallel_prepare()
                        if stop_event.is_set():
                            failure = ExecutionResult(False, "Параллельные ветви остановлены до запуска.", cancelled=True, failed_node=node_id)
                            pending_indexes = []
                        futures_by_index = {}
                        observed = set()
                        branch_errors = []
                        parallel_abort = threading.Event()
                        attempted_indexes = set()

                        def invoke(idx, callback, args):
                            if stop_event.is_set() or parallel_abort.is_set():
                                return False
                            attempted_indexes.add(idx)
                            # An abort racing the marker still prevents dispatch.
                            if stop_event.is_set() or parallel_abort.is_set():
                                return False
                            return callback(*args)

                        def collect_one(idx, future):
                            if idx in observed:
                                return
                            observed.add(idx)
                            try:
                                value = bool(future.result(timeout=0))
                                results[idx] = value
                                branch_done[idx] = value
                                if not value:
                                    branch_errors.append("not_ok")
                            except Exception as exc:
                                branch_errors.append(type(exc).__name__)
                                if tasks[idx][0] == "action":
                                    uncertain_actions.add(idx)

                        def retire_unfinished():
                            # A queued future cancelled successfully never acted.
                            # A false cancellation can mean a callback is already
                            # running; recheck for a definitive result, otherwise
                            # a mutating action is unsafe to replay or continue past.
                            parallel_abort.set()
                            for idx, future in futures_by_index.items():
                                if idx in observed:
                                    continue
                                if future.done():
                                    collect_one(idx, future)
                                elif future.cancel():
                                    observed.add(idx)
                                elif future.done():
                                    collect_one(idx, future)
                                elif tasks[idx][0] == "action":
                                    uncertain_actions.add(idx)

                        executor = ThreadPoolExecutor(max_workers=min(4, max(1, len(pending_indexes))),
                                                      thread_name_prefix="JARVIS-parallel")
                        try:
                            for idx in pending_indexes:
                                if stop_event.is_set():
                                    break
                                callback, args = prepared[idx]
                                future = executor.submit(invoke, idx, callback, args)
                                futures_by_index[idx] = future
                            future_indexes = {future: idx for idx, future in futures_by_index.items()}
                            pending = set(future_indexes)
                            deadline = time.monotonic() + 12.0
                            def collect_done(done):
                                for future in done:
                                    collect_one(future_indexes[future], future)
                            while pending and time.monotonic() < deadline and not stop_event.is_set():
                                done, pending = wait_futures(pending, timeout=0.08, return_when=FIRST_COMPLETED)
                                collect_done(done)
                            # A stop can arrive immediately after a successful
                            # branch. Record only already-confirmed completed
                            # futures without waiting for running ones.
                            ready = {future for future in pending if future.done()}
                            collect_done(ready)
                            pending.difference_update(ready)
                            if pending:
                                retire_unfinished()
                            if any(branch_done):
                                parallel_progress[node_id] = list(branch_done)
                            if uncertain_actions:
                                failure = ExecutionResult(False, "Результат запущенной параллельной ветви не подтверждён. Продолжение отключено, чтобы не повторять действие. Проверьте его результат вручную.", cancelled=stop_event.is_set(), failed_node=node_id, resume_blocked=True)
                            elif stop_event.is_set():
                                failure = ExecutionResult(False, "Параллельные ветви остановлены.", cancelled=True, failed_node=node_id)
                            elif failure is not None:
                                pass
                            else:
                                result_labels = []
                                for idx in range(len(tasks)):
                                    if branch_done[idx] and idx not in future_indexes.values():
                                        result_labels.append("уже выполнено")
                                    elif branch_done[idx]:
                                        result_labels.append("готово")
                                    elif idx in future_indexes.values() and futures_by_index[idx].done():
                                        result_labels.append("готово" if results[idx] else "не выполнено")
                                    elif pending:
                                        result_labels.append("тайм-аут")
                                    else:
                                        result_labels.append("ошибка")
                                # Keep progress from successful branches in the checkpoint.
                                parallel_progress[node_id] = list(branch_done)
                                if pending:
                                    failure = ExecutionResult(False, "Одна из параллельных ветвей превысила лимит 12 секунд.", failed_node=node_id)
                                elif branch_errors or not all(results):
                                    failure = ExecutionResult(False, "Не все параллельные ветви выполнились: " + ", ".join(result_labels), failed_node=node_id)
                                else:
                                    parallel_progress.pop(node_id, None)
                                    variables["parallel_all"] = "true"
                                    variables["parallel_results"] = ", ".join(result_labels)
                                    if notify_callback:
                                        notify_callback("Параллельные ветви завершены: " + variables["parallel_results"])
                        except Exception:
                            # Submission can fail after earlier workers started.
                            retire_unfinished()
                            # submit() may enqueue/start a work item before
                            # failing to return its future. Only an entered
                            # mutating wrapper without a tracked result is unsafe.
                            uncertain_actions.update(idx for idx in attempted_indexes.copy()
                                                     if idx not in futures_by_index and tasks[idx][0] == "action")
                            raise
                        finally:
                            # Do not let a slow branch hold the entire workflow after the deadline.
                            executor.shutdown(wait=False, cancel_futures=True)
                except Exception as exc:
                    parallel_progress[node_id] = list(branch_done)
                    if uncertain_actions:
                        failure = ExecutionResult(False, "Результат запущенной параллельной ветви не подтверждён. Продолжение отключено, чтобы не повторять действие. Проверьте его результат вручную.", cancelled=stop_event.is_set(), failed_node=node_id, resume_blocked=True)
                    else:
                        failure = ExecutionResult(False, f"Ошибка параллельного выполнения: {type(exc).__name__}: {exc}", failed_node=node_id)
            elif kind == "condition":
                passed = evaluate_condition(params["check"], params.get("value", ""))
                branch_command = params["then_command"] if passed else params.get("else_command", "")
                if branch_command:
                    failure, output = run_command(node, branch_command)
                    if not failure:
                        variables["last"] = output
                if not failure and notify_callback:
                    notify_callback("Условие выполнено: ветка «Если да»." if passed else "Условие не выполнено: ветка «Иначе»." if params.get("else_command") else "Условие не выполнено; ветка «Иначе» пропущена.")
            elif kind == "repeat":
                count = int(params["count"])
                for iteration in range(count):
                    if stop_event.is_set():
                        failure = ExecutionResult(False, "Повторение остановлено пользователем.", cancelled=True, failed_node=node_id, resume_blocked=iteration > 0)
                        break
                    failure, output = run_command(node, params["command"])
                    if failure:
                        # The current checkpoint tracks whole nodes, not iterations.
                        # Any prior successful repeat cannot be replayed safely.
                        if iteration > 0:
                            failure.resume_blocked = True
                        break
                    variables["last"] = output
                    if notify_callback:
                        notify_callback(f"Повторение {iteration+1} из {count} выполнено.")
                if failure and failure.resume_blocked:
                    failure.message = "\u041f\u043e\u0432\u0442\u043e\u0440 \u043f\u0440\u0435\u0440\u0432\u0430\u043d; \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u0435 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e, \u0447\u0442\u043e\u0431\u044b \u043d\u0435 \u043f\u043e\u0432\u0442\u043e\u0440\u044f\u0442\u044c \u0443\u0436\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u0435\u043d\u043d\u044b\u0435 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u044f."
            if failure:
                handled = fail_or_continue(node_id, failure)
                if handled is not None:
                    return handled
                # Explicit continue-after-error policy: mark the node as failed and move on.
                if status_callback:
                    status_callback(node_id, "error")
                continue
            completed += 1
            completed_ids.add(node_id)
            completed_ids_order.append(node_id)
            if status_callback:
                status_callback(node_id, "done")
    if errors:
        failed_node = next((node_id for chain in chains for node_id in chain if node_id not in completed_ids), "")
        return ExecutionResult(False, f"Сценарий «{workflow['name']}» завершён с ошибками ({len(errors)}). Успешно: {completed} из {total} блоков.",
                               errors=errors, variables=variables, checkpoint=checkpoint(failed_node))
    return ExecutionResult(True, f"Сценарий «{workflow['name']}» выполнен: {completed} из {total} блоков.",
                           variables=variables, checkpoint=None)

