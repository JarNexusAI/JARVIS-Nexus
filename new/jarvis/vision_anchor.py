"""One named read-only UIA cue. No general screen query or executable target."""
import ctypes as C
from ctypes import wintypes as W
import json, math, subprocess, sys, threading, time
from pathlib import Path
from dataclasses import asdict

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from jarvis import vision_reader as v,notepad_anchor as np,vision_activity as activity
else:
    from . import vision_reader as v,notepad_anchor as np,vision_activity as activity

require = v.require
clock = time.monotonic
ALLOWED = {"calculator": ("Плюс", "Plus", "Равно", "Equals", "Очистить", "Clear"),
           "paint": ("Справка", "Help"), "fixture": ("Образец A",),
           "notepad_items": tuple(np.MENU_CAPTIONS)}
AGE = .20


class Probe:
    """Reuse the reader's bounded walk; never export the surrounding tree."""
    def __init__(self, api, caption):
        self.api, self.caption, self.match = api, caption, None

    def __getattr__(self, name):
        return getattr(self.api, name)

    def property(self, el, key):
        value = self.api.property(el, key)
        # scan requests Name only after checking button, PID, password and state.
        if key == 30005 and value == self.caption:
            require(self.match is None, "ambiguous")
            self.match = el
        return value


def sample(pin, caption, api, native):
    require(caption in ALLOWED[pin.app], "unsupported")
    probe = Probe(api, caption)
    root, tree, _ = v.scan(pin, probe, native)
    el = probe.match
    require(el is not None and native.quick(pin), "stale")
    rows = [d for d in tree if len(d) == 6 and d[1] == 50000 and d[4] == caption]
    require(len(rows) == 1, "ambiguous")
    _, _, hwnd, rid, _, _ = rows[0]
    for key, expected in ((v.u.PID, pin.pid), (v.u.IS_PASSWORD, False),
                          (v.u.CONTROL, 50000), (v.u.IS_OFFSCREEN, False),
                          (30010, True), (v.u.NATIVE_HWND, hwnd), (30005, caption)):
        require(native.quick(pin), "stale")
        value = api.property(el, key)
        require(type(value) is type(expected) and value == expected, "stale")
    require(tuple(el.GetRuntimeId()) == rid, "stale")
    rect = el.CurrentBoundingRectangle
    box = (rect.left, rect.top, rect.right, rect.bottom)
    require(valid(box) and native.quick(pin), "stale")
    return root, el, (tree, rid, hwnd, box)


def valid(b):
    return (len(b) == 4 and all(type(i) is int and abs(i) <= 1000000 for i in b)
            and 0 < b[2]-b[0] <= 16384 and 0 < b[3]-b[1] <= 16384)


def contains(outer, inner):
    return (outer[0] <= inner[0] and outer[1] <= inner[1]
            and outer[2] >= inner[2] and outer[3] >= inner[3])


def convert(box, monitor, logical, scale):
    require(valid(box) and valid(monitor) and contains(monitor, box))
    x, y, w, h = logical
    require(math.isfinite(scale) and 0.5 <= scale <= 8)
    require((x, y) == monitor[:2] and abs(w*scale-(monitor[2]-x)) <= scale/2
            and abs(h*scale-(monitor[3]-y)) <= scale/2)
    left, top = math.floor((box[0]-x)/scale), math.floor((box[1]-y)/scale)
    right, bottom = math.ceil((box[2]-x)/scale), math.ceil((box[3]-y)/scale)
    require(right <= w and bottom <= h)
    return x+left, y+top, right-left, bottom-top


class Monitor(C.Structure):
    _fields_ = [('size', W.DWORD), ('bounds', W.RECT), ('work', W.RECT),
                ('flags', W.DWORD), ('device', W.WCHAR*32)]


def bounds(rect):
    return rect.left, rect.top, rect.right, rect.bottom


def exact_screen(screens, device):
    matches = [s for s in screens if s.name().casefold() == device.casefold()]
    require(device and len(matches) == 1)
    screen = matches[0]
    scale = float(screen.devicePixelRatio())
    require(all(float(s.devicePixelRatio()) == scale for s in screens))
    return screen, scale


