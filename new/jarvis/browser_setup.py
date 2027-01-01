"""One-command setup for the JARVIS Beta extension in installed Chromium browsers.

Chromium deliberately requires Developer Mode and explicit loading of an unpacked
extension. This module attempts those steps with Windows UI Automation. It does not
edit browser preferences or policy registry keys and never claims success until the
extension completes its authenticated loopback handshake with JARVIS.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import datetime
from threading import Lock
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class BrowserTarget:
    key: str
    name: str
    exe: Path
    process_name: str
    extensions_url: str


_CONNECTION_LOG_NAME = "browser_connection_failures.log"
_CONNECTION_LOG_LIMIT = 512 * 1024
_connection_log_lock = Lock()


def _log_connection_failure(browser_name: str, stage: str, reason: str, *, details: str = "") -> None:
    """Write a user-readable browser connection failure to the JARVIS install folder.

    The launcher installs JARVIS into %LOCALAPPDATA%\\Jarvis, which is also
    the data directory used here. Never include the bridge token in diagnostics.
    """
    try:
        from .paths import data_path
        path = data_path(_CONNECTION_LOG_NAME)
        safe_reason = str(reason or "Причина не указана").replace("\r", " ").replace("\n", " ")[:1600]
        safe_details = str(details or "").replace("\r", " ").replace("\n", " ")[:1600]
        # Redact any accidental hex secret/token if an upstream error echoes it.
        safe_reason = re.sub(r"(?i)\b[0-9a-f]{48,128}\b", "[секрет скрыт]", safe_reason)
        safe_details = re.sub(r"(?i)\b[0-9a-f]{48,128}\b", "[секрет скрыт]", safe_details)
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        record = (
            f"[{stamp}] Браузер: {str(browser_name)[:80]}; этап: {str(stage)[:80]}\n"
            f"Причина: {safe_reason}\n"
            + (f"Подробности: {safe_details}\n" if safe_details else "")
            + "-" * 72 + "\n"
        )
        with _connection_log_lock:
            if path.exists() and path.stat().st_size >= _CONNECTION_LOG_LIMIT:
                backup = path.with_name(path.name + ".1")
                try:
                    backup.unlink(missing_ok=True)
                    path.replace(backup)
                except OSError:
                    # If rotation is blocked, retain only the last bounded portion.
                    try:
                        old = path.read_text("utf-8", errors="replace")
                        path.write_text(old[-(_CONNECTION_LOG_LIMIT // 2):], "utf-8")
                    except OSError:
                        pass
            with path.open("a", encoding="utf-8") as stream:
                stream.write(record)
    except (OSError, RuntimeError, ValueError):
        # Diagnostics must never crash the connection workflow.
        pass


_SPECS = {
    "chrome": {
        "name": "Google Chrome", "exe": "chrome.exe", "process": "chrome",
        "url": "chrome://extensions",
        "paths": (r"Google\Chrome\Application\chrome.exe",),
    },
    "edge": {
        "name": "Microsoft Edge", "exe": "msedge.exe", "process": "msedge",
        "url": "edge://extensions",
        "paths": (r"Microsoft\Edge\Application\msedge.exe",),
    },
    "opera_gx": {
        "name": "Opera GX", "exe": "opera.exe", "process": "opera",
        "url": "opera://extensions",
        "paths": (r"Programs\Opera GX\opera.exe", r"Opera GX\opera.exe"),
    },
}


def _existing_file(candidates: Iterable[str | Path]) -> Path | None:
    for value in candidates:
        try:
            path = Path(os.path.expandvars(str(value))).expanduser()
            if path.is_file():
                return path.resolve()
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def _registry_browser_paths() -> dict[str, list[Path]]:
    """Read only documented App Paths / StartMenuInternet registry locations."""
    found: dict[str, list[Path]] = {k: [] for k in _SPECS}
    if os.name != "nt":
        return found
    try:
        import winreg
    except ImportError:
        return found

    roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE,
             winreg.HKEY_CLASSES_ROOT)
    for key, spec in _SPECS.items():
        reg_path = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{spec['exe']}"
        for root in roots:
            try:
                with winreg.OpenKey(root, reg_path) as h:
                    value = winreg.QueryValueEx(h, None)[0]
                candidate = Path(os.path.expandvars(str(value).strip().strip('"')))
                if candidate.is_file():
                    # App Paths\\opera.exe is also used by regular Opera.
                    # Never label a non-GX installation as Opera GX.
                    if key == "opera_gx" and "opera gx" not in str(candidate).casefold():
                        continue
                    found[key].append(candidate.resolve())
            except OSError:
                pass

    # Opera GX has used different StartMenuInternet IDs across releases.
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        base = r"Software\Clients\StartMenuInternet"
        try:
            with winreg.OpenKey(root, base) as h:
                subkeys = [winreg.EnumKey(h, i) for i in range(winreg.QueryInfoKey(h)[0])]
        except OSError:
            subkeys = []
        for sub in subkeys:
            label = sub.casefold()
            if "opera" not in label or "gx" not in label:
                continue
            try:
                with winreg.OpenKey(root, base + "\\" + sub + r"\shell\open\command") as h:
                    command = os.path.expandvars(str(winreg.QueryValueEx(h, None)[0]))
                match = re.match(r'\s*"([^"\r\n]+\.exe)"|\s*([^\s]+\.exe)', command, re.I)
                if match:
                    candidate = Path(match.group(1) or match.group(2))
                    if candidate.is_file():
                        found["opera_gx"].append(candidate.resolve())
            except OSError:
                pass
    return found


def discover_browsers(*, _windows: bool | None = None, _env=None,
                      _registry=None) -> list[BrowserTarget]:
    """Find installed Chrome, Edge and Opera GX without guessing from the default browser.

    Private injectable arguments keep discovery testable without pretending a Linux
    test host is Windows or touching the host registry.
    """
    is_windows = (os.name == "nt") if _windows is None else bool(_windows)
    if not is_windows:
        return []
    env = os.environ if _env is None else _env
    env_roots = [env.get("LOCALAPPDATA", ""), env.get("PROGRAMFILES", ""),
                 env.get("PROGRAMFILES(X86)", "")]
    registry = _registry_browser_paths() if _registry is None else _registry
    results: list[BrowserTarget] = []
    for key, spec in _SPECS.items():
        candidates: list[str | Path] = list(registry.get(key, []))
        for root in env_roots:
            if root:
                candidates.extend(Path(root).joinpath(*str(rel).replace("\\", "/").split("/"))
                              for rel in spec["paths"])
        if key == "opera_gx":
            appdata = env.get("APPDATA")
            if appdata:
                candidates.append(Path(appdata) / "Programs" / "Opera GX" / "opera.exe")
        if key == "opera_gx":
            candidates = [candidate for candidate in candidates
                          if "opera gx" in str(candidate).casefold()]
        exe = _existing_file(candidates)
        if exe:
            results.append(BrowserTarget(key, spec["name"], exe, spec["process"], spec["url"]))
    return results


def _powershell_script() -> Path:
    path = Path(__file__).resolve().parent.parent / "assets" / "connect_browser.ps1"
    if not path.is_file():
        raise FileNotFoundError("Не найден сценарий автоматического подключения браузера.")
    return path


def _format_uia_result(output: str, stderr: str, returncode: int) -> tuple[bool, str]:
    """Decode the last structured result emitted by connect_browser.ps1.

    PowerShell modules occasionally print harmless warning/progress lines before
    the JSON payload. Search backwards for the last JSON object instead of
    assuming stdout's final line is always the payload. Preserve useful process
    diagnostics when the script terminates before Emit() can run.
    """
    lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
    parsed = None
    for line in reversed(lines):
        if not (line.startswith("{") and line.endswith("}")):
            continue
        try:
            candidate = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(candidate, dict) and ("ok" in candidate or "stage" in candidate):
            parsed = candidate
            break

    if parsed is not None:
        ok = bool(parsed.get("ok", False))
        stage = str(parsed.get("stage") or "неизвестный этап")[:100]
        code = str(parsed.get("code") or ("OK" if ok else "UIA_FAILED"))[:80]
        message = str(parsed.get("message") or "PowerShell не передал описание результата.")[:900]
        detail = str(parsed.get("detail") or "").strip()[:1800]
        # Do not let a nominally successful UI script hide a non-zero process
        # exit. A real authenticated /hello is still required by _connect_one.
        if returncode != 0 and ok:
            ok = False
            code = "POWERSHELL_EXIT_" + str(returncode)
            message = "Сценарий автоматизации вернул успех, но PowerShell завершился с ошибкой."
        if ok and not parsed.get("stage") and not parsed.get("code") and not detail:
            # Backward compatibility with older script builds used by tests and
            # installations that may still have the pre-structured helper.
            return True, message
        result = f"Этап: {stage}; код: {code}. {message}"
        if detail:
            result += " Подробности: " + detail
        return ok, result[:2600]

    stdout_tail = " | ".join(lines[-8:])[-900:]
    stderr_lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    stderr_tail = " | ".join(stderr_lines[-8:])[-900:]
    parts = [f"PowerShell завершился без структурированного отчёта (код {returncode})."]
    if stderr_tail:
        parts.append("stderr: " + stderr_tail)
    if stdout_tail:
        parts.append("stdout: " + stdout_tail)
    if not stderr_tail and not stdout_tail:
        parts.append("PowerShell не вернул ни stdout, ни stderr; проверьте запуск powershell.exe и Windows UI Automation.")
    return False, " ".join(parts)[:2600]


def _decode_powershell_output(value: str | bytes | None) -> str:
    """Decode PowerShell output as UTF-8, falling back to the Windows OEM code page.

    The script sets UTF-8 output once it starts. This fallback is for startup/parser
    errors that can occur before any script statement gets executed.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if not value:
        return ""
    try:
        return value.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        codepage = "cp866"
        if os.name == "nt":
            try:
                import ctypes
                cp = int(ctypes.windll.kernel32.GetOEMCP())
                if 1 <= cp <= 65535:
                    codepage = f"cp{cp}"
            except Exception:
                pass
        try:
            return value.decode(codepage, errors="replace")
        except LookupError:
            return value.decode("utf-8", errors="replace")


