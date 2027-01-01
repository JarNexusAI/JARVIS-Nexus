"""Управление Chrome/Edge через локальный порт отладки (без интернета и ИИ)."""
import ctypes, difflib, json, os, re, shutil, socket, subprocess, time, urllib.parse, urllib.request, threading
from pathlib import Path
import pyautogui
import websocket
try:
    import pyperclip
except ImportError:  # запасной ввод оставлен для минимальной комплектации
    pyperclip = None
from jarvis.voice import opt
from jarvis.paths import data_path
from jarvis.win32 import configure_user32, configure_kernel32
from jarvis import beta
from jarvis import browser_extension_adapter as ext

API = "http://127.0.0.1:9222"
_BROWSER_PID = None
_ACTIVE_PROFILE = None
_ACTIVE_PREFERENCE = None
_ENDPOINT_READY = False
CHROMIUM_EXE_NAMES = {"chrome.exe", "msedge.exe", "opera.exe", "browser.exe", "brave.exe", "vivaldi.exe", "chromium.exe", "thorium.exe", "coccoc.exe"}

def _get(path, method="GET", timeout=3):
    req = urllib.request.Request(API + path, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode()

BROWSERS = {
    "Google Chrome": (r"Google\Chrome\Application\chrome.exe",),
    "Microsoft Edge": (r"Microsoft\Edge\Application\msedge.exe",),
    "Opera GX": (r"Programs\Opera GX\opera.exe", r"Opera Software\Opera GX\opera.exe"),
    "Opera": (r"Programs\Opera\opera.exe", r"Opera Software\Opera Stable\opera.exe"),
    "Яндекс Браузер": (r"Yandex\YandexBrowser\Application\browser.exe",),
    "Brave": (r"BraveSoftware\Brave-Browser\Application\brave.exe",),
    "Vivaldi": (r"Vivaldi\Application\vivaldi.exe", r"Programs\Vivaldi\Application\vivaldi.exe"),
    "Chromium": (r"Chromium\Application\chrome.exe", r"Programs\Chromium\Application\chrome.exe"),
    "Mozilla Firefox": (r"Mozilla Firefox\firefox.exe", r"Programs\Firefox\firefox.exe"),
    "LibreWolf": (r"LibreWolf\librewolf.exe",),
    "Waterfox": (r"Waterfox\waterfox.exe",),
}

# Старые сохранённые значения остаются совместимыми.
BROWSER_ALIASES = {"Chrome": "Google Chrome", "Edge": "Microsoft Edge", "Яндекс": "Яндекс Браузер",
                   "Firefox": "Mozilla Firefox"}
_NATIVE_HWND = None
_NATIVE_VERIFIED = None  # (HWND, selected UIA runtime token), not just a remembered HWND
_START_LOCK = threading.RLock()
_NATIVE_NAMES = {"chrome.exe", "msedge.exe", "opera.exe", "browser.exe", "brave.exe", "vivaldi.exe",
                 "chromium.exe", "firefox.exe", "librewolf.exe", "waterfox.exe", "yandex.exe",
                 "tor.exe", "floorp.exe", "sidekick.exe", "maxthon.exe", "thorium.exe",
                 "coccoc.exe", "falkon.exe", "midori.exe", "seamonkey.exe", "k-meleon.exe",
                 "duckduckgo.exe", "avastbrowser.exe", "wavebox.exe", "iexplore.exe"}


def _default_exe():
    try:
        import winreg
        key = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            progid = winreg.QueryValueEx(k, "ProgId")[0]
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, str(progid) + r"\shell\open\command") as k:
            command = os.path.expandvars(str(winreg.QueryValueEx(k, None)[0]))
        m = re.match(r'\s*"([^"\r\n]+\.exe)"|\s*([^\s]+\.exe)', command, re.I)
        return (m.group(1) or m.group(2)) if m else None
    except (OSError, ImportError):
        return None


def _registered_names():
    names = set(_NATIVE_NAMES)
    try:
        import winreg
        base = r"Software\Clients\StartMenuInternet"
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, base) as k:
                    count = winreg.QueryInfoKey(k)[0]
                for i in range(count):
                    try:
                        with winreg.OpenKey(root, base) as k:
                            sub = winreg.EnumKey(k, i)
                        path = base + "\\" + sub + r"\shell\open\command"
                        with winreg.OpenKey(root, path) as k:
                            command = os.path.expandvars(str(winreg.QueryValueEx(k, None)[0]))
                        m = re.match(r'\s*"([^"\r\n]+\.exe)"|\s*([^\s]+\.exe)', command, re.I)
                        if m:
                            names.add(os.path.basename(m.group(1) or m.group(2)).lower())
                    except OSError:
                        pass
            except OSError:
                pass
    except ImportError:
        pass
    exe = _default_exe()
    if exe:
        names.add(os.path.basename(exe).lower())
    return names


def _window_exe(hwnd):
    try:
        user, kernel = configure_user32(), configure_kernel32()
        user.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        user.GetWindowThreadProcessId.restype = ctypes.c_ulong
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p,
                                                       ctypes.POINTER(ctypes.c_ulong)]
        kernel.QueryFullProcessImageNameW.restype = ctypes.c_int
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        pid = ctypes.c_ulong()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel.OpenProcess(0x1000, False, pid.value)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(32768)
            n = ctypes.c_ulong(len(buf))
            if kernel.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                return os.path.basename(buf.value).lower()
        finally:
            kernel.CloseHandle(h)
    except Exception:
        pass
    return ""


def _browser_windows():
    """Returns browser HWNDs without guessing which background window the user intended."""
    if os.name != "nt":
        return []
    try:
        user = configure_user32()
        names = _registered_names()
        found = []
        callback = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        user.EnumWindows.argtypes = [callback, ctypes.c_void_p]
        user.EnumWindows.restype = ctypes.c_int
        def visit(hwnd, _):
            if user.IsWindowVisible(hwnd) and _window_exe(hwnd) in names:
                found.append(hwnd)
            return True
        user.EnumWindows(callback(visit), 0)
        return found
    except Exception:
        return []


def native_enabled():
    if ext.enabled():
        return False
    return True


def _personal(hwnd):
    import psutil
    try:
        user = configure_user32()
        if not hwnd or not user.IsWindowVisible(hwnd) or _window_exe(hwnd) not in _registered_names():
            return False
        cls = ctypes.create_unicode_buffer(128)
        user.GetClassNameW(ctypes.c_void_p(hwnd), cls, len(cls))
        if cls.value not in ("Chrome_WidgetWin_1", "MozillaWindowClass", "OperaWindowClass"):
            return False
        pid = ctypes.c_ulong()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == _BROWSER_PID:
            return False
        for arg in psutil.Process(pid.value).cmdline():
            if arg.startswith("--user-data-dir="):
                folder = Path(arg.split("=", 1)[1].strip('"')).resolve()
                if folder == data_path("browser_profile").resolve() or folder.is_relative_to(data_path("browser_fallbacks").resolve()):
                    return False
        return True
    except (OSError, psutil.Error, ValueError):
        return False


def _native_window():
    """Select only an actual foreground browser, freshly attested cache, or sole window."""
    global _NATIVE_VERIFIED
    fg = configure_user32().GetForegroundWindow()
    if _personal(fg):
        return fg
    cached = _NATIVE_VERIFIED
    if cached and cached[1] and cached[0] == _NATIVE_HWND and _personal(cached[0]):
        if access(cached[0],"tab-id",timeout=1.5) == cached[1]:
            return cached[0]
    _NATIVE_VERIFIED = None
    windows = [h for h in dict.fromkeys(_browser_windows()) if _personal(h)]
    return windows[0] if len(windows)==1 else None


def access(hwnd, op, *args, timeout=4, retry_query=False):
    if ext.enabled():
        return ext.unsupported()
    if not _personal(hwnd):
        return None
    # Query timeout means unavailable; a mutation may have been issued already.
    mutating = op in ("select", "select-index", "address-set-v4") or op.startswith(("yt-","spn-")) or (
        op in ("pause", "play", "start") or re.fullmatch(r"-?\d+", op) is not None)
    def valid_token(value):
        if not isinstance(value,str) or not 1<=len(value)<=4096:
            return False
        parts=value.split(".")
        return all(re.fullmatch(r"(?:0|-?[1-9][0-9]{0,9})",part) and
                   -(2**31)<=int(part)<2**31 for part in parts)
    if op=="tab-map-v3" and (len(args)!=1 or not valid_token(args[0])):
        return None
    if op=="address-set-v4" and (len(args)!=3 or not valid_token(args[0])):
        return None
    if op=="address-check-v4" and (len(args) not in (3,4) or not valid_token(args[0]) or not valid_token(args[1])):
        return None
    selecting=op in ("select","select-index")
    if selecting:
        if len(args)!=3 or not isinstance(args[2],tuple) or len(args[2])!=2:return None
        target,digest=args[2]
        if (not valid_token(args[1]) or not valid_token(target) or
                not isinstance(digest,str) or not re.fullmatch(r"[0-9a-f]{64}",digest)):
            return None
        args=(*args[:2],target,digest)
    wire=["command-v3",op] if mutating else [op]
    limit=max(0.1,min(8.0 if op=="address-set-v4" else 6.0 if op=="address-check-v4" or op.startswith("spn-") or re.fullmatch(r"-?\d+",op) else 4.0,float(timeout)))
    # Capture the process/thread and foreground before any read that may retry.
    # A query retry never authorizes input, changes focus or retries a mutation.
    def query_identity():
        try:
            if not _personal(hwnd):return None
            user=configure_user32();pid=ctypes.c_ulong()
            tid=user.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
            return (user.GetForegroundWindow(),pid.value,tid) if tid and pid.value else None
        except (OSError,AttributeError,NameError,ValueError):return None
    retry_read=bool(retry_query and not mutating and op in ("snapshot","tab-id","tab-ids","address-focused") and 1.0<=limit<=2.5)
    identity=query_identity() if retry_read else None
    attempts=(limit,2.5) if identity else (limit,)
    for attempt,budget in enumerate(attempts):
        if attempt and query_identity()!=identity:return None
        try:
            r = subprocess.run([str(Path(__file__).resolve().parent.parent / "BrowserAccess.exe"), str(hwnd), *wire, *map(str, args)],
                               capture_output=True, encoding="utf8", errors="replace",
                               timeout=budget, creationflags=0x08000000)
            if attempt and query_identity()!=identity:return None
            # The focused address edit may not have appeared in UIA immediately
            # after Ctrl+L. Re-read only; never send Ctrl+L or paste again.
            if r.returncode!=0 and op=="address-focused" and attempt+1<len(attempts):
                print("JARVIS browser query: address-focused no proof; bounded read retry")
                time.sleep(.12);continue
            if op=="start" and r.returncode!=0:
                # Exit 1 is also the helper's catch-all exception path, potentially
                # after invocation. Never interpret it as proof of absent playback.
                return "unknown"
            if r.returncode == 0:
                result=r.stdout.strip()
                if selecting and result!=target:
                    raise BrowserUnavailable("Выбор вкладки не подтверждён. Проверьте её перед повтором.")
                if op=="tab-map-v3":
                    import base64, hashlib
                    if not result or len(result)>4000000 or not result.isascii():return None
                    digest=hashlib.sha256(result.encode("ascii")).hexdigest()
                    rows=[];seen=set()
                    for line in result.split("\n"):
                        token,sep,title=line.partition(":")
                        if (not sep or len(rows)>=512 or token in seen or
                            not valid_token(token)):return None
                        try:
                            raw=base64.b64decode(title,validate=True)
                            if base64.b64encode(raw).decode("ascii")!=title:return None
                            title=raw.decode("utf8")
                            if len(title.encode("utf-16-le"))>8192:return None
                        except ValueError:return None
                        seen.add(token);rows.append((title,(token,digest)))
                    return rows if args[0] in seen else None
                return result
        except subprocess.TimeoutExpired:
            if op=="address-set-v4":
                print("JARVIS browser address: timeout")
            if op=="address-check-v4":
                return "timeout"
            if mutating:
                raise BrowserUnavailable("\u0411\u0440\u0430\u0443\u0437\u0435\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442 \u0437\u0430 \u043e\u0442\u0432\u0435\u0434\u0451\u043d\u043d\u043e\u0435 \u0432\u0440\u0435\u043c\u044f; \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0435 \u043c\u043e\u0433\u043b\u043e \u043f\u0440\u043e\u0438\u0437\u043e\u0439\u0442\u0438. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0431\u0440\u0430\u0443\u0437\u0435\u0440 \u043f\u0435\u0440\u0435\u0434 \u043f\u043e\u0432\u0442\u043e\u0440\u043e\u043c.")
            if attempt+1<len(attempts):
                print("JARVIS browser query: "+op+" timeout; bounded read retry")
                continue
        except OSError:
            pass
        # Nonzero helper exit or a repeated timeout is not a positive proof.
        return None
    return None


