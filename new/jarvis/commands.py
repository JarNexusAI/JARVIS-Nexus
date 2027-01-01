from . import assistant_name as identity
import datetime, difflib, json, random, re, time, urllib.parse, urllib.request
import pyautogui
from . import apps, browser, enhancements, youtube, extended
from . import beta, diagnostics
from .privacy_metadata import private_response,mark_private_exception
from .textnorm import strip_punct
from .win32 import configure_user32, configure_kernel32
configure_user32(); configure_kernel32()

UNITS = {w: i for i, w in enumerate("ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split())}
UNITS.update({w: i * 10 for i, w in enumerate("двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split(), 2)})
UNITS["сто"] = 100
ORDINALS = "перв втор трет четверт пят шест седьм восьм девят десят".split()

def number(s):
    d = re.search(r"\d+", s)
    if d:
        return int(d.group())
    words = s.lower().split()
    found = [UNITS[w] for w in words if w in UNITS]
    if found:
        return sum(found)
    for w in words:
        for i, stem in enumerate(ORDINALS, 1):
            if re.fullmatch(stem + r"(ый|ий|ая|ую|ой|ья|ью|ое)", w):
                return i

def translit(s):
    table = dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюя",
        "a b v g d e zh z i y k l m n o p r s t u f h ts ch sh sch - y - e yu ya".split()))
    return "".join(table.get(c, c) for c in s).replace("-", "")

def find_tab(name, cfg):
    variants = {name.lower(), translit(name.lower()), cfg.get("aliases", {}).get(name.lower(), name.lower())}
    try:
        available = browser.tabs()
    except Exception as exc:
        print("JARVIS: не удалось получить вкладки браузера:", exc)
        return None
    if not available:
        return None
    def score(tab):
        title = (str(tab.get("title", "")) + " " + urllib.parse.urlparse(str(tab.get("url", ""))).netloc).lower()
        parts = re.findall(r"\w+", title)
        return max(1.0 if v in title else max((difflib.SequenceMatcher(None, v, part).ratio()
                   for part in parts), default=0) for v in variants)
    best = max(available, key=score)
    return best if score(best) >= 0.7 else None

def master_volume(value=None, delta=0):
    """Ставит/меняет системную громкость через Core Audio с корректным COM cleanup."""
    from .audio import get_master_volume, set_master_volume
    from . import volume_restore
    if volume_restore.session.may_track():
        from .audio import change_verified_volume
        level,before,after=change_verified_volume(value,delta)
        if before is None or after is None:
            raise RuntimeError("Результат изменения громкости не подтверждён.")
        volume_restore.session.record(before,after)
        return level
    current = get_master_volume()
    level = max(0, min(100, round(current + delta) if value is None else int(value)))
    return set_master_volume(level)

def volume(t):
    if re.search(r"выключи звук|без звука|mute", t):
        from .volume_restore import session
        session.invalidate_other_volume_write()
        pyautogui.press("volumemute")
        return
    n = number(t)
    down = re.search(r"тише|убав|уменьш|пониз|down|lower", t)
    relative = down or re.search(r"громче|увелич|прибав|добав|повы[сш]|подним", t)
    value = None
    if n is not None and (not relative or re.search(r"\bдо \w+", t)):
        value = n
    step = 5 if n is None else n
    try:
        print("громкость:", master_volume(value, -step if down else step))
    except Exception as e:  # запасной вариант: клавиши, каждое нажатие это 2 процента
        from .volume_restore import session
        if session.may_track():
            session.stop()
            raise RuntimeError("Изменение громкости не подтверждено. Повторной команды не отправлял.") from e
        print("громкость клавишами:", e)
        session.invalidate_other_volume_write()
        if value is not None:
            pyautogui.press("volumedown", presses=50)
            pyautogui.press("volumeup", presses=round(value / 2))
        else:
            pyautogui.press("volumedown" if down else "volumeup", presses=max(1, round(step / 2)))

def video(code):
    return browser.js(browser.current(), "(()=>{const v=document.querySelector('video'); if(v){%s; return true} return false})()" % code)

CLICK = """(names => {
  const els = [...document.querySelectorAll('button,a,[role=button],[role=tab],[role=menuitem],input[type=submit],summary')]
    .filter(e => e.getClientRects().length);
  const label = e => (e.getAttribute('aria-label') || e.innerText || e.title || e.value || '').trim().toLowerCase();
  for (const test of [(l, n) => l === n, (l, n) => l.startsWith(n), (l, n) => l.includes(n)])
    for (const n of names) { const el = els.find(e => test(label(e), n)); if (el) { el.click(); return true; } }
  return false;
})"""

def click(name, cfg):
    names = [name, cfg["aliases"].get(name, name)]
    return browser.js(browser.current(), CLICK + "(" + json.dumps(names) + ")")

def _legacy_player_action(letter, phrase=""):
    """Resolve legacy player-letter aliases without typing into an arbitrary page."""
    actions = {"f":"fullscreen_toggle","c":"captions_toggle","t":"theater_toggle","i":"miniplayer"}
    action = actions.get(str(letter).lower())
    if not action:
        return apps.Problem("Эта старая команда плеера недоступна.")
    words = str(phrase).lower()
    # Explicit on/off must not invert the current state, even via a legacy alias.
    if action.endswith("_toggle"):
        if re.search(r"\b(?:выключи|отключи|выйди|скрой|убери|exit|disable|off)\b",words):
            action = action.removesuffix("_toggle") + "_off"
        elif re.search(r"\b(?:включи|разверни|покажи|enable|on)\b",words):
            action = action.removesuffix("_toggle") + "_on"
    try:
        if not browser.running():
            return apps.Problem("Сначала откройте конкретное видео YouTube.")
        tab = browser.current()
        if (not tab or not youtube._video_id(str(tab.get("url",""))) or
                not tab.get("native") or not tab.get("hwnd") or not tab.get("tab_token")):
            return apps.Problem("Не удалось определить проверенную вкладку видео YouTube для этой команды.")
        # Scope the semantic native operation to this captured exact tab/video.
        # The helper checks the HWND, token, foreground and video ID again.
        return youtube._native_reply(tab,action,None,browser)
    except Exception:
        return apps.Problem("Не удалось подтвердить команду плеера. Проверьте вкладку перед повтором.")


def play_youtube(query):
    return youtube.play_query(query, browser)

def discord(cfg):
    tab = find_tab("discord", cfg) or browser.open_url(cfg["sites"]["discord"])
    browser.focus(tab)
    return tab

RPS_ACTIVE = False
RPS_CHOICES = ("камень", "ножницы", "бумага")

def is_rps_start(text):
    """Распознаёт старт игры до обращения к общей языковой модели."""
    s = re.sub(r"[^а-яa-z ]", "", str(text).lower().replace("ё", "е")).strip()
    return bool(re.search(r"\b(сыграем|поиграем)\b|камень ножницы бумага", s))

def rock_paper_scissors(text):
    """Небольшая диалоговая игра: команда запускает раунд, следующий ответ — ход игрока."""
    global RPS_ACTIVE
    s = re.sub(r"[^а-яa-z ]", "", text.lower().replace("ё", "е")).strip()
    if not RPS_ACTIVE and re.search(r"(?:сыграем|поиграем|давай сыграем|камень ножницы бумага)", s):
        RPS_ACTIVE = True
        return "Давайте! Камень, ножницы или бумага?"
    if not RPS_ACTIVE:
        return None
    if s in ("отмена", "отбой", "стоп", "не хочу"):
        RPS_ACTIVE = False
        return "Хорошо, игру отменяю."
    aliases = {"камень": "камень", "камешек": "камень", "ножницы": "ножницы",
               "бумага": "бумага", "бумагу": "бумага", "камень пожалуйста": "камень"}
    player = aliases.get(s)
    if player is None:
        return "Я не расслышал выбор. Скажите: камень, ножницы или бумага. Или скажите «отмена»."
    computer = random.choice(RPS_CHOICES)
    RPS_ACTIVE = False
    if player == computer:
        result = "Ничья!"
    elif (player, computer) in (("камень", "ножницы"), ("ножницы", "бумага"), ("бумага", "камень")):
        result = "Вы выиграли!"
    else:
        result = "В этот раз я выиграл."
    player_spoken = "бумагу" if player == "бумага" else player
    computer_spoken = "бумагу" if computer == "бумага" else computer
    return f"Вы выбрали {player_spoken}, я выбрал {computer_spoken}. {result} Сыграем ещё?"

MEDIA = r"(?:демонстрац|демк|трансляц|стрим\b|screen ?share)"
INTENTS = [
    ("stop_share", r"(выключи|выруби|останови|заверши|прекрати|закончи|убери|отключи|стоп).{0,25}" + MEDIA),
    ("share", r"(включи|вруби|запусти|начни|сделай|открой|стартуй).{0,25}" + MEDIA + r"|^демонстрац|покажи (мой )?экран|(по)?шар[ьи]\w* экран|share (my )?screen"),
    ("game", r"игров\w+ режим|режим игр|game ?mode|gaming mode|(давай |будем |пора )?(поиграем|играть)$"),
    ("mic_off", r"(?:выключи|выруби|отключи|заглуши|замьюти|замуть|mute)\s+(?:мне\s+)?(?:микрофон|мик)(?:\s+в\s+(?:дискорде|discord))?|(?:микрофон|мик)\s+(?:выключи|отключи|замьюти|замуть)"),
    ("mic_on", r"(?:включи|размьюти|размуть|unmute)\s+(?:мне\s+)?(?:микрофон|мик)(?:\s+в\s+(?:дискорде|discord))?|(?:микрофон|мик)\s+(?:включи|размьюти|размуть)"),
    ("deafen", r"наушник|заглуш|оглуш|deafen"),
    ("mic", r"микрофон|microphone|\bмьют|unmute|^mute (discord|me)"),
]

def intent(t):
    t = t.lower().replace("ё", "е")
    if re.match(r"(напиши|отправь|type|send|загугли|найди|нажми)\b", t):
        return None
    return next((name for name, p in INTENTS if re.search(p, t)), None)

def battery():
    if os.name != "nt":
        return "Сведения о батарее доступны только в Windows."
    import ctypes
    from ctypes import wintypes
    class SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [("ACLineStatus", wintypes.BYTE), ("BatteryFlag", wintypes.BYTE),
                    ("BatteryLifePercent", wintypes.BYTE), ("Reserved1", wintypes.BYTE),
                    ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = kernel.GetSystemPowerStatus
    fn.argtypes = [ctypes.POINTER(SYSTEM_POWER_STATUS)]
    fn.restype = wintypes.BOOL
    status = SYSTEM_POWER_STATUS()
    try:
        if not fn(ctypes.byref(status)):
            raise ctypes.WinError(ctypes.get_last_error())
        percent = int(status.BatteryLifePercent)
        return "Батареи не вижу" if percent > 100 else f"Заряд {percent} процентов"
    except Exception as exc:
        print("battery status:", exc)
        return "Не удалось получить сведения о батарее."

def weather(city=None):
    from jarvis.voice import opt
    city = city or opt("city", "Лабинск")
    try:
        g = json.loads(fetch("https://geocoding-api.open-meteo.com/v1/search?count=1&language=ru&name=" + urllib.parse.quote(city)))["results"][0]
        c = json.loads(fetch("https://api.open-meteo.com/v1/forecast?current=temperature_2m&latitude=%s&longitude=%s" % (g["latitude"], g["longitude"])))
        d = round(c["current"]["temperature_2m"])
        return "Сейчас в городе %s %s%d градусов" % (g["name"], "минус " if d < 0 else "", abs(d))
    except Exception as e:
        print("погода:", e)
        return "Не смог узнать погоду"

def calc(t):
    enhanced = enhancements.calculate(t)
    if enhanced:
        return enhanced
    x = re.search(r"сколько будет (.+?) (плюс|минус|умножить на|разделить на|поделить на|[-+*/x]) (.+)", t)
    a, b = (number(x[1]), number(x[3])) if x else (None, None)
    if a is None or b is None:
        return "Не разобрал пример"
    op = x[2][0]
    if op in "р/п" and x[2] != "плюс" and not b:
        return "На ноль делить нельзя"
    r = a + b if x[2] in ("плюс", "+") else a - b if x[2] in ("минус", "-") else a * b if op in "у*x" else a / b
    return f"Будет {round(r, 3):g}"

def today():
    d = datetime.date.today()
    month = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()[d.month - 1]
    day = "понедельник вторник среда четверг пятница суббота воскресенье".split()[d.weekday()]
    from .chat_recent import generated_response
    return generated_response(f"Сегодня {day}, {d.day} {month}")

def new_year():
    d = datetime.date.today()
    return f"До Нового года дней: {(datetime.date(d.year + 1, 1, 1) - d).days}"

def memory_report():
    try:
        from .sysmon import memory, size
        percent, used, total = memory()
        return f"Оперативная память: занято {size(used)} из {size(total)}, свободно {size(total - used)}. Загрузка {percent} процентов."
    except Exception as exc:
        print("JARVIS memory report:", exc)
        return "Не удалось прочитать состояние оперативной памяти Windows."


def disk_report():
    try:
        import shutil
        from pathlib import Path
        root = Path.home().anchor or "C:\\"
        info = shutil.disk_usage(root)
        from .sysmon import size
        return f"На системном диске свободно {size(info.free)} из {size(info.total)}."
    except Exception as exc:
        print("JARVIS disk report:", exc)
        return "Не удалось проверить свободное место на системном диске."


def uptime_report():
    try:
        kernel = configure_kernel32()
        if kernel is None:
            return "Время работы системы можно проверить только в Windows."
        seconds = kernel.GetTickCount64() / 1000
        from .sysmon import duration
        return "Компьютер работает " + duration(seconds) + "."
    except Exception as exc:
        print("JARVIS uptime report:", exc)
        return "Не удалось определить время работы компьютера."


def cpu_report():
    try:
        if os.name != "nt":
            return "Загрузка процессора доступна только в Windows."
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        get_times = kernel.GetSystemTimes
        get_times.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)] * 3
        get_times.restype = ctypes.c_int
        def sample():
            values = [ctypes.c_ulonglong() for _ in range(3)]
            if not get_times(*(ctypes.byref(v) for v in values)):
                raise ctypes.WinError(ctypes.get_last_error())
            return [v.value for v in values]
        a = sample(); time.sleep(0.15); b = sample()
        idle, kernel_time, user_time = (y - x for x, y in zip(a, b))
        total = max(1, kernel_time + user_time)
        load = max(0, min(100, round(100 * (1 - idle / total))))
        return f"Загрузка процессора сейчас около {load} процентов."
    except Exception as exc:
        print("JARVIS CPU report:", exc)
        return "Не удалось измерить загрузку процессора."


def unanswered_report():
    try:
        from .paths import data_path
        path = data_path("unanswered.txt")
        rows = []
        if path.is_file():
            with path.open("rb") as stream:
                stream.seek(0, 2)
                length = stream.tell()
                stream.seek(max(0, length - 512 * 1024))
                rows = stream.read(512 * 1024).decode("utf-8", "replace").splitlines()[-2000:]
        if not rows:
            return "Пока нет сохранённых команд, которые я не понял."
        recent = rows[-5:]
        return f"Сохранено не более {len(rows)} последних запросов без ответа. Последние: " + "; ".join(recent)
    except Exception as exc:
        print("JARVIS unanswered report:", exc)
        return "Не удалось прочитать список запросов без ответа."


def windows_version_report():
    """Return the locally reported Windows edition/build without network access."""
    if os.name != "nt":
        return "Сведения о версии Windows доступны только в Windows."
    try:
        import platform
        return f"Система: {platform.system()} {platform.release()}, сборка {platform.version()}."
    except Exception as exc:
        print("JARVIS OS report:", exc)
        return "Не удалось определить версию Windows."


def processor_report():
    """Report CPU model and logical processor count using local OS metadata."""
    try:
        import platform
        name = platform.processor() or "модель не определена"
        count = os.cpu_count() or 0
        return f"Процессор: {name}. Логических процессоров: {count}."
    except Exception as exc:
        print("JARVIS processor report:", exc)
        return "Не удалось получить сведения о процессоре."


def gpu_report():
    """Query installed display adapters through the built-in Windows CIM provider."""
    if os.name != "nt":
        return "Сведения о видеокарте доступны только в Windows."
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-CimInstance Win32_VideoController -ErrorAction Stop | ForEach-Object {$_.Name}) -join ', '"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8,
            creationflags=0x08000000,
        )
        names = re.sub(r"\s+", " ", result.stdout).strip(" \r\n,")
        if result.returncode == 0 and names:
            return "Видеокарта: " + names[:300] + "."
        return "Не удалось получить название видеокарты."
    except Exception as exc:
        print("JARVIS GPU report:", exc)
        return "Не удалось получить сведения о видеокарте."


def network_report():
    """Perform a short TCP connectivity check without sending user data."""
    import socket
    for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            with socket.create_connection((host, port), timeout=2.0):
                return "Подключение к интернету работает."
        except OSError:
            continue
    return "Не удалось подключиться к внешней сети. Проверьте интернет-соединение."


def local_ip_report():
    """Report a private local IP address; no packets with user data are sent."""
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(1.0)
        sock.connect(("1.1.1.1", 53))
        address = sock.getsockname()[0]
        if address.startswith("127."):
            return "Компьютер пока не получил локальный IP-адрес."
        return f"Локальный IP-адрес этого компьютера: {address}."
    except OSError:
        return "Не удалось определить локальный IP-адрес."
    finally:
        sock.close()


def computer_name_report():
    try:
        import platform
        name = platform.node().strip()
        return f"Имя компьютера: {name}." if name else "Имя компьютера не определено."
    except Exception as exc:
        print("JARVIS computer name:", exc)
        return "Не удалось определить имя компьютера."


