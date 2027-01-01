"""Staged RustCord 0.4.63 local self-state controller, no account API.

Source: VRonGitHub/RustCord tag v0.4.63, apps/rustcord/src/{features,
voice_call,keybinds,paths}.rs. Read local booleans only. No file writes.
"""
from dataclasses import dataclass
from pathlib import Path
import json, os, stat, time, threading

_LOCK=threading.Lock()
class Unverified(RuntimeError):
    pass

@dataclass(frozen=True)
class Snapshot:
    muted: bool
    deafened: bool
    binding_safe: bool
    identity: tuple

def _statkey(s):
    return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
def _pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise Unverified("duplicate JSON keys")
        result[key]=value
    return result
def _read(path):
    # Exact known files, tiny bounded read, reject junction or symlink at leaf.
    before=path.lstat()
    if not stat.S_ISREG(before.st_mode) or getattr(before,"st_file_attributes",0)&0x400 or before.st_size>65536:
        raise Unverified("unsafe prefs file")
    with path.open("rb") as handle:
        if _statkey(os.fstat(handle.fileno()))!=_statkey(before):
            raise Unverified("prefs replaced")
        raw=handle.read(65537)
        if len(raw)!=before.st_size or _statkey(os.fstat(handle.fileno()))!=_statkey(before):
            raise Unverified("prefs changing")
    if _statkey(path.lstat())!=_statkey(before):
        raise Unverified("prefs replaced")
    obj=json.loads(raw,object_pairs_hook=_pairs)
    if not isinstance(obj,dict):
        raise Unverified("invalid prefs")
    return obj,_statkey(before)

def read_state(base=None):
    if base is None:
        appdata=os.environ.get("APPDATA")
        if not appdata: raise Unverified("APPDATA missing")
        base=Path(appdata)/"RustCord"/"RustCord"/"config"
    prefs,pid=_read(base/"prefs.json")
    a,b=prefs.get("self_mute"),prefs.get("self_deaf")
    if type(a) is not bool or type(b) is not bool:
        raise Unverified("voice flags missing")
    # Built-in combinations can be overridden. Decline any custom combination
    # until exact conflict detection is implemented, not merely a guessed Ctrl+M.
    overrides=prefs.get("keybinds",{})
    safe=type(overrides) is dict and not overrides
    try:
        voice,vid=_read(base/"voice.json")
    except FileNotFoundError:
        voice,vid={},None # tagged source defaults all custom keys to zero
    # The exact Windows Ctrl+Shift+M and D global keybinds may match
    # RustCord's own built-ins. Any *other* custom assignment fails closed.
    for stem,expected in (("toggle_mute",0x4D),("toggle_deafen",0x44),
                          ("toggle_screen_share",0),("toggle_streamer_mode",0),
                          ("push_to_mute",0),("push_to_talk",0)):
        key,mods=voice.get(stem+"_key",0),voice.get(stem+"_mods",0)
        safe=safe and type(key) is int and type(mods) is int and (
            (key==0 and mods==0) or (expected!=0 and key==expected and mods==6))
    # No data from these documents is returned beyond local voice flags and
    # binding safety; account identity, settings, chat etc are never logged.
    return Snapshot(a,b,safe,(pid,vid))