def _run_uia_setup(target: BrowserTarget, extension_dir: Path, timeout: int = 90) -> tuple[bool, str]:
    script = _powershell_script()
    args = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-ExecutionPolicy", "Bypass",
            "-File", str(script), "-BrowserExe", str(target.exe),
            "-ProcessName", target.process_name,
            "-ExtensionPath", str(extension_dir),
            "-ExtensionsUrl", target.extensions_url]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(args, capture_output=True, text=False,
                                   timeout=timeout, creationflags=creationflags, check=False)
    except subprocess.TimeoutExpired as exc:
        stdout = _decode_powershell_output(exc.stdout)
        stderr = _decode_powershell_output(exc.stderr)
        _, detail = _format_uia_result(stdout, stderr, -1)
        return False, f"Этап: ожидание UI Automation; код: TIMEOUT. Превышено {timeout} секунд. {detail}"
    except OSError as exc:
        return False, f"Этап: запуск PowerShell; код: PROCESS_START_FAILED. {type(exc).__name__}: {exc}"
    return _format_uia_result(_decode_powershell_output(completed.stdout),
                              _decode_powershell_output(completed.stderr), completed.returncode)


def _is_client_connected(name: str) -> bool:
    from . import beta  # lazy import avoids a circular dependency
    with beta._lock:
        now = time.monotonic()
        return any(c.get("name", "").casefold() == name.casefold()
                   and now - c.get("seen", 0) < beta.ALIVE_SECONDS
                   for c in beta._clients.values())


