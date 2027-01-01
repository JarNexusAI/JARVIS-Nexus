"""Все программы из меню Пуск: ярлыки и приложения Microsoft Store."""
import json, winsound
import difflib, json, os, subprocess, threading
from pathlib import Path
from .paths import data_path

_cache = {}
_cache_lock = threading.Lock()
# Immutable snapshot only during the append-only StartApps phase.
_shortcut_preview_lock = threading.Lock()
_shortcut_preview = None
# Explicit launches arriving during shortcut discovery need not wait for
# Get-StartApps once the complete shortcut preview has been published.
_shortcuts_ready = threading.Event()
_shortcuts_ready.set()

def installed():
    global _shortcut_preview
    with _cache_lock:
        if _cache:
            return dict(_cache)
        _shortcuts_ready.clear()
        try:
            for root in ("PROGRAMDATA", "APPDATA"):
                menu = Path(os.environ.get(root, "?")) / "Microsoft/Windows/Start Menu/Programs"
                for f in menu.rglob("*"):
                    if f.suffix.lower() in (".lnk", ".url", ".appref-ms"):
                        _cache[f.stem.lower()] = str(f)
            # Both shortcut roots are fully scanned (later root overrides are final).
            # StartApps below can only append previously absent keys via setdefault.
            with _shortcut_preview_lock:
                _shortcut_preview = tuple(_cache.items())
        finally:
            # Also release waiters if traversal fails. No preview means the
            # original installed() path, never an incomplete preview.
            _shortcuts_ready.set()
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json"],
                capture_output=True, encoding="utf-8-sig", timeout=20, creationflags=0x08000000).stdout
            for app in json.loads(out.lstrip("\ufeff")):
                _cache.setdefault(app["Name"].lower(), "shell:AppsFolder\\" + app["AppID"])
        except Exception as e:
            print("Get-StartApps:", e)
        finally:
            with _shortcut_preview_lock:
                _shortcut_preview = None
        print("программ найдено:", len(_cache))
        return dict(_cache)
def _calculator_executable():
    """Resolve only the fixed Windows Calculator launcher, never a shortcut."""
    if os.name!="nt":raise OSError("Windows required")
    import ctypes
    from .win32 import configure_kernel32
    kernel=configure_kernel32()
    get_directory=kernel.GetSystemDirectoryW
    get_directory.argtypes=[ctypes.POINTER(ctypes.c_wchar),ctypes.c_uint]
    get_directory.restype=ctypes.c_uint
    buffer=ctypes.create_unicode_buffer(32768)
    size=get_directory(buffer,len(buffer))
    if not 0<size<len(buffer) or size!=len(buffer.value):
        raise OSError("system directory unavailable")
    directory=Path(buffer.value)
    if not directory.is_absolute():raise OSError("system directory path")
    directory=directory.resolve(strict=True)
    target=(directory/"calc.exe").resolve(strict=True)
    if target.parent!=directory or target.name.casefold()!="calc.exe" or not target.is_file():
        raise OSError("calculator identity unavailable")
    return target


def launch_calculator():
    """Explicit one-app native launch. No fuzzy match, shell, or user path."""
    try:
        target=_calculator_executable()
        subprocess.Popen([str(target)],shell=False,cwd=str(target.parent))
        # Process creation is verified by Windows; do not claim a visible
        # window until an actual window observer has confirmed it.
        return "Команда запуска Калькулятора Windows отправлена."
    except (OSError,ValueError,RuntimeError,AttributeError,TypeError):
        return Problem("Не удалось запустить Калькулятор Windows.")


def launch_exact_cached(variants):
    """Try only a known catalog identity, without waiting for a cold scan.

    None means no cached exact match; callers may still use explicit media
    routing. Never fuzzy-match a song/video title to an installed program.
    """
    if type(variants) not in (list, tuple, set, frozenset) or not variants or any(type(v) is not str for v in variants):
        return None
    choices=set(variants)
    target=None
    if _cache_lock.acquire(blocking=False):
        try:
            winner=min((name for name in _cache if name in choices),key=len,default=None)
            if winner is not None:target=_cache[winner]
        finally:_cache_lock.release()
    else:
        # The shortcut phase publishes an immutable preview. Only the same
        # guaranteed-shortest exact winner as launch() may be used early.
        with _shortcut_preview_lock:preview=_shortcut_preview
        if preview:
            winner=min(((name,path) for name,path in preview if name in choices),key=lambda pair:len(pair[0]),default=None)
            if winner is not None and winner[0] and len(winner[0])==min(map(len,choices)):
                target=winner[1]
    if not target:return None
    try:
        if target.startswith("shell:"):subprocess.Popen(["explorer.exe",target])
        else:os.startfile(target)
        return True
    except OSError:
        return Problem("Не удалось запустить найденное приложение.")


def launch(variants):
    from . import chat_client
    chat = chat_client.app_target(variants)
    if chat is not None:
        return _launch_chat(chat)
    target = None
    # Only a concurrent full inventory scan may expose this temporary view.
    # If a present exact match already has the shortest possible variant
    # length, no StartApps entry can improve its score or the insertion tie.
    if not _shortcuts_ready.is_set():
        _shortcuts_ready.wait()
    with _shortcut_preview_lock:
        preview = _shortcut_preview
    if preview and type(variants) in (list, tuple, set, frozenset) and all(type(v) is str for v in variants):
        choices = set(variants)
        if choices:
            winner = min(((name, path) for name, path in preview if name in choices), key=lambda pair:len(pair[0]), default=None)
            if winner is not None and winner[0] and len(winner[0])==min(map(len, choices)):
                target = winner[1]
    if target is None:
        catalog = installed()
        def score(name):
            return max(1.0 if v == name else 0.9 if len(v) > 2 and v in name and "uninstall" not in name
                       and "удал" not in name else difflib.SequenceMatcher(None, v, name).ratio() for v in variants)
        # Exact names always score 1.0. Keep the original shortest-name and
        # catalog-insertion tie-break, and don't scan fuzzy scores for them.
        exact = None
        if type(variants) in (list, tuple, set, frozenset) and all(type(v) is str for v in variants):
            choices = set(variants)
            exact = min((name for name in catalog if name in choices), key=len, default=None)
        best = exact if exact is not None else max(catalog, key=lambda n: (score(n), -len(n)), default=None)
        if not best or (exact is None and score(best) < 0.7):
            print("не нашёл программу", variants)
            return False
        target = catalog[best]
    if target.startswith("shell:"):
        subprocess.Popen(["explorer.exe", target])
    else:
        os.startfile(target)
    return True


import ctypes, time
from ctypes import wintypes
from .win32 import configure_user32, configure_kernel32
U, K = configure_user32(), configure_kernel32()

