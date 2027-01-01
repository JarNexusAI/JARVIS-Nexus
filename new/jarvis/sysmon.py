"""Расширенный мониторинг: память, диски, сеть, видеокарта, процессы. Без лишних библиотек."""
import collections, csv, ctypes, io, shutil, string, subprocess, threading, time

HIDDEN = 0x08000000
history = {"cpu": collections.deque(maxlen=60), "ram": collections.deque(maxlen=60)}
_HISTORY_LOCK = threading.Lock()


def history_snapshot():
    """Consistent copy for the UI renderer while the monitor thread appends samples."""
    with _HISTORY_LOCK:
        return {key: list(values) for key, values in history.items()}


def _record_history(key, value):
    with _HISTORY_LOCK:
        history[key].append(value)


class _Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
        (n, ctypes.c_ulonglong) for n in ("total", "free", "tp", "fp", "tv", "fv", "ev")]


class _Power(ctypes.Structure):
    _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("percent", ctypes.c_ubyte),
                ("saver", ctypes.c_byte), ("left", ctypes.c_ulong), ("full", ctypes.c_ulong)]


class _Interface(ctypes.Structure):  # MIB_IFROW
    _fields_ = ([("name", ctypes.c_wchar * 256)]
                + [(n, ctypes.c_uint32) for n in ("index", "type", "mtu", "speed", "addr_len")]
                + [("addr", ctypes.c_ubyte * 8)]
                + [(n, ctypes.c_uint32) for n in ("admin", "oper", "changed", "in_", "in_u", "in_n", "in_d",
                                                  "in_e", "in_x", "out", "out_u", "out_n", "out_d", "out_e",
                                                  "queue", "descr_len")]
                + [("descr", ctypes.c_char * 256)])


def size(n):
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit in ("Б", "КБ") or n >= 100 else f"{n:.1f} {unit}".replace(".", ",")
        n /= 1024
    return f"{n:.1f} ТБ".replace(".", ",")


def duration(seconds):
    minutes = int(seconds // 60)
    d, h, m = minutes // 1440, minutes // 60 % 24, minutes % 60
    return f"{d} д {h} ч" if d else f"{h} ч {m} мин" if h else f"{m} мин"


def memory():
    m = _Memory()
    m.length = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.load, m.total - m.free, m.total


def disks():
    k = ctypes.windll.kernel32
    mask = k.GetLogicalDrives()
    found = []
    for i, letter in enumerate(string.ascii_uppercase):
        root = letter + ":\\"
        if mask >> i & 1 and k.GetDriveTypeW(root) == 3:  # только несъёмные
            try:
                u = shutil.disk_usage(root)
                found.append((letter + ":", u.used, u.total))
            except OSError:
                pass
    return found


def net_counters():
    """{адаптер: (принято, отправлено)}; копии одного адаптера от фильтров Windows не суммируются."""
    api = ctypes.windll.iphlpapi
    api.GetIfTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong), ctypes.c_int]
    api.GetIfTable.restype = ctypes.c_ulong
    need = ctypes.c_ulong(0)
    api.GetIfTable(None, ctypes.byref(need), False)
    buf = ctypes.create_string_buffer(need.value + 4096)
    need = ctypes.c_ulong(len(buf))
    if api.GetIfTable(buf, ctypes.byref(need), False):
        return {}
    count = ctypes.c_uint32.from_buffer(buf).value
    rows = (_Interface * count).from_buffer(buf, 4)
    found = {}
    for r in rows:
        if r.type != 24 and (r.in_ or r.out):  # 24 — внутренняя петля
            key = bytes(r.addr[:r.addr_len]) or r.index
            found[key] = max(found.get(key, (0, 0)), (r.in_, r.out))
    return found


def net_speed(before, after, seconds):
    down = up = 0
    for key, (i, o) in after.items():
        if key in before:  # счётчики 32-битные и переполняются
            down += (i - before[key][0]) % 2**32
            up += (o - before[key][1]) % 2**32
    return down / seconds, up / seconds


def gpu():
    out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu,memory.used,memory.total",
                          "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5,
                         creationflags=HIDDEN).stdout
    temp, load, used, total = (int(float(x)) for x in out.splitlines()[0].split(","))
    return {"temp": temp, "load": load, "used": used * 2**20, "total": total * 2**20}


def parse_tasks(text, top=3):
    """Из вывода tasklist: число процессов и самые прожорливые по памяти (по имени программы)."""
    total, used = 0, collections.Counter()
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 5:
            continue
        total += 1
        digits = "".join(c for c in row[4] if c.isdigit())
        if digits:
            used[row[0].removesuffix(".exe")] += int(digits) * 1024
    return total, used.most_common(top)


def processes():
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, creationflags=HIDDEN, timeout=5).stdout
    return parse_tasks(out.decode("cp866", "replace"))


def run(system, interval=3.0):
    """Фоновый поток: складывает свежие значения в словарь system."""
    def times():
        t = [ctypes.c_ulonglong() for _ in range(3)]
        ctypes.windll.kernel32.GetSystemTimes(*map(ctypes.byref, t))
        return [v.value for v in t]

    def safe(key, func):
        try:
            system[key] = func()
            return True
        except Exception as exc:
            print("мониторинг", key, exc)
            return False

    previous, network, tick, has_gpu = None, None, 0, True
    while True:
        try:
            now = times()
            if previous:
                idle, kernel, user = (a - b for a, b in zip(now, previous))
                system["cpu"] = round(100 * (1 - idle / max(1, kernel + user)))
                _record_history("cpu", system["cpu"])
            previous = now
            system["ram"], system["ram_used"], system["ram_total"] = memory()
            _record_history("ram", system["ram"])
            stamp, counters = time.time(), net_counters()
            if network:
                system["net"] = net_speed(network[1], counters, max(.1, stamp - network[0]))
            network = stamp, counters
            system["uptime"] = ctypes.windll.kernel32.GetTickCount64() / 1000
            # Monotonic sample stamp lets the UI redraw telemetry only when new
            # values arrive, instead of rebuilding expensive panels every frame.
            system["sampled_at"] = time.monotonic()
        except Exception as exc:
            print("мониторинг:", exc)
        # Slower, staggered secondary probes reduce background CPU/disk wakeups.
        # UI graphs still refresh from the core CPU/RAM/network sampling each cycle.
        if tick % 20 == 0:
            safe("disks", disks)
        if tick % 10 == 0:
            safe("tasks", processes)
        if has_gpu and tick % 17 == 0:
            has_gpu = safe("gpu_info", gpu)
            system["gpu"] = system["gpu_info"]["temp"] if has_gpu else None
        tick += 1
        time.sleep(interval)