def _require_window(*,allow_start=True,return_tab=False):
    global _NATIVE_HWND, _NATIVE_VERIFIED
    with _START_LOCK:
        hwnd = _native_window()
        if not hwnd:
            windows=[h for h in dict.fromkeys(_browser_windows()) if _personal(h)]
            if len(windows)>1:
                raise BrowserUnavailable("Открыто несколько окон браузера. Выберите нужное окно и повторите команду.")
            if windows:
                hwnd=windows[0]
            elif not allow_start:
                raise BrowserUnavailable("Не вижу открытого браузера. Откройте его и повторите команду.")
            else:
                exe=find(_preferred_browser()) or _default_exe() or find("Microsoft Edge")
                if not exe or not os.path.isfile(exe):
                    raise BrowserUnavailable("Выберите установленный браузер в настройках.")
                subprocess.Popen([exe],cwd=str(Path(exe).parent),close_fds=True)
                for _ in range(60):
                    time.sleep(.2)
                    hwnd=_native_window()
                    if hwnd: break
                    if len([h for h in dict.fromkeys(_browser_windows()) if _personal(h)])>1:
                        raise BrowserUnavailable("Открыто несколько окон браузера. Выберите нужное окно.")
        if not hwnd:
            raise BrowserUnavailable("Не удалось дождаться браузера.")
        cached=_NATIVE_VERIFIED
        # For callers needing a document, one exact token+URL snapshot is
        # both admission and result. No redundant helper subprocess.
        selected=_native_tab(hwnd) if return_tab else None
        token=selected.get("tab_token") if return_tab else access(hwnd,"tab-id",timeout=1.5)
        if not token:
            _NATIVE_VERIFIED=None
            raise BrowserUnavailable("Не удалось подтвердить активную вкладку браузера.")
        fg=configure_user32().GetForegroundWindow()
        if (_personal(fg) and fg!=hwnd) or (cached and cached[0]==hwnd and cached[1]!=token and fg!=hwnd
                and len([h for h in dict.fromkeys(_browser_windows()) if _personal(h)])>1):
            _NATIVE_VERIFIED=None
            raise BrowserUnavailable("Окно или вкладка браузера изменились. Выберите нужную и повторите команду.")
        _NATIVE_HWND=hwnd
        _NATIVE_VERIFIED=(hwnd,token)
        return selected if return_tab else hwnd


def _native_front(hwnd=None, personal=False):
    """Активирует конкретное окно браузера и проверяет, что Windows передала ему фокус."""
    global _NATIVE_HWND
    hwnd = _native_window() if hwnd is None else hwnd
    if not (personal or native_enabled()) or not _personal(hwnd):
        return False
    try:
        user = configure_user32()
        if user.IsIconic(hwnd):
            user.ShowWindow(hwnd, 9)
        if user.GetForegroundWindow() != hwnd:
            # Never send Alt to an unrelated foreground app just to force activation.
            user.SetForegroundWindow(hwnd)
            time.sleep(0.12)
        ok = user.GetForegroundWindow() == hwnd
        if ok:
            _NATIVE_HWND = hwnd
        return bool(ok)
    except Exception:
        return False


def _native_tab(hwnd=None):
    hwnd = _native_window() if hwnd is None else hwnd
    title = "Открытый браузер"
    token, url = "", ""
    if hwnd:
        buf = ctypes.create_unicode_buffer(512)
        configure_user32().GetWindowTextW(hwnd, buf, len(buf))
        title = buf.value or title
        snapshot = access(hwnd, "snapshot", timeout=2.5, retry_query=True)
        if snapshot:
            token, _, url = snapshot.partition("\n")
    return {"id": "native:" + token, "title": title, "url": url, "type": "page",
            "native": True, "hwnd": hwnd, "tab_token": token}


def _required_tab(*,allow_start=False):
    """Capture selected document in the same guarded window admission."""
    return _require_window(allow_start=allow_start,return_tab=True)


def _native_target(tab, *, activate=False, address=False, check_url=False):
    """Pin the exact selected browser target; each guarded input gets a fresh check."""
    global _NATIVE_HWND, _NATIVE_VERIFIED
    hwnd = tab.get("hwnd")
    token = tab.get("tab_token")
    if not hwnd or not token or not _personal(hwnd):
        raise BrowserUnavailable("Не удалось однозначно определить вкладку браузера.")
    if activate and not _native_front(hwnd):
        raise BrowserUnavailable("Не удалось активировать окно браузера.")
    user = configure_user32()
    if user.GetForegroundWindow() != hwnd:
        raise BrowserUnavailable("Активное окно или вкладка изменились.")
    if address:
        # The matching C# address-focused helper checks TargetValid(hwnd,token)
        # before AND after the exact focused-address-control predicate.
        if check_url or access(hwnd, "address-focused", token, timeout=2.5, retry_query=True) != "":
            raise BrowserUnavailable("Фокус не подтверждён в адресной строке браузера.")
    elif check_url:
        # One combined selected-tab + document URL snapshot instead of a token-only probe.
        # The helper rechecks the selected token, not an OS-wide atomic lock.
        observed = access(hwnd, "snapshot", timeout=2.5, retry_query=True)
        observed_token, _, observed_url = (observed or "").partition("\n")
        expected_url=tab.get("url","")
        if observed_token==token and expected_url and not observed_url:
            # Same selected token, but a cold UIA document returned no address.
            # Read it once more without activating or sending input.
            if user.GetForegroundWindow()!=hwnd or not _personal(hwnd):
                raise BrowserUnavailable("\u0411\u0440\u0430\u0443\u0437\u0435\u0440 \u043f\u043e\u0442\u0435\u0440\u044f\u043b \u0444\u043e\u043a\u0443\u0441.")
            observed=access(hwnd,"snapshot",timeout=2.5)
            observed_token,_,observed_url=(observed or "").partition("\n")
        if observed_token and observed_token!=token:
            raise BrowserUnavailable("\u0410\u043a\u0442\u0438\u0432\u043d\u0430\u044f \u0432\u043a\u043b\u0430\u0434\u043a\u0430 \u0438\u043b\u0438 \u0430\u0434\u0440\u0435\u0441 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0438\u0441\u044c.")
        if not observed_token or (expected_url and not observed_url):
            raise BrowserUnavailable("\u0411\u0440\u0430\u0443\u0437\u0435\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b \u0432\u043a\u043b\u0430\u0434\u043a\u0443 \u0438\u043b\u0438 \u0430\u0434\u0440\u0435\u0441; \u043a\u043e\u043c\u0430\u043d\u0434\u0430 \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u0435\u043d\u0430. \u041f\u043e\u043f\u0440\u043e\u0431\u0443\u0439\u0442\u0435 \u0441\u043d\u043e\u0432\u0430.")
        if observed_url!=expected_url:
            raise BrowserUnavailable("\u0410\u043a\u0442\u0438\u0432\u043d\u0430\u044f \u0432\u043a\u043b\u0430\u0434\u043a\u0430 \u0438\u043b\u0438 \u0430\u0434\u0440\u0435\u0441 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0438\u0441\u044c.")
    elif access(hwnd, "tab-id", timeout=2.5, retry_query=True) != token:
        raise BrowserUnavailable("\u0410\u043a\u0442\u0438\u0432\u043d\u043e\u0435 \u043e\u043a\u043d\u043e \u0438\u043b\u0438 \u0432\u043a\u043b\u0430\u0434\u043a\u0430 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0438\u0441\u044c \u043b\u0438\u0431\u043e \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u044b.")
    if user.GetForegroundWindow() != hwnd:
        raise BrowserUnavailable("Браузер потерял фокус.")
    _NATIVE_HWND=hwnd
    _NATIVE_VERIFIED=(hwnd,token)
    return hwnd


def _url_matches_requested(requested, actual):
    """Conservative navigation confirmation; never claim unrelated redirects succeeded."""
    try:
        a, b = urllib.parse.urlsplit(requested), urllib.parse.urlsplit(actual)
        if a.scheme == "about":
            return requested == actual
        # YouTube's short-link redirect is safe only for the same strict video ID.
        def video_id(u):
            if (u.scheme != "https" or u.username or u.password or u.port not in (None,443)
                    or u.hostname not in {"youtube.com","www.youtube.com","m.youtube.com","music.youtube.com","youtu.be"}):
                return None
            parts=u.path.strip("/").split("/")
            if u.hostname=="youtu.be" and len(parts)==1:
                v=parts[0]
            elif u.path=="/watch":
                v=(urllib.parse.parse_qs(u.query).get("v") or [""])[0]
            elif len(parts)==2 and parts[0] in ("shorts","live"):
                v=parts[1]
            else:
                return None
            return v if re.fullmatch(r"[A-Za-z0-9_-]{11}",v) else None
        av,bv=video_id(a),video_id(b)
        if av and av==bv:
            return True
        def series_id(u):
            if (u.scheme!="https" or u.username or u.password or u.port not in (None,443)
                    or u.hostname not in {"www.supernatural-spn.com","supernatural-spn.com"}):
                return None
            if u.path.rstrip("/")=="/episodes":return (0,0)
            m=re.fullmatch(r"/episodes/(\d{1,2})-sezon-(\d{1,2})-seri(?:a|ya)(?:-\d+)?/?",u.path)
            if not m:return None
            season,episode=map(int,m.groups())
            counts=(22,22,16,22,22,22,23,23,23,23,23,23,23,20,20)
            return (season,episode) if 1<=season<=len(counts) and 1<=episode<=counts[season-1] else None
        ae,be=series_id(a),series_id(b)
        if ae is not None and ae==be and a.query==b.query and (not a.fragment or a.fragment==b.fragment):
            return True
        return (a.scheme in ("http", "https") and b.scheme in ("http", "https")
                and (a.scheme == b.scheme or (a.scheme, b.scheme) == ("http", "https"))
                and not a.username and not a.password and not b.username and not b.password
                and a.hostname == b.hostname and a.port == b.port
                and (a.path or "/") == (b.path or "/") and a.query == b.query
                and (not a.fragment or a.fragment == b.fragment))
    except ValueError:
        return False