def _window_image_matches(image, exes):
    """Recognize an exact active executable; RustCord updater renames the old image."""
    name=os.path.basename(image).casefold()
    if name in exes:
        return True
    if name!="rustcord.old" or "rustcord.exe" not in exes:
        return False
    # v0.4.63 updater renames its active image to rustcord.old beside the
    # replacement rustcord.exe. Never accept loose matches or arbitrary paths.
    local=os.environ.get("LOCALAPPDATA")
    if not local:
        return False
    install=Path(local)/"Programs"/"RustCord"
    expected=install/"rustcord.old"
    sibling=install/"rustcord.exe"
    try:
        exact=lambda p:os.path.normcase(os.path.abspath(os.fspath(p)))
        if exact(image)!=exact(expected):
            return False
        if not expected.is_file() or not sibling.is_file():
            return False
        # The path we allow is the real installation, not a redirected .old file.
        if exact(expected.resolve(strict=True))!=exact(expected) or exact(sibling.resolve(strict=True))!=exact(sibling):
            return False
    except (OSError,RuntimeError,ValueError):
        return False
    return True


def windows(*exes, strict=False):
    found = []
    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        if U.IsWindowVisible(h) and U.GetWindowTextLengthW(h):
            pid, buf, size = wintypes.DWORD(), ctypes.create_unicode_buffer(520), wintypes.DWORD(520)
            U.GetWindowThreadProcessId(h, ctypes.byref(pid))
            p = K.OpenProcess(0x1000, False, pid.value)
            if p:
                if K.QueryFullProcessImageNameW(p, 0, buf, ctypes.byref(size)) and _window_image_matches(buf.value, exes):
                    found.append(h)
                K.CloseHandle(p)
        return True
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    each_callback = callback_type(each)
    U.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    U.EnumWindows.restype = wintypes.BOOL
    ok=U.EnumWindows(each_callback, 0)
    # Existing callers keep their exact list contract. Only diagnostics may
    # distinguish unavailable enumeration from an empty successful result.
    if strict and not ok:raise OSError("window enumeration unavailable")
    return found

def press(*keys):
    for k in keys:
        U.keybd_event(k, 0, 0, 0)
    for k in reversed(keys):
        U.keybd_event(k, 0, 2, 0)

def front(h):
    if U.IsIconic(h):
        U.ShowWindow(h, 9)
    if U.GetForegroundWindow() == h:
        return True  # лишний Alt уводит фокус из поля ввода
    press(0x12)  # Alt разрешает переключить окно
    U.SetForegroundWindow(h)
    time.sleep(0.15)
    return U.GetForegroundWindow() == h


def chat_client_name():
    from . import chat_client
    return chat_client.display()

def _chat_selected_rust():
    from . import chat_client
    return chat_client.is_rustcord()

def _launch_chat(client):
    # Exact product executable / exact registered app name, never fuzzy match.
    from . import chat_client
    _, exe = chat_client.CLIENTS[client]
    if client == "rustcord":
        p = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "RustCord" / exe
        if p.is_file():
            try:
                os.startfile(str(p))
                return True
            except OSError:
                return False
    target = installed().get(client)
    if not target:
        return False
    try:
        if target.startswith("shell:"):
            subprocess.Popen(["explorer.exe", target])
        else:
            os.startfile(target)
        return True
    except OSError:
        return False

def _chat_window(client, launch_if_missing=True):
    from . import chat_client
    exe = chat_client.CLIENTS[client][1]
    found = windows(exe)
    if not found and launch_if_missing and _launch_chat(client):
        for _ in range(60):
            time.sleep(0.25)
            found = windows(exe)
            if found:
                break
    fg = U.GetForegroundWindow()
    if fg in found:
        return fg
    return found[0] if len(found) == 1 else None

def _chat_pid(h):
    pid = wintypes.DWORD()
    U.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return pid.value

def _chat_focus(h, exe, pid=None):
    if not h or h not in windows(exe):
        return False
    pid = pid or _chat_pid(h)
    if not pid:
        return False
    if U.IsIconic(h):
        U.ShowWindow(h, 9)
    if U.GetForegroundWindow() != h:
        U.SetForegroundWindow(h)
        time.sleep(0.15)
    return U.GetForegroundWindow() == h and h in windows(exe) and _chat_pid(h) == pid

def _rust_problem(action):
    return Problem("RustCord: " + action + ". \u041d\u0430\u0442\u0438\u0432\u043d\u044b\u0439 \u0438\u043d\u0442\u0435\u0440\u0444\u0435\u0439\u0441 \u043d\u0435 \u0434\u0430\u0451\u0442 JARVIS \u043d\u0430\u0434\u0451\u0436\u043d\u043e \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u044c \u044d\u0442\u043e \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0435; \u0432\u044b\u043f\u043e\u043b\u043d\u0438\u0442\u0435 \u0435\u0433\u043e \u0432 \u0441\u0430\u043c\u043e\u043c \u043a\u043b\u0438\u0435\u043d\u0442\u0435.")

def _rust_shortcut(keys):
    # Publisher's ACCESSIBILITY.md: Ctrl+K/F, Ctrl+Shift+M/D only.
    if keys not in ((0x11,0x4B),(0x11,0x46),(0x11,0x10,0x4D),(0x11,0x10,0x44)):
        return _rust_problem("\u043a\u043e\u043c\u0431\u0438\u043d\u0430\u0446\u0438\u044f \u043a\u043b\u0430\u0432\u0438\u0448 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430")
    h = _chat_window("rustcord")
    pid = _chat_pid(h) if h else 0
    if not pid or not _chat_focus(h,"rustcord.exe",pid):
        return _rust_problem("\u043e\u043a\u043d\u043e \u0438\u043b\u0438 \u0444\u043e\u043a\u0443\u0441 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d")
    if U.GetForegroundWindow() != h or _chat_pid(h) != pid:
        return _rust_problem("\u0444\u043e\u043a\u0443\u0441 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f")
    press(*keys)
    return True

def chat_open_search():
    result = _rust_shortcut((0x11,0x46))
    return ("\u0412 RustCord \u0432\u044b\u0437\u0432\u0430\u043d \u043f\u043e\u0438\u0441\u043a (Ctrl+F). \u0412\u0432\u0435\u0434\u0438\u0442\u0435 \u0437\u0430\u043f\u0440\u043e\u0441 \u0432\u0440\u0443\u0447\u043d\u0443\u044e." if result is True else result)

