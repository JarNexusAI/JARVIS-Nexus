"""Бета-режим: управление уже открытым браузером через расширение «JARVIS Beta».

Chrome не позволяет подключиться к запущенному браузеру снаружи, поэтому расширение само
опрашивает JARVIS на 127.0.0.1 и выполняет команды. Доступ только по секретному ключу;
запросы обычных веб-страниц отклоняются.
"""
from __future__ import annotations

import collections
import hmac
import itertools
import json
import math
import os
import re
import secrets
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .paths import data_path
from .voice import opt

PORT = 47821
POLL_SECONDS = 12
ALIVE_SECONDS = 30
MAX_BODY = 256 * 1024
MAX_CLIENTS = 16
MAX_QUEUE = 32
ALLOWED_OPS = {"spnFrame", "tabs", "cdp", "activate", "navigate", "new", "close", "restore", "zoom", "fullscreen"}
ALLOWED_CDP = {"Runtime.evaluate", "Input.insertText", "Input.dispatchKeyEvent",
               "Input.dispatchMouseEvent", "Page.navigate", "Page.bringToFront",
               "Page.getNavigationHistory", "Page.navigateToHistoryEntry"}
SOURCE = Path(__file__).resolve().parent.parent / "assets" / "beta_extension"
NOT_CONNECTED = ("Бета-режим включён, но расширение в браузере не отвечает: не получено подтверждение /hello. "
                 "Скажите «подключись к браузеру» — JARVIS повторно проверит и перезагрузит расширение. "
                 "Проверьте значок JARVIS Beta: OK означает подключение, ! означает ошибку. "
                 "Подробная причина: %LOCALAPPDATA%\\Jarvis\\browser_connection_failures.log; "
                 "события локального моста: %LOCALAPPDATA%\\Jarvis\\beta_bridge.log.")

_lock = threading.Condition()
_clients: dict[str, dict] = {}
_results: dict[int, dict] = {}
_waiting: set[int] = set()
_ids = itertools.count(1)
_server = None
_token = ""
_diag_lock = threading.Lock()


def _origin_allowed(origin: str) -> bool:
    # Edge/Chromium may omit Origin for an extension request with host permissions;
    # an opaque extension context can also serialize it as "null". In every case
    # the loopback host and the per-install secret token are still mandatory.
    return origin in ("", "null") or bool(re.fullmatch(r"chrome-extension://[a-p]{32}", origin))


def _bridge_log(message: str) -> None:
    """Append bounded diagnostics without ever logging the bridge secret."""
    try:
        path = data_path("beta_bridge.log")
        with _diag_lock:
            if path.exists() and path.stat().st_size > 256 * 1024:
                backup = path.with_suffix(".log.1")
                try:
                    backup.unlink(missing_ok=True)
                    path.replace(backup)
                except OSError:
                    pass
            with path.open("a", encoding="utf-8") as stream:
                stream.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + str(message)[:700] + "\n")
    except OSError:
        pass


def _log_bridge_failure(stage: str, reason: str, detail: str = "") -> None:
    _bridge_log(f"{stage}: {reason}; {detail}" if detail else f"{stage}: {reason}")
    try:
        from .browser_setup import _log_connection_failure
        _log_connection_failure("Локальный мост JARVIS", stage, reason, details=detail)
    except Exception:
        pass


def _valid_port(value) -> int | None:
    try:
        port = int(value)
    except (TypeError, ValueError):
        return None
    return port if 1024 <= port <= 65535 else None