def set_state(apps,kind,desired,read=read_state,sleep=time.sleep,clock=time.monotonic,*,snapshot=None):
    """One existing guarded native toggle, local state only, no automatic retry.

    Window/process pin and STOP are rechecked at every I/O boundary. The final
    user32 hotkey is still an external side effect; a concurrent STOP cannot
    retroactively revoke an already dispatched input.
    """
    import math
    from . import task_cancel
    from .verified_context import NativeBackend, WindowIdentity
    if snapshot is None:
        snapshot=NativeBackend().snapshot
    def fail(message):
        return apps.Problem("RustCord: "+message)
    generation=task_cancel.generation()
    sent=False
    focus_attempted=False
    def cancelled():
        return not task_cancel.admitted() or not task_cancel.current(generation)
    def stop_result():
        if sent:
            return fail("Команда остановлена после возможной отправки сочетания. Состояние не подтверждено; повторно не отправлял.")
        if focus_attempted:
            return fail("Команда остановлена до отправки сочетания. Окно могло быть активировано.")
        return fail("Команда остановлена до отправки сочетания. Ничего не отправлял.")
    if kind not in ("mute","deafen") or (desired is not None and type(desired) is not bool):
        return fail("неизвестная команда микрофона.")
    if cancelled():return stop_result()
    if not _LOCK.acquire(blocking=False):
        return fail("уже выполняется другая голосовая команда.")
    try:
        if cancelled():return stop_result()
        exe="rustcord.exe"
        h=apps._chat_window("rustcord",False)
        if cancelled():return stop_result()
        pid=apps._chat_pid(h) if h else 0
        if cancelled():return stop_result()
        pin=snapshot(h) if h and pid else None
        if cancelled():return stop_result()
        def valid_pin(value):
            return (type(value) is WindowIdentity and value.hwnd==h and value.pid==pid
                    and type(pid) is int and pid>0 and type(h) is int and h>0
                    and type(value.birth) in (int,float) and math.isfinite(value.birth) and value.birth>0
                    and value.exe in ("rustcord.exe","rustcord.old")
                    and type(value.window_class) is str and bool(value.window_class))
        def bound(focused=False):
            if cancelled() or not valid_pin(pin):return False
            hs=apps.windows(exe)
            if cancelled():return False
            if (type(hs) not in (tuple,list) or h not in hs or len(set(hs))!=len(hs)
                    or any(type(w) is not int or w<=0 for w in hs)):return False
            for w in hs:
                if cancelled() or apps._chat_pid(w)!=pid:return False
            if cancelled():return False
            fresh=snapshot(h)
            if cancelled() or fresh!=pin:return False
            return not focused or apps.U.GetForegroundWindow()==h
        if not bound():
            if cancelled():return stop_result()
            # Diagnose an already refused command read-only; never rebind it.
            diagnose=getattr(apps,"rustcord_window_problem",None)
            if callable(diagnose):
                try:reason=diagnose()
                except (OSError,RuntimeError,ValueError,TypeError):reason=None
                if cancelled():return stop_result()
                if type(reason) is str and reason:return fail(reason)
            return fail("Открытое окно RustCord не найдено или не подтверждены процесс и его экземпляр.")
        reason=apps._rustcord_process_guard(pid)
        if cancelled():return stop_result()
        if reason:return fail(reason)
        initial=read()
        if cancelled():return stop_result()
        sleep(.06)
        if cancelled():return stop_result()
        current=read()
        if cancelled():return stop_result()
        if initial!=current or not bound():
            if cancelled():return stop_result()
            return fail("Состояние или экземпляр окна меняется, повтори команду.")
        target=lambda value:(value.muted or value.deafened) if kind=="mute" else value.deafened
        if desired is None:
            desired=not target(initial)
        if target(initial)==desired:
            reason=apps._rustcord_process_guard(pid)
            if cancelled():return stop_result()
            if reason:return fail(reason)
            current=read()
            if cancelled():return stop_result()
            if initial!=current or not bound():
                if cancelled():return stop_result()
                return fail("Состояние или экземпляр окна RustCord изменились; состояние не подтверждено.")
            if cancelled():return stop_result()
            return "RustCord: локальное состояние уже соответствует команде. Ограничения сервера не изменялись."
        # In v0.4.63 toggling mic while deafened enables BOTH mic and headphones.
        if kind=="mute" and initial.deafened:
            return fail("Сначала включи звук в наушниках, потом микрофон.")
        if not initial.binding_safe:
            return fail("Проверь настройки горячих клавиш RustCord: обнаружена нестандартная или конфликтующая комбинация.")
        reason=apps._rustcord_process_guard(pid,True)
        if cancelled():return stop_result()
        if reason:return fail(reason)
        if not bound():
            if cancelled():return stop_result()
            return fail("Экземпляр окна RustCord изменился; сочетание не отправлялось.")
        if cancelled():return stop_result()
        focus_attempted=True
        focused=apps._chat_focus(h,exe,pid)
        if cancelled():return stop_result()
        if not focused or not bound(True):
            if cancelled():return stop_result()
            return fail("Не удалось подтвердить активное окно и его экземпляр.")
        current=read()
        if cancelled():return stop_result()
        if initial!=current or not bound(True):
            if cancelled():return stop_result()
            return fail("Состояние или активное окно изменились, команда отменена.")
        reason=apps._rustcord_process_guard(pid,True)
        if cancelled():return stop_result()
        if reason:return fail(reason)
        current=read()
        if cancelled():return stop_result()
        if initial!=current or not bound(True):
            if cancelled():return stop_result()
            return fail("Состояние или активное окно изменились, команда отменена.")
        # Narrow last pre-dispatch check. A concurrent STOP after this check
        # may race the external call; it must never become a success or retry.
        if cancelled():return stop_result()
        sent=True
        apps.press(0x11,0x10,0x4D if kind=="mute" else 0x44)
        if cancelled():return stop_result()
        deadline=clock()+2.5
        for _ in range(25):
            sleep(.10)
            if cancelled():return stop_result()
            if not bound():
                if cancelled():return stop_result()
                return fail("Окно изменилось после команды; состояние не подтверждено.")
            try: current=read()
            except (OSError,ValueError,Unverified):
                if cancelled():return stop_result()
                continue
            if cancelled():return stop_result()
            other_same=(current.deafened==initial.deafened if kind=="mute" else current.muted==initial.muted)
            if target(current)==desired and other_same and current.identity[0]!=initial.identity[0]:
                sleep(.07)
                if cancelled():return stop_result()
                stable=read()
                if cancelled():return stop_result()
                if current==stable and bound():
                    reason=apps._rustcord_process_guard(pid)
                    if cancelled():return stop_result()
                    if reason or not bound():
                        if cancelled():return stop_result()
                        return fail("После команды изменились процесс или экземпляр окна RustCord; состояние не подтверждено.")
                    if cancelled():return stop_result()
                    return "RustCord: локальное состояние подтверждено. Ограничения сервера не изменялись."
                if cancelled():return stop_result()
                return fail("Состояние снова изменилось, повтори команду.")
            if clock()>=deadline: break
        return fail("Комбинация отправлена один раз, но новое состояние не подтверждено.")
    except Exception:
        if cancelled():return stop_result()
        if sent:return fail("Сочетание могло быть отправлено; состояние не подтверждено. Повторно не отправлял.")
        return fail("Не удалось подтвердить локальное состояние микрофона и наушников.")
    finally:
        _LOCK.release()