def _chat_process_snapshot(kernel=None,last_error=None):
    """Bounded local process-name/PID inventory via Toolhelp; no subprocess or account data."""
    class Entry(ctypes.Structure):
        _fields_=[("dwSize",wintypes.DWORD),("cntUsage",wintypes.DWORD),
                  ("th32ProcessID",wintypes.DWORD),("th32DefaultHeapID",ctypes.c_size_t),
                  ("th32ModuleID",wintypes.DWORD),("cntThreads",wintypes.DWORD),
                  ("th32ParentProcessID",wintypes.DWORD),("pcPriClassBase",wintypes.LONG),
                  ("dwFlags",wintypes.DWORD),("szExeFile",wintypes.WCHAR*260)]
    k=kernel if kernel is not None else ctypes.WinDLL("kernel32",use_last_error=True)
    error=last_error if last_error is not None else ctypes.get_last_error
    k.CreateToolhelp32Snapshot.argtypes=[wintypes.DWORD,wintypes.DWORD]
    k.CreateToolhelp32Snapshot.restype=wintypes.HANDLE
    k.Process32FirstW.argtypes=[wintypes.HANDLE,ctypes.POINTER(Entry)]
    k.Process32FirstW.restype=wintypes.BOOL
    k.Process32NextW.argtypes=[wintypes.HANDLE,ctypes.POINTER(Entry)]
    k.Process32NextW.restype=wintypes.BOOL
    k.CloseHandle.argtypes=[wintypes.HANDLE];k.CloseHandle.restype=wintypes.BOOL
    handle=k.CreateToolhelp32Snapshot(0x2,0) # TH32CS_SNAPPROCESS
    if not handle or handle==ctypes.c_void_p(-1).value:
        raise OSError("process snapshot unavailable")
    try:
        row=Entry();row.dwSize=ctypes.sizeof(Entry)
        if not k.Process32FirstW(handle,ctypes.byref(row)):
            raise OSError("process snapshot unreadable")
        result=[];seen=set()
        while True:
            pid=int(row.th32ProcessID);name=str(row.szExeFile).casefold()
            if pid in seen or not name or len(result)>=16384:
                raise ValueError("invalid process snapshot")
            seen.add(pid);result.append((pid,name))
            row.dwSize=ctypes.sizeof(Entry)
            if not k.Process32NextW(handle,ctypes.byref(row)):
                if error()!=18: # ERROR_NO_MORE_FILES
                    raise OSError("incomplete process snapshot")
                return tuple(result)
    finally:
        k.CloseHandle(handle)


def _rustcord_process_guard(pid,for_input=False,snapshot=None):
    """Return a localized refusal reason, or None when exact process identity is unique."""
    check=snapshot if snapshot is not None else _chat_process_snapshot
    try:
        rows=check()
        if not rows or not all(type(p) is int and p>=0 and type(n) is str and n for p,n in rows):
            raise ValueError("invalid process rows")
        if len({p for p,_ in rows})!=len(rows):
            raise ValueError("duplicate process id")
        rust={p for p,n in rows if n.casefold() in ("rustcord.exe","rustcord.old")}
        # A legacy updater image with .old.exe is diagnostic-only, never a
        # valid target, but may still receive the same global combination.
        competitor=any(n.casefold()=="rustcord.old.exe" for _,n in rows)
        if competitor or type(pid) is not int or pid<=0 or rust!={pid}:
            return 'не найден единственный подтверждённый процесс RustCord. Закройте лишние копии клиента и повторите команду.'
        # Other clients in the tray can receive the same global shortcut;
        # do not steal focus or send a key to either while that is possible.
        if for_input and any(n.casefold() in {
            "discord.exe","discordcanary.exe","discordptb.exe","discorddevelopment.exe",
            "discord.old","discordcanary.old","discordptb.old","discorddevelopment.old",
            "discord.old.exe","discordcanary.old.exe","discordptb.old.exe","discorddevelopment.old.exe"
        } for _,n in rows):
            return 'закройте Discord и повторите команду: его глобальное сочетание может сработать одновременно.'
        return None
    except (OSError,RuntimeError,ValueError,TypeError):
        return 'не удалось проверить список процессов; команда не выполнялась.'


def rustcord_window_problem():
    """Explain an already refused RustCord window binding; no activation or keys."""
    try:
        hs=windows("rustcord.exe",strict=True)
        if type(hs) not in (list,tuple) or any(type(h) is not int or h<=0 for h in hs) or len(set(hs))!=len(hs):
            raise ValueError("invalid window rows")
    except (OSError,RuntimeError,ValueError,TypeError):
        return "Windows не предоставила надёжный список окон RustCord. Ничего не отправлено. Откройте клиент на текущем рабочем столе и повторите."
    try:
        rows=_chat_process_snapshot()
        if type(rows) not in (tuple,list) or not 1<=len(rows)<=16384 or not all(type(pid) is int and pid>=0 and type(name) is str and name for pid,name in rows):
            raise ValueError("invalid process rows")
        if len({pid for pid,_ in rows})!=len(rows):raise ValueError("duplicate process id")
        # Diagnostic-only names do not authorize selecting an image.
        pids={pid for pid,name in rows if name.casefold() in ("rustcord.exe","rustcord.old","rustcord.old.exe")}
        if 0 in pids:raise ValueError("invalid RustCord process id")
    except (OSError,RuntimeError,ValueError,TypeError):
        return "не удалось подтвердить процесс RustCord. Ничего не отправлено; повторите после открытия клиента."
    if len(pids)>1 or len(hs)>1:
        return "найдено несколько возможных окон или копий RustCord. Оставьте одно подтверждаемое окно и повторите. Ничего не отправлено."
    if not pids and not hs:
        return "точный процесс RustCord не найден. Откройте клиент и повторите. Ничего не отправлено."
    if pids and not hs:
        return "процесс RustCord найден, но доступное видимое окно не подтверждено. Откройте окно из трея или на текущем рабочем столе и повторите. Ничего не отправлено."
    return "окно RustCord изменилось или не удалось подтвердить его идентичность. Ничего не отправлено; повторите команду."


def _rustcord_set_voice(kind,desired):
    from . import rustcord_voice_state as state
    import sys
    return state.set_state(sys.modules[__name__],kind,desired)

def discord_deafen(deafened):
    if _chat_selected_rust():
        return _rustcord_set_voice("deafen",bool(deafened))
    # No authoritative native deafen state is exposed by the current adapter.
    # An absolute request must never invert an unknown state.
    return Problem("Не могу подтвердить состояние наушников Discord. Для переключения скажите: «Переключи наушники в Discord».")

def chat_toggle(action):
    if action not in ("mute","deafen"):
        return False
    key = 0x4D if action == "mute" else 0x44
    if _chat_selected_rust():
        return _rustcord_set_voice(action,None)
    result = discord_keys(key)
    if result is not True:
        return result
    return "\u041f\u0435\u0440\u0435\u043a\u043b\u044e\u0447\u0430\u0442\u0435\u043b\u044c " + "Discord" + " \u0432\u044b\u0437\u0432\u0430\u043d; \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e."