def geometry(pin, child, box, screens, token, stamp, *, expected_root=None, expected_dpi=None):
    from .qt_screen_annotation import Anchor
    n = v.u.NativeCalculator()
    require(n.quick(pin) and valid(box))
    native_menu=pin.app=="notepad_items"
    if native_menu:
        require(child==0 and valid(expected_root or ()) and type(expected_dpi) is int)
        np.require_pmv2(n)
    else:require(expected_root is None and expected_dpi is None)
    def fn(name, ret, *args):
        f = getattr(n.u, name)
        f.restype, f.argtypes = ret, args
        return f
    ctx = fn("GetThreadDpiAwarenessContext", W.HANDLE)()
    require(fn("GetAwarenessFromDpiAwarenessContext", C.c_int, W.HANDLE)(ctx) == 2)
    get_rect = fn("GetWindowRect", W.BOOL, W.HWND, C.POINTER(W.RECT))
    rect = W.RECT()
    require(get_rect(pin.hwnd, C.byref(rect)))
    win = bounds(rect)
    require(valid(win) and contains(win, box))
    if native_menu:require(win==expected_root)
    if child:
        require(n.control_state(pin, child) == "visible" and n.enabled(child))
        require(get_rect(child, C.byref(rect)) and bounds(rect) == box)
    hit = fn("WindowFromPoint", W.HWND, W.POINT)
    for x in (box[0]+1, (box[0]+box[2])//2, box[2]-2):
        for y in (box[1]+1, (box[1]+box[3])//2, box[3]-2):
            require(hit(W.POINT(x, y)) == (child or pin.hwnd))
    mid = fn("MonitorFromWindow", W.HANDLE, W.HWND, W.DWORD)(pin.hwnd, 0)
    info = Monitor()
    info.size = C.sizeof(info)
    require(mid and fn("GetMonitorInfoW", W.BOOL, W.HANDLE, C.POINTER(Monitor))(mid, C.byref(info)))
    screen, scale = exact_screen(screens, info.device)
    dpi=fn("GetDpiForWindow", W.UINT, W.HWND)(pin.hwnd)
    require(dpi==96*scale)
    if native_menu:require(dpi==expected_dpi)
    logical = screen.geometry().getRect()
    def logical_box(b):
        return convert(b, bounds(info.bounds), logical, scale)
    work = logical_box(bounds(info.work))
    require(work == screen.availableGeometry().getRect() and n.quick(pin))
    if native_menu:
        require(get_rect(pin.hwnd,C.byref(rect)) and bounds(rect)==expected_root)
        require(fn("GetDpiForWindow", W.UINT, W.HWND)(pin.hwnd)==expected_dpi and n.quick(pin))
        np.require_pmv2(n)
    require(0 <= clock()-stamp <= AGE)
    return Anchor(token, screen, logical_box(box), logical_box(win), logical, work, scale, stamp)


def stable(api, previous, current):
    require(api.same(previous[0], current[0]) and api.same(previous[1], current[1])
            and previous[2] == current[2], "unstable")


def worker():
    raw = sys.stdin.buffer.readline(1025)
    require(raw.endswith(b"\n") and len(raw) <= 1024)
    params, caption = json.loads(raw)
    pin = v.Pin(**params)
    v.verify(pin)
    if pin.app=="notepad_items":
        np.stream(pin,caption,emit=lambda line:print(line,end="",flush=True))
        return
    n = v.u.NativeCalculator()
    with v.u.ComRoleUIA() as api:
        first = sample(pin, caption, api, n)
        end = clock()+2.5
        for attempt in range(25):
            if clock() >= end:
                return
            stamp = clock()
            v.verify(pin)
            current = sample(pin, caption, api, n)
            stable(api, first, current)
            v.verify(pin)
            _, _, child, box = current[2]
            require(clock()-stamp <= AGE)
            if attempt:  # only issue after two stable samples and a fresh verification
                print(json.dumps([stamp, child, box]), flush=True)
            time.sleep(.09)


class Binding:
    """GUI: construct on selection, confirm, then start after focus returns.
    GUI polls present() until a ticket or done. Always cancel on selection change.
    """
    def __init__(self, app, hwnd, pid, caption):
        require(type(caption) is str and caption in ALLOWED.get(app, ()), "unsupported")
        self._gen = v.task_cancel.generation()
        self._pin = v.pin_now(app, hwnd, pid)
        self._caption = caption
        self._stop = threading.Event()
        self._expires = clock()+30
        self._token = object()
        self._latest = self._ticket = self._controller = None
        self._phase = "new"
        self._activity = None
        self._activity_reason = None

    @property
    def activity_reason(self):
        return self._activity_reason

    @property
    def done(self):
        if self._stop.is_set() or not v.task_cancel.current(self._gen) or clock() >= self._expires:
            return True
        fence=self._activity
        if fence is not None:
            problem=fence.problem()
            if problem is not None:
                self._activity_reason=problem
                self._stop.set()
                return True
        return False

    def cancel(self):
        self._stop.set()
        if self._activity is not None:self._activity.close()
        if self._ticket is not None:
            try:self._controller.revoke(self._ticket)
            except Exception:pass # guard sees STOP; cleanup must still run

    def confirm(self, parent):
        from PySide6.QtWidgets import QMessageBox
        from PySide6.QtCore import QTimer
        require(self._phase == "new" and not self.done)
        self._phase = "asking"
        p = self._pin
        box = QMessageBox(parent)
        box.setWindowTitle("JARVIS · Подсветить одну кнопку")
        box.setText(f"{v.APPS[p.app]} · PID {p.pid} · окно {p.hwnd:X}\n"
                    f"Проверить и подсветить «{self._caption}» до двух секунд без нажатия? "
                    "После разрешения вернитесь к выбранному окну.")
        yes = box.addButton("Разрешить", QMessageBox.AcceptRole)
        no = box.addButton("Отмена", QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        timer = QTimer(box)
        timer.timeout.connect(lambda: box.reject() if self.done else None)
        timer.start(50)
        try:
            box.exec()
        finally:
            timer.stop()
        if box.clickedButton() is not yes or self.done:
            self.cancel()
            return False
        self._phase = "ready"
        self._expires = min(self._expires, clock()+10)
        return True

    def start(self):
        require(self._phase == "ready" and not self.done)
        try:
            v.verify(self._pin)
            require(not self.done)
            self._activity=activity.ActivityFence.begin()
            v.verify(self._pin)
            require(not self.done)
            self._phase = "running"
            threading.Thread(target=self._run, daemon=True).start()
        except Exception as exc:
            if v.status(exc)=="activity_unavailable":self._activity_reason="activity_unavailable"
            self.cancel()
            raise

    def _receive(self, proc):
        try:
            for _ in range(25):
                line = proc.stdout.readline(193)
                require(line.endswith(b"\n") and len(line) <= 192 and not self.done)
                previous = self._latest
                if self._pin.app=="notepad_items":
                    current=np.decode_packet(line,self._caption,previous=previous)
                else:
                    stamp, child, rect = json.loads(line)
                    require(type(stamp) is float and 0 <= clock()-stamp <= AGE)
                    require(type(child) is int and 0 <= child < 2**32 and valid(rect))
                    current = (stamp, child, tuple(rect))
                    require(previous is None or (previous[1:] == current[1:] and
                            0 < stamp-previous[0] <= AGE))
                self._latest = current
        except Exception:
            pass
        finally:self.cancel()

    def _run(self):
        if not v._gate.acquire(False):
            self.cancel()
            return
        lease = runner = job = proc = reader = None
        attempted = attached = False
        try:
            with v.task_cancel.bind(self._stop, self._gen):
                require(self._activity is not None and not self.done and not v._blocked.is_set())
                lease = v.host._bundle()
                runner = v.host._runner(lease)
                job = runner._OwnedJob()
                root = v.host._system_root()
                exe = v.host._python_host()
                require(not self.done)
                attempted = True
                proc = subprocess.Popen([str(exe), "-I", "-B", str(Path(__file__).resolve())],
                    cwd=Path(__file__).parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, bufsize=0, creationflags=subprocess.CREATE_NO_WINDOW,
                    env={"SystemRoot":root, "WINDIR":root, "PATH":str(Path(root)/"System32")})
                attached = job.attach(proc) is True
                require(attached and not self.done)
                v.verify(self._pin)
                msg = json.dumps([asdict(self._pin), self._caption]).encode("ascii")+b"\n"
                require(not self.done and len(msg) <= 1024 and proc.stdin.write(msg) == len(msg))
                proc.stdin.close()
                reader = threading.Thread(target=self._receive, args=(proc,), daemon=True)
                reader.start()
                deadline = clock()+5
                n = v.u.NativeCalculator()
                while not self.done and clock() < deadline and proc.poll() is None:
                    require(n.quick(self._pin))
                    latest = self._latest
                    require(latest is None or clock()-latest[0] <= AGE)
                    self._stop.wait(.03)
        except Exception:
            pass
        finally:
            self.cancel()
            try:
                clean = v.host.DesktopFixtureLauncher()._cleanup(
                    runner, job, proc, attached, proc is not None and proc.poll() is None, attempted)
                if reader is not None:
                    reader.join(.4)
                    clean = clean and not reader.is_alive()
                if proc is not None:
                    proc.stdout.close()
                if lease is not None:
                    clean = lease.close() and clean
                if not clean:
                    v._blocked.set()
            except Exception:
                v._blocked.set()
            finally:
                v._gate.release()

    def _guard(self):
        from PySide6.QtGui import QGuiApplication
        try:
            require(not self.done)
            latest=self._latest
            if self._pin.app=="notepad_items":
                stamp,child,box,win,dpi=latest
                require(child==0 and 0<=clock()-stamp<=AGE)
                anchor=geometry(self._pin,child,box,QGuiApplication.screens(),self._token,stamp,expected_root=win,expected_dpi=dpi)
            else:
                stamp, child, box = latest
                require(0 <= clock()-stamp <= AGE)
                anchor = geometry(self._pin, child, box, QGuiApplication.screens(), self._token, stamp)
            require(not self.done)
            return anchor
        except Exception:
            self._stop.set()
            return None

    def present(self, controller):
        if self.done or self._phase != "running" or self._latest is None:
            return False
        self._phase = "issued"
        self._controller = controller
        try:
            v.verify(self._pin)
        except Exception:
            self.cancel()
            return False
        anchor = self._guard()
        if anchor is not None:
            self._ticket = controller.present(anchor, explicit=True, guard=self._guard,
                                              generation=self._gen, ttl=2.)
        if self._ticket is None or self.done:
            self.cancel()
            return False
        return True


if __name__ == "__main__":
    try:
        worker()
    except Exception:
        sys.exit(1)

