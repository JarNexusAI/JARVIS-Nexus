"""One explicit synthetic action; no caller-provided target, paths, HWNDs or keys."""
import base64
import hashlib
import queue
import re
import subprocess
import threading
import time
from pathlib import Path

from . import desktop_fixture_launcher as host
from . import task_cancel

PIN = "baf6ec0dedbe24e6cc6f4c50ef7315c257222c4f86675e6204ff1eb41e85ed01"
LABELS = {
    "activate": "Активировать окно и выбрать поле",
    "click": "Нажать «Проверить»",
    "scroll": "Прокрутить список на три строки",
    "type": "Ввести пример текста",
    "select": "Выделить пример (Ctrl+A)",
    "minimize": "Свернуть окно",
    "maximize": "Развернуть окно",
}


def valid(verb, value):
    if type(verb) is not str or type(value) is not str or verb not in LABELS:
        return False
    if verb == "type":
        return bool(value.strip() and re.fullmatch(r"[а-яА-ЯёЁa-zA-Z0-9 .,!?-]{1,48}", value))
    return not value


def _binary(lease):
    folder = Path(__file__).absolute().parent.parent / "assets" / "desktop_actions"
    host._fixed_drive(folder)
    host._directory(folder)
    path = folder / "JarvisOwnedActions.exe"
    stream = host._open_lease(path)
    lease.streams.append(stream)
    if hashlib.sha256(stream.read(host.MAX_FILE + 1)).hexdigest() != PIN:
        raise host._Unavailable()
    return path


def _spawn(path):
    root = host._system_root()
    env = {"SystemRoot":root, "WINDIR":root, "PATH":str(Path(root)/"System32")}
    return subprocess.Popen([str(path)], cwd=path.parent, env=env, shell=False, bufsize=0,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=0x08000000)


def _target(line, pid):
    match = re.fullmatch(rb"READY (\d{1,10}) (\d{1,19}) (-?\d{1,6}) (-?\d{1,6}) (\d{1,5}) (\d{1,5})\r?\n", line)
    if not match:
        return None
    owner, handle, x, y, w, h = map(int, match.groups())
    if owner != pid or not handle or not (12 <= w <= 8192 and 12 <= h <= 4096):
        return None
    return x, y, w, h


def _receive(pipe, messages):
    try:
        for _ in range(2):
            line = pipe.readline(128)
            messages.put_nowait(line)
            if not line:
                return
    except Exception:
        messages.put_nowait(b"")


def _run_action(controller, turn):
    lease = runner = job = proc = reader = None
    attempted = attached = sent = False
    status = "unavailable"
    deadline = time.monotonic() + 40
    try:
        if turn.cancel.is_set() or not valid(*turn.request):
            return
        lease = host._bundle()
        path = _binary(lease)
        runner = host._runner(lease)
        job = runner._OwnedJob()
        if turn.cancel.is_set():
            return
        attempted = True
        proc = _spawn(path)
        attached = job.attach(proc) is True
        status = "refused"
        if not attached or turn.cancel.is_set():
            return
        verb, value = turn.request
        packet = b"OWNED1 " + verb.encode("ascii") + b" " + base64.b64encode(value.encode("utf8")) + b"\n"
        if proc.stdin.write(packet) != len(packet):
            return
        controller._set_state(turn, "awaiting_user")
        messages = queue.Queue(2)
        reader = threading.Thread(target=_receive, args=(proc.stdout, messages), daemon=True)
        reader.start()
        while not turn.cancel.is_set():
            if time.monotonic() >= deadline:
                status = "timeout_unconfirmed"
                return
            try:
                target = _target(messages.get(timeout=.04), proc.pid)
                break
            except queue.Empty:
                continue
        else:
            return
        if not target:
            return
        with task_cancel.DesktopInterruption(turn.cancel, expected=turn.serial) as guard:
            if not guard.active or turn.cancel.is_set() or proc.poll() is not None:
                return
            with controller._lock:
                if controller._turn is not turn or turn.cancel.is_set():
                    return
                turn.target = target if verb not in ("minimize","maximize") else None
                controller._state = "executing"
            # A brief, cancellable cue before the single action. The child checks
            # foreground, last physical input, ownership and bounds again after GO.
            if turn.cancel.wait(.55):
                return
            with controller._lock:
                if (controller._turn is not turn or turn.cancel.is_set() or not guard.active
                        or not task_cancel.current(turn.serial) or proc.poll() is not None):
                    return
                status = "unconfirmed"
                sent = True
                if proc.stdin.write(b"GO\n") != 3:
                    return
            deadline = time.monotonic() + 3
            while proc.poll() is None:
                if time.monotonic() >= deadline:
                    status = "timeout_unconfirmed"
                    return
                if turn.cancel.wait(.02):
                    return
            reader.join(.3)
            if (not reader.is_alive() and proc.returncode == 0 and
                    messages.get_nowait() in (b"VERIFIED\r\n", b"VERIFIED\n")):
                # A child exit/receipt can become ready concurrently with STOP.
                # Accept verified evidence only while this exact turn is still
                # admitted; a later STOP cannot imply the sent action was undone.
                with controller._lock:
                    if (controller._turn is turn and not turn.cancel.is_set()
                            and guard.active and task_cancel.current(turn.serial)):
                        status = "confirmed"
                    else:
                        status = "stopped_unconfirmed"
            elif proc.returncode == 2:
                status = "refused"
    except Exception:
        if sent:
            status = "unconfirmed"
    finally:
        clean = controller._cleanup(runner, job, proc, attached,
                                    proc is not None and (not attached or proc.poll() is None), attempted)
        if reader is not None and reader.ident is not None:
            reader.join(.5)
            clean = clean and not reader.is_alive()
        if clean and proc is not None:
            proc.stdout.close()
        if clean and lease is not None:
            clean = lease.close()
        if not clean:
            controller._finish(turn, "cleanup_unconfirmed", (job, proc, reader, lease))
        else:
            controller._finish(turn, status, go_sent=sent)


def run(controller, turn):
    with task_cancel.bind(turn.cancel, expected=turn.serial):
        _run_action(controller, turn)