def _connect_one(target: BrowserTarget) -> tuple[bool, str]:
    from . import beta
    if _is_client_connected(target.name):
        return True, "уже подключён"
    # All Chromium engines use one shared unpacked extension folder and one
    # authenticated loopback bridge. The setup script reloads the card, including
    # Edge's localized Reload/Перезагрузить action, before we wait for a heartbeat.
    try:
        extension_dir = beta.install()
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        _log_connection_failure(target.name, "Подготовка расширения", "Не удалось создать или обновить папку расширения JARVIS Beta.", details=detail)
        return False, "Не удалось подготовить папку расширения JARVIS Beta: " + detail
    last_detail = ""
    for attempt in range(2):
        ok, detail = _run_uia_setup(target, extension_dir)
        last_detail = detail
        if not ok:
            if _is_client_connected(target.name):
                return True, "подключён"
            reason = detail or "UI Automation завершилась без сообщения об ошибке."
            # Keep the actual failing step/code as the primary reason. The previous
            # generic text masked whether failure happened while focusing Edge,
            # reading its accessibility tree, toggling Developer Mode or loading
            # the unpacked extension.
            _log_connection_failure(target.name, "UI Automation", reason,
                                    details=f"Путь расширения: {extension_dir}. Повтор: {attempt + 1}/2.")
            return False, reason
        deadline = time.monotonic() + (18.0 if attempt == 0 else 12.0)
        while time.monotonic() < deadline:
            if _is_client_connected(target.name):
                return True, "подключён"
            time.sleep(0.2)
        # An unpacked MV3 service worker may need a second explicit reload after
        # Edge has just opened its extension manager. Never report success without
        # the authenticated /hello heartbeat.
    reason = ("Расширение не отправило аутентифицированный запрос /hello в локальный мост "
              "за время ожидания после двух попыток автоматической настройки. "
              "Проверьте, что JARVIS Beta включено, разрешено в режиме разработчика и "
              "service worker не остановлен браузером.")
    _log_connection_failure(target.name, "Подтверждение /hello", reason,
                            details=f"Последнее сообщение UI Automation: {last_detail or '(пусто)'}. "
                                    f"Папка расширения: {extension_dir}. "
                                    "Время ожидания: 18 секунд + 12 секунд.")
    return False, ("расширение было показано на странице управления, но браузер не отправил "
                   "подтверждённое подключение в локальный мост. Проверьте карточку JARVIS Beta "
                   "и индикатор расширения: OK означает подключение, ! — ошибка. "
                   "Причина записана в %LOCALAPPDATA%\\Jarvis\\browser_connection_failures.log. "
                   "Дополнительные сетевые события: %LOCALAPPDATA%\\Jarvis\\beta_bridge.log. " + str(last_detail))