def timezone_report():
    try:
        now = datetime.datetime.now().astimezone()
        offset = now.strftime("UTC%z")
        zone = now.tzname() or "местное время"
        return f"Часовой пояс: {zone}, смещение {offset}."
    except Exception as exc:
        print("JARVIS timezone:", exc)
        return "Не удалось определить часовой пояс."


def process_count_report():
    if os.name != "nt":
        return "Подсчёт процессов доступен только в Windows."
    try:
        flags = {"creationflags": 0x08000000} if os.name == "nt" else {}
        result = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, timeout=8, **flags)
        if result.returncode != 0:
            return "Не удалось получить список процессов."
        from .sysmon import parse_tasks
        total, _ = parse_tasks(result.stdout.decode("cp866", "replace"), top=0)
        return f"Сейчас запущено примерно {total} процессов."
    except Exception as exc:
        print("JARVIS process count:", exc)
        return "Не удалось подсчитать запущенные процессы."


def running_apps_report():
    """List visible desktop applications without returning background service noise."""
    if os.name != "nt":
        return "Список открытых окон доступен только в Windows."
    script = ("$ErrorActionPreference='Stop'; Get-Process | Where-Object { $_.MainWindowTitle } "
              "| Sort-Object ProcessName | Select-Object -First 12 "
              "| ForEach-Object { '{0}: {1}' -f $_.ProcessName, $_.MainWindowTitle }")
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8,
            creationflags=0x08000000,
        )
        rows = [re.sub(r"\s+", " ", x).strip()[:180] for x in result.stdout.splitlines() if x.strip()]
        if result.returncode == 0 and rows:
            return "Открытые окна: " + "; ".join(rows[:12]) + "."
        return "Не удалось получить список открытых окон."
    except Exception as exc:
        print("JARVIS running windows:", exc)
        return "Не удалось получить список открытых окон."


def screen_resolution_report():
    if os.name != "nt":
        return "Разрешение экрана можно определить только в Windows."
    try:
        import ctypes
        user = ctypes.WinDLL("user32", use_last_error=True)
        fn = user.GetSystemMetrics
        fn.argtypes = [ctypes.c_int]
        fn.restype = ctypes.c_int
        width, height = int(fn(0)), int(fn(1))
        if width <= 0 or height <= 0:
            return "Не удалось определить разрешение экрана."
        return f"Разрешение основного экрана: {width} на {height} пикселей."
    except Exception as exc:
        print("JARVIS screen resolution:", exc)
        return "Не удалось определить разрешение экрана."


def drives_report():
    try:
        import shutil
        partitions = shutil.disk_partitions(all=False)
        roots = []
        for item in partitions:
            try:
                shutil.disk_usage(item.mountpoint)
                roots.append(item.device.rstrip("\\/"))
            except OSError:
                continue
        return "Доступные диски: " + (", ".join(dict.fromkeys(roots)) if roots else "не найдены") + "."
    except Exception as exc:
        print("JARVIS drives:", exc)
        return "Не удалось получить список дисков."


QUESTIONS = [
    (r"спокойной ночи", lambda: "Спокойной ночи, сэр"),
    (r"^(пока|до свидания)$", lambda: "До свидания"),
    (r"хорошего дня", lambda: "Хорошего дня"),
    (r"^(ты )?(здесь|тут)$", lambda: "Да, сэр."),
    (r"сколько будет", None),
    (r"который час|сколько (сейчас )?врем", lambda: clock()),
    (r"какое (сегодня )?число|какой (сегодня )?день|какая (сегодня )?дата", today),
    (r"до нового года", new_year),
    (r"погод|на улице", weather),
    (r"как (?:называется )?(?:мой )?компьютер|имя (?:моего )?компьютера|название компьютера", computer_name_report),
    (r"какой (?:у меня )?часовой пояс|сколько времени (?:в моём|в моем) часовом поясе", timezone_report),
    (r"сколько (?:сейчас )?(?:запущено )?процессов|число процессов", process_count_report),
    (r"какое (?:у меня )?разрешение экрана|размер экрана в пикселях", screen_resolution_report),
    (r"какие диски (?:есть|подключены)|список дисков|сколько дисков", drives_report),
    (r"какие (?:программы|приложения|окна) (?:сейчас )?открыты|что открыто на компьютере|покажи открытые окна", running_apps_report),
    (r"заряд|батаре", battery),
    (r"(?:есть ли )?интернет|подключен ли интернет|проверь интернет|работает ли интернет", network_report),
    (r"(?:мой )?(?:локальный )?ip(?: адрес)?|айпи(?: адрес)? компьютера|какой у меня ip", local_ip_report),
    (r"какая (?:у меня )?(?:версия )?windows|версия системы|какая операционная система", windows_version_report),
    (r"какой (?:у меня )?(?:процессор|cpu)|модель процессора|сколько ядер|сколько потоков", processor_report),
    (r"какая (?:у меня )?видеокарта|модель видеокарты|название gpu", gpu_report),
    (r"сколько (?:оперативной )?памяти|сколько озу|состояние памяти|загрузка памяти", memory_report),
    (r"сколько (?:места|пространства) (?:свободно|осталось) на (?:системном )?диске|состояние диска", disk_report),
    (r"как долго (?:работает|включен|включён) компьютер|сколько времени компьютер включен", uptime_report),
    (r"нагрузка процессора|процессор загружен|сколько процентов cpu", cpu_report),
    (r"какие команды ты не понял|какие запросы без ответа|что ты не понял", unanswered_report),
    (r"как (у тебя )?дела|как ты\b", lambda: "Все системы в норме, сэр. Спасибо, что спросили."),
    (r"кто ты|как тебя зовут", lambda: f"Я {identity.current.display}, ваш голосовой ассистент."),
    (r"что (ты )?(умеешь|можешь)", lambda: "Открываю программы и сайты, управляю браузером, YouTube, Discord, файлами, окнами и звуком; ставлю будильники и напоминания, считаю, сообщаю погоду и состояние компьютера."),
    (r"спасибо|молодец", lambda: "Всегда пожалуйста, сэр."),
    (r"^привет|доброе утро|добрый (день|вечер)", lambda: f"Здравствуйте! {identity.current.display} на связи."),
    (r"монет", lambda: random.choice(["Орёл", "Решка"])),
    (r"случайное число", lambda: f"Выпало {random.randint(1, 100)}"),
    (r"шутк|анекдот|пошути", lambda: enhancements.joke()),
    (r"как (?:поставить|установить|завести) будильник|как разбудить", lambda: "Скажите: «поставь будильник на семь тридцать» или «разбуди меня в 07:30». Ежедневный режим можно включить словами «каждый день»."),
    (r"как (?:выключить|остановить|отложить) будильник", lambda: "Скажите «выключи будильник» или «отложи будильник на пять минут»."),
    (r"(?:что умеешь|команды) (?:на )?ютуб|возможности ютуб", lambda: "Могу искать и включать ролики, выбирать их по номеру, ставить паузу, перематывать, менять громкость и скорость, управлять субтитрами, повтором, полноэкранным режимом, мини-плеером, лайком и подпиской. Некоторые действия зависят от авторизации и текущего интерфейса YouTube."),
    (r"(?:что умеешь|команды) (?:в )?дискорд|возможности дискорд", lambda: "Могу управлять микрофоном, оглушением, демонстрацией экрана, звонками, каналами и сообщениями. Для отдельных действий требуется открытый Discord и активный голосовой канал."),
    (r"как (?:работает|пользоваться) будильник", lambda: "Будильник сохраняется на компьютере и продолжает ждать заданное время после перезапуска JARVIS. Когда он сработает, включится повторяющийся сигнал. Остановить его можно голосом или отложить на несколько минут."),
    (r"что такое (?:искусственный интеллект|ии)\??", lambda: "Искусственный интеллект — это методы, позволяющие программам выполнять задачи, которые обычно требуют человеческого восприятия или рассуждения: распознавать речь, находить закономерности и формировать ответы."),
    (r"что такое (?:процессор|cpu)\??", lambda: "Процессор — главный вычислительный компонент компьютера. Он исполняет инструкции программ и координирует работу системы."),
    (r"что такое (?:оперативная память|озу|ram)\??", lambda: "Оперативная память хранит данные, которые сейчас нужны программам. После выключения компьютера её содержимое очищается."),
    (r"что такое (?:видеокарта|gpu)\??", lambda: "Видеокарта обрабатывает графику и параллельные вычисления. Она особенно важна для игр, видео и задач машинного обучения."),
    (r"что такое (?:ssd|жесткий диск|жесткий накопитель)\??", lambda: "SSD — твердотельный накопитель без движущихся частей. Обычно он быстрее обычного механического жёсткого диска и ускоряет загрузку системы и программ."),
    (r"что такое (?:vpn)\??", lambda: "VPN создаёт зашифрованное соединение между устройством и VPN-сервером. Он может защищать трафик в недоверенной сети, но сам по себе не делает пользователя полностью анонимным."),
    (r"что такое (?:dns)\??", lambda: "DNS — система, которая сопоставляет доменные имена, например example.com, с IP-адресами серверов."),
    (r"что такое (?:ip|айпи)(?: адрес)?\??", lambda: "IP-адрес — сетевой адрес устройства или соединения, по которому пакеты данных доставляются в сети."),
    (r"что такое (?:браузер|веб браузер)\??", lambda: "Браузер — программа для открытия сайтов и веб-приложений. Я работаю в обычном окне браузера."),
    (r"как (?:управлять|пользоваться) браузером|команды браузера", lambda: "Скажите «управляй открытым браузером» и выберите окно. Доступны команды «новая вкладка», «следующая вкладка», «назад», «обнови страницу» и «закрой вкладку»."),
    (r"будет ли будильник если компьютер выключен|будильник при выключенном компьютере", lambda: "При полном выключении компьютера будильник не сработает. При переходе Windows в сон JARVIS запрашивает таймер пробуждения, но это зависит от настроек питания и поддержки устройства."),
    (r"как (?:настроить|работает) громкость будильника|насколько громкий будильник", lambda: "При срабатывании будильник временно устанавливает системную громкость на 100 процентов и снимает mute. После остановки восстанавливаются прежняя громкость и состояние mute."),
    (r"(?:помощь|список команд|какие команды ты знаешь|покажи команды)", lambda: "Основные группы команд: браузер и вкладки; YouTube и видео; Discord и звонки; Windows и файлы; звук и окна; таймеры, будильники и напоминания; заметки; вопросы, расчёты и справка. Актуальные примеры в интерфейсе Qt: откройте «Справка», затем «Справочник команд». Файл JARVIS_commands.txt содержит исторический каталог и отдельные уточнения. Неизвестные фразы можно посмотреть командой «какие команды ты не понял»."),
]

def question(t):
    if re.match(r"(напиши|отправь|загугли|найди|открой|включи)\b", t):
        return None
    # Keep these conversational commands on the fast local path and preserve
    # any explicit subject instead of routing them into generic Q&A/search.
    toast_match = re.fullmatch(
        r"(?:скажи (?:мне )?|произнеси |предложи |новый |подними )?тост(?:(?: за| на| по случаю) (.+))?", t
    )
    if toast_match:
        subject = toast_match.group(1)
        return (r"тост", lambda: enhancements.toast(subject))
    joke_match = re.fullmatch(
        r"(?:шутка|пошути|расскажи (?:мне )?(?:шутку|анекдот)|анекдот)(?: про (.+))?", t
    )
    if joke_match:
        subject = joke_match.group(1)
        return (r"шутка", lambda: enhancements.joke(subject))
    if re.fullmatch(r"(?:сделай|скажи|расскажи) (?:мне )?комплимент|комплимент|подбодри меня", t):
        return (r"комплимент", enhancements.compliment)
    return next(((p, f) for p, f in QUESTIONS if re.search(p, t)), None)

def fix_names(text):
    """Compatibility hook for local name normalization."""
    return text




def priority(t):
    """Свои ответы важнее общих «кто такой …» из Википедии."""
    if re.match(r"(напиши|отправь|загугли|найди в|открой|включи)\b", t):
        return None
    if info := explain(t):
        return info
    if re.search(r"сколько (дней )?(осталось )?до нового года", t):
        return new_year()
    return None

SEND = re.compile(r"(?:(?:отправь|отправить|отправляй|скинь)(?: мое| это)?(?: сообщение| его)?|(?:нажми|жми)(?: на)? (?:энтер|enter|интер|ввод))(?: (?:в|на) (?:дискорд[еу]?|discord))?")
results = []  # ссылки из последнего поиска
_results_context = None

def _native_search_context(tab):
    if not tab or not tab.get("native") or not tab.get("hwnd") or not tab.get("tab_token"):
        return None
    url = str(tab.get("url", ""))
    try:
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != "https" or parsed.hostname not in ("www.google.com","www.bing.com")
                or parsed.port not in (None,443) or parsed.username or parsed.password
                or parsed.path != "/search" or not urllib.parse.parse_qs(parsed.query).get("q")):
            return None
    except ValueError:
        return None
    return (tab["hwnd"],tab["tab_token"],url)


LINKS = """(()=>{const h=[...document.querySelectorAll('#search a h3, #rso a h3, li.b_algo h2 a, a.OrganicTitle-Link')].filter(e=>e.offsetParent).slice(0,8);
    return h.map((e,i)=>{if(!e.dataset.j){e.dataset.j=1;e.prepend((i+1)+'. ')} return e.closest('a').href})})()"""

def harvest(tab, tries=10):
    global _results_context
    if tab and tab.get("native"):
        # Native mode has no DOM extraction: keep HTTP rows only in their exact search tab.
        context = _native_search_context(tab)
        if context is not None and context == _results_context:
            return bool(results)
        results.clear(); _results_context = None
        return False
    results.clear(); _results_context = None
    if not tab:
        return False
    for _ in range(tries):
        if found := browser.js(tab, LINKS):
            results.extend(found)
            break
        time.sleep(.15)
    return bool(results)

def _search_http(query, engine):
    """Получает ссылки из HTML поиска с ограничением времени, запроса и ответа."""
    from html import unescape
    query = str(query)[:180]
    if engine not in ("google", "bing"):
        raise ValueError("Неизвестный поисковик")
    base = "https://www.google.com/search?q=" if engine == "google" else "https://www.bing.com/search?q="
    req = urllib.request.Request(base + urllib.parse.quote(query), headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    })
    with urllib.request.urlopen(req, timeout=4.5) as response:
        raw = response.read(6 * 1024 * 1024 + 1)
    if len(raw) > 6 * 1024 * 1024:
        raise ValueError("Поисковый ответ превышает 6 МБ")
    html = raw.decode("utf-8", "replace")
    pattern = (r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>\s*<h3\b[^>]*>(.*?)</h3>'
               if engine == "google" else r'<h2\b[^>]*>\s*<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>')
    found = []
    for match in re.finditer(pattern, html, re.I | re.S):
        url, title_html = match.group(1), match.group(2)
        title = unescape(re.sub(r"<[^>]+>", "", title_html)).strip()
        url = unescape(url)
        if url.startswith("/url?q="):
            url = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("q", [""])[0]
        if not url.startswith(("http://", "https://")):
            continue
        host = urllib.parse.urlparse(url).netloc.lower()
        if not title or any(x in host for x in ("google.com", "bing.com", "microsoft.com")):
            continue
        if all(item["url"] != url for item in found):
            found.append({"title": title, "url": url})
        if len(found) >= 8:
            break
    return found