def close_selected_chat():
    from . import chat_client
    exe=chat_client.executable()
    found=windows(exe)
    if not found:
        return Problem("\u041d\u0435\u0442 \u043e\u0442\u043a\u0440\u044b\u0442\u043e\u0433\u043e \u043e\u043a\u043d\u0430 "+chat_client.display()+".")
    for h in found:
        pid=_chat_pid(h)
        if not pid or h not in windows(exe) or _chat_pid(h)!=pid or not U.PostMessageW(h,0x0010,0,0):
            return Problem("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0437\u0430\u043a\u0440\u044b\u0442\u044c "+chat_client.display()+".")
    for _ in range(12):
        if not windows(exe):
            return "\u041e\u043a\u043d\u043e "+chat_client.display()+" \u0437\u0430\u043a\u0440\u044b\u0442\u043e. \u041a\u043b\u0438\u0435\u043d\u0442 \u043c\u043e\u0436\u0435\u0442 \u043e\u0441\u0442\u0430\u0442\u044c\u0441\u044f \u0432 \u0442\u0440\u0435\u0435."
        time.sleep(0.1)
    return Problem("\u041e\u043a\u043d\u043e "+chat_client.display()+" \u0435\u0449\u0451 \u043e\u0442\u043a\u0440\u044b\u0442\u043e.")


def discord_window():
    if _chat_selected_rust():
        return _chat_window("rustcord")
    found = windows("discord.exe")
    if not found and launch({"discord"}):
        for _ in range(60):
            time.sleep(0.25)
            if found := windows("discord.exe"):
                time.sleep(3)
                break
    return found[0] if found else None

def _discord_toggle_guard(pid=None, snapshot=None):
    """Fail closed before a global Discord voice key when another client may hear it."""
    try:
        rows=(snapshot if snapshot is not None else _chat_process_snapshot)()
        if not rows or not all(type(p) is int and p>=0 and type(n) is str and n for p,n in rows):
            raise ValueError("invalid process rows")
        if len({p for p,_ in rows})!=len(rows):
            raise ValueError("duplicate process id")
        names={p:n.casefold() for p,n in rows}
        # Stable Discord is the selected native product; even hidden/tray copies
        # of other chat clients can receive the same global keyboard shortcut.
        if any(n in ("rustcord.exe","rustcord.old","rustcord.old.exe") for n in names.values()):
            return "Закройте RustCord и повторите команду: его глобальное сочетание может сработать одновременно."
        if any(n in ("discordcanary.exe","discordptb.exe","discorddevelopment.exe",
                     "discord.old","discordcanary.old","discordptb.old","discorddevelopment.old",
                     "discord.old.exe","discordcanary.old.exe","discordptb.old.exe","discorddevelopment.old.exe")
               for n in names.values()):
            return "Закройте другую версию Discord и повторите команду: глобальное сочетание может сработать одновременно."
        # Electron may legitimately have several same-name renderer processes;
        # do not confuse them with additional visible target windows.
        if pid is not None and (type(pid) is not int or pid<=0 or names.get(pid)!="discord.exe"):
            return "Процесс выбранного окна Discord не подтверждён."
        return None
    except (OSError,RuntimeError,ValueError,TypeError):
        return "Не удалось проверить список процессов; команда не выполнялась."


_DISCORD_VOICE_TOGGLE_LOCK = threading.Lock()

def discord_keys(key):
    # Only the existing explicit voice-toggle combinations are allowed.
    from . import task_cancel
    from .verified_context import NativeBackend, WindowIdentity
    import math
    generation=task_cancel.generation()
    launch_attempted=focus_attempted=sent=False
    if type(key) is not int or key not in (0x4D,0x44):
        return Problem("Глобальное сочетание Discord не подтверждено.")
    try:
        if _chat_selected_rust():
            return Problem('RustCord: уточните действие: включи наушники, выключи наушники или переключи наушники.')
    except Exception:
        return Problem("Не удалось подтвердить выбранный клиент Discord; сочетание не отправлялось.")

    def stale():
        # The selected client can change while a queued command is running.
        # Do not re-route an already admitted Discord operation into RustCord.
        try:
            return (not task_cancel.admitted() or not task_cancel.current(generation)
                    or _chat_selected_rust() or not task_cancel.current(generation))
        except Exception:
            return True
    def stopped():
        if sent:
            return Problem("Discord: сочетание могло быть отправлено один раз; состояние не подтверждено. Повторно не отправлял.")
        if launch_attempted or focus_attempted:
            return Problem("Discord: команда отменена до отправки сочетания. Окно клиента могло открыться или активироваться.")
        return Problem("Discord: команда отменена до отправки сочетания. Ничего не отправлял.")
    def failed(message):
        return stopped() if stale() else Problem(message)
    if stale():return stopped()
    if not _DISCORD_VOICE_TOGGLE_LOCK.acquire(blocking=False):
        return Problem("Discord: уже выполняется другое переключение микрофона или наушников.")
    try:
        if stale():return stopped()
        reason=_discord_toggle_guard()
        if stale():return stopped()
        if reason:return Problem(reason)
        initial_foreground=U.GetForegroundWindow()
        if stale():return stopped()
        found=windows("discord.exe",strict=True)
        def valid_rows(rows):
            return (type(rows) in (tuple,list) and len(rows)<=64
                    and all(type(w) is int and w>0 for w in rows)
                    and len(set(rows))==len(rows))
        if stale():return stopped()
        if not valid_rows(found):return Problem("Не удалось подтвердить список окон Discord.")
        already_open=bool(found)
        native=NativeBackend()
        # Pin the original selected existing HWND before the legacy helper,
        # which may otherwise reselect a recycled handle or a newer window.
        original_h=original_pin=None
        if already_open:
            original_h=(initial_foreground if initial_foreground in found else
                        found[0] if len(found)==1 else None)
            if original_h is None:return Problem("Не удалось однозначно подтвердить первоначальное окно Discord.")
            original_pin=native.snapshot(original_h)
            if stale():return stopped()
            if type(original_pin) is not WindowIdentity:
                return Problem("Не удалось подтвердить первоначальный экземпляр окна Discord.")
        # No replacement cold launch when an initially open target disappears.
        # Existing cold launch may already have started when STOP arrives.
        launch_attempted=not already_open
        h=_chat_window("discord",launch_if_missing=not already_open)
        if stale():return stopped()
        if not h or (already_open and h!=original_h):
            return Problem("Не удалось однозначно подтвердить первоначальное окно Discord.")
        pid=_chat_pid(h)
        if stale():return stopped()
        pin=native.snapshot(h)
        if stale():return stopped()
        if already_open and pin!=original_pin:
            return Problem("Первоначальный экземпляр окна Discord изменился; сочетание не отправлялось.")
        def valid_pin(value):
            return (type(value) is WindowIdentity and type(h) is int and h>0
                    and type(pid) is int and pid>0 and value.hwnd==h and value.pid==pid
                    and type(value.birth) in (int,float) and math.isfinite(value.birth) and value.birth>0
                    and value.exe=="discord.exe" and type(value.window_class) is str and bool(value.window_class))
        def bound(focused=False):
            if stale() or not valid_pin(pin):return False
            hs=windows("discord.exe",strict=True)
            if stale() or not valid_rows(hs) or h not in hs:return False
            for w in hs:
                if stale() or _chat_pid(w)!=pid:return False
            if stale() or native.snapshot(h)!=pin or stale():return False
            if focused and U.GetForegroundWindow()!=h:return False
            return not stale()
        if not bound():
            return failed("Не удалось подтвердить экземпляр окна Discord.")
        def focus_unchanged():
            # The user may switch to a third window while this command waits.
            fg=U.GetForegroundWindow()
            return not stale() and fg in (initial_foreground,h)
        if not focus_unchanged():
            return failed("Активное окно изменилось; сочетание не отправлялось.")
        if not already_open:
            time.sleep(3)
            if stale():return stopped()
            if not bound() or not focus_unchanged():
                return failed("Окно Discord изменилось при запуске; сочетание не отправлялось.")
        reason=_discord_toggle_guard(pid)
        if stale():return stopped()
        if reason:return Problem(reason)
        if not bound() or not focus_unchanged():
            return failed("Окно Discord изменилось; сочетание не отправлялось.")
        if stale():return stopped()
        focus_attempted=True
        focused=_chat_focus(h,"discord.exe",pid)
        if stale():return stopped()
        if not focused or not bound(True):
            return failed("Не удалось подтвердить активное окно и экземпляр Discord; сочетание не отправлялось.")
        reason=_discord_toggle_guard(pid)
        if stale():return stopped()
        if reason:return Problem(reason)
        if not bound(True):
            return failed("Активное окно Discord изменилось; сочетание не отправлялось.")
        # The OS call is a single existing global hotkey; STOP cannot retract
        # an input already handed to user32. Never retry or claim state proof.
        if stale():return stopped()
        sent=True
        press(0x11,0x10,key)
        if stale():return stopped()
        time.sleep(0.1)
        if stale():return stopped()
        if not bound(True):return stopped()
        reason=_discord_toggle_guard(pid)
        if stale() or reason or not bound(True):return stopped()
        # Do not restore an older foreground HWND: no reliable proof that the
        # user has not taken over during the global hotkey transaction.
        return True
    except Exception:
        if sent or stale():return stopped()
        return Problem("Не удалось подтвердить окно или сочетание Discord; сочетание не отправлялось.")
    finally:
        _DISCORD_VOICE_TOGGLE_LOCK.release()