def connect_all() -> str:
    """Enable Beta and connect all detected supported browsers."""
    from . import beta
    from .voice import setopt
    if os.name != "nt":
        _log_connection_failure("(все браузеры)", "Платформа", "Автоматическое подключение браузеров доступно только в Windows.")
        return "Автоматическое подключение браузеров доступно только в Windows."
    try:
        setopt("beta", True)
        beta.start()
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        _log_connection_failure("(все браузеры)", "Запуск локального моста", "Не удалось запустить локальный сервер, к которому подключается расширение.", details=detail)
        return "Не удалось запустить локальный мост браузера. Причина записана в %LOCALAPPDATA%\\Jarvis\\browser_connection_failures.log: " + detail

    try:
        targets = discover_browsers()
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        _log_connection_failure("(все браузеры)", "Поиск установленных браузеров", "Не удалось проверить наличие поддерживаемых браузеров.", details=detail)
        return "Не удалось определить установленные браузеры. Причина записана в %LOCALAPPDATA%\\Jarvis\\browser_connection_failures.log."
    if not targets:
        reason = "Не найдены установленные Google Chrome, Microsoft Edge или Opera GX."
        _log_connection_failure("(все браузеры)", "Поиск установленных браузеров", reason,
                                details="Проверены стандартные App Paths, StartMenuInternet и типовые каталоги установки.")
        return "Не нашёл установленные Google Chrome, Microsoft Edge или Opera GX. Проверьте, что браузер установлен обычным способом. Причина записана в %LOCALAPPDATA%\\Jarvis\\browser_connection_failures.log."

    successes, failures = [], []
    for target in targets:
        try:
            ok, detail = _connect_one(target)
        except Exception as exc:
            ok, detail = False, f"ошибка {type(exc).__name__}: {exc}"
            _log_connection_failure(target.name, "Необработанная ошибка", "Произошло исключение во время автоматического подключения.", details=detail)
        (successes if ok else failures).append((target.name, detail))

    parts = []
    if successes:
        parts.append("Подключено: " + ", ".join(name for name, _ in successes) + ".")
    if failures:
        parts.append("Не удалось автоматически завершить подключение: " + "; ".join(
            f"{name} — {detail}" for name, detail in failures) + ". Браузер не подтвердил подключение; автоматическое подключение не завершено. Причины сохранены в %LOCALAPPDATA%\\Jarvis\\browser_connection_failures.log.")
    if not failures:
        parts.append("Бета-режим готов. Я буду работать в том браузере, которым вы пользуетесь сейчас.")
    return " ".join(parts)