def shortcut(*keys):
    # Use physical virtual-key codes even when the active keyboard layout is Russian.
    if ext.enabled():
        return ext.unsupported()
    codes={"ctrl":17,"shift":16,"alt":18,"tab":9,"enter":13,"esc":27,"left":37,"right":39}
    if not all(k in codes or re.fullmatch("[a-z0-9]",k) for k in keys):
        return pyautogui.hotkey(*keys)
    user=configure_user32()
    pressed=[]
    try:
        for key in keys:
            vk=codes[key] if key in codes else ord(key.upper())
            user.keybd_event(vk,0,0,0)
            pressed.append(vk)
    finally:
        for vk in reversed(pressed):user.keybd_event(vk,0,2,0)
    time.sleep(.08)


def _paste(text: str, check_focus=None) -> None:
    """Paste only into the currently verified destination; restore clipboard on failure."""
    value = str(text)
    if pyperclip is not None:
        previous = None
        try:
            previous = pyperclip.paste()
        except Exception:
            pass
        if check_focus:
            check_focus()
        try:
            pyperclip.copy(value)
            if check_focus:
                check_focus()
            shortcut("ctrl", "v")
            time.sleep(0.12)
        finally:
            if previous is not None:
                try:
                    # Do not overwrite clipboard changes made by the user meanwhile.
                    if pyperclip.paste() == value:
                        pyperclip.copy(previous)
                except Exception:
                    pass
        return
    if not value.isascii():
        raise RuntimeError("Для ввода кириллицы нужен pyperclip")
    if check_focus:
        check_focus()
        raise BrowserUnavailable("Для безопасного ввода в браузере нужен pyperclip.")
    pyautogui.write(value, interval=0.005)

def _app_path_exe(exe_name: str):
    """Find an installed browser through the Windows App Paths registry."""
    if os.name != "nt":
        return None
    try:
        import winreg
        key_path = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE,
                     winreg.HKEY_CLASSES_ROOT):
            try:
                with winreg.OpenKey(root, key_path) as key:
                    value = os.path.expandvars(str(winreg.QueryValueEx(key, None)[0]).strip().strip('"'))
                if os.path.isfile(value):
                    return value
            except OSError:
                continue
    except (ImportError, OSError):
        pass
    return None


def find(name):
    name = BROWSER_ALIASES.get(name, name)
    if name in ("Браузер по умолчанию", "Системный браузер"):
        exe = _default_exe()
        return exe if exe and os.path.isfile(exe) else None
    rels = BROWSERS.get(name, ())
    roots = []
    for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "LOCALAPPDATA", "APPDATA"):
        value = os.environ.get(key)
        if value and value not in roots:
            roots.append(value)
    for root in roots:
        for rel in rels:
            path = os.path.join(root, rel)
            if os.path.isfile(path):
                return path
    commands = {"Google Chrome": ("chrome", "chrome.exe"),
                "Microsoft Edge": ("msedge", "msedge.exe"),
                "Opera GX": ("opera", "opera.exe"), "Opera": ("opera", "opera.exe"),
                "Brave": ("brave", "brave.exe"), "Яндекс Браузер": ("browser", "browser.exe"),
                "Vivaldi": ("vivaldi", "vivaldi.exe"), "Chromium": ("chromium", "chrome.exe")}
    for command in commands.get(name, ()):
        path = shutil.which(command)
        if path and os.path.isfile(path):
            return path
    exe_names = {"Google Chrome": "chrome.exe", "Microsoft Edge": "msedge.exe",
                 "Opera GX": "opera.exe", "Opera": "opera.exe", "Brave": "brave.exe",
                 "Яндекс Браузер": "browser.exe", "Vivaldi": "vivaldi.exe", "Chromium": "chrome.exe"}
    if name in exe_names:
        path = _app_path_exe(exe_names[name])
        if path:
            return path
    if name == "Google Chrome":
        for env_key in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
            root = os.environ.get(env_key)
            if root:
                candidate = os.path.join(root, "Google", "Chrome", "Application", "chrome.exe")
                if os.path.isfile(candidate):
                    return candidate
    return None

def default_browser():
    return "Браузер по умолчанию" if find("Браузер по умолчанию") else None


def available_browsers():
    names = [name for name in BROWSERS if find(name)]
    exe = _default_exe()
    if exe and os.path.isfile(exe):
        label = "Браузер по умолчанию"
        if label not in names:
            names.append(label)
    return names

def _devtools_version():
    """Accept only the loopback DevTools endpoint owned by the selected port."""
    try:
        data = json.loads(_get("/json/version", timeout=.5))
        ws_url = str(data.get("webSocketDebuggerUrl", "")) if isinstance(data, dict) else ""
        parsed = urllib.parse.urlsplit(ws_url)
        api_port = urllib.parse.urlsplit(API).port
        if (isinstance(data, dict) and data.get("Browser") and parsed.scheme == "ws"
                and parsed.hostname in ("127.0.0.1", "localhost", "::1")
                and parsed.port == api_port and parsed.path.startswith("/devtools/")):
            return data
    except Exception:
        pass
    return None


def _profile_start_lock(profile):
    """Cross-process lock: concurrent commands must not spawn extra Chromium instances."""
    class _Lock:
        def __enter__(self):
            _START_LOCK.acquire()
            self.file = None
            try:
                if os.name == "nt":
                    import msvcrt
                    lock_path = profile / ".jarvis_browser_start.lock"
                    self.file = open(lock_path, "a+b")
                    self.file.seek(0, os.SEEK_END)
                    if self.file.tell() == 0:
                        self.file.write(b"0")
                        self.file.flush()
                    deadline = time.monotonic() + 25.0
                    while True:
                        try:
                            self.file.seek(0)
                            msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
                            break
                        except OSError:
                            if time.monotonic() >= deadline:
                                raise RuntimeError("Другой процесс JARVIS слишком долго запускает браузер. Не создаю второе окно; повторите команду через несколько секунд.")
                            time.sleep(0.1)
                return self
            except Exception:
                if self.file is not None:
                    self.file.close()
                    self.file = None
                _START_LOCK.release()
                raise
        def __exit__(self, exc_type, exc, tb):
            if self.file is not None:
                import msvcrt
                try:
                    self.file.seek(0)
                    msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
                finally:
                    self.file.close()
            _START_LOCK.release()
    return _Lock()


def _pid_alive(pid):
    """Check a process without truncating its HANDLE on 64-bit Windows."""
    if not pid or os.name != "nt":
        return False
    try:
        kernel = configure_kernel32()
        handle = kernel.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        code = ctypes.c_ulong()
        try:
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == 259)
        finally:
            kernel.CloseHandle(handle)
    except Exception as exc:
        print("JARVIS browser process check:", exc)
        return False


def _profile_processes(profile):
    """Return (pid, exe, debugging_port) for Chromium processes using this exact JARVIS profile."""
    if os.name != "nt":
        return []
    import psutil
    target = os.path.normcase(os.path.abspath(profile))
    found = []
    for process in psutil.process_iter(["name"]):
        exe = (process.info["name"] or "").lower()
        if exe not in CHROMIUM_EXE_NAMES:
            continue
        try:
            args = process.cmdline()
        except (psutil.Error, OSError):
            continue
        flags = {}
        for index, arg in enumerate(args):
            key, sep, value = arg.partition("=")
            if key in ("--user-data-dir", "--remote-debugging-port"):
                flags[key] = value if sep else (args[index+1] if index+1 < len(args) else "")
        folder = flags.get("--user-data-dir")
        if not folder or os.path.normcase(os.path.abspath(folder)) != target:
            continue
        if any(arg.startswith("--type=") for arg in args):
            continue
        try:
            port = int(flags.get("--remote-debugging-port", 0))
        except ValueError:
            port = 0
        found.append((process.pid, exe, port))
    return found


def _profile_window_handles(profile):
    """Get visible top-level windows owned by the JARVIS-profile Chromium processes."""
    if os.name != "nt" or profile is None:
        return []
    pid = _BROWSER_PID if profile == _ACTIVE_PROFILE else None
    pids = {pid} if pid and _pid_alive(pid) else {
        pid for pid, _exe, _port in _profile_processes(profile)
    }
    if not pids:
        return []
    user = configure_user32()
    found = []
    callback = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    user.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user.GetWindowThreadProcessId.restype = ctypes.c_ulong
    user.EnumWindows.argtypes = [callback, ctypes.c_void_p]
    user.EnumWindows.restype = ctypes.c_int
    def visit(hwnd, _):
        if user.IsWindow(hwnd):
            pid = ctypes.c_ulong()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids:
                class_buf = ctypes.create_unicode_buffer(128)
                try:
                    user.GetClassNameW(hwnd, class_buf, len(class_buf))
                    class_name = class_buf.value
                except Exception:
                    class_name = ""
                # Chromium's top-level browser frame class stays stable while the
                # page title may be blank, localized, or still loading.
                if not class_name or class_name.startswith("Chrome_WidgetWin"):
                    found.append(hwnd)
        return True
    user.EnumWindows(callback(visit), 0)
    return found


def _focus_hwnd(hwnd):
    """Restore/maximize and foreground one exact JARVIS window using pointer-safe Win32 calls."""
    if os.name != "nt" or not hwnd:
        return False
    try:
        user = configure_user32()
        kernel = configure_kernel32()
        # Restore first, then maximize only if the saved placement was maximized.
        # Calling SW_SHOWMAXIMIZED unconditionally can preserve a stale/off-screen
        # placement after monitor changes; SW_RESTORE lets Windows recalculate it.
        was_iconic = bool(user.IsIconic(hwnd))
        user.ShowWindow(hwnd, 9)  # SW_RESTORE
        user.BringWindowToTop(hwnd)
        try:
            # Keep the window top-level/visible without changing its size or position.
            user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)
        except Exception:
            pass
        if not user.IsWindowVisible(hwnd):
            user.ShowWindow(hwnd, 5)  # SW_SHOW
        foreground = user.GetForegroundWindow()
        target_pid = ctypes.c_ulong()
        foreground_pid = ctypes.c_ulong()
        target_thread = user.GetWindowThreadProcessId(hwnd, ctypes.byref(target_pid))
        foreground_thread = user.GetWindowThreadProcessId(foreground, ctypes.byref(foreground_pid)) if foreground else 0
        current_thread = kernel.GetCurrentThreadId()
        if target_pid.value:
            try:
                user.AllowSetForegroundWindow(target_pid.value)
            except Exception:
                pass
        attached = []
        try:
            for thread_id in {target_thread, foreground_thread}:
                if thread_id and thread_id != current_thread and user.AttachThreadInput(current_thread, thread_id, True):
                    attached.append(thread_id)
            if foreground != hwnd:
                # A brief Alt press allows a normal foreground transition on Windows.
                user.keybd_event(0x12, 0, 0, 0)
                user.keybd_event(0x12, 0, 2, 0)
            user.SetForegroundWindow(hwnd)
            user.SetActiveWindow(hwnd)
            user.SetFocus(hwnd)
            user.BringWindowToTop(hwnd)
        finally:
            for thread_id in reversed(attached):
                user.AttachThreadInput(current_thread, thread_id, False)
        time.sleep(0.25)
        return bool(user.IsWindow(hwnd) and user.IsWindowVisible(hwnd) and user.GetForegroundWindow() == hwnd)
    except Exception as exc:
        print("JARVIS browser window activation:", exc)
        return False