def search(query):
    """Open Google first, then use existing bounded public HTML fallback."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    global results, _results_context
    query = str(query).strip()[:180]
    if not query:
        return apps.Problem("Укажите, что нужно найти.")
    results.clear(); _results_context = None
    tab = browser.open_url("https://www.google.com/search?q=" + urllib.parse.quote(query))
    if not tab:
        return apps.Problem("Не удалось подтвердить открытие поиска.")
    native = bool(tab.get("native"))
    context = _native_search_context(tab) if native else None
    if native and context is None:
        return apps.Problem("Не удалось однозначно определить вкладку поиска.")
    if harvest(tab):
        if not native:browser.activate()
        return "Назовите номер сайта."
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="JarvisSearch") as pool:
        futures = {pool.submit(_search_http,query,engine):engine for engine in ("google","bing")}
        try:
            for future in as_completed(futures,timeout=5.5):
                try:found=future.result()
                except Exception:continue
                clean=[]
                for href in found or []:
                    try:
                        u=urllib.parse.urlsplit(str(href))
                        if u.scheme in ("http","https") and u.hostname and not u.username and not u.password:
                            clean.append(str(href))
                    except ValueError:continue
                if clean:
                    results[:]=clean
                    break
        except TimeoutError:pass
    if results:
        if native:
            _results_context=context
            # HTTP result order can differ from the visible personalized page.
            names=[f"{i}. {urllib.parse.urlsplit(href).hostname}{urllib.parse.urlsplit(href).path[:60]}" for i,href in enumerate(results,1)]
            return "Нашёл ссылки отдельно от страницы: " + "; ".join(names) + ". Назовите номер сайта."
        browser.activate()
        return "Назовите номер сайта."
    if native:
        return apps.Problem("Страница поиска открыта, но список ссылок не получен.")
    try:
        tab=browser.open_url("https://www.bing.com/search?q="+urllib.parse.quote(query))
        if harvest(tab,tries=8):
            browser.activate()
            return "Назовите номер сайта."
    except Exception:pass
    browser.activate()
    return apps.Problem("Не вижу результатов. Проверьте подключение или доступность поисковика.")

def pick(t):
    """Open a numbered search result without overwriting a different native tab."""
    global _results_context
    x = re.fullmatch(r"(?:(?:открой|выбери|перейди на) )?(?:сайт |ссылку )?(?:номер )?(\w+(?:-\w+)?)(?: сайт| ссылку| по счету)?", t)
    n = x and spoken_number(x[1])
    if not n:
        return None
    if not 1 <= n <= len(results):
        return apps.Problem("Такого номера нет в списке.")
    if _results_context is not None or (browser.native_enabled() and not beta.enabled()):
        if not browser.running():
            results.clear(); _results_context = None
            return apps.Problem("Вкладка поиска недоступна. Повторите поиск.")
        actual = browser.current()
        context = _native_search_context(actual)
        if context is None or context != _results_context:
            results.clear(); _results_context = None
            return apps.Problem("Вкладка поиска изменилась. Повторите поиск.")
        url = results[n - 1]
        try:
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme not in ("http","https") or not parsed.hostname or parsed.username or parsed.password:
                return apps.Problem("Некорректная ссылка в результатах поиска.")
        except ValueError:
            return apps.Problem("Некорректная ссылка в результатах поиска.")
        if not browser.open_existing(actual["hwnd"],url,False,expected_tab=actual):
            return apps.Problem("Не удалось подтвердить открытие ссылки.")
        return True
    if not browser.open_url(results[n-1]):
        return apps.Problem("Не удалось открыть ссылку.")
    browser.activate()
    return True

def desktop():
    """Настоящий рабочий стол, даже если он перенесён в OneDrive."""
    import ctypes
    buf = ctypes.create_unicode_buffer(520)
    ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)
    return Path(buf.value) if isinstance(buf.value, str) and buf.value else Path.home() / "Desktop"

CLOSE_EXPLORER = re.compile(
    r"(?:закрой|закрыть|закройте|выключи|выключить)(?: мне)?(?: все| весь)?(?: открытые)?(?: (?:вкладки|окна|папки))?"
    r"(?: (?:в|во|из|у))? проводник\w*(?: полностью| (?:все )?(?:вкладки|окна|папки))?"
    r"|(?:закрой|закрыть|закройте) все (?:открытые )?папки")

# ---------- бета-режим, ссылки и комментарии ----------

BETA_CONNECT = re.compile(
    r"(?:подключись|подключи|соединись|соедини) (?:к )?(?:(?:моему|моим|своему|своим) )?"
    r"(?:браузеру|браузерам|браузер|браузеры|chrome|edge|opera gx|опера gx|опера гх|хрому|эджу|опере gx|опера)"
    r"(?: ко всем| все| тоже)?"
)
BETA_ON = re.compile(r"(?:(?:включи|включить|активируй|запусти) )?(?:бета|бетта) (?:режим|версию)|(?:включи|включить|активируй|запусти) (?:бету|бетту|режим (?:бета|бетта))")
BETA_OFF = re.compile(r"(?:выключи|выключить|отключи|отключить|выруби|деактивируй) (?:бету|бетту|(?:бета|бетта) (?:режим|версию)|режим (?:бета|бетта))")
COPY_LINK = re.compile(
    r"(?:скопируй|копируй|скопировать|копировать|дай|пришли|покажи)(?: мне)? "
    r"(?:(?:эту|этот|эта|текущее|текущий|текущую) )?(?:ссылку|адрес|url)"
    r"(?: из адресной строки)?"
    r"(?: (?:на )?(?:(?:это|этот|эту|этом|текущее|текущий|текущую) )?"
    r"(сайт|сайта|видео|ролик|ролика|страницу|страницы|вкладку|вкладки))?"
)
BROWSER_FULLSCREEN_COMMAND = re.compile(
    r"(?:открой|запусти|покажи|разверни|включи|переключи) "
    r"(?:мне |свой |мой )?(?:браузер|браузер джарвиса|браузер джарвис) "
    r"(?:в (?:полноэкранном режиме|поноэкранном режиме|полноэкранный режим|полный экран)"
    r"|на весь экран|на полный экран|полноэкранный режим|полный экран)",
    re.I,
)
SEND_CLIPBOARD_LINK = re.compile(
    r"(?:(?:отправь|отправить|отправляй|скинь|кинь|перешли|пошли|передай|закинь|поделись)(?: мне)? "
    r"(?:(?:скопированную|скопированная|скопированный|эту|текущую|последнюю) )?ссылк(?:у|ой)"
    r"(?: из (?:буфера|буфера обмена|буфера обмена компьютера))? (?:в|на) (?:дискорд|discord)(?: чат)?"
    r"|(?:отправь|отправить|скинь|кинь|перешли|пошли|передай|закинь|поделись)(?: мне)? (?:в|на) (?:дискорд|discord) "
    r"(?:(?:скопированную|скопированная|скопированный|эту|текущую) )?ссылк(?:у|ой))"
)


def _clipboard_http_url():
    """Extract one safe HTTP(S) URL from the clipboard without sending arbitrary text."""
    import pyperclip
    raw = str(pyperclip.paste() or "")[:16_384]
    match = re.search(r"(?<![A-Za-z0-9+.-:])https?://[^\s<>\"']+", raw, re.I)
    if not match:
        return None
    candidate = match.group(0).rstrip(".,;:!?)]}>")
    try:
        parts = urllib.parse.urlsplit(candidate)
        hostname = parts.hostname
        # Accessing .port also validates the numeric port range and syntax.
        _ = parts.port
    except ValueError:
        return None
    if (parts.scheme.lower() not in ("http", "https") or not hostname
            or parts.username or parts.password or "@" in parts.netloc
            or re.search(r"[\x00-\x20\x7f]", candidate)):
        return None
    if len(candidate) > 4000:
        return None
    return candidate


def send_clipboard_link_to_discord(require_clipboard=False):
    """Send the copied URL to the currently selected desktop Discord chat."""
    try:
        url = _clipboard_http_url()
    except Exception as exc:
        return apps.Problem("Не удалось прочитать буфер обмена: " + str(exc))
    if not url and not require_clipboard:
        try:
            if browser.running():
                current_url = str(browser.current().get("url", "")).strip()
                parts = urllib.parse.urlsplit(current_url)
                if parts.scheme in ("http", "https") and parts.hostname and not parts.username and not parts.password:
                    url = current_url
        except Exception:
            pass
    if not url:
        return apps.Problem("В буфере обмена нет скопированной HTTP(S)-ссылки. Скопируйте ссылку и повторите команду.")
    result=apps.discord_message(None, url)
    if isinstance(result, apps.Problem):
        return result
    if not result:
        return apps.Problem("Не удалось отправить ссылку. Откройте Discord и нужный канал или личный чат, затем повторите команду.")
    return "Отправил ссылку в " + apps.chat_client_name() + "."


COMMENT = re.compile(
    r"(?:"
    r"\b(?:напиши|напишите|написать|оставь|оставить|добавь|добавить)(?: мне)?(?: пожалуйста)?"
    r"[\s,]+комм?ент(?:арий|арии|)\b"
    r"(?:\s+(?:под|к|на)(?:\s+(?:этим|этому|это|этот))?\s+(?:видео|роликом|ролику|ролик))?"
    r"(?:[\s,:—-]+(?:с\s+текстом|текст)\b)?(?:[\s,:—-]+что\b(?!\s+(?:за|это|такое)\b))?"
    r"|\bпрокомментируй(?:те)?(?: пожалуйста)?[\s,]+(?:(?:это|этот|этим)\s+)?(?:видео|ролик)\b"
    r")\s*[,.:—-]*\s*(.*)", re.I | re.S)

# Команды, которым нужен браузер: в бете без расширения сразу объясняем, что не так.
_raw_comment = None


def note_raw(text):
    """Запоминает комментарий до того, как из команды уберут регистр и знаки препинания."""
    global _raw_comment, _raw_reminder_text
    found = COMMENT.search(str(text))
    _raw_comment = found[1].strip() if found else None
    from . import reminder_command as rc
    raw=rc.raw_without_wake(text)
    _raw_reminder_text=raw if rc.command_body(raw) is not None or (pending and isinstance(pending[0],rc.ReminderDraft)) else None


def copy_link(kind):
    if not browser.running():
        return apps.Problem(beta.NOT_CONNECTED if beta.enabled() else "Браузер JARVIS не открыт, копировать нечего.")
    url = str(browser.current().get("url", "")).strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return apps.Problem("На этой вкладке нет сайта, ссылку копировать неоткуда.")

    host = (parts.hostname or "").lower()
    path = parts.path or "/"
    video_id = None
    if host == "youtu.be":
        video_id = path.strip("/").split("/", 1)[0] or None
    elif host == "youtube.com" or host.endswith(".youtube.com"):
        if path == "/watch":
            video_id = (urllib.parse.parse_qs(parts.query).get("v") or [None])[0]
        elif path.startswith("/shorts/"):
            video_id = path.split("/", 3)[2] if len(path.split("/")) > 2 else None
        elif path.startswith(("/live/", "/shorts/", "/clip/", "/embed/")):
            video_id = path.split("/", 3)[2] if len(path.split("/")) > 2 else None

    is_video_request = bool(kind and kind.startswith(("видео", "ролик")))
    if video_id:
        # Copy a canonical shareable YouTube URL instead of tracking parameters or
        # a youtu.be redirect. Keep Shorts/live URL type so the target remains exact.
        if path.startswith(("/shorts/", "/live/", "/clip/", "/embed/")):
            route = next(prefix for prefix in ("/shorts/", "/live/", "/clip/", "/embed/") if path.startswith(prefix))
            url = "https://www.youtube.com" + route + urllib.parse.quote(video_id)
        else:
            url = "https://www.youtube.com/watch?v=" + urllib.parse.quote(video_id)
    elif is_video_request and youtube._is_youtube(url):
        return apps.Problem("Сейчас не открыт ролик. Откройте видео или скажите «скопируй ссылку на сайт».")

    pyperclip.copy(url)
    return "Ссылка на текущую страницу скопирована."


def write_comment(body):
    global pending
    body = body.strip().strip("«»\"").strip()
    if not body:
        return "Скажите текст сразу после команды. Например: «напиши комментарий отличное видео»."
    body = body[:1].upper() + body[1:]
    draft, problem = youtube.draft_comment(body, browser)
    if not draft:
        return apps.Problem(problem)

    def send(yes=True):
        return youtube.submit_comment(draft, body, browser) if yes else youtube.cancel_comment(draft, browser)

    send.is_comment = True
    pending = (send, time.time() + 90)
    return f"Комментарий вписан: «{body}». Отправить? Скажите «да» или «отмена»."


def browser_extra(said, original):
    """Бета-режим, копирование ссылки и комментарии. None, если команда не отсюда."""
    global _raw_comment
    raw, _raw_comment = _raw_comment, None
    words = said.replace("-", " ")
    try:
        if SEND_CLIPBOARD_LINK.fullmatch(words):
            explicit_copy = bool(re.search(r"скопирован|буфер", words))
            return send_clipboard_link_to_discord(require_clipboard=explicit_copy)
        if BETA_CONNECT.fullmatch(words) or words in ("управляй открытым браузером","используй открытый браузер","подключись к открытому браузеру"):
            return browser.open_browser()
        if BETA_ON.fullmatch(words) or BETA_OFF.fullmatch(words) or words=="используй отдельный браузер":
            return "Использую обычное окно браузера без расширения."
        found = COMMENT.search(original)
        if found and COMMENT.match(said):
            return write_comment(raw if raw is not None else found[1])
        if link := COPY_LINK.fullmatch(words):
            return copy_link(link[1])
    except Exception as exc:
        print("браузер:", exc)
        return apps.Problem(str(exc) or "Не удалось выполнить команду в браузере.")
    return None


def _implicit_launch(query,cfg):
    """Resolve a known app/site before interpreting an ambiguous short title."""
    name=str(query).strip(" .!?")
    if name.startswith("мне "):name=name[4:].strip()
    explicit=re.fullmatch(r"(?:приложение|программу|игру) (.+)",name)
    if explicit:name=explicit.group(1).strip()
    if not name:return None
    app_map=cfg.get("apps",{});site_map=cfg.get("sites",{});aliases=cfg.get("aliases",{})
    alias=app_map.get(name,aliases.get(name,name))
    if not isinstance(alias,str):return None
    alias=alias.lower()
    variants={name,alias,translit(name)}
    if explicit or name in app_map or alias in app_map:
        result=apps.launch(variants)
        return result if result or isinstance(result,apps.Problem) else apps.Problem("Не удалось запустить выбранное приложение.")
    site=site_map.get(name) or site_map.get(alias)
    if site:
        try:
            result=browser.open_url(site)
            return True if result else apps.Problem("Не удалось подтвердить открытие выбранного сайта.")
        except (OSError,RuntimeError,ValueError):
            return apps.Problem("Не удалось открыть выбранный сайт.")
    return apps.launch_exact_cached(variants)


class ConfirmationCancelled(str):
    """A revoked/expired prompt is not a successfully executed command."""
    confirmation_cancelled = True


def pending_reply_kind(text):
    """Classify the raw reply without alias/context expansion or side effects."""
    if pending is None:
        return "none"
    if not isinstance(pending, tuple) or len(pending) != 2:
        return "unexpected"
    action, until = pending
    if type(until) not in (int, float) or not float("-inf") < until < float("inf"):
        return "unexpected"
    if not callable(action):
        from . import reminder_command as rc
        if isinstance(action, rc.ReminderDraft):
            return "reminder"
        return "unexpected"
    reply = " ".join(str(text).lower().replace("ё", "е").split()).strip(" .!?,")
    # Explicit urgent alarm control still works, but must revoke the old token.
    if re.fullmatch(r"(?:выключи|останови|отмени|отбой) (?:мой )?будильник|отложи (?:мой )?будильник(?: на .+)?", reply):
        return "urgent_alarm"
    if time.time() >= pending[1]:
        return "expired"
    comment = getattr(action, "is_comment", False) is True
    if reply in {"да", "давай", "подтверждаю", "отправь", "отправляй", "да отправь"} or (comment and reply == "отправить"):
        return "accept"
    if comment and reply in {"нет", "не надо", "не отправляй"}:
        return "comment_reject"
    if reply in {"нет", "не подтверждаю", "отмена", "отмени", "стоп", "отбой", "не надо"}:
        return "reject"
    return "unexpected"


def _consume_pending_reply(kind):
    """Revoke before any effect, including a confirmed callable."""
    global pending, _raw_reminder_text, _raw_comment
    if pending is None:
        return None
    token = pending
    pending = None
    _raw_reminder_text = _raw_comment = None
    if not isinstance(token, tuple) or len(token) != 2:
        return ConfirmationCancelled("Ожидающее действие отменено. Повторите исходную команду.")
    action, until = token
    if type(until) not in (int, float) or not float("-inf") < until < float("inf"):
        return ConfirmationCancelled("Ожидающее действие отменено. Повторите исходную команду.")
    if kind == "urgent_alarm":
        return None
    if kind == "accept" and callable(action) and time.time() < until:
        return action(True) if getattr(action, "is_comment", False) is True else action()
    if kind == "comment_reject":
        # Preserve the legacy explicit rejection of a prepared comment. Do
        # not publish it, and do not touch an expired or unrelated draft.
        if callable(action) and getattr(action, "is_comment", False) is True and time.time() < until:
            try:
                result = action(False)
                return ConfirmationCancelled(str(result) if result else "Комментарий не отправлен.")
            except Exception:
                return ConfirmationCancelled("Комментарий не отправлен; не удалось подтвердить очистку черновика.")
        return ConfirmationCancelled("Комментарий не отправлен.")
    if kind in {"expired", "accept"}:
        return ConfirmationCancelled("Срок подтверждения истёк. Действие отменено; повторите исходную команду.")
    if kind == "reject":
        return ConfirmationCancelled("Ожидающее действие отменено.")
    return ConfirmationCancelled("Ожидающее действие отменено. Новая команда не выполнена; повторите её.")


def _calculator_launch_intent(text):
    """Only explicit single Calculator launches, never arithmetic or a suffix."""
    if type(text) is not str or not 1<=len(text)<=180 or not text.isprintable():return False
    clean=" ".join(text.casefold().replace("ё","е").split()).strip(" .!?")
    clean=re.sub(r"^(?:пожалуйста,?\s+|будь добр,?\s+)","",clean,count=1)
    clean=re.sub(r"(?:,?\s+пожалуйста|,?\s+будь добр)$","",clean,count=1)
    return bool(re.fullmatch(r"(?:(?:открой|запусти)(?: мне)?|"
        r"(?:можешь(?: мне)?|мне нужно|мне надо|хочу) (?:открыть|запустить)|"
        r"давай (?:откроем|запустим)) (?:приложение |программу )?"
        r"(?:калькулятор|calculator)(?: windows)?",clean))


def _run_impl(text, cfg, *, allow_aliases=True):
    original = str(text)
    from .mixed_plan_runtime import Pending as MixedPending
    from .core.mixed_plan_intent import classify as mixed_classify
    if type(pending) is tuple and len(pending)==2 and type(pending[0]) is MixedPending:
        return apps.Problem("\u042d\u0442\u043e\u0442 \u043f\u043b\u0430\u043d \u0442\u0440\u0435\u0431\u0443\u0435\u0442 \u043f\u0440\u044f\u043c\u043e\u0433\u043e \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f.")
    if mixed_classify(original).status!="not_ours":
        from . import command_aliases
        if not (allow_aliases and command_aliases.resolve(original)):
            return apps.Problem("Mixed native plan requires direct local confirmation.")
    from . import scoped_filename
    if scoped_filename.route_request(original):
        return scoped_filename.private_response("Поиск в выбранной папке доступен только по прямой явной команде в Jar. Ничего не открыто.")
    from . import semantic_memory
    if semantic_memory.project_correction_reserved(original):
        from .privacy_metadata import private_response
        return private_response("Исправление статуса доступно только по прямому запросу. Ничего не изменено.")
    pending_kind = pending_reply_kind(original)
    from . import viewing_reminders
    if viewing_reminders.is_request(original):
        if pending_kind=="none":return viewing_reminders.handle(original)
        if pending_kind=="reminder":
            return "Сначала завершите или отмените текущее напоминание. Напоминание о времени просмотра не создано."
    from . import conditional_reminders
    if conditional_reminders.is_request(original):
        if pending_kind=="none":return conditional_reminders.handle(original)
        if pending_kind=="reminder":
            return "Сначала завершите или отмените текущее напоминание. Условное напоминание не создано."
    if pending_kind == "reminder":
        return _one_shot_reminder(original)
    if pending_kind != "none":
        reply = _consume_pending_reply(pending_kind)
        if pending_kind != "urgent_alarm":
            return reply
        return extra(" ".join(original.lower().replace("ё", "е").split()).strip(" .!?,"))
    from . import spn_direct_episode
    if spn_direct_episode.parse(original) is not None:
        return apps.Problem(spn_direct_episode.REFUSED)
    from . import assistant_preferences as preference_model
    preference_request=preference_model.request(original)
    if preference_request is not None:
        if preference_request.op=="invalid":
            return apps.Problem("Личные, секретные или недопустимые сведения не сохранены.")
        return apps.Problem("Откройте «ИИ → Настроить память» для изменения предпочтений.")
    from .assistant_knowledge import chat_query
    if chat_query(original) is not None:
        return apps.Problem("Поиск базы знаний доступен в чате JARVIS. Ничего не открыто.")
    reminder_answer = _one_shot_reminder(original)
    if reminder_answer is not None:
        return reminder_answer
    from . import deferred_actions
    deferred_answer=deferred_actions.handle(original)
    if deferred_answer is not None:return deferred_answer
    text = strip_punct(text)  # запятые из распознавания не должны ломать команды
    said = " ".join(re.sub(r"\b(пожалуйста|сэр)\b", " ", text.lower().replace("ё", "е")).split()).strip(" .")
    said = extended.normalize_utterance(said)
    from . import chat_client,clock_intent,youtube_search_intent,youtube_result_intent,schedule_command
    clock_kind=clock_intent.intent(original)
    calculator_open=_calculator_launch_intent(original)
    explicit_search=youtube_search_intent.is_request(original)
    result_request=youtube_result_intent.parse(original)
    native_alarm=schedule_command.is_alarm_request(original)
    if calculator_open or clock_kind is not None or explicit_search or native_alarm or (result_request is not None and (result_request.strict_context or youtube._direct_mode(browser))):
        # Exact saved alias keeps its route; never let a search query's words
        # fall into broad SPN, media, Windows or fuzzy application handlers.
        if allow_aliases and pending is None:
            from . import command_aliases
            target=command_aliases.resolve(said)
            if target:
                with chat_client.command_scope(target) as routed:
                    return _run_impl(routed,cfg,allow_aliases=False)
        if calculator_open:return apps.launch_calculator()
        if clock_kind is not None:return clock_intent.answer(clock_kind)
        if native_alarm:return extra(said,alarm_only=True)
        if explicit_search:return youtube_search_intent.perform(original,browser,youtube,apps.Problem,explicit=allow_aliases)
        if result_request is not None:
            result=youtube.handle_result_request(result_request,browser,recover_current=bool(allow_aliases and pending is None and youtube_result_intent.explicit_current_ordinal(original,result_request)))
            if result is not None:return result
    deafen_state=re.fullmatch(r"(?P<verb>включи|выключи|отключи) (?:мне )?наушники(?: в (?:дискорде|discord))?",said)
    if deafen_state is None and chat_client.is_rustcord():
        deafen_state=re.fullmatch(r"(?P<verb>включи|выключи|отключи) (?:мне )?звук в (?:дискорде|discord)",said)
    if deafen_state:
        return apps.discord_deafen(deafen_state.group('verb') != '\u0432\u043a\u043b\u044e\u0447\u0438')
    if explicit_toggle := re.fullmatch(r"переключи (микрофон|мик|наушники)(?: в (?:дискорде|discord))?|переключи (звук) в (?:дискорде|discord)",said):
        return apps.chat_toggle("mute" if explicit_toggle.group(1) in ("\u043c\u0438\u043a\u0440\u043e\u0444\u043e\u043d","\u043c\u0438\u043a") else "deafen")
    # This established exact request asks about speech recognition only.
    # Keep all general/PC/full diagnostics and earlier precedence unchanged.
    if said == "проверь распознавание":
        try:
            return diagnostics.recognition_report()
        except Exception as exc:
            # Preserve cancellation and do not expose paths or provider details.
            from concurrent.futures import CancelledError
            if isinstance(exc, (InterruptedError, CancelledError)):
                raise
            return apps.Problem("Не удалось проверить распознавание речи. Проверьте доступ к файлам движка и повторите проверку.")
    if re.fullmatch(r"(?:проведи|запусти|сделай|выполни) (?:полную )?диагностику(?: компьютера| пк)?|проверь (?:мой )?компьютер|диагностика jarvis", said):
        return diagnostics.center_report() + "\n\n=== АППАРАТНОЕ СОСТОЯНИЕ ===\n" + diagnostics.full_report()
    from . import spn
    try:
        series_answer = spn.handle(said, near)
    except (RuntimeError, OSError, ValueError) as exc:
        return apps.Problem("Ошибка управления сериалом. " + str(exc))
    if series_answer is not None:
        return series_answer
    extended_answer = extended.handle(said, cfg)
    if extended_answer is not None:
        return extended_answer
    # User aliases are exact, persistent phrases, but their target always returns
    # through this same parser (including any existing confirmation requirements).
    alias_target=None
    if allow_aliases and pending is None:
        try:
            from . import command_aliases
            alias_target = command_aliases.resolve(said)
        except Exception:
            alias_target = None
    if alias_target:
        # Execute the saved target through the same guarded parser exactly
        # once, including explicit chat-client override and raw title text.
        # Never expand an alias into a pending confirmation or another alias.
        with chat_client.command_scope(alias_target) as routed:
            return _run_impl(routed,cfg,allow_aliases=False)
    if rps_answer := rock_paper_scissors(said):
        return rps_answer
    if CLOSE_EXPLORER.fullmatch(said):
        return apps.close_explorer()

    # Window fullscreen is an OS/window action (F11), not a browser-extension
    # tab command. Route it before the optional Beta gate so the own JARVIS
    # browser can always be restored and expanded independently.
    if BROWSER_FULLSCREEN_COMMAND.fullmatch(said):
        try:
            if not browser.open_browser():
                return apps.Problem("Не удалось открыть окно браузера JARVIS.")
            browser.fullscreen(True)
            return "Открываю браузер в полноэкранном режиме."
        except Exception as exc:
            print("JARVIS browser fullscreen open:", exc)
            return apps.Problem(str(exc))

    # Player fullscreen is a separate YouTube action (F), not browser fullscreen (F11).
    if youtube.VIDEO_FULLSCREEN_ON_RE.fullmatch(said):
        result = youtube._youtube_control(said, browser)
        if result is not None:
            return result

    if (handled := browser_extra(said, original)) is not None:
        return handled

    # Эти команды всегда относятся к настольному приложению Discord, а не к браузеру.
    if re.fullmatch(r"(?:включи|запусти|начни|стартуй|покажи|вруби) (?:стрим|стриминг|трансляцию|демонстрацию экрана|демонстрацию|показ экрана)(?: в (?:дискорде|discord))?", said):
        return apps.screen_share(True)
    if re.fullmatch(r"(?:выключи|останови|заверши|прекрати|отключи|выруби) (?:стрим|стриминг|трансляцию|демонстрацию экрана|демонстрацию|показ экрана)(?: в (?:дискорде|discord))?", said):
        return apps.screen_share(False)

    # Не отдаём известного персонажа в общий поиск: там запрос иногда
    # приводил к нерелевантному совпадению с именем музыканта.
    if re.fullmatch(
        r"(?:кто такой|кто такая|кто это|что такое|расскажи про|расскажи о|" 
        r"кто такой персонаж) (?:губка ?боб|спанч ?боб|спанчбоб|" 
        r"губка боб квадратные штаны)(?: квадратные штаны)?", said
    ):
        return ("Губка Боб Квадратные Штаны — вымышленный персонаж и главный герой "
                "одноимённого мультсериала. Это жёлтая морская губка, которая живёт "
                "в подводном городе Бикини-Боттом и работает поваром в ресторане «Красти Краб». "
                "Его лучший друг — морская звезда Патрик.")

    # Only the user's explicit, non-alias manual launch can use this
    # disconnected-browser path. Strict player/current/restore and plan
    # operations remain unchanged; no fallback after a paired request.
    if allow_aliases:
        try:
            manual_browser_result=browser.manual_open_disconnected(original)
            if manual_browser_result is not None:
                return manual_browser_result
        except (RuntimeError,OSError,ValueError) as exc:
            return apps.Problem(str(exc))

    # Browser startup/restore must be handled before the generic app/site dispatcher.
    # In earlier builds activate() could fail to match a blank/loading tab title and
    # the caller still returned success, leaving the window hidden or minimized.
    if re.fullmatch(r"(?:открой|запусти|покажи|разверни|восстанови) (?:мне |свой |мой )?(?:браузер|браузер джарвиса|браузер джарвис)", said):
        try:
            return browser.open_browser()
        except Exception as exc:
            print("JARVIS browser open/restore:", exc)
            return apps.Problem(str(exc))

    if said in ("открой ютуб", "запусти ютуб", "открой youtube", "запусти youtube", "ютуб", "youtube"):
        try:
            browser.open_url("https://www.youtube.com/")
            return "Выполняю команду YouTube."
        except Exception as exc:
            print("JARVIS YouTube open:", exc)
            return apps.Problem("Не удалось открыть YouTube в браузере JARVIS: " + str(exc))

    # Управление YouTube выполняется раньше общих команд «включи …».
    youtube_result = youtube.handle(said, browser, raw_text=original if not alias_target else None,
                                    resolve_implicit=lambda query:_implicit_launch(query,cfg))
    if youtube_result is not None:
        return youtube_result

    # «На рабочий стол» / «скрой все» скрывает окна Windows сочетанием Win+D.
    if re.fullmatch(r"(?:на рабочий стол|покажи рабочий стол|скрой все|скрой все окна|сверни все окна|сверни все|убери все окна|сверни окна|верни окна|покажи все окна|восстанови окна)", said):
        pyautogui.hotkey("win", "d")
        return "Показываю рабочий стол." if said not in ("верни окна", "покажи все окна", "восстанови окна") else "Возвращаю окна."

    # Расширенные команды обрабатываются до старой таблицы совпадений:
    # это устраняет слишком узкие шаблоны и предотвращает уход вопросов в поиск.
    if answer := enhancements.days_until(said):
        return answer
    if answer := enhancements.ip_address(said):
        return answer
    if answer := enhancements.calculate(said):
        return answer
    if re.fullmatch(r"(расскажи (мне )?(интересный )?факт|удиви меня|интересный факт|факт|есть интересный факт)", said):
        return enhancements.fact()
    if re.fullmatch(r"(загадай (мне )?загадку|скажи (мне )?загадку|новая загадка|загадка|хочу загадку)", said):
        return enhancements.riddle()
    if re.fullmatch(r"(подскажи (мне )?ответ|ответ на загадку|отгадка|скажи ответ|какой ответ)", said):
        return enhancements.riddle_answer()
    toast_match = re.fullmatch(
        r"(?:скажи (?:мне )?|произнеси |предложи |новый |подними )?тост(?:(?: за| на| по случаю) (.+))?", said
    )
    if toast_match:
        return enhancements.toast(toast_match.group(1))
    joke_match = re.fullmatch(
        r"(?:шутка|пошути|расскажи (?:мне )?(?:шутку|анекдот)|анекдот)(?: про (.+))?", said
    )
    if joke_match:
        return enhancements.joke(joke_match.group(1))
    if re.fullmatch(r"(?:сделай|скажи|расскажи) (?:мне )?комплимент|комплимент|подбодри меня", said):
        return enhancements.compliment()

    if action := enhancements.player_command(said, browser):
        return action
    if action is False:
        return apps.Problem("Не удалось управлять плеером на текущей странице. Убедитесь, что видео открыто и страница загружена.")
    if t := re.fullmatch(r"(?:настрой|настроить|запомни|научись включать) (остановку )?(?:демонстраци\w*|демк\w+|трансляци\w+)(?: экрана)?(?: (?:в )?(?:дискорде?|discord))?", said):
        return apps.teach_share(not t[1])
    if re.fullmatch(r"(следующее|другое) окно|переключи окно|смени окно", said):
        pyautogui.hotkey("alt", "tab")
        return True
    if re.fullmatch(r"(какие|перечисли) (окна|программы)( сейчас)?( открыты)?", said):
        return "Открыто: " + ", ".join(sorted({exe for _, _, exe in apps.open_windows() if exe}))
    if x := re.fullmatch(r"(?:переключись|переключи|переключиться|перейди|вернись) (?:на |в |во |к )(?:окно |приложение |программу )?(.+)|(?:покажи|открой|разверни) (?:окно|приложение) (.+)", said):
        name = x[1] or x[2]
        if not re.search(r"вкладк|канал|сервер|стол|сайт|ссылк|номер|монитор|экран|трек|видео|серв|колонк|наушник", name):
            return apps.switch_to([name, translit(name)])
    if re.fullmatch(r"(?:(?:поставь|постав)(?: это| видео| фильм| сериал)? на паузу|(?:видео |фильм )?(?:на )?паузу?|пауза"
                    r"|(?:останови|стоп) (?:видео|фильм|сериал)|(?:продолжи|продолжай|запусти дальше)(?: видео| фильм| сериал| просмотр)?"
                    r"|сними (?:с )?паузу?|сними с паузы|плей|воспроизведи)", said):
        return apps.play_pause()
    if said in ("нажми пробел", "пробел"):
        pyautogui.press("space")
        return True
    if not pending and SEND.fullmatch(said):
        result=apps.discord_enter()
        return result if result or isinstance(result,apps.Problem) else apps.Problem("Не смог открыть Дискорд для отправки.")
    # сериалы: просто вводим название, сезон и серию в поиск
    if x := re.fullmatch(r"(?:открой|включи|запусти|поставь|найди|покажи)(?: мне)? (.*(?:сезон|сери[яюи]|сериал).*)", said):
        name = x[1]
        if not re.search(r"вкладк|следующ|предыдущ|на ютуб", name):
            return search(name)
    if re.search(r"сайт|ссылк", said) and re.search(r"номер|перв|втор|трет|четв|пят|шест|седьм|восьм|\d", said):
        try:
            if browser.running():
                harvest(browser.current(),1)
            else:
                harvest(None,1)
        except Exception:
            harvest(None,1)
        if (done := pick(said)) is not None:
            return done
    if results and (done := pick(said)) is not None:
        return done
    if x := re.fullmatch(r"(?:найди|поищи|загугли)(?: в (?:интернете|гугле|браузере|поиске))? (?!файл|папку|на странице|товар|игру)(.+)", said):
        return search(x[1])
    """Выполняет команду. False, если не понял."""
    t = extended.normalize_utterance(text.lower().replace("ё", "е"))
    if (done := plus(t.strip(" .!?"), cfg)) is not None:
        return done
    def m(pattern):
        return re.search(pattern, t)

    if answer := priority(t):
        return answer
    # Built-in FAQ patterns are pure local matches. Resolve them before the
    # broader app/file automation router to avoid needless matcher work.
    if q := question(t):
        return q[1]() if q[1] else calc(t)
    done = mine(t.strip(" .!?,"), text.strip(), cfg)
    if done is not None:
        return done
    if re.fullmatch(r"открой приложение (дискорд|discord)", t.strip(" .!?")):
        return apps.discord_show()
    folder_result = create_folder_command(t.strip(" .!?"))
    if folder_result is not None:
        return folder_result
    if mode_action := enhancements.mode_exit(t):
        if mode_action == "toggle_unmute":
            try:
                master_volume()
            except Exception:
                pyautogui.press("volumeup")
            return "Режим тишины выключен. Звук восстановлен."
        if mode_action == "exit_fullscreen":
            try:
                if browser.keys("esc"):
                    return "Отправил Escape в активную вкладку браузера. Проверьте полноэкранный режим."
            except Exception:
                pass
            return apps.Problem("Не удалось безопасно завершить полноэкранный режим браузера.")
        if mode_action == "work_mode_off":
            return "Рабочий режим выключен. Обычный режим восстановлен."
        if mode_action == "wake_screen":
            pyautogui.press("esc")
            pyautogui.moveRel(1, 0, duration=0)
            return "Режим сна выключен."
        if mode_action == "game_mode_off":
            try:
                os.startfile("steam://exit")
            except Exception:
                pass
            return "Игровой режим выключен."
    if answer := enhancements.answer_question(t.strip(" .!?")):
        return answer
    done = more(t.strip(" .!?,"), cfg)
    if done is not None:
        return done
    done = extra(t.strip(" .!?"))
    if done is not None:
        return done
    if not re.match(r"(напиши|отправь|type|send|загугли|найди)\b", t):
        done = browser.tab_command(t.strip(" .!?"), number)
        if done is not None:
            return done
    act = intent(t)
    if act == "mic_off":
        return apps.discord_mic(True)
    if act == "mic_on":
        return apps.discord_mic(False)
    if act == "mic":
        return apps.Problem("Уточните действие: выключить или включить микрофон в Discord.")
    if act == "deafen":
        return apps.Problem("Уточните действие: включить, выключить или переключить наушники в выбранном клиенте.")
    if act in ("share", "stop_share"):
        return apps.screen_share(act == "share")
    if act == "game":
        return apps.game_mode()

    if x := m(r"^(?:нажми|кликни|click|press)\s+(?:на\s+)?(?:кнопку\s+)?(.+)"):
        return click(x.group(1), cfg)
    elif m(r"пропусти рекламу|skip ad"):
        return browser.js(browser.current(), "(()=>{const b=document.querySelector('[class*=ytp-ad-skip],.ytp-skip-ad-button'); if(b){b.click();return true} return false})()")
    elif x := m(r"(?:перейди|переключись|открой)?.*?(?:вкладк\w*|\btab\b)\s*(.*)"):
        rest = x.group(1).strip()
        if m(r"закрой|close"):
            browser.close(find_tab(rest, cfg) if rest else browser.current())
        elif m(r"новую|new tab"):
            browser.open_url("about:blank", new_tab=True)
        else:
            before = t.split("вкладк")[0]
            n = number(rest or before) or number(before)
            if n and len(rest.split()) <= 2:
                browser.by_number(n)
            elif rest and (tab := find_tab(rest, cfg)):
                browser.focus(tab)
            else:
                return False
    elif m(r"громк|тише|громче|звук|volume|mute"):
        volume(t)
    elif x := m(r"(?:включи|найди|play)\s+(?:на ютубе|на youtube|видео|ролик)\s+(.+)|play (.+) on youtube|(?:включи|найди) (.+) на (?:ютубе|youtube)"):
        play_youtube(next(g for g in x.groups() if g))
    elif m(r"пауза|останови|pause|stop video"):
        return video("v.pause()")
    elif m(r"продолжи|воспроизведи|resume"):
        return video("v.play()")
    elif m(r"перемотай|skip|rewind"):
        sec = number(t) or 10
        return video(f"v.currentTime += {-sec if m(r'назад|back|rewind') else sec}")
    elif m(r"на весь экран|полный экран|full ?screen"):
        return _legacy_player_action("f",t)
    elif m(r"следующ\w+ (видео|ролик)|next video"):
        browser.js(browser.current(), "document.querySelector('.ytp-next-button')?.click()")
    elif x := m(r"(?:канал|чат|channel|chat)\s+(.+)"):
        from . import chat_client
        if chat_client.is_rustcord():
            return apps.discord_open(x.group(1))
        tab = discord(cfg)
        browser.key(tab, "k", "KeyK", 75, mods=2)
        time.sleep(0.5)
        browser.type_text(tab, x.group(1))
        time.sleep(0.8)
        browser.enter(tab)
    elif x := m(r"^(?:напиши|отправь|type|send)\s+(.+)"):
        tab = browser.current()
        browser.type_text(tab, text[x.start(1):])
        if m(r"^(отправь|send)"):
            browser.enter(tab)
    elif x := m(r"^(?:открой|запусти|включи|вруби|open|launch)\s+(.+)"):
        name = re.sub(r"\b(мне|пожалуйста|приложение|программу|игру)\b", "", x.group(1)).strip(" .!?")
        if name in cfg["sites"]:
            browser.open_url(cfg["sites"][name])
        else:
            alias = cfg["apps"].get(name, cfg["aliases"].get(name, name))
            if apps.launch({name, alias.lower(), translit(name)}):
                return True
            tab = browser.match(name) if browser.running() else None
            if tab:
                browser.focus(tab)
                browser.activate()
                return True
            # Голосовое «включи [название ролика/канала]» — поиск и запуск первого результата YouTube.
            if re.match(r"^включи\s+", t) and not re.search(r"\b(звук|микрофон|камеру|свет|режим|демонстрац|субтитры|wifi|wi-fi)\b", name):
                return bool(play_youtube(name))
            return False
    elif x := m(r"^(?:загугли|найди|search)\s+(.+)"):
        browser.open_url("https://www.google.com/search?q=" + urllib.parse.quote(x.group(1)))
    elif m(r"сверни|рабочий стол|minimize"):
        pyautogui.hotkey("win", "d")
    elif m(r"закрой (это|окно|программу|приложение)|close window"):
        pyautogui.hotkey("alt", "f4")
    elif m(r"скрин\b|скриншот|снимок экрана|screenshot"):
        pyautogui.hotkey("win", "printscreen")
    elif m(r"который час|сколько (сейчас )?врем|what time"):
        return clock()
    else:
        return False
    return True


import ctypes, os, subprocess, threading
from pathlib import Path
from .paths import data_path
from . import voice
from .alarm import AlarmManager
from .audio import get_master_volume, set_master_volume, get_master_state, set_master_state

ALARM_SOUND = Path(__file__).resolve().parent.parent / "assets" / "jarvis_alarm.wav"


def run(text, cfg, *, allow_aliases=True):
    """Timed public dispatcher; stores numeric latency only, never command text."""
    import time
    from .performance import record_latency
    started = time.perf_counter()
    success = False
    try:
        from . import chat_client
        with chat_client.command_scope(text) as routed:
            result = _run_impl(routed, cfg) if allow_aliases else _run_impl(routed, cfg, allow_aliases=False)
        success = bool(result) and not isinstance(result, apps.Problem)
        return result
    except browser.BrowserUnavailable as exc:
        return apps.Problem(str(exc))
    finally:
        record_latency("command_dispatch", (time.perf_counter() - started) * 1000, success)

def _alarm_start(previous_volume):
    """Start bundled signal, boosting only with a durable prior master state."""
    import winsound
    saved = previous_volume
    if not ALARM_SOUND.is_file():
        raise FileNotFoundError("Звуковой файл будильника недоступен.")
    try:
        # The manager captures and journals the previous master state first.
        # None is the explicit fallback: ring at the existing level, without
        # altering volume or mute when restoration cannot be guaranteed.
        if saved is not None:
            set_master_volume(100)
        winsound.PlaySound(str(ALARM_SOUND), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)
        return saved
    except Exception:
        try:
            winsound.PlaySound(None, 0)
        except Exception:
            pass
        if saved is not None:
            try:
                set_master_state(saved) if isinstance(saved, dict) else set_master_volume(saved)
            except Exception as restore_exc:
                print("Будильник: не удалось восстановить громкость:", type(restore_exc).__name__)
        raise


def _alarm_stop(previous_volume):
    import winsound
    winsound.PlaySound(None, 0)
    # Propagate restore failure: the manager retains the durable recovery
    # record and retries, instead of acknowledging a failed restoration.
    if previous_volume is not None:
        if isinstance(previous_volume, dict):
            set_master_state(previous_volume)
        else:  # backwards compatibility with earlier alarm state
            set_master_volume(previous_volume)


alarm_manager = AlarmManager(on_start=_alarm_start, on_stop=_alarm_stop, prepare_output=get_master_state)


pending, timers, NOTES = None, [], data_path("notes.txt")
_timer_lock = threading.RLock()
_raw_reminder_text = None
_reminder_pending_stamp = None


def _one_shot_reminder(text):
    """Own only one-shot reminder requests and our dedicated clarification."""
    global pending,_raw_reminder_text,_reminder_pending_stamp
    from . import reminder_command as rc,task_cancel
    generation=task_cancel.generation()
    def stopped():
        return not task_cancel.admitted() or not task_cancel.current(generation)
    raw=_raw_reminder_text
    _raw_reminder_text=None
    chosen=str(text)
    if raw is not None:
        # A workflow or unrelated command must never inherit another request's
        # raw text. Compare the same normalized admission representation.
        from . import custom
        if imperative(custom.clean(raw))==imperative(custom.clean(chosen)):
            chosen=raw
    own=bool(pending and isinstance(pending[0],rc.ReminderDraft))
    explicit=rc.command_body(chosen) is not None
    cancel=rc.CANCEL_SCHEDULED.fullmatch(rc.normalize(chosen))
    stamp=_reminder_pending_stamp
    if stamp is not None and stamp[0]!=id(pending):
        _reminder_pending_stamp=None;stamp=None
    if not (own or explicit or cancel):return None
    if own and stamp is not None and not task_cancel.current(stamp[1]):
        # STOP may arrive while the busy command is publishing its draft.
        # A later reply must not turn that stale draft into a new reminder.
        pending=None;_reminder_pending_stamp=None;own=False
        if cancel or not explicit:
            return apps.Problem("Предыдущий черновик напоминания отменён. Сохранённое расписание не менял.")
    if stopped():
        if own:pending=None;_reminder_pending_stamp=None
        return apps.Problem("Остановлено до сохранения напоминания.")
    if pending and time.time()>=pending[1]:
        pending=None
        if own:_reminder_pending_stamp=None
        if own and cancel:return "Создание напоминания отменено."
        if own and not explicit:return "Время уточнения истекло. Скажите «напомни», чтобы начать заново."
        own=False
    if pending and not own:
        return "Сначала завершите ожидающее действие: подтвердите его или скажите «отмена»."
    if cancel and not own:
        label=cancel.group(2) or ""
        if cancel.group(1) and label:return apps.Problem("Укажите только последнее напоминание или точный текст.")
        return _cancel_one_shot_reminder(label)
    if own and cancel:
        pending=None;_reminder_pending_stamp=None
        return "Создание напоминания отменено."
    # Use the actual durable queue's existing last pre-commit cancellation
    # callback. There is no rollback or lock held across disk I/O.
    original_pending=pending
    attempted=False;committed=False;fence_refused=False
    def clear_owned_draft():
        global pending,_reminder_pending_stamp
        pending=None;_reminder_pending_stamp=None
    def stop_result():
        if own and pending is original_pending:
            clear_owned_draft()
        if committed:
            return apps.Problem("Остановлено после начала записи. Напоминание уже сохранено; автоматически не удалял.")
        if not attempted or fence_refused:
            return apps.Problem("Остановлено до сохранения напоминания. Напоминание не создано.")
        return apps.Problem("Остановлено; сохранение напоминания не подтверждено. Проверьте расписание; повторно не создавал.")
    def schedule(seconds,message):
        nonlocal attempted,committed,fence_refused
        if stopped():return False
        from . import one_shot_reminders
        manager=one_shot_reminders.manager()
        if stopped():return False
        attempted=True
        def precommit_stop():
            nonlocal fence_refused
            if stopped():
                fence_refused=True
                return True
            return False
        row=manager.add(message,seconds,stop=precommit_stop)
        if type(row) is not dict or row.get("kind")!="once" or row.get("message")!=message:
            raise RuntimeError("Unconfirmed reminder commit")
        committed=True
        return True
    draft,result=rc.advance(chosen,pending[0] if own else None,schedule=schedule)
    if stopped():return stop_result()
    token=(draft,time.time()+90) if draft is not None else None
    # Keep only process-local identity and generation, not a second draft copy.
    _reminder_pending_stamp=(id(token),generation) if token is not None else None
    pending=token
    if stopped():
        if pending is token:clear_owned_draft()
        return stop_result()
    return result


def _cancel_one_shot_reminder(message=""):
    from . import reminder_command as rc,one_shot_reminders
    label=rc.normalize(message)
    if len(label)>=2 and (label[0],label[-1]) in (("<",">"),('"','"'),("'","'")):
        label=label[1:-1].strip()
    try:status=one_shot_reminders.cancel_text(label)
    except OSError:return apps.Problem("Не удалось проверить или отменить сохранённое напоминание.")
    if status=="ambiguous":return apps.Problem("Есть несколько напоминаний с таким текстом. Уточните нужное действие.")
    return "Напоминание отменено." if status=="cancelled" else "Нет подходящего разового напоминания."

def delay(s):
    """Секунды из фразы «через 10 минут», «на полчаса»."""
    if "полчаса" in s:
        return 1800
    x = re.search(r"(секунд|минут|час)", s)
    if not x:
        return None
    n = number(s[:x.start()]) or 1
    return n * {"секунд": 1, "минут": 60, "час": 3600}[x[1]]

def list_one_shot_reminders():
    """Read durable pending reminder rows without starting workers."""
    from . import one_shot_reminders
    return one_shot_reminders.list_for_ui()


def cancel_one_shot_exact(identifier, expected):
    """Cancel precisely the displayed persisted row, not a stale copy."""
    from . import one_shot_reminders
    return one_shot_reminders.cancel_exact(identifier,expected)


def add_one_shot_for_ui(message,seconds,expected_rows):
    if (not isinstance(message,str) or not message.strip() or len(message)>300
            or type(seconds) is not int or not 60<=seconds<=365*86400
            or type(expected_rows) is not list):
        raise ValueError("Некорректный текст или время напоминания.")
    from . import one_shot_reminders
    return one_shot_reminders.add(message,seconds,expected_rows)

def _schedule_timer(sec, callback, *, kind="deferred", message="", result_row=False):
    """Generic in-session timers; reminders always use their durable queue."""
    if sec is None or not 0 <= float(sec) <= 366 * 24 * 3600:
        return False
    if kind=="reminder":
        from . import one_shot_reminders
        # Never retain a supplied callback for a reminder; its persisted
        # content is inert text, delivered by the trusted reminder backend.
        row=one_shot_reminders.add(message,sec)
        return row if result_row else True
    with _timer_lock:
        timers[:] = [item for item in timers if item.is_alive()]
        timer = None
        def fire():
            with _timer_lock:
                if timer not in timers:return
                timer._jarvis_firing=True
            try:
                callback()
            finally:
                with _timer_lock:
                    if timer in timers:
                        timers.remove(timer)
        timer = threading.Timer(float(sec), fire)
        timer.daemon = True
        timer._jarvis_kind=kind;timer._jarvis_message=message;timer._jarvis_firing=False
        timers.append(timer)
        try:timer.start()
        except Exception:
            timers.remove(timer)
            raise
    return True

def later(sec, message):
    """Schedule a short-lived voice reminder without retaining completed timers."""
    text=str(message)
    prefix="Напоминаю: "
    reminder=text.startswith(prefix)
    return _schedule_timer(sec, lambda: voice.speak(text),kind="reminder" if reminder else "timer",message=text[len(prefix):] if reminder else "")

def confirm(question, action):
    global pending
    pending = (action, time.time() + 25)
    return question + " Скажите «да» или «отмена»."

def cmd(*args, timeout=15):
    """Run a fixed-argument helper with a timeout; never block voice control forever."""
    try:
        options = {"creationflags": 0x08000000} if os.name == "nt" else {}
        return subprocess.run(args, timeout=timeout, check=False, **options).returncode == 0
    except (OSError, subprocess.TimeoutExpired) as exc:
        print("command helper failed:", args[0] if args else "<empty>", exc)
        return False

def window(code):
    u = ctypes.windll.user32
    u.ShowWindow(u.GetForegroundWindow(), code)
    return True

def _parse_alarm_time(raw):
    """Use the same complete, unambiguous spoken/numeric clock grammar as reminders."""
    from jarvis.reminder_command import _clock
    value=" ".join(str(raw).lower().replace("ё","е").split())
    value=re.sub(r"\b(каждый день|ежедневно)\b","",value).strip()
    clock=_clock(value)
    if clock is None:
        raise ValueError("Укажите одно точное время от 00:00 до 23:59.")
    return clock


def extra(t, *, alarm_only=False):
    """Команды компьютера, программ, Дискорда, игр, будильника и помощника."""
    global pending
    alarm_text = t.lower().replace("ё", "е").strip(" .!?,")
    if re.fullmatch(r"(?:отмени|удали|выключи|останови) все (?:мои )?будильники", alarm_text):
        try:
            count=alarm_manager.cancel_all()
            return f"Будильники отменены: {count}." if count else "Будильники не установлены."
        except OSError:
            return apps.Problem("Не удалось отменить будильники. Проверьте их текущее состояние.")
    if alarm_cancel:=re.fullmatch(r"(?:выключи|останови|отмени|удали) (?:мой )?будильник (?:в|на) (.+)",alarm_text):
        try:
            from .reminder_command import parse_time
            when=parse_time("в "+alarm_cancel.group(1))
            if when is None or when.seconds is not None or when.day:raise ValueError("Неоднозначное время")
            return "Будильник отменён." if alarm_manager.cancel_at(when.hour,when.minute) else apps.Problem("Не удалось однозначно найти будильник на это время. "+alarm_manager.status())
        except (ValueError,OSError):
            return apps.Problem("Уточните уникальное время будильника, например «отмени будильник на 07:30».")
    if re.fullmatch(r"(?:выключи|останови|отмени|отбой) (?:мой )?будильник", alarm_text):
        try:
            if alarm_manager.dismiss():return "Будильник выключен."
            if alarm_manager.cancel():return "Будильник отменён."
            if alarm_manager.snapshot().get("alarms"):return "Уточните время будильника для отмены или скажите «отмени все будильники». "+alarm_manager.status()
            return "Будильник сейчас не звонит и не установлен."
        except OSError:
            return apps.Problem("Не удалось сохранить состояние будильников. Проверьте их текущее состояние.")
    if re.fullmatch(r"отложи (?:мой )?будильник(?: на .+)?", alarm_text):
        m_snooze = re.search(r"на (.+)", alarm_text)
        minutes=5
        if m_snooze:
            from jarvis.reminder_command import _duration,_number
            raw=m_snooze.group(1)
            seconds=_duration(raw)
            minutes=(seconds//60 if seconds is not None and seconds%60==0 else
                     _number(raw) if seconds is None else None)
            if minutes is None or not 1<=minutes<=30:
                return apps.Problem("Укажите число от 1 до 30 полных минут для повтора будильника.")
        try:
            target=alarm_manager.snooze(minutes)
        except OSError:
            return apps.Problem("Не удалось сохранить повтор будильника. Проверьте его состояние.")
        return f"Будильник отложен до {target:%H:%M}." if target else "Сейчас нет звонящего будильника, который можно отложить."
    if re.fullmatch(r"(?:какой|покажи|проверь|есть ли) (?:мой )?будильник|статус будильника", alarm_text):
        return alarm_manager.status()
    alarm_single_head=r"(?:разбуди(?: меня)?|(?:поставь|установи|создай|добавь)(?: мне)? будильник|будильник)"
    m_alarm_after = re.fullmatch(alarm_single_head+r" через (.+)", alarm_text)
    if m_alarm_after:
        from jarvis.reminder_command import parse_time
        when=parse_time("через "+m_alarm_after.group(1))
        seconds=when.seconds if when is not None else None
        if seconds is None or not 60<=seconds<=30*86400 or seconds%60:
            return apps.Problem("Укажите от 1 минуты до 30 дней, целое число минут. Например: «поставь будильник через десять минут».")
        try:
            target = alarm_manager.schedule_in(seconds//60)
        except OSError:
            return apps.Problem("Не удалось сохранить новый будильник. Проверьте расписание и повторите попытку.")
        return f"Будильник установлен через {seconds//60} минут, на {target:%H:%M}. Сигнал будет повторяться до отключения."
    m_alarm = re.fullmatch(alarm_single_head+r" (.+)", alarm_text)
    if m_alarm:
        raw = m_alarm.group(1)
        daily = bool(re.search(r"\b(каждый день|ежедневно)\b", raw))
        raw = re.sub(r"\b(каждый день|ежедневно)\b", "", raw).strip()
        raw = re.sub(r"^(?:в|на)\s+", "", raw).strip()
        try:
            hour, minute = _parse_alarm_time(raw)
            target = alarm_manager.schedule(hour, minute, daily=daily)
            suffix = " каждый день" if daily else ""
            return f"Будильник установлен на {target:%H:%M}{suffix}. Сигнал будет повторяться, пока вы его не отключите."
        except OSError:
            return apps.Problem("Не удалось сохранить новый будильник. Проверьте расписание и повторите попытку.")
        except ValueError as exc:
            return "Не разобрал время будильника. Пример: «поставь будильник на 07:30». " + str(exc)
    if alarm_only:return apps.Problem("Уточните команду будильника и одно точное время. Ничего не изменено.")
    def m(p):
        return re.search(p, t)
    def key(*k):
        pyautogui.hotkey(*k)
        return True

    if m(r"отмени (выключение|перезагрузку)"):
        cmd("shutdown", "/a")
        return "Выключение отменено"
    if re.fullmatch(r"отмени (?:последнее|таймер)",t):
        with _timer_lock:
            timers[:] = [item for item in timers if item.is_alive()]
            candidates=[item for item in timers if not getattr(item,"_jarvis_firing",False) and (t=="отмени последнее" or getattr(item,"_jarvis_kind",None)!="reminder")]
            if not candidates:return "Отменять нечего"
            timer=candidates[-1];timers.remove(timer);timer.cancel()
        return "Отменил"
    if x := m(r"^напиши (?!что )(\w+),? что (.+)"):
        name = re.sub(r"[еуюы]$", "", x[1])
        from . import chat_client
        selected_client=chat_client.selected()
        result=apps.discord_open(name,x[2])
        if isinstance(result,apps.Problem):
            return result
        if not result:
            return False
        def confirmed_send():
            with chat_client.use_client(selected_client):
                return apps.discord_enter()
        return confirm("Текст набран. Проверьте получателя. Отправить?", confirmed_send)
    if m(r"(выключи|перезагрузи) (компьютер|комп|пк)|^перезагрузи$|^выключи компьютер"):
        flag = "/r" if "перезагруз" in t else "/s"
        sec = delay(t) or 5
        return confirm("Выполнить выключение?" if flag == "/s" else "Перезагрузить?",
                       lambda: cmd("shutdown", flag, "/t", str(sec)))
    if m(r"спящий режим|усыпи компьютер"):
        return confirm("Уйти в сон?", lambda: bool(ctypes.windll.powrprof.SetSuspendState(0, 0, 0)) or True)
    if m(r"заблокируй"):
        return bool(ctypes.windll.user32.LockWorkStation())
    if m(r"очисти корзину"):
        return confirm("Очистить корзину навсегда?", lambda: ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 7) == 0)
    if m(r"открой (папку )?загрузки"):
        os.startfile(Path.home() / "Downloads")
        return True
    if m(r"диспетчер задач"):
        return key("ctrl", "shift", "esc")

    if m(r"выключи игровой режим|закрой (стим|steam)"):
        os.startfile("steam://exit")
        return True
    if m(r"закрой (дискорд|discord)"):
        return apps.close_selected_chat()
    if m(r"закрой (?:все )?(?:окна )?браузер(?:ы)?"):
        return apps.close_browsers()
    if x := m(r"переключись на (стим|дискорд|браузер)"):
        exe = {"стим": ("steamwebhelper.exe", "steam.exe"), "дискорд": ("discord.exe",), "браузер": ("chrome.exe", "msedge.exe")}[x[1]]
        if exe == ("discord.exe",):
            return apps.switch_to(["discord"])
        found = apps.windows(*exe)
        return bool(found) and apps.front(found[0])
    if m(r"сверни (это|окно)"):
        return window(6)
    if m(r"разверни окно"):
        return window(3)
    if x := m(r"окно (влево|вправо)"):
        return key("win", "left" if x[1] == "влево" else "right")
    if m(r"на (второй|другой) монитор"):
        return key("win", "shift", "right")

    if m(r"(следующ|предыдущ)\w+ (трек|песн)"):
        return key("nexttrack" if "следующ" in t else "prevtrack")
    if x := m(r"скорость (полтора|два|обычная|нормальная|один)"):
        return video("v.playbackRate = %s" % {"полтора": 1.5, "два": 2}.get(x[1], 1))
    if m(r"субтитры"):
        return _legacy_player_action("c",t)
    if m(r"видео (по)?(тише|громче)"):
        return video("v.volume = Math.min(1, Math.max(0, v.volume %s .2))" % ("-" if "тише" in t else "+"))
    if m(r"(звук|громкость) на компьютере") and number(t) is not None:
        volume("поставь громкость на %d" % number(t))
        return True

    if x := m(r"(?:зайди|перейди) (?:в|на) канал (.+)"):
        return apps.discord_open(x[1])
    if m(r"выйди из (канала|звонка)|сбрось звонок|отклони звонок"):
        return apps.discord_click("^(Disconnect|Decline|Отключиться|Отклонить)")
    if m(r"(ответь на|прими) звонок"):
        return apps.discord_click("^(Accept|Join Call|Принять|Ответить|Присоединиться к звонку)")
    if m(r"сохрани повтор"):
        return key("alt", "f10")
    if m(r"(начни|включи|останови|выключи) запись"):
        return key("alt", "f9")
    if x := m(r"(?:запусти|поиграем в) (?:игру )?(.+)"):
        if apps.game(x[1]):
            return True

    if m(r"таймер") and delay(t):
        later(delay(t), "Сэр, таймер сработал")
        return "Таймер поставлен"
    # Explicit one-shot reminders are parsed before all other commands.
    if x := m(r"^запомни[:,]? (.+)"):
        from . import assistant_preferences as preference_model
        if not preference_model.ordinary_note_allowed(t):
            return apps.Problem("Предпочтения меняются через настройки памяти. Личные и секретные сведения не сохранены.")
        with NOTES.open("a", encoding="utf-8") as f:
            f.write(x[1] + "\n")
        return "Запомнил"
    if m(r"что я (просил )?(запомнить|просил)"):
        try:
            return private_response(NOTES.read_text("utf-8").strip().replace("\n", ". ")) if NOTES.exists() else "Заметок нет"
        except Exception as exc:
            mark_private_exception(exc)
            raise
    return None


import shutil, sys, pyperclip
TABLE = [(a.split("|"), b) for a, b in (line.split(" = ", 1) for line in '\nсделай ярче|слишком тускло|слишком темно|прибавь яркость|яркость выше = br:20\nсделай темнее|слишком ярко|режет глаза|убавь яркость|яркость ниже = br:-20\nзагрузка процессора|насколько загружен процессор = ps:\'Процессор загружен на {0} процентов\' -f (Get-CimInstance Win32_Processor).LoadPercentage\nсколько свободно памяти|сколько свободной оперативки = ps:\'Свободно {0:N1} гигабайт памяти\' -f ((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB)\nчто грузит компьютер|почему тормозит комп = ps:\'Больше всего грузят: \' + ((Get-Process | sort CPU -Desc | select -First 3).Name -join \', \')\nтемпература видеокарты|насколько нагрелась видюха = ps:\'Видеокарта, градусов: \' + (nvidia-smi --query-gpu=temperature.gpu --format=csv,noheader)\nсколько места на диске|сколько свободно на диске = py:f"Свободно {shutil.disk_usage(\'C:/\').free // 2**30} гигабайт"\nсколько я за компьютером|сколько работает компьютер = py:f"Компьютер включен {ctypes.windll.kernel32.GetTickCount64() // 60000} минут"\nмой айпи|какой у меня ip = py:"Ваш адрес " + fetch("https://api.ipify.org")\nпроверь интернет|скорость интернета|тормозит интернет = url:https://fast.com\nзвук на наушники|переключи на колонки|настройки звука|выключи микрофон компьютера = open:ms-settings:sound\nночной режим|береги глаза = open:ms-settings:nightlight\nне беспокоить|убери уведомления = open:ms-settings:notifications\nнастройки вайфая|открой вайфай|нет вайфая = open:ms-settings:network-wifi\nнастройки блютуз|включи блютуз|подключи наушники = open:ms-settings:bluetooth\nсмени обои|поменяй фон = open:ms-settings:personalization-background\nнастройки питания|энергосбережение|максимальная производительность = open:ms-settings:powersleep\nпроверь обновления|обнови виндовс = open:ms-settings:windowsupdate\nочисти временные файлы|мало места = open:ms-settings:storagesense\nизвлеки флешку|открой устройства = open:ms-settings:usb\nоткрой параметры|настройки компьютера = open:ms-settings:\nпанель управления = open:control.exe\nтемная тема|слишком белое = theme:0\nсветлая тема = theme:1\nпогаси экран|выключи монитор = py:ctypes.windll.user32.PostMessageW(0xFFFF, 0x112, 0xF170, 2) or True\nсмени раскладку|переключи язык = key:win+space\nсверни все кроме этого = key:win+home\nразложи окна = key:win+z\nновый рабочий стол = key:win+ctrl+d\nследующий рабочий стол = key:win+ctrl+right\nпокажи все окна = key:win+tab\nтолько второй экран = open:DisplaySwitch.exe|/external\nдублируй экран = open:DisplaySwitch.exe|/clone\nрасширь экран|верни оба экрана = open:DisplaySwitch.exe|/extend\nоткрой документы = open:shell:Personal\nоткрой картинки|открой фотки = open:shell:My Pictures\nоткрой видеозаписи = open:shell:My Video\nнедавние файлы|что я открывал = open:shell:recent\nпоследний скачанный файл|открой что скачал = py:os.startfile(max((Path.home()/"Downloads").iterdir(), key=os.path.getmtime)) or True\nсоздай папку * = py:create_desktop_folder(q)\nнайди файл *|где файл * = open:search-ms:query={q}\nдиспетчер задач|открой диспетчер задач = open:taskmgr.exe\nмонитор ресурсов|открой монитор ресурсов = open:resmon.exe\nмонитор производительности = open:perfmon.exe\nуправление дисками = open:diskmgmt.msc\nдиспетчер устройств = open:devmgmt.msc\nпросмотр событий = open:eventvwr.msc\nслужбы windows|открой службы = open:services.msc\nистория надежности windows = open:perfmon.exe|/rel\nскрин области|вырежи кусок экрана = key:win+shift+s\nзаписывай экран|останови запись экрана = key:win+alt+r\nначни диктовку|я продиктую|закончи диктовку = key:win+h\nвыдели все = key:ctrl+a\nскопируй|копировать = key:ctrl+c\nвставь|вставить = key:ctrl+v\nпрочитай буфер|что я скопировал = py:pyperclip.paste()[:300] or "Буфер пуст"\nистория буфера = key:win+v\nновая строка|с новой строки = key:shift+enter\nсотри слово|удали слово = key:ctrl+backspace\nотмени ввод|верни как было = key:ctrl+z\nсохрани|сохрани файл = key:ctrl+s\nнайди на странице = key:ctrl+f\nдобавь в закладки|запомни страницу = web:ctrl+d\nоткрой закладки = web:ctrl+shift+o\nоткрой историю браузера = web:ctrl+h\nзагрузки браузера = web:ctrl+j\nинкогнито|приватное окно = web:ctrl+shift+n\nраспечатай страницу = web:ctrl+p\nскопируй ссылку|дай ссылку = py:pyperclip.copy(browser.current()["url"]) or True\nчто играет|что сейчас играет|как называется это видео = py:"Сейчас открыто: " + browser.current()["title"]\nна повтор|повторяй это видео = video:v.loop = !v.loop\nв начало видео|начни сначала = video:v.currentTime = 0\nтеатральный режим = yt:t\nмини плеер = yt:i\nпоставь лайк|нравится это видео = js:document.querySelector(\'like-button-view-model button\').click()\nмои подписки = url:https://youtube.com/feed/subscriptions\nсмотреть позже = url:https://youtube.com/playlist?list=WL\nвключи мою волну|включи мою музыку = url:https://music.yandex.ru\nоткрой спотифай = url:https://open.spotify.com\nвключи что-нибудь спокойное|хочу расслабиться = yt_play:спокойная музыка\nвключи песню *|поставь исполнителя * = yt_play:{q}\nстрим на твиче *|открой стримера * = url:https://twitch.tv/{q}\nкто стримит|открой мои стримы = url:https://twitch.tv/directory/following\nоткрой сервер *|личка с * = py:apps.discord_open(q)\nоткрой телеграм веб|прочитай сообщения в телеграме = url:https://web.telegram.org\nмои игры|открой библиотеку = open:steam://open/games\nмагазин стима = open:steam://store\nобнови игры|что качается в стиме = open:steam://open/downloads\nдрузья в стиме|кто из друзей онлайн = open:steam://open/friends\nнайди игру *|сколько стоит игра * = url:https://store.steampowered.com/search/?term={q}\nпокажи фпс = key:alt+r\nоткрой почту|есть новые письма = url:https://mail.google.com\nнапиши письмо = url:https://mail.google.com/mail/?view=cm\nоткрой гугл диск = url:https://drive.google.com\nсоздай документ = url:https://docs.new\nсоздай презентацию = url:https://slides.new\nследующий слайд = key:right\nпредыдущий слайд = key:left\nпереведи *|как по английски * = url:https://translate.google.com/?sl=ru&tl=en&text={q}\nчто такое *|кто такой * = url:https://ru.wikipedia.org/w/index.php?search={q}\nкак пишется *|курс *|во сколько закат*|время в *|счет матча *|сколько дней до * = google\nчто идет в кино = url:https://www.google.com/search?q=афиша+кино\nновости|что нового в мире = url:https://news.google.com/?hl=ru\nпогода в *|что там в городе * = py:fetch("https://wttr.in/" + urllib.parse.quote(q) + "?format=%C,+%t&lang=ru")\nпогода на завтра|погода на неделю|будет ли дождь = url:https://wttr.in/?lang=ru\nнайди рецепт *|что приготовить из * = url:https://www.google.com/search?q=рецепт+{q}\nзакажи пиццу|хочу есть = url:https://www.google.com/search?q=доставка+пиццы\nнайди товар *|сколько стоит * = url:https://www.ozon.ru/search/?text={q}\nотследи посылку * = url:https://t.17track.net/ru#nums={q}\nмаршрут до *|как добраться до * = url:https://www.google.com/maps/dir/?api=1&destination={q}\nпробки|что на дорогах = url:https://www.google.com/maps/@?api=1&map_action=map&layer=traffic\nнайди билеты в *|сколько лететь до * = url:https://www.google.com/travel/flights?q=flights+to+{q}\nдобавь в список покупок *|надо купить * = py:add_item(q)\nпрочитай список покупок|что купить = py:", ".join(items()) or "Список пуст"\nудали из списка * = py:drop_item(q)\nкакие напоминания|сколько таймеров = py:f"Активных таймеров и напоминаний: {sum(x.is_alive() for x in timers) + len(list_one_shot_reminders())}"\nзапусти секундомер = py:watch.update(t=time.time()) or "Секундомер пошел"\nостанови секундомер|сколько прошло = py:f"Прошло секунд: {int(time.time() - watch[\'t\'])}" if watch else "Секундомер не запущен"\nпомодоро|засеки работу = py:later(1500, "Напоминаю: сделайте перерыв") and "Двадцать пять минут пошли"\nнапоминай пить воду|следи чтобы я пил воду = py:[later(3600 * n, "Напоминаю: выпейте воды") for n in range(1, 9)] and "Буду напоминать каждый час"\nразминка для глаз|глаза устали = say:Двадцать секунд смотрите вдаль, потом поморгайте десять раз.\nдыхательное упражнение|я нервничаю = say:Вдох на четыре счета, задержка на четыре, выдох на шесть. Повторите пять раз.\nрасскажи факт|удиви меня = rnd:У осьминога три сердца.;Мед может храниться очень долго и не портиться.;Сутки на Венере длиннее ее года.\nзагадай загадку = rnd:Что можно увидеть с закрытыми глазами? Сон.;Что становится больше, если от него брать? Яма.\nбрось кубик|кинь кости = py:f"Выпало {random.randint(1, 6)}"\nда или нет|реши за меня = rnd:Да.;Нет.\nкамень ножницы бумага = say:Давайте сыграем. Выберите камень, ножницы или бумагу.\nвыбери между *|что лучше * = py:random.choice(re.split(" или | и ", q))\nскажи тост = say:За то, чтобы код запускался с первого раза!\nновое английское слово = rnd:Challenge, испытание.;Improve, улучшать.;Reliable, надежный.\nперезапустись|перезагрузи себя = self:restart\nвыключись|закрой себя|закройся|отключись = self:exit\nзапускайся вместе с компьютером|включи автозапуск = self:auto\nне запускайся сам|выключи автозапуск = self:noauto\nдоброе утро = py:f"Доброе утро, сэр. {today()}. {weather()}"\nя ухожу|я отошел = py:pyautogui.press("playpause") or bool(ctypes.windll.user32.LockWorkStation())\nрежим фильма|будем смотреть кино = multi:на весь экран;не беспокоить\nрабочий режим|режим учебы = multi:открой почту;открой гугл диск\nрежим тишины|тихий режим = multi:выключи звук;не беспокоить\nрежим сна|я спать = multi:пауза;слишком ярко;погаси экран\n'.strip().splitlines())]
watch, SHOP = {}, data_path("shopping.txt")


def fetch(url):
    """Fetch a bounded response only from approved HTTPS services, including redirects."""
    from urllib.parse import urlsplit
    allowed = {"wttr.in", "api.ipify.org", "geocoding-api.open-meteo.com", "api.open-meteo.com"}

    def approved(value):
        try:
            parsed = urlsplit(str(value))
            return (parsed.scheme == "https" and (parsed.hostname or "").lower() in allowed
                    and parsed.username is None and parsed.password is None
                    and parsed.port in (None, 443))
        except ValueError:
            return False

    if not approved(url):
        raise ValueError("Недопустимый адрес внешнего запроса")

    class SafeRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not approved(newurl):
                raise ValueError("Отклонено перенаправление на недоверенный адрес")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    request = urllib.request.Request(str(url), headers={"User-Agent": "JARVIS/0.1.5"})
    opener = urllib.request.build_opener(SafeRedirect())
    with opener.open(request, timeout=6) as response:
        data = response.read(1_000_001)
    if len(data) > 1_000_000:
        raise ValueError("Ответ внешнего сервиса превышает 1 МБ")
    return data.decode("utf-8", "replace")


def create_desktop_folder(name):
    """Create exactly one safe folder directly on the Desktop; never follow user paths."""
    value = str(name).strip().rstrip(". ")
    if (not value or len(value) > 80 or value in {".", ".."}
            or any(ch in value for ch in ('/', '\\', ':', '\x00'))
            or re.search(r'[<>"|?*\x00-\x1f]', value)):
        return "Название папки недопустимо. Укажите короткое имя без пути."
    if value.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        return "Это имя зарезервировано Windows. Выберите другое."
    root = desktop().resolve()
    target = (root / value).resolve()
    if target.parent != root:
        return "Можно создавать папки только непосредственно на рабочем столе."
    target.mkdir(parents=False, exist_ok=True)
    return "Папка создана на рабочем столе."


def items():
    try:
        if not SHOP.exists() or SHOP.stat().st_size > 64_000:
            return []
        lines = SHOP.read_text("utf-8").splitlines()
        return [line[:200] for line in lines[-500:] if line.strip()][:500]
    except (OSError, UnicodeError):
        return []


def _save_items(lines):
    clean = [str(x).replace("\r", " ").replace("\n", " ").strip()[:200]
             for x in lines if str(x).strip()][:500]
    raw = "\n".join(clean)
    if len(raw.encode("utf-8")) > 64_000:
        raise ValueError("Список покупок слишком большой")
    SHOP.parent.mkdir(parents=True, exist_ok=True)
    temp = SHOP.with_suffix(SHOP.suffix + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, SHOP)


def add_item(q):
    value = str(q).replace("\r", " ").replace("\n", " ").strip()[:200]
    if not value:
        return "Не указано, что добавить."
    current = items()
    if any(item.casefold() == value.casefold() for item in current):
        return "Этот товар уже есть в списке."
    if len(current) >= 500:
        return "Список покупок заполнен. Сначала удалите несколько пунктов."
    _save_items(current + [value])
    return "Добавил"


def drop_item(q):
    needle = str(q).strip()[:200]
    if not needle:
        return "Не указано, что удалить."
    current = items()
    remaining = [item for item in current if needle.casefold() not in item.casefold()]
    _save_items(remaining)
    return "Убрал" if len(remaining) != len(current) else "Такого пункта в списке нет."

def shell(code):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + code],
                       capture_output=True, encoding="utf-8", timeout=20, creationflags=0x08000000)
    return r.returncode == 0 and (r.stdout.strip() or True)

_self_lifecycle=None

def configure_lifecycle(controller):
    global _self_lifecycle
    _self_lifecycle=controller


def myself(what):
    """Only explicit self commands; direct/old launchers cannot restart/enable autostart."""
    from .app_lifecycle import LifecycleController,LifecycleError
    controller=_self_lifecycle
    if controller is None:
        # Direct/source imports must fail closed for restart or enable.
        # Keep one controller even here, so duplicate exit is also guarded.
        controller=LifecycleController(None)
        configure_lifecycle(controller)
    try:
        return controller.execute(what)
    except LifecycleError as exc:
        return apps.Problem(str(exc))
    except Exception as exc:
        print("JARVIS self lifecycle:",type(exc).__name__)
        return apps.Problem("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u0440\u0438\u043c\u0435\u043d\u0438\u0442\u044c \u043a\u043e\u043c\u0430\u043d\u0434\u0443 JARVIS.")


def act(spec, q, cfg):
    if spec == "google":
        browser.open_url("https://www.google.com/search?q=" + urllib.parse.quote(q))
        return True
    kind, arg = spec.split(":", 1)
    if kind == "key":
        pyautogui.hotkey(*arg.split("+"))
    elif kind == "web":
        return browser.keys(*arg.split("+"))
    elif kind == "open":
        target, _, param = arg.replace("{q}", urllib.parse.quote(q)).partition("|")
        os.startfile(target, "open", param) if param else os.startfile(target)
    elif kind == "url":
        browser.open_url(arg.replace("{q}", urllib.parse.quote(q)))
    elif kind == "ps":
        return shell(arg)
    elif kind == "br":
        return bool(shell("$m='root/WMI'; $b=(Get-CimInstance -Namespace $m WmiMonitorBrightness).CurrentBrightness; "
            "Get-CimInstance -Namespace $m WmiMonitorBrightnessMethods | Invoke-CimMethod -MethodName WmiSetBrightness "
            "-Arguments @{Timeout=1; Brightness=[byte][math]::Max(0,[math]::Min(100,$b+(%s)))} -ErrorAction Stop | Out-Null" % arg))
    elif kind == "theme":
        return bool(shell("'AppsUseLightTheme','SystemUsesLightTheme' | %% { Set-ItemProperty HKCU:/Software/Microsoft/Windows/CurrentVersion/Themes/Personalize $_ %s }" % arg))
    elif kind == "video":
        return video(arg)
    elif kind == "js":
        return browser.js(browser.current(), "(()=>{%s; return true})()" % arg)
    elif kind == "yt":
        return _legacy_player_action(arg)
    elif kind == "yt_play":
        play_youtube(arg.replace("{q}", q))
    elif kind == "say":
        return arg
    elif kind == "rnd":
        return random.choice(arg.split(";"))
    elif kind == "py":
        # `arg` comes only from the built-in, developer-authored TABLE above;
        # user speech is supplied as the inert string `q`. Still restrict builtins
        # so a future catalogue mistake cannot gain unrestricted `__import__`/open/exec.
        names = ("shutil", "ctypes", "Path", "os", "time", "random", "re", "urllib",
                 "pyperclip", "browser", "apps", "pyautogui", "fetch", "today", "weather",
                 "items", "timers", "watch", "later", "list_one_shot_reminders", "add_item", "drop_item", "desktop",
                 "current_folder", "voice", "create_desktop_folder")
        safe_globals = {name: globals()[name] for name in names if name in globals()}
        safe_globals["__builtins__"] = {
            "bool": bool, "int": int, "str": str, "len": len, "min": min, "max": max,
            "sum": sum, "range": range, "round": round, "all": all, "any": any,
            "sorted": sorted, "enumerate": enumerate,
        }
        return eval(arg, safe_globals, {"q": q})
    elif kind == "self":
        return myself(arg)
    elif kind == "multi":
        return all([bool(run(part, cfg)) for part in arg.split(";")])
    return True

VERB = r"(открой|включи|выключи|закрой|сделай|запусти|поставь|сверни|найди)"

def more(t, cfg):
    t = " ".join(re.sub(r"\b(пожалуйста|мне|ну|а|сэр|ка)\b", " ", t).split())
    # Legacy callers cannot schedule an arbitrary parser callback. The
    # exact user-derived delayed route stores only a typed action.
    from . import deferred_actions
    deferred=deferred_actions.handle(t)
    if deferred is not None:return deferred
    parts = re.split(r" (?:а потом|и потом|потом|затем|и)(?= %s\b)" % VERB, t)
    parts = [p for p in parts[::2]] if len(parts) > 1 else parts
    if len(parts) > 1 and not re.match(r"(напиши|отправь|запомни|напомни)", t):
        return all([bool(run(p.strip(), cfg)) for p in parts])
    for phrases, spec in TABLE:
        for p in phrases:
            if p.endswith("*"):
                stem = p[:-1]
                if t.startswith(stem) and len(t) > len(stem):
                    q = t[len(stem):].strip()
                    return act(spec, t if spec == "google" else q, cfg)
            elif t == p:
                return act(spec, "", cfg)
    return None


# ---------- новые команды ----------

VERBS = {"открыть": "открой", "закрыть": "закрой", "запустить": "запусти", "включить": "включи",
         "выключить": "выключи", "удалить": "удали", "написать": "напиши", "отправить": "отправь",
         "свернуть": "сверни", "перезагрузить": "перезагрузи", "врубить": "вруби"}

def imperative(s):
    """«закрыть террарию» -> «закрой террарию». Меняется только первое слово."""
    first, _, rest = s.partition(" ")
    return (VERBS.get(first, first) + " " + rest).strip()

HELP = [
    (r"игров\w+ режим", "Игровой режим открывает Steam, Discord и браузер, если они ещё не запущены."),
    (r"рабочий набор приложений|рабочий набор сайтов", 'Настройте набор в локальной конфигурации.'),
    (r"папочка", "По команде «папочка идёт спать» компьютер выключается через пятнадцать секунд. Отменить: «отмени выключение»."),
    (r"демонстрац|демк", "Демонстрация экрана показывает экран один в голосовом канале Discord. Сначала зайдите в канал."),
    (r"^мини\b|появись|мини (окно|приложение|режим)", "По команде «появись» или «перейди в мини режим» открывается вертикальное мини-окно в правом нижнем углу: сфера, имя Jar и индикатор состояния. Вернуть полное окно: «покажи полное окно»."),
    (r"тих\w+ режим|режим тишины", "Режим тишины выключает звук и открывает настройки уведомлений."),
    (r"режим фильма", "Режим фильма разворачивает видео и открывает настройки уведомлений."),
    (r"рабочий режим|режим учебы", "Рабочий режим открывает почту и Гугл Диск."),
    (r"режим сна", "Режим сна ставит видео на паузу, убавляет яркость и гасит экран."),
    (r"ночной режим", "Ночной режим открывает настройки ночного света Windows."),
    (r"^стоп\b", "Слово «стоп» отменяет ожидание команды."),
    (r"^выкл\b", "Кнопка «Выкл» отключает прослушивание, пока вы не нажмёте «Вкл»."),
]

def explain(t):
    """«Что за игровой режим» и подобные вопросы о самом Джарвисе."""
    x = re.match(r"(?:а )?(?:что (?:такое|за|делает|значит|будет если сказать)|объясни|расскажи (?:про|о))\s+(?:команд\w+ |кнопк\w+ )?(.+)", t)
    return next((text for p, text in HELP if re.search(p, x[1])), None) if x else None

GENSHIN = r"C:\Program Files (x86)\Genshin Impact game\GenshinImpact.exe"

def genshin(cfg):
    path = cfg.get("genshin_path", GENSHIN)
    if not os.path.exists(path):
        return apps.Problem("Не нашёл Genshin Impact по пути " + path)
    try:
        os.startfile(path, cwd=os.path.dirname(path))
    except OSError:
        return apps.Problem("Genshin Impact не запустился. Возможно, вы отклонили запрос администратора.")
    return True

def program(names, paths):
    for p in paths:
        p = os.path.expandvars(p)
        if os.path.exists(p):
            os.startfile(p, cwd=os.path.dirname(p))
            return True
    return apps.launch(set(names))

OPERA = r"(опер[ауы]|opera)( ?(джи ?икс|джи ?х|джикс|джей ?икс|жэ ?икс|же ?икс|гэ ?икс|гх|gx|g x|джи экс))?( браузер)?"

def opera():
    return program(["opera gx", "браузер opera gx"], [
        r"%LOCALAPPDATA%\Programs\Opera GX\launcher.exe", r"%LOCALAPPDATA%\Programs\Opera GX\opera.exe",
        r"%ProgramFiles%\Opera GX\launcher.exe", r"%ProgramFiles%\Opera GX\opera.exe"]) \
        or apps.Problem("Не нашёл Opera GX на компьютере.")

def configured_routine(cfg, name):
    configured = cfg.get("routines", {}) if isinstance(cfg, dict) else {}
    entry = configured.get(name, {}) if isinstance(configured, dict) else {}
    if not isinstance(entry, dict) or set(entry) != {"sites", "apps"}:
        return apps.Problem('Настройте набор в локальной конфигурации.')
    sites, programs = entry["sites"], entry["apps"]
    if type(sites) is not list or type(programs) is not list or len(sites)+len(programs) not in range(1, 9):
        return apps.Problem('Настройте набор в локальной конфигурации.')
    site_map, app_map = cfg.get("sites", {}), cfg.get("apps", {})
    if not isinstance(site_map, dict) or not isinstance(app_map, dict):
        return apps.Problem('Настройте набор в локальной конфигурации.')
    urls, names = [], []
    for key in sites:
        if type(key) is not str or type(site_map.get(key)) is not str:
            return apps.Problem('Настройте набор в локальной конфигурации.')
        url = site_map[key]
        try: parts = urllib.parse.urlsplit(url)
        except ValueError: return apps.Problem('Настройте набор в локальной конфигурации.')
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
            return apps.Problem('Настройте набор в локальной конфигурации.')
        urls.append(url)
    for key in programs:
        if type(key) is not str or type(app_map.get(key)) is not str or not re.fullmatch(r"[\w .+()-]{1,80}", app_map[key]):
            return apps.Problem('Настройте набор в локальной конфигурации.')
        names.append([app_map[key].lower()])
    # Use the existing bounded routine executor; explicit local mapping only.
    return routine(urls, names)

# --- закрытие программ ---
KNOWN = {"опер": "opera", "opera": "opera", "террар": "terraria", "геншин": "genshinimpact", "дискорд": "discord", "стим": "steam",
         "телеграм": "telegram", "хром": "chrome", "блокнот": "notepad", "калькулятор": "calculator",
         "опен впн": "openvpn-gui", "openvpn": "openvpn-gui", "впн": "openvpn-gui", "вмвар": "vmware-view",
         "vmware": "vmware-view", "хорайзон": "vmware-view", "horizon": "vmware-view", "дота": "dota2", "доту": "dota2",
         "майнкрафт": "javaw", "спотифай": "spotify", "ворд": "winword", "эксель": "excel", "раст": "rustclient"}
PROTECTED = {"explorer", "python", "pythonw", "jarvis", "system", "svchost", "csrss", "winlogon", "dwm", "lsass", "services", "cmd"}

def processes():
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, creationflags=0x08000000).stdout
    return {line.split('","')[0].strip('"') for line in out.decode("cp866", "replace").splitlines() if line}

def close_app(name):
    from . import chat_client
    if chat_client.app_target([name]) is not None:
        return apps.close_selected_chat()
    wanted = next((v for k, v in KNOWN.items() if k in name), None)
    variants = {wanted} if wanted else {name, translit(name), translit(name)[:-1]}
    def score(exe):
        stem = exe.lower().removesuffix(".exe")
        if stem in PROTECTED:
            return 0
        return max(1.0 if v == stem else 0.9 if len(v) > 3 and v in stem else
                   difflib.SequenceMatcher(None, v, stem).ratio() for v in variants)
    running = processes()
    found = [e for e in running if score(e) >= (0.9 if wanted else 0.75)]
    if not found:
        return apps.Problem(f"Не вижу запущенной программы «{name}».")
    exe = max(found, key=score)
    for h in apps.windows(exe.lower()):
        ctypes.windll.user32.PostMessageW(h, 0x10, 0, 0)  # сначала просим закрыться по-хорошему
    time.sleep(2.5)
    if exe in processes() and not cmd("taskkill", "/f", "/t", "/im", exe):
        return apps.Problem("Windows не даёт закрыть эту программу. Запустите JARVIS от имени администратора.")
    return True

# --- сообщения в Discord ---
def discord_send(name, message):
    result=apps.discord_message(name, message)
    if isinstance(result, apps.Problem):
        return result
    if not result:
        return apps.Problem("Не смог отправить сообщение в Дискорд. Подробности в загрузках.")
    return "Отправил в " + apps.chat_client_name() + "."

# --- проводник ---
here = None  # папка, открытая последней
EXTENSIONS = {"тхт": "txt", "ткст": "txt", "пдф": "pdf", "док": "doc", "докс": "docx", "джейпег": "jpg", "жпг": "jpg",
              "пнг": "png", "мп3": "mp3", "мп4": "mp4", "зип": "zip", "рар": "rar", "экзе": "exe"}

def places():
    h = Path.home()
    return {"рабочий стол": desktop(), "загрузки": h / "Downloads", "документы": h / "Documents",
            "картинки": h / "Pictures", "изображения": h / "Pictures", "видео": h / "Videos", "музыка": h / "Music"}

def current_folder():
    """Папка верхнего окна проводника, иначе та, что открывали голосом."""
    for h in apps.windows("explorer.exe"):
        out = shell("(New-Object -ComObject Shell.Application).Windows() | ? { $_.HWND -eq %d } | "
                    "%% { $_.Document.Folder.Self.Path }" % h)
        if isinstance(out, str) and os.path.isdir(out.splitlines()[0]):
            return Path(out.splitlines()[0])
    return here

def show_folder(path):
    global here
    here = Path(path)
    os.startfile(str(path))
    return True

def spoken(name):
    name = re.sub(r"\s*точка\s*(\w+)", lambda m: "." + EXTENSIONS.get(m[1], translit(m[1])), name)
    return name.strip(" «»\"'")

def find_items(name, folders=None, files=True, dirs=True):
    """Файлы и папки с похожим названием; лучшие первыми."""
    name = spoken(name)
    variants = {name, translit(name)}
    if folders is None:
        folders = [f for f in [current_folder()] if f] or list(places().values())
    found = []
    for folder in folders:
        try:
            for item in folder.iterdir():
                if not (files and item.is_file() or dirs and item.is_dir()):
                    continue
                names = {item.name.lower(), item.stem.lower()}
                score = max(1.0 if v == n else difflib.SequenceMatcher(None, v, n).ratio() for v in variants for n in names)
                if score >= 0.8:
                    found.append((score, item))
        except OSError:
            pass
    found.sort(key=lambda x: -x[0])
    return [i for s, i in found if s == found[0][0]] if found else []

def unsafe(path):
    """Системные папки голосом не удаляем."""
    p = path.resolve()
    home = Path.home().resolve()
    system = [Path(os.environ.get(v, "C:/Windows")).resolve() for v in ("WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")]
    return (len(p.parts) <= 2 or p == home or p in home.parents or p in [x.resolve() for x in places().values()]
            or p.name.lower() == "appdata" or any(p == s or s in p.parents for s in system))

def recycle(path):
    class Op(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p), ("func", ctypes.c_uint), ("src", ctypes.c_wchar_p), ("dst", ctypes.c_wchar_p),
                    ("flags", ctypes.c_ushort), ("aborted", ctypes.c_int), ("maps", ctypes.c_void_p), ("title", ctypes.c_wchar_p)]
    source = ctypes.create_unicode_buffer(str(path) + "\0")
    op = Op(None, 3, ctypes.cast(source, ctypes.c_wchar_p), None, 0x40 | 0x10 | 0x400 | 0x4000, 0, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.aborted

def explorer(t):
    if x := re.fullmatch(r"открой (?:мне )?(?:локальный |жесткий )?диск ([a-zа-я]+)", t):
        letter = {"с": "c", "си": "c", "цэ": "c", "це": "c", "д": "d", "дэ": "d", "ди": "d", "е": "e", "и": "e",
                  "эф": "f", "ф": "f"}.get(x[1], x[1][:1])
        root = letter.upper() + ":\\"
        return show_folder(root) if os.path.exists(root) else apps.Problem(f"Диска {letter.upper()} нет.")
    if re.fullmatch(r"открой проводник", t):
        os.startfile("explorer.exe")
        return True
    if re.fullmatch(r"(на уровень выше|на уровень вверх|папка выше|вернись в проводнике)", t):
        folder = current_folder()
        return show_folder(folder.parent) if folder else apps.Problem("Проводник не открыт.")
    if x := re.fullmatch(r"открой (папку|файл) (.+)", t):
        kind, name = x[1], x[2]
        if kind == "папку" and name in places():
            return show_folder(places()[name])
        args = dict(files=kind == "файл", dirs=kind == "папку")
        found = find_items(name, **args) or (here and find_items(name, [here], **args)) or find_items(name, [Path.home(), *places().values()], **args)
        if not found:
            return apps.Problem(f"Не нашёл «{name}».")
        if kind == "папку":
            return show_folder(found[0])
        os.startfile(str(found[0]))
        return True
    if x := re.fullmatch(r"(?:удали|сотри) (файл|папку) (.+)", t):
        found = find_items(x[2], files=x[1] == "файл", dirs=x[1] == "папку")
        if not found:
            return apps.Problem(f"Не нашёл «{x[2]}». Откройте нужную папку и повторите.")
        if len(found) > 1:
            return apps.Problem("Нашлось несколько: " + ", ".join(i.name for i in found[:4]) + ". Назовите точнее, с расширением.")
        target = found[0]
        if unsafe(target):
            return apps.Problem("Это системная или основная папка, удалять не буду.")
        return confirm(f"Удалить {target.name} из папки {target.parent.name or target.parent} в корзину?",
                       lambda: recycle(target))
    return None


def create_folder_command(t):
    """Создание папки в указанной директории, включая несколько вложенных уровней.

    Поддерживает: «создай папку Отчёты», «создай папку 2027 внутри папки Проекты»,
    «создай в загрузках папку Архив» и относительные пути вида «А\Б\В».
    """
    original_t = t.strip(" .!?,")
    s = original_t.lower().replace("ё", "е")
    # A known location is not a folder name.
    destination = r"(?:на рабочем столе|на рабочий стол|на desktop|в загрузках|в загрузки|в документах|в документы)"
    location_only = re.fullmatch(
        rf"создай (?:новую )?папку (?P<where>{destination})|"
        rf"создай (?P<before>{destination}) (?:новую )?папку", s)
    if location_only:
        where = location_only.group("where") or location_only.group("before")
        base = (Path(desktop()) if where.startswith("на ") else
                Path.home() / ("Downloads" if "загруз" in where else "Documents"))
        try:
            if not base.is_dir():
                return apps.Problem("Указанная папка назначения не найдена.")
            for number in range(1, 1001):
                name = "Новая папка" if number == 1 else f"Новая папка ({number})"
                target = base / name
                try:
                    target.mkdir(parents=False, exist_ok=False)
                except FileExistsError:
                    continue
                show_folder(target)
                return "Папка создана: " + str(target)
            return apps.Problem("Не удалось подобрать свободное имя папки.")
        except OSError:
            return apps.Problem("Не удалось создать папку в указанном месте.")
    location_first = re.fullmatch(
        rf"создай (?:новую )?папку (?P<where>{destination}) (?:с названием |с именем |под названием )?(?P<name>.+)", original_t, re.IGNORECASE)
    if location_first:
        where = location_first.group("where").lower()
        where = {"на рабочий стол": "на рабочем столе", "на desktop": "на рабочем столе",
                 "в загрузки": "в загрузках", "в документы": "в документах"}.get(where, where)
        original_t = "создай папку " + location_first.group("name") + " " + where
    patterns = [
        (r"создай (?:новую )?папку (.+?) внутри (?:папки )?(.+)", "inside"),
        (r"создай (?:новую )?папку (.+?) в (?:папке )?(.+)", "inside"),
        (r"создай (?:новую )?папку (.+?) под (?:папкой )?(.+)", "inside"),
        (r"создай в (?:папке )?(.+?) папку (.+)", "in"),
        (r"создай (?:новую )?папку (.+)", "simple"),
    ]
    match, kind = None, None
    for pattern, mode in patterns:
        # Сравниваем без учёта регистра, но забираем имена из оригинальной фразы,
        # чтобы «Новая Папка» не превращалась в «новая папка».
        match = re.fullmatch(pattern, original_t, re.IGNORECASE)
        if match:
            kind = mode
            break
    if not match:
        return None

    def clean_relative(raw):
        raw = spoken(raw).strip(" .")
        raw = raw.replace("\\", "/")
        # Не допускаем абсолютные пути, диски и выход из выбранной папки.
        if not raw or raw.startswith("/") or re.match(r"^[a-zа-я]:", raw) or ".." in raw.split("/"):
            raise ValueError("Недопустимый путь")
        parts = [part.strip() for part in raw.split("/") if part.strip() not in ("", ".")]
        if not parts or any(part in ("..", "") for part in parts):
            raise ValueError("Недопустимый путь")
        return Path(*parts)

    try:
        known = places()
        by_name = {k.lower().replace("ё", "е"): Path(v) for k, v in known.items()}
        by_name.update({"рабочем столе": Path(desktop()), "desktop": Path(desktop()),
                        "загрузках": Path.home() / "Downloads", "документах": Path.home() / "Documents"})

        if kind == "inside":
            folder_name, parent_name = match.group(1), match.group(2)
            parent_key = parent_name.strip(" «»\"'").lower().replace("ё", "е")
            if parent_key in by_name:
                base = by_name[parent_key]
            else:
                parent_path = clean_relative(parent_name)
                found = find_items(parent_name, files=False, dirs=True)
                if len(found) == 1:
                    base = found[0]
                elif len(found) > 1:
                    return apps.Problem("Нашлось несколько папок с таким названием. Уточните, в какой именно создать вложенную.")
                else:
                    base = (current_folder() or desktop()) / parent_path
            target = base / clean_relative(folder_name)
        elif kind == "in":
            base_name, folder_name = match.group(1), match.group(2)
            base_key = base_name.strip(" «»\"'").lower().replace("ё", "е")
            if base_key in by_name:
                base = by_name[base_key]
            else:
                base_path = clean_relative(base_name)
                found = find_items(base_name, files=False, dirs=True)
                if len(found) == 1:
                    base = found[0]
                elif len(found) > 1:
                    return apps.Problem("Нашлось несколько папок с таким названием. Уточните путь.")
                else:
                    base = (current_folder() or desktop()) / base_path
            target = base / clean_relative(folder_name)
        else:
            raw = match.group(1)
            # Уточнение места назначения в конце фразы.
            place = None
            for phrase, path in sorted(by_name.items(), key=lambda item: len(item[0]), reverse=True):
                suffixes = (" в " + phrase, " на " + phrase)
                normalized_raw = raw.lower().replace("ё", "е")
                suffix = next((candidate for candidate in suffixes if normalized_raw.endswith(candidate)), None)
                if suffix:
                    raw, place = raw[:-len(suffix)], path
                    break
            base = place or current_folder() or desktop()
            target = base / clean_relative(raw)

        existed = target.is_dir()
        target.mkdir(parents=True, exist_ok=True)
        show_folder(target)
        return ("Такая папка уже существует: " if existed else "Папка создана: ") + str(target)
    except (OSError, ValueError) as e:
        print("создание папки:", e)
        return apps.Problem("Не удалось создать папку. Проверьте название, вложенность и права доступа.")

# --- сериал ---
ORDINAL = {stem: i for i, stem in enumerate(
    "перв втор трет четверт пят шест седьм восьм девят десят одиннадцат двенадцат тринадцат четырнадцат пятнадцат "
    "шестнадцат семнадцат восемнадцат девятнадцат двадцат".split(), 1)}

def spoken_number(words):
    """«5», «пятую», «двадцать вторая», «пятнадцатый»."""
    total = 0
    for w in words.split():
        if w.isdigit() or re.fullmatch(r"\d+-?\w{1,3}", w):
            total += int(re.match(r"\d+", w)[0])
        elif w in UNITS:
            total += UNITS[w]
        else:
            x = re.fullmatch(r"(.+?)(ый|ий|ой|ая|ья|ую|ью|ое|ья|ей|ьей|ом|ем|ье)", w)
            total += ORDINAL.get(x[1], 0) if x else 0
    return total

def near(t, word):
    """Число рядом со словом «сезон»/«серия»: «3 сезон» или «сезон 3»."""
    num = r"((?:(?:двадцать|тридцать) )?(?:\d+(?:-\w+)?|\w+(?:ый|ий|ой|ая|ья|ую|ью|надцать|дцать)|один|два|три|четыре|пять|шесть|семь|восемь|девять|десять))"
    before, after = num + " " + word, word + r"\w* (?:номер )?" + num
    # «пятая серия» или «серия пять»: смотрим, стоит ли число перед первым из слов «сезон»/«серия»
    first = re.search(r"сезон|сери[яюи]", t)
    number_first = first and re.search(num + r" $", t[:first.start()])
    for p in ((before, after) if number_first else (after, before)):
        for x in re.finditer(p, t):
            if n := spoken_number(x[1]):
                return n

def mine(t, original, cfg):
    """Новые команды. None, если фраза не отсюда."""
    t = imperative(re.sub(r"\b(пожалуйста|сэр)\b", "", t).strip(" ,"))
    t = " ".join(t.split())

    if x := re.fullmatch(r"(?:напиши|отправь)(?: в (?:дискорде?|discord))?(?: сообщение)? (?!что )([\w.-]+),? (?:что|сообщение|текст) (.+)", t):
        name = re.sub(r"[еуюы]$", "", x[1])
        return discord_send(name, x[2][:1].upper() + x[2][1:])
    if x := re.fullmatch(r"(?:напиши|отправь) (?:в (?:дискорде?|discord)|сообщение в (?:дискорде?|discord))[:,]? (.+)", t):
        return discord_send(None, x[1][:1].upper() + x[1][1:])
    if re.fullmatch(r"((отправь|отправить)( сообщение| это)?|нажми (на )?(энтер|enter|интер|ввод))", t) and not pending:
        return discord_send(None, None)
    if re.match(r"(напиши|отправь|type|send|загугли|найди|запомни|напомни)\b", t):
        return None

    if re.search(r"папочк\w* (идет|пошел|уходит) спать", t):
        if not cmd("shutdown", "/s", "/t", "15"):
            return apps.Problem("Не смог выключить компьютер.")
        return "Спокойной ночи. Выключаю компьютер через пятнадцать секунд."
    if t == 'рабочий набор приложений':
        return configured_routine(cfg, "work_apps")
    if re.fullmatch(r"(открой|запусти|включи|вруби) (игру )?(ген[шщчж]\w*( ?импа[кх]\w*)?|genshin( impact)?)", t):
        return genshin(cfg)
    if re.fullmatch(r"(открой|запусти|включи) (приложение |программу )?(дискорда?|discord)", t):
        result=apps.discord_show()
        return result if result or isinstance(result,apps.Problem) else apps.Problem("Не смог открыть приложение Discord.")
    # «джи икс» распознаётся по-разному, поэтому после «открой опера» принимаем любой короткий хвост
    if " и " not in t and (re.fullmatch(r"(открой|запусти|вруби) (мне )?(браузер )?(опер[ауы]?|opera)([ -]+[\w.]+){0,3}", t)
                           or re.fullmatch(r"(включи )?(браузер )?" + OPERA, t)
                           or re.fullmatch(r"(опера|opera)[ -]+(gx|g x|джи[ -]?\w*)", t)):
        return opera()
    done = explorer(t)
    if done is not None:
        return done
    if x := re.fullmatch(r"(?:закрой|выключи|выруби) (?:игру |программу |приложение )?(.+)", t):
        name, explicit = x[1], t.startswith("закрой")
        other = r"(вкладк|окно|это|программу|приложение|браузер|стим|steam|себя|все|остальн)"
        if explicit and not re.match(other, name) and not re.search(r"вкладк", name):
            return close_app(name)
        if not explicit and any(k in name for k in ("террар", "геншин", "openvpn", "впн", "horizon", "vmware")):
            return close_app(name)
    return None


# ---------- дополнения ----------
video_no = 0
# Public snapshot: routines are configured locally, not hard-coded.
VIDEOS = "[...document.querySelectorAll('ytd-video-renderer a#video-title')]"

def say_number(n):
    ones = "ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split()
    if n < 20:
        return ones[n]
    tens = "двадцать тридцать сорок пятьдесят".split()[n // 10 - 2]
    return tens + (" " + ones[n % 10] if n % 10 else "")

def clock():
    now = datetime.datetime.now()
    def form(n, a, b, c):
        return c if 11 <= n % 100 <= 14 else a if n % 10 == 1 else b if 2 <= n % 10 <= 4 else c
    m = say_number(now.minute)
    m = re.sub(r"один$", "одна", re.sub(r"два$", "две", m))
    from .chat_recent import generated_response
    return generated_response("Сейчас %s %s %s %s" % (say_number(now.hour), form(now.hour, "час", "часа", "часов"),
                                   m, form(now.minute, "минута", "минуты", "минут")))

def run_program(*names):
    from . import chat_client
    if chat_client.app_target(names) is not None:
        return apps.launch(list(names))
    if apps.launch(list(names)):
        return True
    for root in (desktop(), Path(os.environ.get("PUBLIC", "")) / "Desktop"):
        for f in root.glob("*"):
            if any(n in f.stem.lower() for n in names):
                os.startfile(str(f))
                return True
    return False

def routine(urls, programs):
    failed = []
    try:
        for index, url in enumerate(urls):
            # Keep one JARVIS browser window; a multi-site routine gets tabs in it.
            browser.open_url(url, new_tab=(index > 0))
    except Exception as e:
        print("браузер:", e)
        failed.append("браузер")
    failed += [p[0] for p in programs if not run_program(*p)]
    return apps.Problem("Не смог открыть: " + ", ".join(failed)) if failed else True

def plus(t, cfg):
    global video_no, here
    # The newer YouTube controller must run before the legacy DOM-only handler below.
    # Otherwise `plus()` intercepts search/select requests first and bypasses its HTTP fallback.
    youtube_answer = youtube.handle(t, browser)
    if youtube_answer is not None:
        return youtube_answer
    if t == 'рабочий набор сайтов':
        return configured_routine(cfg, "work_sites")
    if t == "я проснулся":
        return configured_routine(cfg, "wake")
    if x := re.fullmatch(r"(?:найди|поищи)(?: мне)? (?:в|на) (?:ютубе?|youtube) (?:видео |ролики? )?(.+)", t):
        video_no = 0
        browser.open_url("https://www.youtube.com/results?search_query=" + urllib.parse.quote(x[1]))
        return True
    if x := re.fullmatch(r"(?:включи|открой|запусти) (?:(следующ\w+)|(?:(.+?) )?(?:видео|ролик)(?: номер (.+))?)(?: видео| ролик)?", t):
        n = video_no + 1 if x[1] else spoken_number(x[3] or x[2] or "")
        tab = browser.current() if n else None
        if tab and ("/results" in tab["url"] or "/watch" in tab["url"] and video_no):
            if "/watch" in tab["url"]:
                browser.js(tab, "history.back()")
                time.sleep(1.5)
            if not browser.js(tab, "(()=>{const a=%s[%d]; if(a){a.click(); return true}})()" % (VIDEOS, n - 1)):
                return apps.Problem("Не вижу видео с таким номером")
            video_no = n
            return True
    if x := re.fullmatch(r"открой (?:(файл|папку) )?(.+?) (?:из|в) (?:этой|этой же|той) папк[еи]", t):
        folder = here or current_folder()
        if not folder:
            return apps.Problem("Сначала откройте папку")
        name = spoken(x[2])
        keys = {name, translit(name)}
        found = find_items(name, [folder], files=x[1] != "папку", dirs=x[1] != "файл") or [
            i for i in folder.iterdir() if any(k in i.name.lower() for k in keys)]
        if not found:
            return apps.Problem("Не нашёл в этой папке")
        if found[0].is_dir():
            return show_folder(found[0])
        os.startfile(str(found[0]))
        return True
    return None