def discord_mic(muted=True):
    """Выставляет конкретное состояние микрофона через доступные кнопки Discord, а не слепое переключение."""
    if _chat_selected_rust():
        return _rustcord_set_voice('mute',bool(muted))
    h = discord_window()
    previous = U.GetForegroundWindow()
    if not h or not front(h):
        return Problem("Не смог активировать окно Discord.")
    mute_action = r'^(Mute|Mute Microphone|Turn Off Microphone|Отключить микрофон|Выключить микрофон|Отключить звук)$'
    unmute_action = r'^(Unmute|Unmute Microphone|Turn On Microphone|Включить микрофон|Включить звук)$'
    if muted:
        script = SHARE.replace("__WIN__", str(h)) + f"""
if (Find '{unmute_action}' 1) {{ exit 10 }}
if (-not (Hit '{mute_action}' 4)) {{ exit 11 }}
Start-Sleep -Milliseconds 700
if (Find '{unmute_action}' 2) {{ exit 0 }}
exit 12
"""
    else:
        script = SHARE.replace("__WIN__", str(h)) + f"""
if (Find '{mute_action}' 1) {{ exit 10 }}
if (-not (Hit '{unmute_action}' 4)) {{ exit 11 }}
Start-Sleep -Milliseconds 700
if (Find '{mute_action}' 2) {{ exit 0 }}
exit 12
"""
    code = powershell(script, 30)
    if previous and previous != h:
        front(previous)
    if code == 0:
        return True
    if code == 10:
        return "Микрофон уже выключен." if muted else "Микрофон уже включён."
    if code == 11:
        return Problem("Не нашёл кнопку микрофона в Discord. Проверьте, что открыто окно звонка.")
    return Problem("Не смог подтвердить состояние микрофона в Discord. Проверьте значок микрофона.")

class Problem(str):
    """Не получилось, и есть что объяснить."""
    def __bool__(self):
        return False

SHARE = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class W {
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr FindWindowEx(IntPtr p, IntPtr a, string c, string t);
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("oleacc.dll")] public static extern int AccessibleObjectFromWindow(IntPtr h, uint id, ref Guid iid, [MarshalAs(UnmanagedType.IUnknown)] out object o);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, UIntPtr e);
}
"@
$null = [W]::SetProcessDPIAware()
$A = [System.Windows.Automation.AutomationElement]
$main = [IntPtr]__WIN__
$root = $A::FromHandle($main)