def _configured_port() -> int | None:
    """Read the port the already-installed extension was generated with."""
    # Prefer the last published runtime port, then recover from the extension
    # config left by older builds that used an ephemeral fallback.
    try:
        port = _valid_port(data_path("beta_bridge_port.txt").read_text("ascii").strip())
        if port:
            return port
    except OSError:
        pass
    try:
        config = data_path("beta_extension") / "config.js"
        raw = config.read_text("utf-8", errors="replace")
        # New first-run installs create the unpacked extension folder before the
        # Beta bridge starts. Its default port is only a placeholder and must not
        # pin the bridge to a busy port. Older config.js files without this flag
        # remain readable for backwards compatibility.
        object_match = re.search(r"const\s+CONFIG\s*=\s*(\{.*?\})\s*;", raw, re.S)
        if object_match:
            try:
                config_data = json.loads(object_match.group(1))
                if config_data.get("portPinned") is False:
                    return None
                return _valid_port(config_data.get("port"))
            except (ValueError, TypeError, AttributeError):
                pass
        match = re.search(r'["\']port["\']\s*:\s*(\d+)', raw)
        if match:
            return _valid_port(match.group(1))
    except OSError:
        pass
    return None


def _save_configured_port(port: int) -> None:
    try:
        path = data_path("beta_bridge_port.txt")
        temp = path.with_suffix(".tmp")
        temp.write_text(str(int(port)), encoding="ascii")
        os.replace(temp, path)
    except OSError:
        # config.js remains a fallback source for the selected port.
        pass


def enabled() -> bool:
    return False


def token() -> str:
    """Load or atomically create the per-user shared secret."""
    path = data_path("beta_token.txt")
    try:
        value = path.read_text("ascii").strip()
        if re.fullmatch(r"[0-9a-f]{48,128}", value):
            return value
    except OSError:
        pass
    value = secrets.token_hex(32)
    temp = path.with_suffix(".tmp")
    temp.write_text(value, "ascii")
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, path)
    return value


