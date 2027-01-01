"""Read-only Windows/OS diagnostics built on psutil and native providers."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path



_CORE_RUNTIME = None
_RECOGNITION_PROVIDER = None

def set_recognition_provider(provider) -> None:
    """Attach a lazy provider for the currently active ASR backend."""
    global _RECOGNITION_PROVIDER
    _RECOGNITION_PROVIDER = provider

def set_core_runtime(runtime) -> None:
    """Attach the shared Core instance for the diagnostics screen."""
    global _CORE_RUNTIME
    _CORE_RUNTIME = runtime


def core_report() -> str:
    """Read-only health and action-registration report for JARVIS Core."""
    lines = ["JARVIS Core:"]
    runtime = _CORE_RUNTIME
    if runtime is None:
        lines.append("• Core: не инициализирован")
        return "\n".join(lines)
    try:
        health = runtime.health()
        lines.append(f"• Состояние: {health.get('status', 'unknown')}")
        lines.append(f"• База данных: {'доступна' if health.get('database') else 'ошибка'}")
        lines.append(f"• Версия схемы: {health.get('schema_version')}")
        lines.append("• Сервисы: " + ", ".join(health.get("services", [])))
        lines.append("• Модули: " + (", ".join(health.get("modules", [])) or "не зарегистрированы"))
        actions = runtime.services.get("actions").list()
        lines.append(f"• Зарегистрировано действий: {len(actions)}")
        for action in actions[:16]:
            lines.append(f"  - {action.id}: {action.title} [{action.risk}] / {action.source}")
    except Exception as exc:
        lines.append(f"• Проверка Core завершилась ошибкой: {type(exc).__name__}: {str(exc)[:180]}")
    return "\n".join(lines)

def _psutil():
    try:
        import psutil
        return psutil
    except Exception as exc:
        raise RuntimeError("Для диагностики не установлен psutil. Переустановите компоненты JARVIS.") from exc


def process_report(limit: int = 12) -> str:
    psutil = _psutil()
    processes = []
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            info = proc.info
            processes.append((str(info.get("name") or "?"), int(info.get("pid") or 0),
                              int(getattr(info.get("memory_info"), "rss", 0))))
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    processes.sort(key=lambda row: row[2], reverse=True)
    lines = [f"Запущенных процессов: {len(processes)}. Топ по оперативной памяти:"]
    for name, pid, mem in processes[:max(1, min(limit, 20))]:
        lines.append(f"• {name} (PID {pid}) — {mem / (1024**2):.0f} МБ")
    return "\n".join(lines)


def snapshot() -> dict:
    psutil = _psutil()
    cpu = psutil.cpu_percent(interval=0.35)
    memory = psutil.virtual_memory()
    disks = []
    for part in psutil.disk_partitions(all=False):
        if os.name == "nt" and "cdrom" in (part.opts or "").lower():
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
            disks.append({"mount": part.mountpoint, "used": usage.percent,
                          "free": usage.free, "total": usage.total})
        except (PermissionError, OSError):
            continue
    battery = None
    try:
        info = psutil.sensors_battery()
        if info:
            battery = {"percent": round(info.percent), "plugged": bool(info.power_plugged)}
    except Exception:
        pass
    return {"cpu": round(cpu), "ram": round(memory.percent), "ram_used": memory.used,
            "ram_total": memory.total, "disks": disks, "battery": battery,
            "processes": len(psutil.pids())}


def _gpu_info() -> str | None:
    if os.name != "nt":
        return None
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total",
                                 "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                timeout=4, creationflags=creationflags, check=False)
        if result.returncode != 0 or not result.stdout.strip():
            return None
        return result.stdout.strip().splitlines()[0][:240]
    except (OSError, subprocess.TimeoutExpired):
        return None


def _physical_disks() -> str | None:
    if os.name != "nt":
        return None
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    script = "Get-PhysicalDisk | Select-Object FriendlyName,MediaType,HealthStatus,OperationalStatus,Size | ConvertTo-Json -Compress"
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, timeout=8, creationflags=creationflags, check=False)
        if result.returncode != 0 or not result.stdout.strip():
            return None
        import json
        rows = json.loads(result.stdout)
        if isinstance(rows, dict):
            rows = [rows]
        return "; ".join(f"{row.get('FriendlyName','Disk')}: {row.get('HealthStatus','?')}/{row.get('OperationalStatus','?')}"
                         for row in rows[:8] if isinstance(row, dict)) or None
    except Exception:
        return None


def autostart_entries() -> list[str]:
    if os.name != "nt":
        raise RuntimeError("Список автозагрузки доступен только в Windows.")
    import winreg
    paths = [r"Software\Microsoft\Windows\CurrentVersion\Run",
             r"Software\Microsoft\Windows\CurrentVersion\RunOnce"]
    result = []
    for hive, label in ((winreg.HKEY_CURRENT_USER, "Пользователь"), (winreg.HKEY_LOCAL_MACHINE, "Компьютер")):
        for path in paths:
            try:
                with winreg.OpenKey(hive, path, 0, winreg.KEY_READ) as key:
                    index = 0
                    while True:
                        try:
                            name, value, _kind = winreg.EnumValue(key, index)
                        except OSError:
                            break
                        result.append(f"{label}: {name} — {str(value)[:180]}")
                        index += 1
            except OSError:
                continue
    return result


def full_report() -> str:
    state = snapshot()
    lines = ["Диагностика компьютера (только чтение):",
             f"• CPU: {state['cpu']}%", f"• ОЗУ: {state['ram']}% ({state['ram_used'] // 1024**2} / {state['ram_total'] // 1024**2} МБ)",
             f"• Процессов: {state['processes']}"]
    for disk in state["disks"][:8]:
        lines.append(f"• Диск {disk['mount']}: занято {disk['used']}%, свободно {disk['free'] // 1024**3} ГБ")
    if state["battery"]:
        lines.append(f"• Батарея: {state['battery']['percent']}%" + (" (питание от сети)" if state['battery']['plugged'] else ""))
    gpu = _gpu_info()
    if gpu:
        lines.append("• NVIDIA: " + gpu)
    physical = _physical_disks()
    if physical:
        lines.append("• Физические диски: " + physical)
    lines += ["", process_report(8)]
    lines.append("Температура CPU не публикуется этим отчётом: Windows не предоставляет её одинаково на всех моделях.")
    return "\n".join(lines)


def recognition_report() -> str:
    """Read-only health check for the TinyASR engine files."""
    from . import tinyasr_engine as engine

    lines = ["Проверка распознавания речи (без запуска микрофона):"]
    if _RECOGNITION_PROVIDER is not None:
        try:
            active_backend = _RECOGNITION_PROVIDER()
            lines.append("• Активный движок: " + (str(active_backend) if active_backend else "ещё не запущен"))
        except Exception as exc:
            lines.append(f"• Активный движок: недоступен ({type(exc).__name__})")
    folder = engine.engine_dir()
    for name, label in ((engine.ENGINE_EXE, "Движок TinyASR " + engine.ENGINE_VERSION),
                        (engine.MODEL_FILE, "Модель en-ru-uk")):
        path = folder / name
        lines.append(f"• {label}: " + (f"найден ({path.stat().st_size // 1024} КБ)" if path.is_file() else "не скачан"))
    lines.append(f"• Папка: {folder}")
    try:
        import sounddevice as sd
        devices = [d for d in sd.query_devices() if int(d.get("max_input_channels", 0)) > 0]
        lines.append(f"• Микрофоны, видимые PortAudio: {len(devices)}")
    except Exception as exc:
        lines.append(f"• Аудиовход: не удалось проверить ({type(exc).__name__})")
    return "\n".join(lines)


def integration_report() -> str:
    """Check availability signals for app integrations without reading accounts/messages."""
    lines = ["Проверка внешних интеграций (без чтения переписок и токенов):"]
    try:
        import psutil
        running = {str(p.info.get("name") or "").lower() for p in psutil.process_iter(["name"])}
        for name, patterns in (("Discord", ("discord.exe", "discordcanary.exe")),
                               ("Steam", ("steam.exe",)),
                               ("Chrome", ("chrome.exe",)),
                               ("Opera", ("opera.exe", "launcher.exe"))):
            lines.append(f"• {name}: {'запущен' if any(x in running for x in patterns) else 'не запущен'}")
    except Exception:
        lines.append("• Список процессов: недоступен (psutil)")
    try:
        from . import beta
        lines.append("• Браузер: управление через Windows")
    except Exception as exc:
        lines.append("• Браузер: управление через Windows")
    try:
        import sounddevice as sd
        outputs = [d for d in sd.query_devices() if int(d.get("max_output_channels", 0)) > 0]
        inputs = [d for d in sd.query_devices() if int(d.get("max_input_channels", 0)) > 0]
        lines.append(f"• Аудиоустройства: входов {len(inputs)}, выходов {len(outputs)}")
    except Exception:
        lines.append("• Аудиоустройства: недоступны для проверки")
    return "\n".join(lines)


def performance_report(resource_snapshot: dict | None = None, *, summary=None) -> str:
    """Show JARVIS process resource use and recent UI/command timing symptoms."""
    from . import performance
    lines = ["Производительность JARVIS:", performance.resource_report(resource_snapshot)]
    if summary is None:summary = performance.latency_summary()
    if not summary:
        lines.append("• История задержек пока не накоплена.")
    else:
        for stage, values in sorted(summary.items()):
            lines.append(f"• {stage}: p95 {values['p95_ms']} мс, среднее {values['avg_ms']} мс, измерений {values['count']}")
    lines.extend("• Рекомендация: " + item for item in performance.diagnose_latency(summary=summary))
    return "\n".join(lines)


def center_report(resource_snapshot: dict | None = None) -> str:
    """Build the complete diagnostic center report; caller should run it off the UI thread."""
    from . import performance
    try:summary=performance.latency_summary()
    except Exception:summary={}
    sections = []
    for label, func in (("ПРОИЗВОДИТЕЛЬНОСТЬ", lambda: performance_report(resource_snapshot,summary=summary)),
                        ("ПРИЧИНЫ ЗАДЕРЖЕК И ЗАВИСАНИЙ", lambda: "\n".join(performance_hang_hints(summary=summary))),
                        ("TINYASR / РЕЗЕРВНОЕ РАСПОЗНАВАНИЕ", recognition_report),
                        ("JARVIS CORE", core_report),
                        ("ВНЕШНИЕ ИНТЕГРАЦИИ", integration_report)):
        try:
            sections.append(f"=== {label} ===\n{func()}")
        except Exception as exc:
            sections.append(f"=== {label} ===\nПроверка завершилась ошибкой: {type(exc).__name__}: {str(exc)[:200]}")
    return "\n\n".join(sections)


def performance_hang_hints(*,summary=None) -> list[str]:
    """Translate observed timing/resource signals into cautious hang diagnostics."""
    from . import performance
    hints = performance.diagnose_latency(summary=summary)
    try:
        psutil = _psutil()
        process = psutil.Process(os.getpid())
        memory = process.memory_info().rss
        threads = process.num_threads()
        hints.append(f"Текущая память JARVIS: {memory / (1024*1024):.0f} МБ; потоков: {threads}.")
        if memory > 1_200 * 1024 * 1024:
            hints.append("Память JARVIS выше 1,2 ГБ. Проверьте количество открытых окон/моделей и перезапустите приложение, если нагрузка не снижается.")
        if threads > 120:
            hints.append("У JARVIS необычно много потоков. Проверьте повторное создание фоновых задач или аудиопотоков.")
    except Exception:
        hints.append("Текущие метрики процесса недоступны.")
    return hints