# Discord (как и Chrome) прячет свои кнопки, пока их не попросит программа специальных возможностей
function Wake {
  $child = [W]::FindWindowEx($main, [IntPtr]::Zero, 'Chrome_RenderWidgetHostHWND', $null)
  foreach ($h in $child, $main) {
    if ($h -eq [IntPtr]::Zero) { continue }
    $iid = [Guid]'618736e0-3c3d-11cf-810c-00aa00389b71'
    $obj = $null
    $null = [W]::AccessibleObjectFromWindow($h, [uint32]4294967292, [ref]$iid, [ref]$obj)
    $null = [W]::SendMessage($h, 0x3D, [IntPtr]::Zero, [IntPtr](-4))
    $null = [W]::SendMessage($h, 0x3D, [IntPtr]::Zero, [IntPtr](-25))
  }
}
function All { $root.FindAll('Descendants', [System.Windows.Automation.Condition]::TrueCondition) }
function WaitTree {
  $end = (Get-Date).AddSeconds(8)
  do {
    Wake
    if ((All).Count -gt 40) { return $true }
    Start-Sleep -Milliseconds 400
  } while ((Get-Date) -lt $end)
  return $false
}
function Find($pattern, $seconds) {
  $end = (Get-Date).AddSeconds($seconds)
  do {
    foreach ($e in All) {
      try {
        if ($e.Current.Name -match $pattern -and $e.Current.ControlType.ProgrammaticName -ne 'ControlType.Text') { return $e }
      } catch {}
    }
    Start-Sleep -Milliseconds 250
  } while ((Get-Date) -lt $end)
  return $null
}
function Press($e) {
  $p = $null
  try {
    if ($e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$p)) { $p.Invoke(); return $true }
    if ($e.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$p)) { $p.Select(); return $true }
    $r = $e.Current.BoundingRectangle   # нажимаем мышью, если по-другому нельзя
    if ($r.IsEmpty -or $r.Width -lt 2) { return $false }
    $null = [W]::SetCursorPos([int]($r.X + $r.Width / 2), [int]($r.Y + $r.Height / 2))
    Start-Sleep -Milliseconds 80
    [W]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero)
    [W]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
    return $true
  } catch { return $false }
}
function Label($pattern) {
  # подпись без своей кнопки (так бывает с плиткой экрана): щёлкаем по ней мышью
  foreach ($e in All) {
    try {
      if ($e.Current.Name -match $pattern) {
        $r = $e.Current.BoundingRectangle
        if (-not $r.IsEmpty -and $r.Width -ge 2) {
          $null = [W]::SetCursorPos([int]($r.X + $r.Width / 2), [int]($r.Y + $r.Height / 2))
          Start-Sleep -Milliseconds 80
          [W]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero)
          [W]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
          return $true
        }
      }
    } catch {}
  }
  return $false
}
function Hit($pattern, $seconds) {
  $e = Find $pattern $seconds
  if ($e -eq $null) { return (Label $pattern) }
  return (Press $e)
}
function Fail($code) {
  # A numeric failure code is sufficient; never export names of chat/UI elements.
  exit $code
}
if (-not (WaitTree)) { Fail 3 }
"""
VOICE = '^(Disconnect|Отключиться|Отсоединиться)'
STOP_BUTTON = '^(Stop (Streaming|Sharing)( (Your|My)? ?(Screen|Stream))?|End (Stream|Streaming|Share)|Остановить (стрим|трансляцию|демонстрацию|показ)( экрана)?|Прекратить (стрим|трансляцию|демонстрацию|показ)( экрана)?|Завершить (стрим|трансляцию|демонстрацию|показ)( экрана)?|Выключить (стрим|трансляцию|демонстрацию|показ)( экрана)?|Отключить (стрим|трансляцию|демонстрацию|показ)( экрана)?)'
START = r"""
if (Find '%STOP%' 0) { exit 7 }
$share = '^(Share( Your)? Screen|Screen ?Share|Демонстрация экрана|Демонстрировать экран|Показать (свой )?экран|Покажите свой экран|Поделиться( своим| вашим)? экраном|Продемонстрир\w+( свой)? экран|Демонстрация (своего |вашего )?экрана|Включить демонстрацию|Начать демонстрацию|Транслировать экран)'
if (-not (Hit $share 5)) { if (Find '%VOICE%' 0) { Fail 5 } else { Fail 4 } }
Start-Sleep -Milliseconds 900
if (Find '%STOP%' 0) { exit 0 }
$null = Hit '^(Screens?|Entire Screen|Экраны?|Весь экран)( \(\d+\))?$' 3
Start-Sleep -Milliseconds 400
if (-not (Hit '^(Screen|Экран|Display|Дисплей|Monitor|Монитор) ?1\b' 4)) {
  if (-not (Hit '^(Entire Screen|Весь экран)' 1)) { Fail 6 }
}
Start-Sleep -Milliseconds 500
$null = Hit '^(Go Live|Share|Прямой эфир|Начать (стрим|трансляцию|демонстрацию)|В эфир|Поделиться)$' 3
if (Find '%STOP%' 5) { exit 0 }
Fail 8
""".replace("%STOP%", STOP_BUTTON).replace("%VOICE%", VOICE)
STOP = "if (-not (Find '%s' 3)) { exit 9 }\nif (-not (Hit '%s' 2)) { Fail 5 }\nStart-Sleep -Milliseconds 900\nif (-not (Find '%s' 1)) { exit 0 }\nFail 5" % (STOP_BUTTON, STOP_BUTTON, STOP_BUTTON)

REASONS = {
    3: "Discord не показывает свои кнопки. Перезапустите Discord и повторите.",
    4: "Сначала зайдите в голосовой канал, потом включу демонстрацию.",
    5: "Не нашёл кнопку демонстрации в Discord.",
    6: "Окно выбора открылось, но экран 1 я не нашёл.",
    8: "Нажал всё, но не уверен, что демонстрация началась. Проверьте Discord.",
    9: "Демонстрация сейчас не идёт.",
}

def powershell(script, timeout):
    # Each invocation owns a unique closed-before-launch script. Concurrent
    # operations cannot overwrite another invocation's pending PowerShell file.
    import tempfile
    path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig",
                                         prefix="jarvis_discord_", suffix=".ps1",
                                         dir=os.environ.get("TEMP"), delete=False) as handle:
            path = Path(handle.name)
            handle.write(script)
        return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)],
                              timeout=timeout, creationflags=0x08000000).returncode
    except (subprocess.TimeoutExpired, OSError):
        return -1
    finally:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

def screen_share_auto(on):
    if _chat_selected_rust():
        return Problem('RustCord: начните демонстрацию вручную через Go Live и выберите окно или экран. Горячая клавиша по умолчанию не назначена; её переключатель может сразу транслировать игру с предыдущими параметрами, а текущее состояние JARVIS не может надёжно подтвердить.' if on else 'RustCord: остановите демонстрацию кнопкой Stop Streaming в самом клиенте. JARVIS не может подтвердить, идёт ли трансляция; автоматическое переключение может запустить передачу игры.')
    h = discord_window()
    if not h:
        return Problem("Не смог открыть приложение Discord.")
    front(h)
    code = powershell(SHARE.replace("__WIN__", str(h)) + (START if on else STOP), 75)
    print("демонстрация, код", code)
    if code == 0:
        return True
    if code == 7:
        return "Демонстрация уже идёт."
    text = REASONS.get(code, "Не получилось управлять демонстрацией.")
    return Problem(text)

def game_mode():
    from . import browser, chat_client
    tasks = subprocess.run(["tasklist"], capture_output=True, creationflags=0x08000000).stdout.lower()
    ok = True
    for exe, name in ((b"steam.exe", "steam"), (chat_client.executable().encode("ascii"), chat_client.selected())):
        if exe not in tasks:
            ok = launch({name}) and ok
    try:
        # Attach to or start the single private JARVIS browser profile. A personal
        # Chrome/Edge window must not be mistaken for JARVIS's controlled browser.
        browser.start()
    except Exception as exc:
        print("JARVIS browser start:", exc)
        ok = False
    return ok

def discord_click(pattern):
    if _chat_selected_rust():
        return _rust_problem('\u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u0437\u0432\u043e\u043d\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e')
    h = discord_window()
    if not h or not front(h):
        return False
    return powershell(SHARE.replace("__WIN__", str(h)) + "$null = WaitTree\nif (Hit '%s' 4) { exit 0 } else { exit 1 }" % pattern, 40) == 0

def discord_open(name, text=None):
    if _chat_selected_rust():
        result=_rust_shortcut((0x11,0x4B))
        return _rust_problem("Ctrl+K; \u0432\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0447\u0430\u0442 \u0432\u0440\u0443\u0447\u043d\u0443\u044e") if result is True else result
    import pyperclip
    h = discord_window()
    if not h or not front(h):
        return False
    press(0x11, 0x4B)
    time.sleep(0.4)
    pyperclip.copy(name); press(0x11, 0x56)
    time.sleep(0.8)
    press(0x0D)
    if text:
        time.sleep(0.6)
        pyperclip.copy(text); press(0x11, 0x56)
    return True

def game(query):
    """Ищет установленную игру Steam по названию и запускает."""
    import re, winreg
    short = {"дот": "dota 2", "кс": "counter-strike", "каэс": "counter-strike", "пабг": "pubg", "раст": "rust",
             "гта": "grand theft auto", "апекс": "apex legends", "варфрейм": "warframe", "террари": "terraria"}
    q = next((v for k, v in short.items() if query.startswith(k)), query)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            root = Path(winreg.QueryValueEx(key, "SteamPath")[0])
        libs = re.findall(r'"path"\s+"([^"]+)"', (root / "steamapps/libraryfolders.vdf").read_text("utf-8"))
    except OSError:
        return False
    for lib in [str(root)] + libs:
        for f in Path(lib.replace("\\\\", "\\")).glob("steamapps/appmanifest_*.acf"):
            s = f.read_text("utf-8", "replace")
            name = re.search(r'"name"\s+"([^"]+)"', s)
            if name and (q in name[1].lower() or difflib.SequenceMatcher(None, q, name[1].lower()).ratio() > .75):
                os.startfile("steam://rungameid/" + f.stem.split("_")[1])
                return True
    return False


def discord_show():
    """Открывает приложение Discord на весь экран, даже если оно свёрнуто или в трее."""
    if _chat_selected_rust():
        h=_chat_window("rustcord")
        if h and _chat_focus(h,"rustcord.exe"):
            return True
        return _rust_problem("\u0444\u043e\u043a\u0443\u0441 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d")
    h = discord_window()
    if not h:
        return False
    U.ShowWindow(h, 3)  # развернуть
    front(h)
    return True

def discord_enter():
    """Просто нажимает Enter в Discord, как сочетания клавиш для микрофона."""
    if _chat_selected_rust():
        return _rust_problem('\u043f\u043e\u043b\u0435 \u0441\u043e\u043e\u0431\u0449\u0435\u043d\u0438\u044f \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e')
    previous, h = U.GetForegroundWindow(), discord_window()
    if not h or not front(h):
        return False
    press(0x0D)
    time.sleep(0.1)
    if previous and previous != h:
        front(previous)
    return True

def discord_message(name, message):
    """Печатает в выбранный Discord-чат и отправляет сообщение; буфер всегда восстанавливается."""
    if _chat_selected_rust():
        return _rust_problem('\u043f\u043e\u043b\u0443\u0447\u0430\u0442\u0435\u043b\u044c \u0441\u043e\u043e\u0431\u0449\u0435\u043d\u0438\u044f \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d')
    import pyperclip
    h = discord_window()
    if not h or not front(h):
        return False
    try:
        old = pyperclip.paste()
    except Exception:
        old = None
    try:
        if name:
            press(0x11, 0x4B)          # Ctrl+K — поиск собеседника/канала
            time.sleep(0.4)
            pyperclip.copy(name); press(0x11, 0x56)
            time.sleep(0.9)
            press(0x0D)
            time.sleep(0.8)
        if message:
            if not name:
                # Current-channel mode: explicitly focus the composer before paste.
                rect = wintypes.RECT()
                U.GetWindowRect(h, ctypes.byref(rect))
                width, height = rect.right - rect.left, rect.bottom - rect.top
                if width <= 500 or height <= 300:
                    return False
                import pyautogui
                pyautogui.click(rect.left + int(width * 0.62), rect.bottom - min(58, max(38, int(height * 0.055))))
                time.sleep(0.15)
            pyperclip.copy(str(message))
            press(0x11, 0x56)
            time.sleep(0.25)
        if U.GetForegroundWindow() != h:
            return False
        press(0x0D)
        time.sleep(0.2)
        return U.GetForegroundWindow() == h
    except Exception as exc:
        print("Discord send message:", exc)
        return False
    finally:
        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:
                pass


# ---------- демонстрация по точкам, которые показал пользователь ----------

def share_points():
    try:
        with open(data_path("share.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def anchors(h):
    """Кнопка демонстрации привязана к левому нижнему углу, окно выбора экрана к центру."""
    r = wintypes.RECT()
    U.GetWindowRect(h, ctypes.byref(r))
    return (r.left, r.bottom), ((r.left + r.right) // 2, (r.top + r.bottom) // 2)

def cursor():
    p = wintypes.POINT()
    U.GetCursorPos(ctypes.byref(p))
    return p.x, p.y

def click(x, y):
    U.SetCursorPos(x, y)
    time.sleep(0.25)
    U.mouse_event(2, 0, 0, 0, 0)
    time.sleep(0.05)
    U.mouse_event(4, 0, 0, 0, 0)

def teach_share(on):
    """Пользователь наводит мышь, Джарвис запоминает точку и сам по ней щёлкает."""
    if _chat_selected_rust():
        return Problem('RustCord: обучение демонстрации недоступно. Используйте Go Live и выбор окна или экрана вручную.')
    from . import voice
    h = discord_window()
    if not h or not front(h):
        return Problem("Не смог открыть Дискорд.")
    if on:
        prompts = ["Наведите мышь на кнопку демонстрации экрана слева внизу и не трогайте.",
                   "Теперь наведите на вкладку Весь экран.",
                   "Теперь наведите на первый экран.",
                   "Теперь наведите на кнопку начала трансляции. Если нажимать больше нечего, не двигайте мышь."]
    else:
        prompts = ["Наведите мышь на кнопку остановки демонстрации и не трогайте."]
    steps, last = [], None
    for n, prompt in enumerate(prompts):
        voice.speak(prompt)
        time.sleep(6)
        x, y = cursor()
        if last and abs(x - last[0]) < 8 and abs(y - last[1]) < 8:
            break
        anchor = "corner" if n == 0 else "center"
        ox, oy = anchors(h)[0 if n == 0 else 1]
        steps.append([anchor, x - ox, y - oy])
        winsound.Beep(1200, 150)
        if not front(h):
            return Problem("Окно Дискорда потерялось, настройку нужно повторить.")
        click(x, y)
        last = (x, y)
        time.sleep(1.5)
    data = share_points()
    data["start" if on else "stop"] = steps
    with open(data_path("share.json"), "w", encoding="utf-8") as f:
        json.dump(data, f)
    return "Запомнил. Теперь буду нажимать сам."

def screen_share(on):
    """Управляет демонстрацией; калиброванные клики считаются успешными только после проверки состояния."""
    if _chat_selected_rust():
        return Problem('RustCord: начните демонстрацию вручную через Go Live и выберите окно или экран. Горячая клавиша по умолчанию не назначена; её переключатель может сразу транслировать игру с предыдущими параметрами, а текущее состояние JARVIS не может надёжно подтвердить.' if on else 'RustCord: остановите демонстрацию кнопкой Stop Streaming в самом клиенте. JARVIS не может подтвердить, идёт ли трансляция; автоматическое переключение может запустить передачу игры.')
    steps = share_points().get("start" if on else "stop")
    if not steps:
        result = screen_share_auto(on)
        if result is True or isinstance(result, str) and not isinstance(result, Problem):
            return result
        return Problem("Сам кнопку не нашёл. Зайдите в голосовой канал и скажите: настрой "
                       + ("демонстрацию." if on else "остановку демонстрации."))
    h = discord_window()
    if not h or not front(h):
        return Problem("Не смог открыть Дискорд.")
    time.sleep(0.5)
    before = cursor()
    for anchor, dx, dy in steps:
        if U.GetForegroundWindow() != h and not front(h):
            return Problem("Дискорд перестал быть активным, демонстрацию не включил.")
        ox, oy = anchors(h)[0 if anchor == "corner" else 1]
        click(ox + dx, oy + dy)
        time.sleep(1.0)
    U.SetCursorPos(*before)
    # Проверяем наличие команды остановки трансляции. Для выключения — её отсутствие.
    check = SHARE.replace("__WIN__", str(h)) + (
        f"if (Find '{STOP_BUTTON}' 4) {{ exit 0 }} else {{ exit 1 }}" if on
        else f"if (Find '{STOP_BUTTON}' 3) {{ exit 1 }} else {{ exit 0 }}"
    )
    code = powershell(check, 20)
    if code == 0:
        return True
    return Problem("Нажатие выполнено, но Discord не подтвердил изменение состояния демонстрации. Проверьте панель звонка.")


# ---------- переключение между открытыми окнами ----------

def open_windows():
    """[(окно, заголовок, имя программы)] для всего, что видно на панели задач."""
    found = []
    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        n = U.GetWindowTextLengthW(h)
        # без скрытых, служебных и вспомогательных окон
        if not (U.IsWindowVisible(h) and n) or U.GetWindowLongW(h, -20) & 0x80 or U.GetWindow(h, 4):
            return True
        title = ctypes.create_unicode_buffer(n + 1)
        U.GetWindowTextW(h, title, n + 1)
        pid, buf, size, exe = wintypes.DWORD(), ctypes.create_unicode_buffer(520), wintypes.DWORD(520), ""
        U.GetWindowThreadProcessId(h, ctypes.byref(pid))
        p = K.OpenProcess(0x1000, False, pid.value)
        if p:
            if K.QueryFullProcessImageNameW(p, 0, buf, ctypes.byref(size)):
                exe = os.path.splitext(os.path.basename(buf.value))[0]
            K.CloseHandle(p)
        if title.value != "Program Manager":
            found.append((h, title.value, exe))
        return True
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    each_callback = callback_type(each)
    U.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    U.EnumWindows.restype = wintypes.BOOL
    U.EnumWindows(each_callback, 0)
    return found

NICKS = {"дискорд": "discord", "стим": "steam", "хром": "chrome", "гугл хром": "chrome", "эдж": "msedge",
         "опер": "opera", "телеграм": "telegram", "проводник": "explorer", "геншин": "genshin", "террари": "terraria",
         "ворд": "winword", "эксель": "excel", "блокнот": "notepad", "код": "code", "вижуал": "code",
         "впн": "openvpn", "хорайзон": "vmware", "ютуб": "youtube", "браузер": "chrome msedge opera firefox browser"}

def switch_to(names):
    """Выводит вперёд окно, больше всего похожее на одно из названий."""
    from . import chat_client
    chat=chat_client.app_target(names)
    if chat is not None:
        h=_chat_window(chat,False)
        return _chat_focus(h, chat_client.CLIENTS[chat][1])
    words = []
    for name in names:
        words.append(name)
        words += next((v for k, v in NICKS.items() if name.startswith(k)), "").split()
    best, best_score = None, 0.7
    for h, title, exe in open_windows():
        parts = [exe.lower(), title.lower()] + title.lower().split()
        for w in words:
            stem = w[:max(4, len(w) - 2)]
            for part in parts:
                score = 1.0 if part == w else 0.9 if len(w) > 2 and stem in part else difflib.SequenceMatcher(None, w, part).ratio()
                if score > best_score:
                    best, best_score = h, score
    if not best:
        return Problem("Не нашёл такое открытое окно.")
    return True if front(best) else Problem("Windows не дала переключить окно.")


# ---------- пауза в любом плеере ----------

SPACE_APPS = {"chrome", "msedge", "firefox", "opera", "browser", "brave", "vlc", "mpc-hc", "mpc-hc64", "mpc-be64",
              "potplayermini64", "potplayermini", "kmplayer", "video.ui", "microsoft.media.player", "wmplayer", "mpv"}

def play_pause():
    """Пробел, если впереди браузер или плеер; иначе медиаклавиша, чтобы не нажать пробел в игре или чате."""
    h = U.GetForegroundWindow()
    exe = next((e.lower() for w, _, e in open_windows() if w == h), "")
    press(0x20 if exe in SPACE_APPS else 0xB3)
    return True


def close_browsers():
    """Закрывает видимые окна распространённых браузеров, не завершая фоновые процессы принудительно."""
    exes = ("chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "browser.exe",
            "brave.exe", "vivaldi.exe", "chromium.exe", "yandex.exe", "librewolf.exe",
            "waterfox.exe", "tor.exe", "floorp.exe", "thorium.exe", "maxthon.exe",
            "falkon.exe", "midori.exe", "seamonkey.exe", "iexplore.exe")
    handles = list(dict.fromkeys(windows(*exes)))
    if not handles:
        return Problem("Открытых окон браузера не найдено.")
    for h in handles:
        U.PostMessageW(h, 0x10, 0, 0)  # WM_CLOSE, штатное закрытие окна
    for _ in range(50):
        time.sleep(0.1)
        remaining = [h for h in handles if U.IsWindow(h) and U.IsWindowVisible(h)]
        if not remaining:
            return True
    return Problem("Не все окна браузера закрылись. Возможно, браузер ждёт подтверждения или сохранения данных.")


# ---------- проводник ----------

def explorer_windows():
    """Окна проводника с папками. Панель задач и рабочий стол сюда не попадают."""
    found = []
    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        name = ctypes.create_unicode_buffer(64)
        U.GetClassNameW(h, name, 64)
        if name.value in ("CabinetWClass", "ExploreWClass") and U.IsWindowVisible(h):
            found.append(h)
        return True
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    each_callback = callback_type(each)
    U.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    U.EnumWindows.restype = wintypes.BOOL
    U.EnumWindows(each_callback, 0)
    return found

def close_explorer():
    """Закрывает все окна проводника вместе со вкладками. Сам процесс explorer.exe не трогаем."""
    opened = explorer_windows()
    if not opened:
        return Problem("Проводник не открыт.")
    failed = []
    for h in opened:
        if not U.PostMessageW(h, 0x10, 0, 0):  # WM_CLOSE, как крестик окна
            failed.append(h)
    for _ in range(50):
        time.sleep(0.1)
        remaining = explorer_windows()
        if not remaining:
            return True
    return Problem("Не все окна проводника закрылись. Проверьте, не ждёт ли папка подтверждения или завершения операции.")