def _install_to(target: Path, browser_name: str | None = None) -> Path:
    """Copy and verify all unpacked extension files into the user data folder."""
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    manifest_path = SOURCE / "manifest.json"
    background_path = SOURCE / "background.js"
    if not manifest_path.is_file() or not background_path.is_file():
        missing = [str(p) for p in (manifest_path, background_path) if not p.is_file()]
        raise FileNotFoundError("В пакете JARVIS отсутствуют файлы расширения: " + ", ".join(missing))
    try:
        manifest = json.loads(manifest_path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Не удалось прочитать manifest.json расширения JARVIS Beta: {exc}") from exc
    if (manifest.get("manifest_version") != 3
            or (manifest.get("background") or {}).get("service_worker") != "background.js"
            or background_path.stat().st_size < 1000):
        raise RuntimeError("Файлы расширения JARVIS Beta неполные или повреждены.")

    for name, source in (("manifest.json", manifest_path), ("background.js", background_path)):
        destination = target / name
        temporary = target / ("." + name + ".new")
        shutil.copyfile(source, temporary)
        os.replace(temporary, destination)

    with _lock:
        server = _server
    saved_port = _configured_port() if server is None else None
    port = server.server_address[1] if server else (saved_port or PORT)
    config = {"port": port, "portPinned": bool(server or saved_port), "token": token()}
    if browser_name:
        config["browserName"] = str(browser_name)[:40]
    config_tmp = target / ".config.js.new"
    config_tmp.write_text("const CONFIG = %s;\n" % json.dumps(config, ensure_ascii=False), "utf-8")
    os.replace(config_tmp, target / "config.js")

    for name in ("manifest.json", "background.js", "config.js"):
        item = target / name
        if not item.is_file() or item.stat().st_size == 0:
            raise RuntimeError(f"Не удалось подготовить файл расширения JARVIS Beta: {item}")
    return target


def install() -> Path:
    """Prepare the shared unpacked extension folder, even before Beta is enabled."""
    return _install_to(data_path("beta_extension"))


def prepare_extension() -> Path:
    """Materialize and verify browser-extension files during every app startup.

    This is deliberately separate from beta.start(): preparing the files must not
    enable the bridge or create a connection attempt until the user enables Beta.
    """
    folder = install()
    _bridge_log(f"Browser extension assets prepared: {folder}")
    return folder


def install_for(browser_key: str, browser_name: str) -> Path:
    """Create a browser-specific unpacked-extension folder and client identity label."""
    if not re.fullmatch(r"[a-z0-9_]{2,24}", str(browser_key)):
        raise ValueError("Недопустимый идентификатор браузера")
    return _install_to(data_path("beta_extension_" + browser_key), browser_name)


def connect_all() -> str:
    """Voice-command entry point: enable Beta and connect Chrome, Edge and Opera GX."""
    from .browser_setup import connect_all as _connect_all
    return _connect_all()


def _touch(data) -> dict:
    """Validate and register a browser extension client."""
    if not isinstance(data, dict):
        raise ValueError("client must be an object")
    cid = str(data.get("id", ""))[:64]
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", cid):
        raise ValueError("invalid client id")
    name = str(data.get("name", "Браузер"))[:40]
    try:
        focused = float(data.get("focused", 0))
    except (TypeError, ValueError):
        focused = 0.0
    # The extension reports Date.now() in milliseconds. Clamp untrusted client
    # timestamps so a malformed client cannot permanently win focus selection.
    if not math.isfinite(focused) or focused < 0:
        focused = 0.0
    focused = min(focused, time.time() * 1000 + 30_000)
    now = time.monotonic()
    client = _clients.get(cid)
    if client is None:
        for key in list(_clients):
            if now - _clients[key].get("seen", 0) > ALIVE_SECONDS * 5:
                _clients.pop(key, None)
        if len(_clients) >= MAX_CLIENTS:
            raise OverflowError("too many browser clients")
        client = _clients.setdefault(cid, {"id": cid, "queue": collections.deque()})
    client.update(name=name, focused=focused, seen=now)
    return client


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body=None, origin=""):
        raw = json.dumps(body if body is not None else {}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if origin == "null" or re.fullmatch(r"chrome-extension://[a-p]{32}", origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        try:
            if raw:
                self.wfile.write(raw)
        except OSError:
            pass

    def do_OPTIONS(self):
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "").lower()
        expected_host = "127.0.0.1:%d" % self.server.server_address[1]
        if (host != expected_host or self.path not in ("/hello", "/poll", "/result", "/focus")
                or origin == "" or not _origin_allowed(origin)):
            _bridge_log(f"preflight rejected: host={host!r} path={self.path!r} origin={origin!r}")
            return self._send(403, origin=origin)
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        # Edge 143+ may include a Private Network Access preflight header for
        # loopback targets. Grant it only to the authenticated extension origin.
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        # All traffic is loopback-only; keep per-connection reads bounded as well.
        self.connection.settimeout(POLL_SECONDS + 10)
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "").lower()
        expected_host = "127.0.0.1:%d" % self.server.server_address[1]
        if host != expected_host or not _origin_allowed(origin):
            _bridge_log(f"request rejected: host={host!r} path={self.path!r} origin={origin!r}")
            return self._send(403, origin=origin)
        if self.path not in ("/hello", "/poll", "/result", "/focus"):
            return self._send(404, origin=origin)
        try:
            raw_length = self.headers.get("Content-Length", "")
            if not raw_length.isdigit():
                return self._send(411, origin=origin)
            length = int(raw_length)
            if not 0 < length <= MAX_BODY:
                return self._send(413, origin=origin)
            raw = self.rfile.read(length)
            if len(raw) != length:
                return self._send(400, origin=origin)
            data = json.loads(raw)
            if not isinstance(data, dict):
                return self._send(400, origin=origin)
            if not hmac.compare_digest(str(data.get("token", "")), _token):
                _bridge_log(f"token rejected: path={self.path!r} origin={origin!r}")
                return self._send(403, origin=origin)
            client_data = data.get("client")
            with _lock:
                client = _touch(client_data)
                if self.path == "/hello":
                    # Explicit startup handshake: connection success is reported only
                    # after a browser extension has authenticated against this server.
                    reply = {"ok": True, "protocol": 1, "browser": client["name"]}
                    _bridge_log(f"authenticated hello: browser={client['name']!r} origin={origin or '(no Origin)'!r}")
                elif self.path == "/poll":
                    end = time.monotonic() + POLL_SECONDS
                    while not client["queue"] and time.monotonic() < end and _server is self.server:
                        _lock.wait(max(.01, end - time.monotonic()))
                    client["seen"] = time.monotonic()
                    reply = {"cmd": client["queue"].popleft()} if client["queue"] else {}
                elif self.path == "/result":
                    number = data.get("id")
                    if isinstance(number, int) and not isinstance(number, bool) and number in _waiting:
                        _results[number] = {
                            "ok": bool(data.get("ok")),
                            "result": data.get("result"),
                            "error": str(data.get("error", ""))[:1000],
                        }
                    reply = {}
                else:
                    reply = {}
                _lock.notify_all()
            self._send(200, reply, origin=origin)
        except OverflowError:
            _bridge_log(f"too many clients: path={self.path!r} origin={origin!r}")
            self._send(429, origin=origin)
        except (ValueError, KeyError, TypeError) as exc:
            _bridge_log(f"bad request: path={self.path!r} error={type(exc).__name__}: {exc}")
            self._send(400, origin=origin)
        except OSError:
            pass