class BrowserUnavailable(RuntimeError):
    pass


def _preferred_browser():
    name = opt("browser", "Google Chrome")
    return BROWSER_ALIASES.get(name, name)


def _browser_candidates(preferred):
    order = (preferred, "Google Chrome", "Microsoft Edge", "Brave", "Яндекс Браузер",
             "Opera GX", "Opera", "Vivaldi", "Chromium")
    seen = set()
    for name in order:
        exe = find(name)
        if not exe or Path(exe).name.lower() not in CHROMIUM_EXE_NAMES:
            continue
        key = os.path.normcase(os.path.realpath(exe))
        if key in seen:
            continue
        seen.add(key)
        yield name, exe
        if Path(exe).name.lower() == "opera.exe":
            launcher = Path(exe).with_name("launcher.exe")
            if launcher.is_file():
                yield name, str(launcher)


def _browser_attempts(preferred):
    legacy = data_path("browser_profile")
    try:
        owner = (legacy / "jarvis_browser_family.txt").read_text("ascii").strip()
    except (OSError, UnicodeError):
        owner = None
    for name, exe in _browser_candidates(preferred):
        family = Path(exe).stem.lower()
        if family in ("opera", "launcher"):
            family = "opera-gx" if "opera gx" in exe.casefold() else "opera"
        if family == owner or (owner is None and name == preferred):
            profile = legacy
        else:
            profile = data_path("browser_fallbacks") / family
        yield name, exe, profile, family


def _set_endpoint(profile, pid, port):
    global API, _BROWSER_PID, _ACTIVE_PROFILE, current_id, _NATIVE_HWND, _NATIVE_VERIFIED, _ENDPOINT_READY
    url = f"http://127.0.0.1:{port}"
    if profile != _ACTIVE_PROFILE or API != url or pid != _BROWSER_PID:
        current_id = None
        _ENDPOINT_READY = False
    API, _ACTIVE_PROFILE, _BROWSER_PID = url, profile, pid
    _NATIVE_HWND = None
    _NATIVE_VERIFIED = None


def _attach_existing(profile, rows=None):
    if rows is None:
        rows = _profile_processes(profile)
    for pid, _exe, port in rows:
        if 0 < port < 65536:
            _set_endpoint(profile, pid, port)
            if version := _devtools_version():
                return version
    return None


def _finish_start(version, force_new):
    global current_id, _ENDPOINT_READY, _NATIVE_HWND, _NATIVE_VERIFIED
    _ENDPOINT_READY = True
    from . import adfilter
    adfilter.ensure(version, API)
    _NATIVE_HWND = None
    _NATIVE_VERIFIED = None
    if force_new:
        tab = json.loads(_get("/json/new?about:blank", "PUT"))
        if tab.get("webSocketDebuggerUrl"):
            call(tab, "Page.bringToFront")
        current_id = tab.get("id")
        if not current_id:
            raise BrowserUnavailable("Браузер JARVIS не смог создать вкладку.")
    return version