def start(port=None):
    """Start the loopback bridge on a stable port shared with the loaded extension.

    Previous releases silently switched to a fresh ephemeral port whenever 47821
    was occupied. A running MV3 service worker kept its old CONFIG.port and then
    retried the wrong address forever. Reuse the port already published to the
    extension; only choose an ephemeral port on the first install, and persist it.
    """
    global _server, _token
    with _lock:
        if _server:
            return _server.server_address[1]
        _token = token()

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            block_on_close = False
            allow_reuse_address = False

        explicit = port is not None
        saved = _configured_port() if not explicit else None
        requested = int(port) if explicit else (saved or PORT)
        try:
            _server = Server(("127.0.0.1", requested), _Handler)
        except OSError as exc:
            if explicit or saved:
                _log_bridge_failure("Запуск локального моста", f"Закреплённый порт {requested} занят или недоступен.",
                                    f"{type(exc).__name__}: {exc}")
                raise RuntimeError(
                    f"Не удалось запустить локальный мост бета-режима на закреплённом порту {requested}: {exc}. "
                    "Порт занят другим процессом; завершите вторую копию JARVIS или освободите порт. "
                    "Порт не будет самовольно изменён, чтобы расширение не продолжило обращаться к старому адресу."
                ) from exc
            # First install only: choose one fallback and persist it so subsequent
            # launches and the extension use exactly the same endpoint.
            try:
                _server = Server(("127.0.0.1", 0), _Handler)
                _save_configured_port(_server.server_address[1])
                _bridge_log(f"default port {requested} busy; pinned fallback port {_server.server_address[1]}")
            except OSError as fallback:
                _log_bridge_failure("Запуск локального моста", "Не удалось выбрать резервный порт.",
                                    f"{type(fallback).__name__}: {fallback}")
                raise RuntimeError(f"Не удалось запустить локальный мост бета-режима: {fallback}") from fallback
        actual = int(_server.server_address[1])
        if not explicit:
            _save_configured_port(actual)
        _bridge_log(f"bridge listening on 127.0.0.1:{actual}")
        threading.Thread(target=_server.serve_forever, name="JARVIS-Beta-HTTP", daemon=True).start()
        return actual


def stop():
    global _server
    with _lock:
        server, _server = _server, None
        _clients.clear()
        _results.clear()
        _waiting.clear()
        _lock.notify_all()
    if server:
        server.shutdown()
        server.server_close()


def _alive():
    now = time.monotonic()
    stale = [key for key, client in _clients.items() if now - client.get("seen", 0) > ALIVE_SECONDS * 5]
    for key in stale:
        _clients.pop(key, None)
    return [c for c in _clients.values() if now - c["seen"] < ALIVE_SECONDS]


def client(wait=0.0):
    """Browser extension with the most recent user focus event, or None."""
    end = time.monotonic() + wait
    with _lock:
        while True:
            found = _alive()
            if found:
                return max(found, key=lambda c: c["focused"])
            if time.monotonic() >= end:
                return None
            _lock.wait(.1)


def connected(wait=0.0) -> bool:
    return client(wait) is not None


def request(op, client_id=None, timeout=15.0, **args):
    """Queue one command for the selected extension client and await its reply."""
    op = str(op)
    if op not in ALLOWED_OPS:
        raise ValueError("Операция браузера не разрешена: " + op)
    if op in ("navigate", "new"):
        from urllib.parse import urlsplit
        url = str(args.get("url", "")).strip()
        parts = urlsplit(url)
        is_blank = url.lower() == "about:blank"
        if not is_blank and (parts.scheme not in ("http", "https") or not parts.hostname
                             or parts.username or parts.password):
            raise ValueError("Бета-режим разрешает переход только на обычные HTTP(S)-сайты")
        args["url"] = url
    if op == "zoom":
        if not isinstance(args.get("tabId"), int) or isinstance(args.get("tabId"), bool):
            raise ValueError("Для масштабирования требуется идентификатор вкладки")
        if args.get("direction") not in ("in", "out", "reset"):
            raise ValueError("Неизвестная команда изменения масштаба")
    if op == "fullscreen":
        if not isinstance(args.get("windowId"), int) or isinstance(args.get("windowId"), bool):
            raise ValueError("Для полноэкранного режима требуется идентификатор окна")
        if not isinstance(args.get("enabled"), bool):
            raise ValueError("Не задано состояние полноэкранного режима")
    if op == "cdp":
        method = args.get("method")
        params = args.get("params", {})
        if method not in ALLOWED_CDP or not isinstance(params, dict):
            raise ValueError("Отклонён небезопасный вызов DevTools")
        if method == "Runtime.evaluate":
            expression = params.get("expression", "")
            if not isinstance(expression, str) or not expression or len(expression) > 160_000:
                raise ValueError("Слишком длинный или пустой сценарий браузера")
        elif method == "Input.insertText":
            text = params.get("text", "")
            if not isinstance(text, str) or len(text) > 16_000:
                raise ValueError("Слишком большой текст для ввода в браузер")
        elif method == "Input.dispatchMouseEvent":
            event_type = params.get("type")
            if event_type not in ("mouseMoved", "mousePressed", "mouseReleased", "mouseWheel"):
                raise ValueError("Недопустимый тип события мыши")
            for field in ("x", "y"):
                value = params.get(field)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 10000:
                    raise ValueError("Координаты мыши должны быть в диапазоне 0..10000")
            if event_type in ("mousePressed", "mouseReleased"):
                if params.get("button", "left") not in ("left", "right", "middle", "back", "forward"):
                    raise ValueError("Недопустимая кнопка мыши")
                count = params.get("clickCount", 1)
                if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 3:
                    raise ValueError("Недопустимое число кликов")
            if event_type == "mouseWheel":
                for field in ("deltaX", "deltaY"):
                    value = params.get(field, 0)
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > 5000:
                        raise ValueError("Недопустимое значение прокрутки")
    start()
    number = next(_ids)
    command = {"id": number, "op": str(op), "args": args}
    end = time.monotonic() + max(0.1, float(timeout))
    with _lock:
        target = _clients.get(client_id) if client_id else None
        if target is None:
            found = _alive()
            target = max(found, key=lambda c: c["focused"]) if found else None
        if not target or time.monotonic() - target.get("seen", 0) >= ALIVE_SECONDS:
            raise RuntimeError(NOT_CONNECTED)
        if len(target["queue"]) >= MAX_QUEUE:
            raise RuntimeError("В бета-режиме накопилось слишком много команд. Повторите запрос позже.")
        _waiting.add(number)
        target["queue"].append(command)
        _lock.notify_all()
        try:
            while number not in _results:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    if command in target["queue"]:
                        target["queue"].remove(command)
                    raise RuntimeError("Браузер не ответил вовремя. Проверьте расширение «JARVIS Beta».")
                _lock.wait(min(0.1, remaining))
            reply = _results.pop(number)
        finally:
            _waiting.discard(number)
    if not reply.get("ok"):
        error = str(reply.get("error", ""))
        if "chrome://" in error or "Cannot access" in error or "extensions gallery" in error:
            raise RuntimeError("Браузер не разрешает управлять служебной страницей. Откройте обычный сайт.")
        raise RuntimeError("Расширение не выполнило команду: " + error)
    return reply.get("result")