def _launch_managed(exe, profile):
    profile.mkdir(parents=True, exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    args = [exe, "--remote-debugging-address=127.0.0.1", f"--remote-debugging-port={port}",
            "--user-data-dir=" + str(profile), "--no-first-run", "--no-default-browser-check",
            "--disable-background-mode", "--new-window", "--start-maximized", "about:blank"]
    process = subprocess.Popen(args, cwd=str(Path(exe).parent), close_fds=True)
    _set_endpoint(profile, process.pid, port)
    deadline = time.monotonic() + 12
    exit_deadline = None
    while time.monotonic() < deadline:
        code = process.poll()
        if code is None:
            if version := _devtools_version():
                return version
        else:
            # Opera and other launchers can hand off to a new browser PID.
            if exit_deadline is None:
                exit_deadline = time.monotonic() + 2
            if version := _attach_existing(profile):
                return version
            if time.monotonic() >= exit_deadline:
                raise BrowserUnavailable(f"процесс завершился с кодом {code & 0xffffffff} (0x{code & 0xffffffff:08X})")
        time.sleep(.15)
    raise BrowserUnavailable("процесс запущен, но локальное управление не ответило за 12 секунд")


def start(force_new=False):
    if ext.enabled():
        return ext.current()
    if force_new:
        tab=_required_tab(allow_start=True)
        hwnd=tab["hwnd"]
        open_existing(hwnd,"about:blank",True,expected_tab=tab)
    else:
        hwnd=_require_window()
    return {"Browser":_window_exe(hwnd)}


def start_managed(force_new=False):
    global _ACTIVE_PREFERENCE, _ENDPOINT_READY
    if ext.enabled():
        return ext.unsupported()
    preferred = _preferred_browser()
    lock_profile = data_path("browser_profile")
    lock_profile.mkdir(parents=True, exist_ok=True)
    with _profile_start_lock(lock_profile):
        if (_ENDPOINT_READY and _ACTIVE_PREFERENCE == preferred and _pid_alive(_BROWSER_PID)
                and (version := _devtools_version())):
            return _finish_start(version, force_new)
        _ENDPOINT_READY = False
        attempts = list(_browser_attempts(preferred))
        if not attempts:
            raise BrowserUnavailable("Не найден браузер для JARVIS. Для управления сайтами установите Chrome, Edge или Opera GX.")
        from .browser_setup import _log_connection_failure
        failures = []
        for name, exe, profile, family in attempts:
            rows = _profile_processes(profile)
            version = _attach_existing(profile, rows)
            if version is None:
                try:
                    if rows:
                        raise BrowserUnavailable("профиль JARVIS уже открыт, но локальное управление не отвечает")
                    version = _launch_managed(exe, profile)
                except (OSError, BrowserUnavailable) as exc:
                    failures.append(f"{name}: {exc}")
                    _log_connection_failure(name, "Запуск браузера JARVIS", str(exc), details=str(exe))
                    continue
            if profile == lock_profile:
                try:
                    (profile / "jarvis_browser_family.txt").write_text(family, "ascii")
                except OSError:
                    pass
            if name != preferred:
                print("JARVIS: используется резервный браузер", name)
            _ACTIVE_PREFERENCE = preferred
            return _finish_start(version, force_new)
        raise BrowserUnavailable("Не удалось открыть браузер JARVIS. " + " | ".join(failures)
                                 + ". Подробности в browser_connection_failures.log.")


# Strict, user-facing manual launch only. The normal paired/browser APIs
# below never fall back; this operation deliberately does not access tabs,
# use OS coordinates, attach to a profile, or claim any page/player state.
_MANUAL_BROWSER_OPEN = re.compile(r"(?:открой|запусти) (?:мне |мой |наш )?браузер(?: джарвис[а]?)?")
_MANUAL_YOUTUBE_HOME = re.compile(r"(?:открой|запусти) (?:мне )?(?:ютуб|youtube)")
_MANUAL_YOUTUBE_SEARCH = re.compile(r"(?:открой|найди|поищи|покажи) (?:мне )?(?:в|на) (?:ютубе?|youtube) (.+)", re.I)
_MANUAL_YOUTUBE_CONTEXT = re.compile(r"(?:^|\s)(?:затем|потом|далее|после этого|и открой|и включи|и выбери|и запусти|и закрой|и поставь|и выключи|из списка|из результатов|первое видео|второе видео|третье видео|это видео|тот ролик|этот ролик|следующее видео|предыдущее видео)(?:\s|$)")
_MANUAL_BROWSER_NAMES = {"Google Chrome":"chrome.exe","Microsoft Edge":"msedge.exe","Opera GX":"opera.exe","Opera":"opera.exe","Brave":"brave.exe","Яндекс Браузер":"browser.exe","Vivaldi":"vivaldi.exe","Chromium":("chromium.exe","chrome.exe")}

def manual_open_intent(text):
    if type(text) is not str or len(text)>300 or any(ord(c)<32 or 127<=ord(c)<160 for c in text):
        return None
    text=" ".join(text.strip().split()).rstrip(".!?").strip()
    norm=text.lower().replace("ё","е")
    if _MANUAL_BROWSER_OPEN.fullmatch(norm):return ("browser",None)
    if _MANUAL_YOUTUBE_HOME.fullmatch(norm):return ("youtube_home",None)
    match=_MANUAL_YOUTUBE_SEARCH.fullmatch(text)
    if not match:return None
    query=match.group(1).strip()
    if not query or len(query)>200 or any(c in query for c in ";|`"):
        return None
    if _MANUAL_YOUTUBE_CONTEXT.search(query.lower().replace("ё","е")) or re.fullmatch(r"(?:номер )?(?:\d+|первое|первый|один|второе|второй|два|третье|третий|три|четвертое|четвертый|четыре|пятое|пятый|пять|шестое|шестой|шесть|седьмое|седьмой|семь|восьмое|восьмой|восемь|девятое|девятый|девять|десятое|десятый|десять|следующее|следующий|предыдущее|предыдущий|любое|любой|видео|ролик)\s*(?:видео|ролик)?",query.lower().replace("ё","е")):
        return None
    return ("youtube_search",query)

def manual_open_disconnected(text):
    """Return a status string only for an explicit manual-launch intent.

    None means the existing strict route must handle it. No retry after a
    paired request or any uncertain mutating operation is ever performed.
    """
    intent=manual_open_intent(text)
    if intent is None or not ext.enabled() or ext.browser_bridge.connected():return None
    kind,query=intent
    # Explicit browser preference wins; then the last user-chosen installer
    # browser. With neither, use the registered HTTPS default (never the
    # historical implicit Chrome default).
    preference=opt("browser",None)
    if preference is None or preference=="":
        last=opt("browser_extension_last_browser",None)
        if last not in (None,"edge","chrome"):
            raise RuntimeError("Выберите браузер в настройках JARVIS.")
        preference={"edge":"Microsoft Edge","chrome":"Google Chrome",None:"Браузер по умолчанию"}[last]
    if type(preference) is not str:raise RuntimeError("Выберите браузер в настройках JARVIS.")
    preference=BROWSER_ALIASES.get(preference,preference)
    exe=find(preference)
    if not exe:raise RuntimeError("Выбранный браузер не найден. Проверьте браузер в настройках JARVIS.")
    path=Path(exe)
    if not path.is_absolute():raise RuntimeError("Путь выбранного браузера не подтверждён.")
    try:path=path.resolve(strict=True)
    except OSError:raise RuntimeError("Путь выбранного браузера не подтверждён.") from None
    name=path.name.lower()
    expected=_MANUAL_BROWSER_NAMES.get(preference)
    # The explicit system-default setting may return any known supported
    # Chromium executable; it must still be a real absolute file.
    if preference in ("Браузер по умолчанию","Системный браузер"):
        valid=name in CHROMIUM_EXE_NAMES
    else:
        valid=expected is not None and (name in expected if isinstance(expected,tuple) else name==expected)
    if not valid or not path.is_file():raise RuntimeError("Исполняемый файл выбранного браузера не подтверждён.")
    publisher={"msedge.exe":"Microsoft Corporation","chrome.exe":"Google LLC"}.get(name)
    if preference not in ("Google Chrome","Microsoft Edge","Браузер по умолчанию","Системный браузер"):publisher=None
    if publisher is None:
        raise RuntimeError("Ручной запуск без расширения поддерживает проверенные Edge и Chrome. Выберите браузер в настройках.")
    try:
        from .windows_publisher import verify_publisher
        trusted=verify_publisher(path,publisher)
    except Exception:trusted=False
    if trusted is not True:raise RuntimeError("Windows не подтвердила подпись выбранного браузера.")
    args=[str(path)]
    if kind=="youtube_home":args.append("https://www.youtube.com/")
    elif kind=="youtube_search":args.append("https://www.youtube.com/results?search_query="+urllib.parse.quote(query,safe=""))
    # Pairing may have completed while resolving a browser; in that case
    # let the existing verified operation run, rather than use manual mode.
    if not ext.enabled() or ext.browser_bridge.connected():return None
    try:subprocess.Popen(args,shell=False)
    except OSError:raise RuntimeError("Не удалось передать запрос выбранному браузеру.") from None
    return ("Передал запрос на запуск браузера. Связь расширения не подтверждена; "
            "вкладками и плеером пока управлять не могу." if kind=="browser" else
            "Передал запрос YouTube выбранному браузеру. Открытие страницы и воспроизведение не подтверждены. "
            "Для управления вкладками и выбора видео подключите расширение в настройках.")

def open_browser():
    """Start/attach to the one JARVIS profile, restore its window and verify the window handle."""
    if ext.enabled():
        return ext.activate(ext.current())
    if beta.enabled():
        if not activate():
            raise RuntimeError("Не удалось показать окно вашего браузера.")
        return True
    if native_enabled():
        tab=_required_tab(allow_start=True)
        _native_target(tab,activate=True)
        return True
    version = start()
    if not version:
        raise RuntimeError("Браузер JARVIS не ответил на локальный интерфейс управления (DevTools).")
    last_error = None
    for _ in range(3):
        if activate():
            return True
        time.sleep(0.35)
        try:
            handles = _profile_window_handles(_ACTIVE_PROFILE)
            last_error = "Процесс браузера запущен, но Windows не вернула его видимое окно" if not handles else "Окно найдено, но Windows не передала ему фокус"
        except Exception as exc:
            last_error = str(exc)
    raise RuntimeError("Не удалось показать окно браузера JARVIS. " + str(last_error or "Проверьте панель задач и разрешения Windows."))

def tabs():
    if ext.enabled():
        return ext.tabs()
    if beta.enabled():
        return beta.tabs()
    if native_enabled():
        return [_required_tab()]
    start()
    rows = [t for t in json.loads(_get("/json/list")) if t.get("type") == "page"]
    if not rows:
        try:
            rows = [json.loads(_get("/json/new?about:blank", "PUT"))]
        except Exception as exc:
            raise RuntimeError("Браузер JARVIS открылся, но в нём нет доступной вкладки: %s" % exc)
    return rows


def call(tab, method, **params):
    if ext.enabled() or tab.get("extension"):
        return ext.unsupported()
    if tab.get("beta"):
        return beta.cdp(tab, method, params)
    endpoint = urllib.parse.urlsplit(str(tab.get("webSocketDebuggerUrl", "")))
    api_port = urllib.parse.urlsplit(API).port
    if (endpoint.scheme != "ws" or endpoint.hostname not in ("127.0.0.1", "localhost", "::1")
            or endpoint.port != api_port or not endpoint.path.startswith("/devtools/")):
        raise RuntimeError("Отклонён недоверенный адрес локального DevTools")
    ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=10, suppress_origin=True)
    try:
        ws.send(json.dumps({"id": 1, "method": method, "params": params}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") == 1:
                if msg.get("error"):
                    raise RuntimeError(str(msg["error"].get("message", "CDP command failed")))
                return msg.get("result", {})
    finally:
        ws.close()


current_id = None


def focus(tab):
    global current_id
    if ext.enabled() or (tab and tab.get("extension")):
        return ext.activate(tab)
    current_id = tab["id"]
    if tab.get("beta"):
        beta.on_tab(tab, "activate")
        return
    if tab.get("native"):
        _native_target(tab, activate=True)
    else:
        call(tab, "Page.bringToFront")
        activate()


def current():
    """Return the active browser document and its captured native tab identity."""
    global _NATIVE_HWND
    if ext.enabled():
        return ext.current()
    if beta.enabled():
        return beta.current()
    if native_enabled():
        return _required_tab()
    all_tabs = tabs()
    if not all_tabs:
        raise RuntimeError("В браузере JARVIS нет открытых вкладок")
    visible = [t for t in all_tabs if js(t, "document.visibilityState") == "visible"]
    selected = next((t for t in visible if t["id"] == current_id), None)
    return selected or (visible or all_tabs)[0]


def js(tab, code):
    if ext.enabled() or tab.get("extension"):
        return ext.unsupported()
    if tab.get("native"):
        if code.startswith("document.body.innerText.slice("):
            _native_target(tab)
            return access(tab["hwnd"],"read",tab["tab_token"])
        return None
    r = call(tab, "Runtime.evaluate", expression=code, returnByValue=True, userGesture=True)
    result = r.get("result", {})
    if result.get("exceptionDetails"):
        raise RuntimeError(str(result["exceptionDetails"].get("text", "JavaScript execution failed")))
    return result.get("value")


def _profile_browser_hwnd():
    """Find the browser window belonging to JARVIS's dedicated profile."""
    if native_enabled():
        return _required_tab()["hwnd"]
    try:
        handles = _profile_window_handles(_ACTIVE_PROFILE)
        if not handles:
            return None
        user = configure_user32()
        foreground = user.GetForegroundWindow()
        return foreground if foreground in handles else handles[0]
    except Exception:
        return None


def fullscreen(enabled=True):
    """Ensure the active JARVIS browser window is fullscreen (F11), not just maximized."""
    if ext.enabled():
        return ext.fullscreen(enabled)
    enabled = bool(enabled)
    if beta.enabled():
        return bool(beta.fullscreen(enabled))
    if os.name != "nt":
        return False
    native_tab = _required_tab() if native_enabled() else None
    if native_tab:
        _native_target(native_tab, activate=True)
        hwnd = native_tab["hwnd"]
    else:
        if not _ENDPOINT_READY and not _NATIVE_HWND:
            start()
        hwnd = _profile_browser_hwnd()
    if not hwnd:
        raise RuntimeError("Не удалось определить окно браузера JARVIS для полноэкранного режима.")
    if not native_tab and not _focus_hwnd(hwnd):
        raise RuntimeError("Не удалось активировать окно браузера перед переключением полноэкранного режима.")
    user = configure_user32()
    def is_fullscreen():
        # F11 removes WS_CAPTION from Chromium's top-level frame; maximized
        # windows retain the caption style. This distinguishes the two states.
        style = int(user.GetWindowLongW(hwnd, -16)) & 0xFFFFFFFF
        return not bool(style & 0x00C00000)  # WS_CAPTION
    current = is_fullscreen()
    if current != enabled:
        if native_tab:
            _native_target(native_tab)
        pyautogui.press("f11")
        time.sleep(0.35)
    if is_fullscreen() != enabled:
        raise RuntimeError("Windows не подтвердил переключение полноэкранного режима браузера.")
    return True


def _auto_fullscreen_after_navigation(url):
    try:
        if urllib.parse.urlsplit(str(url)).scheme in ("http", "https") and bool(opt("browser_fullscreen_on_navigation", True)):
            fullscreen(True)
    except Exception as exc:
        # Navigation should still succeed if the browser refuses its window state.
        print("JARVIS browser fullscreen:", exc)


def open_url(url, new_tab=False, *, allow_start=True):
    """Navigate in JARVIS's one browser window; reject unsafe URL schemes."""
    raw_url = str(url).strip()
    parsed = urllib.parse.urlsplit(raw_url)
    if parsed.scheme not in ("http", "https", "about"):
        raise ValueError("Разрешены только HTTP(S)-сайты и about:blank")
    if parsed.scheme == "about" and raw_url.lower() != "about:blank":
        raise ValueError("Разрешена только пустая служебная вкладка about:blank")
    if parsed.scheme in ("http", "https") and (not parsed.hostname or parsed.username or parsed.password):
        raise ValueError("Некорректный адрес сайта")
    url = raw_url
    if ext.enabled():
        tab = ext.open_url(url, new_tab)
        return tab
    if beta.enabled():
        # The extension focuses the exact target tab/window; never perform a second
        # global HWND/title lookup that could activate a different browser.
        tab = beta.open_url(url, new_tab)
        _auto_fullscreen_after_navigation(url)
        return tab
    if native_enabled():
        tab=_required_tab(allow_start=allow_start)
        return open_existing(tab["hwnd"],url,new_tab,expected_tab=tab)
    start()
    if new_tab:
        tab = json.loads(_get("/json/new?" + urllib.parse.quote(str(url), safe=":/?=&%#"), "PUT"))
        focus(tab)
        _auto_fullscreen_after_navigation(url)
        return tab
    tab = current()
    call(tab, "Page.bringToFront")
    result = call(tab, "Page.navigate", url=str(url))
    if result.get("errorText"):
        raise RuntimeError("Chromium не смог открыть страницу: " + str(result["errorText"]))
    tab["url"] = str(url)
    for _ in range(40):
        try:
            state = js(tab, "document.readyState")
            if state in ("interactive", "complete"):
                break
        except Exception:
            pass
        time.sleep(0.1)
    try:
        tab["title"] = str(js(tab, "document.title") or tab.get("title", ""))
    except Exception:
        pass
    activate()
    _auto_fullscreen_after_navigation(url)
    return tab

def close(tab):
    if ext.enabled() or (tab and tab.get("extension")):
        return ext.close(tab)
    if tab.get("beta"):
        return bool(beta.on_tab(tab, "close"))
    if tab.get("native"):
        try:
            _native_target(tab, activate=True)
            shortcut("ctrl", "w")
        except BrowserUnavailable:
            return False
    else:
        _get("/json/close/" + tab["id"])
    return True


def by_number(n):
    """Select a valid tab by native verified index or the existing beta path."""
    return go(n)


def key(tab, name, code, vk, mods=0, text=""):
    if ext.enabled() or tab.get("extension"):
        return ext.unsupported()
    if tab.get("native"):
        modifiers = []
        if mods & 1: modifiers.append("alt")
        if mods & 2: modifiers.append("ctrl")
        if mods & 4: modifiers.append("win")
        if mods & 8: modifiers.append("shift")
        # Activation includes fresh token and foreground proof immediately
        # before the shortcut; preserve both clipboard guards after copy.
        _native_target(tab, activate=True)
        if modifiers:
            shortcut(*modifiers, name.lower())
        elif text:
            _paste(text, lambda: _native_target(tab))
        else:
            pyautogui.press(name.lower())
        return
    base = dict(key=name, code=code, windowsVirtualKeyCode=vk, modifiers=mods)
    call(tab, "Input.dispatchKeyEvent", type="keyDown" if text else "rawKeyDown", text=text, **base)
    call(tab, "Input.dispatchKeyEvent", type="keyUp", **base)


def enter(tab):
    if ext.enabled() or tab.get("extension"):
        return ext.unsupported()
    if tab.get("native"):
        _native_target(tab, activate=True)
        shortcut("enter")
    else:
        key(tab, "Enter", "Enter", 13, text="\r")


def type_text(tab, text):
    if ext.enabled() or tab.get("extension"):
        return ext.unsupported()
    if tab.get("native"):
        _native_target(tab, activate=True)
        _paste(str(text), lambda: _native_target(tab))
    else:
        call(tab, "Input.insertText", text=str(text))

def norm(s):
    return re.findall(r"\w+", s.lower().replace("ё", "е"))

def latin(w):
    return "".join(dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюя",
        "a,b,v,g,d,e,zh,z,i,y,k,l,m,n,o,p,r,s,t,u,f,h,ts,ch,sh,sch,,y,,e,yu,ya".split(","))).get(c, c) for c in w)

def like(a, b):
    if a == b:
        return 1.0
    stem = max(4, len(a) - 3)  # окончания не важны: сверхъестественные/-ое
    if len(a) >= 4 and a[:stem] == b[:stem]:
        return 0.95
    return difflib.SequenceMatcher(None, a, b).ratio()

def _tab_rank(query, tab):
    # The extension deliberately redacts private/unknown URLs as None.
    # urlparse(None) returns a bytes netloc: never concatenate it with a
    # title, and never rank or activate a redacted tab by its display label.
    if type(query) is not str or type(tab) is not dict:
        return None
    title,url=tab.get("title"),tab.get("url")
    if (type(title) is not str or type(url) is not str or not 1<=len(url)<=8192
            or any(ord(c)<=32 or 127<=ord(c)<160 for c in url)):
        return None
    try:
        parsed=urllib.parse.urlparse(url)
        blank=url in {
            "about:blank","about:newtab","edge://newtab","edge://newtab/",
            "edge://new-tab-page","edge://new-tab-page/","chrome://newtab",
            "chrome://newtab/","chrome://new-tab-page","chrome://new-tab-page/"}
        if not blank and (parsed.scheme not in ("http","https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or (parsed.port is not None and not 1<=parsed.port<=65535)):
            return None
        if type(parsed.netloc) is not str:return None
    except ValueError:
        return None
    words=norm(title+" "+parsed.netloc)
    q=norm(query)
    if not q or not words:return 0.0
    return sum(max(like(v,w) for w in words for v in (x,latin(x))) for x in q)/len(q)


def score(query, tab):
    value=_tab_rank(query,tab)
    return 0.0 if value is None else value


def match(query, limit=0.75):
    # Drop unknown tab targets rather than treating them as zero-scored
    # candidates, even if a caller supplies a zero matching threshold.
    found=[(value,t) for t in tabs() if (value:=_tab_rank(query,t)) is not None]
    best=max(found,key=lambda p:p[0],default=(0,None))
    return best[1] if best[0]>=limit else None

def activate():
    """Activate the selected tab; in Beta the extension's Window API is authoritative."""
    if ext.enabled():
        return ext.activate(ext.current())
    if beta.enabled():
        try:
            tab = beta.current()
            # chrome.windows.update(..., {focused:true}) is the authoritative operation.
            # Native HWND/title matching is best-effort only: some browsers localize or
            # temporarily blank the window title, which must not turn a success into failure.
            # chrome.tabs.update + chrome.windows.update in the extension are
            # authoritative. A native title-based focus pass can select another window.
            beta.on_tab(tab, "activate")
            return True
        except Exception as exc:
            print("JARVIS beta activation:", exc)
            return False
    if os.name != "nt":
        return False
    if native_enabled():
        tab=_required_tab()
        _native_target(tab,activate=True)
        return True
    profile = _ACTIVE_PROFILE
    if profile is None:
        return False
    try:
        # Do not call start() here: callers often have just called it, and we must not spawn a window.
        handles = _profile_window_handles(profile)
        if not handles:
            # A tab title is not a stable way to identify a Chromium window (it may be blank while loading).
            # The exact process id is the authority; the profile-process lookup can lag a fraction of a second.
            deadline = time.time() + 8.0
            while time.time() < deadline and not handles:
                time.sleep(0.1)
                handles = _profile_window_handles(profile)
        if not handles:
            return False
        # Prefer the last foreground window if it belongs to this profile, otherwise the first exact PID match.
        user = configure_user32()
        foreground = user.GetForegroundWindow()
        hwnd = foreground if foreground in handles else handles[0]
        if not _focus_hwnd(hwnd):
            # Retry once after a short delay; Windows can deny the first foreground request during creation.
            time.sleep(0.15)
            return _focus_hwnd(hwnd)
        try:
            if not _NATIVE_HWND:
                tab = current()
                call(tab, "Page.bringToFront")
        except Exception as exc:
            print("JARVIS browser tab activation:", exc)
        return True
    except Exception as exc:
        print("JARVIS browser activation:", exc)
        return False

def _beta_front(title):
    """Выводит вперёд окно пользовательского браузера с этой вкладкой, не меняя его размер."""
    if os.name != "nt":
        return True
    try:
        user = configure_user32()
        windows = []
        for hwnd in _browser_windows():
            buf = ctypes.create_unicode_buffer(512)
            user.GetWindowTextW(hwnd, buf, len(buf))
            windows.append((hwnd, buf.value))
        matches = [h for h, name in windows if title and name.startswith(title[:60])]
        if not matches and len(windows) == 1:
            matches = [windows[0][0]]
        if not matches:
            return False
        hwnd = matches[0]
        if user.IsIconic(hwnd):
            user.ShowWindow(hwnd, 9)
        if user.GetForegroundWindow() != hwnd:
            pyautogui.press("alt")
            user.SetForegroundWindow(hwnd)
            time.sleep(0.15)
        return user.GetForegroundWindow() == hwnd
    except Exception as exc:
        print("JARVIS beta window:", exc)
        return False

def _beta_key(tab, name, modifiers=0):
    """Dispatch a browser key through CDP, independent of desktop keyboard focus."""
    key_name = str(name).strip().lower()
    special = {
        "space": (" ", "Space", 32), "esc": ("Escape", "Escape", 27),
        "escape": ("Escape", "Escape", 27), "enter": ("Enter", "Enter", 13),
        "return": ("Enter", "Enter", 13), "tab": ("Tab", "Tab", 9),
        "backspace": ("Backspace", "Backspace", 8), "delete": ("Delete", "Delete", 46),
        "home": ("Home", "Home", 36), "end": ("End", "End", 35),
        "left": ("ArrowLeft", "ArrowLeft", 37), "right": ("ArrowRight", "ArrowRight", 39),
        "up": ("ArrowUp", "ArrowUp", 38), "down": ("ArrowDown", "ArrowDown", 40),
        "pageup": ("PageUp", "PageUp", 33), "pagedown": ("PageDown", "PageDown", 34),
        "insert": ("Insert", "Insert", 45), "f1": ("F1", "F1", 112),
        "f2": ("F2", "F2", 113), "f3": ("F3", "F3", 114), "f4": ("F4", "F4", 115),
        "f5": ("F5", "F5", 116), "f6": ("F6", "F6", 117), "f7": ("F7", "F7", 118),
        "f8": ("F8", "F8", 119), "f9": ("F9", "F9", 120), "f10": ("F10", "F10", 121),
        "f11": ("F11", "F11", 122), "f12": ("F12", "F12", 123),
    }
    if key_name in special:
        key, code, vk = special[key_name]
    elif len(key_name) == 1 and key_name.isalpha() and key_name.isascii():
        upper = key_name.upper()
        key = upper if modifiers & 8 else key_name
        code, vk = "Key" + upper, ord(upper)
    elif len(key_name) == 1 and key_name.isdigit():
        key, code, vk = key_name, "Digit" + key_name, ord(key_name)
    else:
        raise ValueError("Неподдерживаемая клавиша браузера: " + key_name)
    base = {"key": key, "code": code, "windowsVirtualKeyCode": vk, "modifiers": modifiers}
    call(tab, "Input.dispatchKeyEvent", type="rawKeyDown", **base)
    call(tab, "Input.dispatchKeyEvent", type="keyUp", **base)


def keys(*k):
    if ext.enabled():
        return ext.keys(*k)
    if beta.enabled():
        # Browser chrome shortcuts must use the extension APIs, not renderer key events.
        # CDP key events are still used for shortcuts handled by the web page/player.
        names = [str(item).strip().lower() for item in k]
        mods = set(names) & {"ctrl", "control", "shift", "alt", "win", "cmd", "meta"}
        key_names = [x for x in names if x not in mods]
        if len(key_names) == 1:
            key_name = key_names[0]
            tab = beta.current()
            if mods & {"ctrl", "control"} and key_name == "t" and "shift" not in mods:
                return bool(beta.open_url("about:blank", new_tab=True))
            if mods & {"ctrl", "control"} and key_name == "w" and "shift" not in mods:
                return bool(beta.on_tab(tab, "close"))
            if mods & {"ctrl", "control"} and key_name == "t" and "shift" in mods:
                return bool(beta.request("restore", tab["client"], timeout=10))
            if mods & {"ctrl", "control"} and key_name == "tab":
                rows = sorted(beta.tabs(False), key=lambda x: (x.get("windowId", 0), x.get("index", 0)))
                if not rows:
                    return False
                pos = next((i for i, row in enumerate(rows) if row["tabId"] == tab["tabId"]), 0)
                step = -1 if "shift" in mods else 1
                target = rows[(pos + step) % len(rows)]
                beta.on_tab(target, "activate")
                return True
            if mods & {"alt"} and key_name in ("left", "right"):
                nav = call(tab, "Page.getNavigationHistory")
                entries = nav.get("entries", [])
                index = int(nav.get("currentIndex", -1)) + (-1 if key_name == "left" else 1)
                if 0 <= index < len(entries):
                    call(tab, "Page.navigateToHistoryEntry", entryId=entries[index]["id"])
                    return True
                return False
            if mods & {"ctrl", "control"} and key_name in ("+", "=", "-", "0"):
                direction = "reset" if key_name == "0" else ("in" if key_name in ("+", "=") else "out")
                return bool(beta.request("zoom", tab["client"], timeout=10,
                                          tabId=tab["tabId"], direction=direction))
        tab = beta.current()
        modifier_bits = {"alt": 1, "ctrl": 2, "control": 2, "win": 4,
                         "cmd": 4, "meta": 4, "shift": 8}
        modifiers = 0
        pressed = []
        for item in k:
            name = str(item).strip().lower()
            if name in modifier_bits:
                modifiers |= modifier_bits[name]
            else:
                pressed.append(name)
        if not pressed:
            return False
        for name in pressed:
            _beta_key(tab, name, modifiers)
        return True
    if native_enabled():
        tab = _required_tab()
        hwnd = tab["hwnd"]
        try:
            _native_target(tab, activate=True)
            shortcut(*k)
            return True
        except BrowserUnavailable:
            return False
    start()
    if not activate():
        return False
    shortcut(*k)
    return True

def go(n):
    """Select the requested existing tab by a verified native index, not cycling keys."""
    global _NATIVE_HWND, _NATIVE_VERIFIED
    if ext.enabled():
        return ext.go(n)
    if beta.enabled():
        return beta.go(n) and activate()
    if native_enabled():
        if not isinstance(n, int) or (n < 1 and n != -1):
            return False
        tab = _required_tab()
        hwnd = tab["hwnd"]
        try:
            _native_target(tab, activate=True)
            titles = access(hwnd,"tab-map-v3",tab["tab_token"],timeout=1.5)
            if not titles:
                return False
            count = len(titles)
            if n != -1 and n > count:
                return False
            _native_target(tab)
        except BrowserUnavailable:
            return False
        # Mutation timeouts are uncertain, not ordinary preflight failure.
        selected=access(hwnd,"select-index",n,tab["tab_token"],titles[-1 if n==-1 else n-1][1],timeout=2)
        if selected:
            _NATIVE_HWND=hwnd
            _NATIVE_VERIFIED=(hwnd,selected)
        return bool(selected)
    start()
    if not activate():
        return False
    if n > len(tabs()):
        return False
    if n == -1: pyautogui.hotkey("ctrl", "9")
    elif n <= 8: pyautogui.hotkey("ctrl", str(n))
    else:
        pyautogui.hotkey("ctrl", "8")
        for _ in range(n - 8): pyautogui.hotkey("ctrl", "tab")
    time.sleep(0.2)
    return True
SCROLL = {"вниз": "window.scrollBy({top: innerHeight * 0.8, behavior: 'smooth'})",
          "вверх": "window.scrollBy({top: -innerHeight * 0.8, behavior: 'smooth'})",
          "в начало": "window.scrollTo({top: 0, behavior: 'smooth'})",
          "в конец": "window.scrollTo({top: document.documentElement.scrollHeight, behavior: 'smooth'})"}
# слова, которые не являются названием вкладки
FILLER = r"\b(открой|закрой|выключи|убери|перейди|переключись|переключи|покажи|на|в|во|к|с|мне|все|эту|текущую|вкладк\w*)\b"


def tab_command(t, number):
    """True/False/текст ответа; None, если это не про браузер."""
    global _NATIVE_HWND, _NATIVE_VERIFIED
    if not ("вкладк" in t or re.fullmatch(
        r"(?:вернись )?назад|(?:перейди )?вперед|(?:обнови|перезагрузи)(?: страницу)?|"
        r"(?:увеличь|уменьши) (?:масштаб|страницу)|"
        r"(?:пролистай|прокрути|листай|скролл)\w*(?: страницу)? (?:вниз|вверх|в начало|в конец)|"
        r"(?:открой|зайди на|перейди на) (?:сайт|страницу) .+", t
    )):
        return None
    if x := re.match(r"(?:открой|зайди на|перейди на) (?:сайт|страницу) (.+)", t):
        q=x[1].replace(" точка ", ".")
        scope=re.search(r" в (?:уже )?открытом браузере$",q)
        if scope:q=q[:scope.start()]
        direct="." in q and " " not in q
        url="https://"+q if direct else "https://www.google.com/search?q="+urllib.parse.quote(q)
        tab=open_url(url,allow_start=False) if scope else open_url(url)
        if direct:return bool(tab)
        if tab.get("native") or tab.get("extension"): return True
        for _ in range(16):
            time.sleep(0.25)
            if js(tab,"(()=>{const h=document.querySelector('#search a h3'); if(h){h.click(); return true}})()"): break
        return True
    if ext.enabled():
        return ext.tab_command(t, number)
    if beta.enabled():
        rows = sorted(beta.tabs(False), key=lambda x: x.get("index", 0))
        all_rows = beta.tabs(True)
        closing = bool(re.match(r"(закрой|выключи|убери)\b", t))
        if re.search(r"(какие|список|перечисли).*вкладк", t):
            names = [x.get("title", "Без названия")[:40] for x in all_rows]
            return f"Открыто вкладок: {len(names)}. " + ". ".join(names[:10])
        if re.search(r"нов\w+ вкладк", t):
            return bool(beta.open_url("about:blank", new_tab=True))
        if re.search(r"(верни|восстанови|открой).*закрыт", t):
            cid = rows[0].get("client") if rows else (beta.client() or {}).get("id")
            return bool(beta.request("restore", cid, timeout=10)) if cid else False
        if re.search(r"следующ\w+ вкладк", t) or re.search(r"предыдущ\w+ вкладк", t):
            if len(rows) < 2:
                return False
            active = next((i for i, row in enumerate(rows) if row.get("active")), 0)
            step = -1 if re.search(r"предыдущ\w+ вкладк", t) else 1
            return bool(beta.on_tab(rows[(active + step) % len(rows)], "activate"))
        if re.fullmatch(r"(вернись )?назад", t): return keys("alt", "left")
        if re.fullmatch(r"(перейди )?вперед", t): return keys("alt", "right")
        if re.fullmatch(r"(обнови|перезагрузи)( страницу| вкладку)?", t): return keys("f5")
        if x := re.fullmatch(r"(увеличь|уменьши) (масштаб|страницу)", t):
            return keys("ctrl", "+" if x[1] == "увеличь" else "-")
        if x := re.fullmatch(r"(?:пролистай|прокрути|листай|скролл)\w*(?: страницу)? (вниз|вверх|в начало|в конец)", t):
            js(current(), SCROLL[x[1]]); return True
        if "вкладк" in t:
            if closing and re.search(r"(все )?(остальные|другие)", t):
                keep = beta.current()["id"]
                closed = 0
                for row in rows:
                    if row["id"] != keep:
                        beta.on_tab(row, "close")
                        closed += 1
                return closed > 0
            name = " ".join(re.sub(FILLER, " ", t).split())
            number_value = -1 if "последн" in name else number(name) if len(name.split()) <= 2 else None
            if number_value is not None:
                target = rows[number_value - 1 if number_value > 0 else -1] if rows and (number_value == -1 or 0 < number_value <= len(rows)) else None
                if not target:
                    return False
                return bool(beta.on_tab(target, "close" if closing else "activate"))
            if not name or name in ("эту", "текущую"):
                return bool(beta.on_tab(beta.current(), "close")) if closing else False
            found = match(name)
            if found:
                if closing:
                    return bool(beta.on_tab(found, "close"))
                focus(found)
                return True
            return False
        return None
    if native_enabled():
        if re.search(r"(какие|список|перечисли).*вкладк", t):
            return (access(_required_tab()["hwnd"],"tabs") or "Не удалось прочитать вкладки.").replace("\n",". ")[:600]
        if re.match(r"(закрой|выключи|убери) ", t):
            if re.fullmatch(r"(закрой|выключи|убери) (?:(эту|текущую|активную) )?вкладку", t):
                return keys("ctrl", "w")
            return "Можно закрыть только текущую вкладку. Сначала переключитесь на нужную вкладку."
        if re.search(r"нов\w+ вкладк", t): return keys("ctrl", "t")
        if re.search(r"(верни|восстанови|открой).*закрыт", t): return keys("ctrl", "shift", "t")
        if re.search(r"следующ\w+ вкладк", t): return keys("ctrl", "tab")
        if re.search(r"предыдущ\w+ вкладк", t): return keys("ctrl", "shift", "tab")
        if re.fullmatch(r"(вернись )?назад", t): return keys("alt", "left")
        if re.fullmatch(r"(перейди )?вперед", t): return keys("alt", "right")
        if re.fullmatch(r"(обнови|перезагрузи)( страницу| вкладку)?", t): return keys("f5")
        if x := re.fullmatch(r"(увеличь|уменьши) (масштаб|страницу)", t):
            return keys("ctrl", "+" if x[1] == "увеличь" else "-")
        if x := re.fullmatch(r"(?:пролистай|прокрути|листай|скролл)\w*(?: страницу)? (вниз|вверх|в начало|в конец)", t):
            return keys({"вниз":"pagedown", "вверх":"pageup", "в начало":"home", "в конец":"end"}[x[1]])
            return True
        if x := re.match(r"(?:открой|зайди на|перейди на) (?:сайт|страницу) (.+)", t):
            q=x[1].replace(" точка ", ".")
            return bool(open_url(("https://"+q) if "." in q and " " not in q else "https://www.google.com/search?q="+urllib.parse.quote(q)))
        if "вкладк" in t:
            name=" ".join(re.sub(FILLER," ",t).split())
            n=-1 if "последн" in name else number(name) if len(name.split())<=2 else None
            if n: return go(n)
            tab = _required_tab()
            hwnd = tab["hwnd"]
            rows=access(hwnd,"tab-map-v3",tab["tab_token"]) or []
            hits=[row for row in rows if norm(name) and norm(name) in norm(row[0])]
            if len(hits)==1:
                try:
                    _native_target(tab, activate=True)
                except BrowserUnavailable:
                    return False
                selected=access(hwnd,"select",hits[0][0],tab["tab_token"],hits[0][1])
                if selected:
                    _NATIVE_HWND=hwnd
                    _NATIVE_VERIFIED=(hwnd,selected)
                return bool(selected)
            return "Уточните название или номер вкладки."
        return None
    closing = re.match(r"(закрой|выключи|убери)\b", t)
    if re.search(r"(верни|восстанови|открой).*закрыт", t): return keys("ctrl", "shift", "t")
    if re.search(r"(какие|список|перечисли).*вкладк", t):
        names = [x["title"][:40] for x in tabs()]
        return f"Открыто вкладок: {len(names)}. " + ". ".join(names[:7])
    if re.search(r"нов\w+ вкладк", t): return bool(open_url("about:blank", new_tab=True))
    if re.search(r"следующ\w+ вкладк", t): return keys("ctrl", "tab")
    if re.search(r"предыдущ\w+ вкладк", t): return keys("ctrl", "shift", "tab")
    if re.fullmatch(r"(вернись )?назад", t): return keys("alt", "left")
    if re.fullmatch(r"(перейди )?вперед", t): return keys("alt", "right")
    if re.fullmatch(r"(обнови|перезагрузи)( страницу| вкладку)?", t): return keys("f5")
    if x := re.fullmatch(r"(?:пролистай|прокрути|листай|скролл)\w*(?: страницу)? (вниз|вверх|в начало|в конец)", t):
        js(current(), SCROLL[x[1]]); return True
    if x := re.fullmatch(r"(увеличь|уменьши) (масштаб|страницу)", t):
        return keys("ctrl", "+" if x[1] == "увеличь" else "-")
    if "вкладк" not in t: return None
    if closing and re.search(r"(все )?(остальные|другие)",t):
        keep=current()["id"]
        for x in tabs():
            if x["id"]!=keep: close(x)
        return True
    name=" ".join(re.sub(FILLER," ",t).split())
    n=-1 if "последн" in name else number(name) if len(name.split())<=2 else None
    if n:
        if not go(n): return False
        return close(current()) if closing else True
    if not name or name in ("эту","текущую"): return close(current()) if closing else False
    if closing and re.search(r"\bвсе\b",t): found=[x for x in tabs() if score(name,x)>=0.75]
    else: found=[x for x in [match(name)] if x]
    for x in found:
        close(x) if closing else focus(x)
    if found and not closing: activate()
    return bool(found)
def running():
    """True only when the controlled JARVIS profile is reachable, not when any browser exists."""
    if ext.enabled():
        ext.current()
        return True
    if beta.enabled():
        return beta.connected(1)
    if native_enabled():
        return bool(_personal(configure_user32().GetForegroundWindow()) or any(_personal(h) for h in _browser_windows()))
    with _START_LOCK:
        if (_ENDPOINT_READY and _ACTIVE_PREFERENCE == _preferred_browser()
                and _pid_alive(_BROWSER_PID) and _devtools_version()):
            return True
        for _name, _exe, profile, _family in _browser_attempts(_preferred_browser()):
            if profile.is_dir() and _attach_existing(profile):
                return True
        return False

def player_frame(tab, path, frame, expression):
    """Only address a child of this episode tab, never a separate player tab."""
    if ext.enabled() or tab.get("extension"):
        return ext.unsupported()
    if tab.get("beta"):
        return beta.on_tab(tab,"spnFrame",path=path,frame=frame,expression=expression)
    endpoint = urllib.parse.urlsplit(tab.get("webSocketDebuggerUrl",""))
    if (endpoint.scheme!="ws" or endpoint.hostname not in ("127.0.0.1","localhost","::1")
            or endpoint.port!=urllib.parse.urlsplit(API).port or not endpoint.path.startswith("/devtools/page/")):
        return None
    ws=websocket.create_connection(endpoint.geturl(),timeout=5,suppress_origin=True)
    children=[]
    def send(i,method,params,session=None):
        msg=dict(id=i,method=method,params=params)
        if session: msg["sessionId"]=session
        ws.send(json.dumps(msg))
        while True:
            r=json.loads(ws.recv())
            if r.get("method")=="Target.attachedToTarget":
                child=r["params"]
                info=child["targetInfo"]
                if info["type"]=="iframe" and info["url"]==frame:
                    children.append(child["sessionId"])
            if r.get("id")==i: return r.get("result",{})
    try:
        send(1,"Target.setAutoAttach",dict(autoAttach=True,flatten=True,waitForDebuggerOnStart=False))
        state=send(2,"Runtime.evaluate",dict(expression="document.hidden?'':location.href",returnByValue=True))
        url=urllib.parse.urlsplit(state.get("result",{}).get("value",""))
        if (url.scheme!="https" or url.hostname not in ("www.supernatural-spn.com","supernatural-spn.com")
                or url.path.rstrip("/")!=path.rstrip("/") or len(children)!=1):
            return None
        return send(3,"Runtime.evaluate",dict(expression=expression,returnByValue=True,userGesture=True,
                    awaitPromise=True,timeout=3000),children[0]).get("result",{}).get("value")
    finally:
        ws.close()


def open_existing(hwnd, url, new_tab=True, expected_tab=None, *, activate=True):
    global _NATIVE_HWND, _NATIVE_VERIFIED
    if ext.enabled():
        return ext.unsupported()
    if not hwnd:
        raise BrowserUnavailable("Не определено окно браузера.")
    url = str(url).strip()
    parsed = urllib.parse.urlsplit(url)
    if not (url == "about:blank" or (parsed.scheme in ("http","https") and parsed.hostname
                                     and not parsed.username and not parsed.password)):
        raise ValueError("Недопустимый адрес")
    if parsed.scheme in ("http","https"):
        _ = parsed.port # reject malformed port before any input
    print("JARVIS browser navigation stage: admission_snapshot")
    tab = _native_tab(hwnd)
    if expected_tab is not None and (not tab.get("tab_token") or
            (tab.get("tab_token")==expected_tab.get("tab_token") and expected_tab.get("url") and not tab.get("url"))):
        raise BrowserUnavailable("\u0411\u0440\u0430\u0443\u0437\u0435\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b \u0432\u043a\u043b\u0430\u0434\u043a\u0443 \u0438\u043b\u0438 \u0430\u0434\u0440\u0435\u0441 \u043f\u0435\u0440\u0435\u0434 \u043f\u0435\u0440\u0435\u0445\u043e\u0434\u043e\u043c. \u041f\u043e\u043f\u0440\u043e\u0431\u0443\u0439\u0442\u0435 \u0441\u043d\u043e\u0432\u0430.")
    if expected_tab is not None and (not expected_tab.get("tab_token")
            or tab.get("tab_token") != expected_tab.get("tab_token")
            or ("hwnd" in expected_tab and expected_tab["hwnd"] != hwnd)
            or ("url" in expected_tab and expected_tab["url"] != tab.get("url"))):
        raise BrowserUnavailable("Active tab or address changed before navigation; navigation canceled.")
    check_url = expected_tab is not None and "url" in expected_tab
    print("JARVIS browser navigation stage: admission_guard")
    _native_target(tab, activate=activate, check_url=check_url)
    if new_tab:
        print("JARVIS browser navigation stage: old_inventory")
        old_ids = access(hwnd, "tab-ids", timeout=2.5, retry_query=True)
        ids = (old_ids or "").splitlines()
        if not ids or len(ids)!=len(set(ids)) or tab["tab_token"] not in ids:
            raise BrowserUnavailable("Не удалось определить вкладки перед открытием новой.")
        # A helper read intervened, so keep fresh validation before Ctrl+T.
        print("JARVIS browser navigation stage: newtab_guard")
        _native_target(tab, check_url=check_url)
        shortcut("ctrl", "t")
        print("JARVIS browser navigation stage: newtab_sent")
        deadline = time.monotonic()+10.0
        new_token=None
        previous_seen_url=None
        blank_urls={"about:blank","about:newtab","edge://newtab","edge://new-tab-page",
                    "chrome://newtab","chrome://new-tab-page"}
        def blankish(value):
            if not value or value.lower().rstrip("/") in blank_urls:
                return True
            # Edge may replace the initial blank/internal document with its
            # configured Microsoft new-tab page. Only this exact HTTPS origin
            # and NTP path are a permissible stabilization transition.
            try:
                parsed=urllib.parse.urlsplit(value)
                return (parsed.scheme=="https" and parsed.hostname=="ntp.msn.com"
                        and parsed.username is None and parsed.password is None
                        and parsed.port in (None,443)
                        and (parsed.path in ("","/") or parsed.path.rstrip("/")=="/edge/ntp"))
            except ValueError:
                return False
        while time.monotonic()<deadline:
            print("JARVIS browser navigation stage: newtab_snapshot")
            if configure_user32().GetForegroundWindow()!=hwnd:
                raise BrowserUnavailable("Browser lost focus after new-tab input; navigation canceled.")
            current=_native_tab(hwnd)
            token=current.get("tab_token")
            if not token:
                time.sleep(.12);continue
            if new_token is not None and token!=new_token:
                raise BrowserUnavailable("Selected tab changed before navigation.")
            if token==tab["tab_token"]:
                time.sleep(.12);continue
            if token in ids:
                raise BrowserUnavailable("Selected tab changed before navigation.")
            new_token=token
            observed_url=current.get("url","")
            if previous_seen_url is not None and previous_seen_url!=observed_url:
                if not (blankish(previous_seen_url) and blankish(observed_url)):
                    raise BrowserUnavailable("New tab document changed before navigation.")
            previous_seen_url=observed_url
            print("JARVIS browser navigation stage: newtab_inventory")
            raw=access(hwnd,"tab-ids",timeout=2.5,retry_query=True)
            fresh=raw.splitlines() if raw else []
            print("JARVIS browser navigation counts: old="+str(len(ids))+";new="+str(len(fresh)))
            if not fresh:
                time.sleep(.12);continue
            if len(fresh)!=len(set(fresh)) or not set(ids).issubset(fresh) or set(fresh)-set(ids) not in (set(),{token}):
                raise BrowserUnavailable("New tab identity is ambiguous; navigation canceled.")
            if set(fresh)==set(ids):
                time.sleep(.12);continue
            print("JARVIS browser navigation stage: newtab_stability")
            confirmed=_native_tab(hwnd)
            if not confirmed.get("tab_token"):
                time.sleep(.12);continue
            if confirmed.get("tab_token")!=token:
                raise BrowserUnavailable("Selected tab changed before navigation.")
            actual_url=confirmed.get("url","")
            if actual_url!=observed_url:
                if not (blankish(observed_url) and blankish(actual_url)):
                    raise BrowserUnavailable("New tab document changed before navigation.")
                previous_seen_url=actual_url
                time.sleep(.12);continue
            print("JARVIS browser navigation stage: newtab_exact_guard")
            _native_target(confirmed,check_url=True)
            tab=confirmed
            break
        else:
            print("JARVIS browser navigation stage: newtab_stabilization_timeout")
            raise BrowserUnavailable("New tab created but identity not confirmed; navigation canceled.")
        if url=="about:blank":
            _NATIVE_HWND=hwnd
            _NATIVE_VERIFIED=(hwnd,tab["tab_token"])
            return tab
        # The exact stabilized guard above has no intervening UI mutation.
        # SetAddress rechecks the same document and selected tab before writing.
    # Existing-tab path has just performed the guarded activation and has no
    # intervening UI operation, so do not immediately repeat the same probe.
    # Targeted UIA edit, not global Ctrl+L or blind typing. The helper's
    # mutation never retries. Unknown SetValue outcome cannot fall back.
    tab_token=tab["tab_token"]
    previous_url=tab.get("url","")
    print("JARVIS browser navigation stage: address_set")
    started=time.monotonic()
    try:
        prepared=access(hwnd,"address-set-v4",tab_token,previous_url,url,timeout=8)
    finally:
        print("JARVIS browser address stage: set_ms="+str(round((time.monotonic()-started)*1000)))
    reasons={"target","identity","pattern","focus","readback","unknown","invalid","timeout"}
    def address_failure(value):
        reason=value if isinstance(value,str) and value in reasons else "unavailable"
        print("JARVIS browser address: "+reason)
        raise BrowserUnavailable("\u0411\u0440\u0430\u0443\u0437\u0435\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b \u0430\u0434\u0440\u0435\u0441\u043d\u0443\u044e \u0441\u0442\u0440\u043e\u043a\u0443 ("+reason+"). \u041f\u0435\u0440\u0435\u0445\u043e\u0434 \u043d\u0435 \u043e\u0442\u043f\u0440\u0430\u0432\u043b\u0435\u043d.")
    if not isinstance(prepared,str) or not re.fullmatch(r"(?:set|keyboard):(?:0|-?[1-9]\d{0,9})(?:\.(?:0|-?[1-9]\d{0,9}))*",prepared):
        address_failure(prepared)
    method,address_token=prepared.split(":",1)
    def check_address(expected=None):
        print("JARVIS browser navigation stage: address_readback" if expected is not None else "JARVIS browser navigation stage: address_focus_check")
        if configure_user32().GetForegroundWindow()!=hwnd:address_failure("focus")
        args=(tab_token,address_token,previous_url) if expected is None else (tab_token,address_token,previous_url,expected)
        started=time.monotonic()
        try:
            result=access(hwnd,"address-check-v4",*args,timeout=6)
        finally:
            print("JARVIS browser address stage: check_ms="+str(round((time.monotonic()-started)*1000)))
        if result!="ok":address_failure(result)
        if configure_user32().GetForegroundWindow()!=hwnd:address_failure("focus")
    if method=="keyboard":
        check_address()
        shortcut("ctrl","a")
        _paste(url,check_address)
    # Both paths require exact requested-value readback and still-pinned
    # target/focus immediately before the only Enter.
    check_address(url)
    shortcut("enter")
    print("JARVIS browser navigation stage: enter_sent")
    deadline=time.monotonic()+6.0
    while time.monotonic()<deadline:
        if configure_user32().GetForegroundWindow()!=hwnd:
            raise BrowserUnavailable("Переход отправлен, но браузер потерял фокус; результат не подтверждён.")
        snapshot=_native_tab(hwnd)
        if not snapshot.get("tab_token"):
            time.sleep(.15);continue # no proof yet; do not treat as a selected-tab change
        if snapshot.get("tab_token")!=tab.get("tab_token"):
            raise BrowserUnavailable("Активная вкладка изменилась; переход не подтверждён.")
        if _url_matches_requested(url,snapshot.get("url","")):
            print("JARVIS browser navigation stage: confirmed")
            # This local returned snapshot can be reused by the same command,
            # never globally cached or used to skip a later mutation guard.
            _NATIVE_HWND=hwnd
            _NATIVE_VERIFIED=(hwnd,snapshot["tab_token"])
            return dict(snapshot,_navigation_verified=True)
        time.sleep(.15)
    raise BrowserUnavailable("Переход отправлен, но нужный адрес не подтверждён. Проверьте вкладку.")


def extension_mode_enabled():
    """Explicit user opt-in only; no legacy beta or coordinate fallback."""
    return ext.enabled()