# ---------- вкладки в том же виде, что и у собственного браузера ----------

def _tab(row, cid):
    return {"id": "beta:%s:%s" % (cid, row["tabId"]), "tabId": row["tabId"], "client": cid,
            "windowId": row.get("windowId"), "title": row.get("title", ""), "url": row.get("url", ""),
            "active": row.get("active", False), "current": row.get("current", False),
            "type": "page", "beta": True}


def tabs(all_windows=True):
    target = client(4)
    if not target:
        raise RuntimeError(NOT_CONNECTED)
    rows = [_tab(r, target["id"]) for r in request("tabs", target["id"]) or []]
    return rows if all_windows else [t for t in rows if t["current"]]


def current():
    rows = tabs(False)
    if not rows:
        raise RuntimeError("В браузере нет открытых вкладок.")
    return next((t for t in rows if t["active"]), rows[0])


def on_tab(tab, op, timeout=15.0, **args):
    return request(op, tab["client"], timeout, tabId=tab["tabId"], **args)


def cdp(tab, method, params):
    if method not in ALLOWED_CDP:
        raise ValueError("Метод DevTools не разрешён в бета-режиме: " + str(method))
    if not isinstance(params, dict):
        raise TypeError("Параметры DevTools должны быть объектом")
    return on_tab(tab, "cdp", method=method, params=params) or {}


def fullscreen(enabled: bool = True):
    """Set the current browser window to fullscreen (or maximized) via the extension."""
    tab = current()
    return on_tab(tab, "fullscreen", windowId=tab.get("windowId"), enabled=bool(enabled))


def _reusable(old, new):
    """Можно ли открыть адрес в текущей вкладке, не потеряв то, чем занят пользователь."""
    from urllib.parse import urlsplit
    a, b = urlsplit(old), urlsplit(new)
    if old in ("", "about:blank") or a.scheme in ("chrome", "edge", "browser", "opera") and "newtab" in old.replace("-", ""):
        return True
    def is_youtube_host(host):
        return host == "youtu.be" or host == "youtube.com" or bool(host and host.endswith(".youtube.com"))
    if is_youtube_host(a.hostname) and is_youtube_host(b.hostname):
        return True
    return a.hostname == b.hostname and a.path == b.path == "/search"


def open_url(url, new_tab=False):
    rows = tabs(False)
    active = next((t for t in rows if t["active"]), None)
    if active and not new_tab and _reusable(active["url"], url):
        row = on_tab(active, "navigate", url=url)
        return _tab(row, active["client"])
    cid = active["client"] if active else None
    target = client()
    row = request("new", cid or target["id"], url=url)
    return _tab(row, cid or target["id"])


def go(number):
    """Вкладка слева направо в текущем окне; -1 — последняя."""
    rows = tabs(False)
    if not rows or number > len(rows) or number == 0:
        return False
    on_tab(rows[number - 1 if number > 0 else -1], "activate")
    return True
