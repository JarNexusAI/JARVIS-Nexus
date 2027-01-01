"""Fail-closed capability contract for actual playback-time reminders.

Only the explicit typed desktop YouTube telemetry endpoint is supported.
Do not activate a timer via wall time or existing point-in-time media probes.
No browser connection, polling, persistence or speech is started at import.
"""
from __future__ import annotations
from dataclasses import dataclass
import math
import re
from .reminder_command import command_body,_duration,_negative_time,normalize

_TOKEN=re.compile(r"[A-Za-z0-9_-]{16,128}")
_TRIGGER=re.compile(r"\b(?:времен[ия] просмотра|(?:активного )?просмотра|просматривания)\b",re.I)
_TIME=re.compile(r"(?<!\w)(?:через|спустя) (.+?) (?:активного )?(?:времени )?просмотра\b",re.I)
_TIME_TAIL=re.compile(r"(?:секунд\w*|минут\w*|час\w*|полчаса|день|дня|дней)$",re.I)
MAX_VIEW_SECONDS=2*3600
MAX_SAMPLE_GAP=12.

def _outside_quotes(text):
    chars=[];closing=None
    for ch in text:
        if closing:
            chars.append(" ")
            if ch==closing:closing=None
        elif ch in ('"',"«","<","'"):
            closing={'"':'"',"«":"»","<":">","'":"'"}[ch];chars.append(" ")
        else:chars.append(ch)
    return "".join(chars)

def is_request(text):
    if type(text) is str and normalize(text) in ("покажи напоминание просмотра","отмени напоминание просмотра","возобнови напоминание просмотра на текущем видео"):return True
    if type(text) is not str:return False
    body=command_body(text)
    if body is None:return False
    masked=_outside_quotes(body)
    # Exact viewing-relative time intent, not quoted reminder text or
    # ordinary reminder content mentioning a review/viewing.
    return any(_TIME_TAIL.search(m[1]) for m in _TIME.finditer(masked))

def parse_duration(text):
    if not is_request(text):return None
    raw=command_body(text)
    if raw is None:return None
    matches=list(_TIME.finditer(_outside_quotes(raw)))
    if len(matches)!=1:return None
    match=matches[0]
    amount=raw[match.start(1):match.end(1)]
    if _negative_time(amount):return None
    seconds={"час":3600,"минуту":60,"секунду":1}.get(normalize(amount)) or _duration(amount)
    return seconds if seconds and 0<seconds<=MAX_VIEW_SECONDS else None

def _number(value,lo,hi):
    return type(value) in (int,float) and math.isfinite(value) and lo<=value<=hi

@dataclass(frozen=True)
class PlaybackPin:
    """Opaque pairing-session, approved tab/document, exact media element."""
    session:str
    window_id:int
    tab_id:int
    document:str
    player:str
    site:str
    def __post_init__(self):
        if (not all(type(x) is str and _TOKEN.fullmatch(x) for x in (self.session,self.document,self.player))
                or type(self.window_id) is not int or self.window_id<0
                or type(self.tab_id) is not int or self.tab_id<0
                or self.site not in ("youtube","spn")):
            raise ValueError("Invalid authorized playback identity")

@dataclass(frozen=True)
class PlaybackProof:
    """A future trusted browser observer must supply this richer evidence.

    continuity changes on seek, pause, waiting, media replacement, ad,
    visibility loss, rate change, lifecycle or transport discontinuity.
    observed_at is local monotonic time at validated response receipt.
    played is cumulative VERIFIED foreground playing seconds in this
    continuity, never raw currentTime nor timer elapsed.
    """
    pin:PlaybackPin
    continuity:str
    sequence:int
    observed_at:float
    playing:bool
    visible:bool
    ready:bool
    position:float
    rate:float
    played:float
    def __post_init__(self):
        if (type(self.pin) is not PlaybackPin or type(self.continuity) is not str or not _TOKEN.fullmatch(self.continuity)
                or type(self.sequence) is not int or self.sequence<0
                or not _number(self.observed_at,0,1e12)
                or any(type(v) is not bool for v in (self.playing,self.visible,self.ready))
                or not _number(self.position,0,1e8) or not _number(self.rate,.25,4)
                or not _number(self.played,0,1e8)):
            raise ValueError("Invalid playback evidence")

class PlaybackAccumulator:
    """Pure acceptance contract; never uses the legacy browser probe.

    Explicit same pin or no credit. Unknown/reordering invalidates the next
    interval. Expired pairing/changed player requires a new user authorization,
    rather than automatically migrating elapsed time to another video.
    """
    def __init__(self,pin,target_seconds,*,initial_credit=0):
        if type(pin) is not PlaybackPin or not _number(target_seconds,1,MAX_VIEW_SECONDS) or not _number(initial_credit,0,target_seconds):
            raise ValueError("Invalid viewing reminder")
        self.pin=pin;self.target=float(target_seconds);self.credit=float(initial_credit)
        self.previous=None;self.invalidated=False;self.high_sequence=-1
    def unknown(self):
        self.previous=None
    def ingest(self,proof):
        if self.invalidated or self.complete:return 0.
        if type(proof) is not PlaybackProof:
            self.unknown();return 0.
        if proof.pin!=self.pin:
            self.unknown();self.invalidated=True;return 0.
        if proof.sequence<=self.high_sequence:
            self.unknown();return 0.
        self.high_sequence=proof.sequence
        previous=self.previous
        self.previous=proof if proof.playing and proof.visible and proof.ready else None
        if self.previous is None or previous is None or previous.continuity!=proof.continuity:return 0.
        elapsed=proof.observed_at-previous.observed_at
        credit=proof.played-previous.played
        travel=proof.position-previous.position
        if (not 0<elapsed<=MAX_SAMPLE_GAP or proof.rate!=previous.rate
                or not 0<credit<=elapsed or travel<=0
                or abs(travel-credit*proof.rate)>.25):
            self.unknown();return 0.
        added=min(credit,self.target-self.credit)
        self.credit+=added
        return added
    @property
    def complete(self):return self.credit>=self.target
# Persist only inert reminder content and verified accumulated seconds. Never
# persist a URL, video identifier, browser session, token or media observation.
import json
from pathlib import Path
import threading
import time
import uuid
from .paths import data_path
from .durable_once import _ExclusiveOwner
from .schedule_storage import ScheduleStorage,strict_json,ScheduleStorageConflict

FILE=data_path("viewing_reminder.json")
POLL_SECONDS=8.
TASK_FIELDS={"id","message","target","credit"}

def _task(row):
    if (type(row) is not dict or set(row)!=TASK_FIELDS or type(row["id"]) is not str
            or not re.fullmatch(r"view-[0-9a-f]{24}",row["id"])
            or type(row["message"]) is not str or not 0<len(row["message"])<=300 or row["message"]!=" ".join(row["message"].split())
            or any(ord(c)<32 or 127<=ord(c)<160 for c in row["message"])
            or not _number(row["target"],1,MAX_VIEW_SECONDS)
            or not _number(row["credit"],0,row["target"]) or row["credit"]>=row["target"]):
        raise ValueError("Invalid viewing reminder task")
    return dict(row)

class BrowserViewingBackend:
    """Explicitly select current allowed tab once, subsequently pin exact URL."""
    def __init__(self,*,adapter=None,bridge=None,monotonic=time.monotonic):
        if adapter is None:
            from . import browser_extension_adapter as adapter
        if bridge is None:
            from . import browser_bridge as bridge
        self.adapter=adapter;self.bridge=bridge;self.monotonic=monotonic
        self.identity=None;self.pin=None
    def _request(self,op,args):
        if not self.adapter.enabled() or not self.bridge.connected():
            raise RuntimeError("Typed browser mode disconnected")
        return self.bridge.request(op,timeout=5,**args)
    def _validate(self,raw,identity,expected=None):
        if (type(raw) is not dict or set(raw)!={"windowId","tabId","url","documentId","viewingKey","status","proof"}
                or raw["status"]!="ok" or type(raw["windowId"]) is not int or type(raw["tabId"]) is not int
                or raw["windowId"]!=identity["windowId"] or raw["tabId"]!=identity["tabId"] or raw["url"]!=identity["expectedUrl"]
                or type(raw["proof"]) is not dict or set(raw["proof"])!={"player","continuity","sequence","playing","visible","ready","position","rate","played"}):
            raise ValueError("Unconfirmed playback proof")
        p=raw["proof"]
        pin=PlaybackPin(raw["viewingKey"],raw["windowId"],raw["tabId"],raw["documentId"],p["player"],"youtube")
        if expected is not None and pin!=expected:raise ValueError("Viewing target changed")
        proof=PlaybackProof(pin,p["continuity"],p["sequence"],self.monotonic(),p["playing"],p["visible"],p["ready"],p["position"],p["rate"],p["played"])
        return pin,proof
    def start(self):
        if not self.adapter.enabled() or not self.bridge.connected():raise RuntimeError("Connect the browser extension")
        tab=self.adapter.current()
        if type(tab) is not dict or tab.get("active") is not True:raise ValueError("Current tab not active")
        identity=self.adapter.pin(tab)
        if not self.bridge.viewing_url(identity["expectedUrl"]):raise ValueError("Only desktop YouTube watch pages support verified viewing")
        raw=self._request("viewingStart",identity)
        pin,proof=self._validate(raw,identity)
        self.identity=identity;self.pin=pin
        return pin,proof
    def probe(self,pin):
        if pin!=self.pin or self.identity is None:raise ValueError("Viewing authorization changed")
        raw=self._request("viewingProbe",dict(self.identity,documentId=pin.document,viewingKey=pin.session))
        return self._validate(raw,self.identity,pin)[1]
    def stop(self,pin):
        if pin!=self.pin or self.identity is None:return
        try:self._request("viewingStop",dict(self.identity,documentId=pin.document,viewingKey=pin.session))
        except Exception:pass
        finally:self.pin=None;self.identity=None

def _default_fire(message):
    from . import voice
    voice.speak("Напоминание: "+message)

class ViewingManager:
    def __init__(self,path=FILE,on_fire=_default_fire,*,start_worker=True):
        self.path=Path(path);self._owner=_ExclusiveOwner(self.path);self._storage=ScheduleStorage(self.path,32_000)
        self._cv=threading.Condition();self._closed=False;self._row=None;self._active=None;self._callback=on_fire;self._thread=None
        raw=self._storage.load_bytes()
        if raw is not None:
            try:
                doc=strict_json(raw)
                if type(doc) is not dict or set(doc)!={"schema_version","task"} or type(doc["schema_version"]) is not int or doc["schema_version"]!=1:raise ValueError()
                self._row=None if doc["task"] is None else _task(doc["task"])
            except (ValueError,TypeError,OverflowError,UnicodeError,RecursionError):
                self._storage.mark_issue("Damaged viewing reminder file; no automatic replay.")
        if start_worker:
            self._thread=threading.Thread(target=self._run_owned,daemon=True,name="JARVIS-viewing-reminder")
            self._thread.start()
    def _require(self):
        if self._closed:raise RuntimeError("Viewing reminder stopped")
        self._storage.require_current()
    def _commit(self,row):
        checked=None if row is None else _task(row)
        payload=json.dumps({"schema_version":1,"task":checked},ensure_ascii=False,allow_nan=False).encode("utf8")
        self._storage.commit(payload,strict=True);self._row=checked;self._cv.notify_all()
    def list(self):
        with self._cv:
            self._require()
            return None if self._row is None else dict(self._row,active=self._active is not None)
    def start(self,message,target,backend):
        with self._cv:
            self._require()
            if self._row is not None:raise ValueError("Cancel or resume the existing viewing reminder first")
            row=_task({"id":"view-"+uuid.uuid4().hex[:24],"message":message,"target":target,"credit":0.})
            pin,proof=backend.start()
            try:
                accumulator=PlaybackAccumulator(pin,target);accumulator.ingest(proof)
                if accumulator.invalidated or type(proof) is not PlaybackProof or proof.pin!=pin:raise ValueError("Unconfirmed viewing identity")
                self._commit(row);self._active=(backend,pin,accumulator);self._cv.notify_all()
            except Exception:
                backend.stop(pin);raise
            return dict(row)
    def resume(self,backend):
        with self._cv:
            self._require()
            if self._row is None or self._active is not None:raise ValueError("No inactive viewing reminder")
            pin,proof=backend.start()
            try:
                acc=PlaybackAccumulator(pin,self._row["target"],initial_credit=self._row["credit"]);acc.ingest(proof)
                if acc.invalidated or type(proof) is not PlaybackProof or proof.pin!=pin:raise ValueError("Unconfirmed viewing identity")
                self._active=(backend,pin,acc);self._cv.notify_all()
            except Exception:
                backend.stop(pin);raise
            return dict(self._row)
    def cancel(self,identifier):
        active=None
        with self._cv:
            self._require()
            if self._row is None or self._row["id"]!=identifier:return False
            self._commit(None);active=self._active;self._active=None
        if active:active[0].stop(active[1])
        return True
    def tick(self):
        with self._cv:
            if self._closed or self._active is None:return 0.
            active=self._active
            try:self._require()
            except OSError:self._active=None;return 0.
        backend,pin,acc=active
        try:proof=backend.probe(pin)
        except Exception:proof=None
        finished=None;stop=False
        with self._cv:
            if self._closed or self._active is not active:return 0.
            if type(proof) is not PlaybackProof or proof.pin!=pin:
                acc.unknown();self._active=None;stop=True;added=0.
            else:
                added=acc.ingest(proof)
                if added>0:
                    try:
                        if acc.complete:
                            finished=self._row["message"];self._commit(None);self._active=None;stop=True
                        else:self._commit(dict(self._row,credit=acc.credit))
                    except (OSError,ValueError):
                        finished=None;self._active=None;stop=True;added=0.
        if stop:backend.stop(pin)
        if finished is not None:
            with self._cv:
                if self._closed:return added
            try:self._callback(finished)
            except Exception:pass
        return added
    def _run_owned(self):
        try:
            while True:
                with self._cv:
                    if self._closed:return
                    if self._active is None:self._cv.wait();continue
                    self._cv.wait(POLL_SECONDS)
                    if self._closed:return
                self.tick()
        finally:self._owner.close()
    def close(self):
        with self._cv:
            self._closed=True;active=self._active;self._active=None;self._cv.notify_all()
        if active:active[0].stop(active[1])
        if self._thread and self._thread is not threading.current_thread():self._thread.join(timeout=2)
        if self._thread is None:self._owner.close()

_lock=threading.Lock()
_singleton=None
def manager():
    global _singleton
    with _lock:
        if _singleton is None or _singleton._closed:_singleton=ViewingManager()
        return _singleton
def existing():
    with _lock:return _singleton if _singleton is not None and not _singleton._closed else None
def restore():
    try:FILE.lstat()
    except FileNotFoundError:return "not configured"
    manager();return "called"
def stop_existing():
    m=existing()
    if m:m.close()
def _list():
    m=existing()
    if m:return m.list()
    try:FILE.lstat()
    except FileNotFoundError:return None
    raise RuntimeError("Viewing reminder manager unavailable")

def handle(text):
    if not is_request(text):return None
    action=normalize(text)
    if action in ("покажи напоминание просмотра","отмени напоминание просмотра","возобнови напоминание просмотра на текущем видео"):
        try:
            row=_list()
            if not row:return "Нет напоминания просмотра."
            if action=="покажи напоминание просмотра":
                remaining=math.ceil(row["target"]-row["credit"])
                status="активно" if row["active"] else "ожидает явного возобновления"
                return f"Напоминание просмотра: осталось {remaining} сек.; {status}."
            if action=="отмени напоминание просмотра":
                return "Напоминание просмотра отменено." if manager().cancel(row["id"]) else "Напоминание уже изменилось."
            manager().resume(BrowserViewingBackend());return "Продолжаю считать подтверждённое воспроизведение текущего видео YouTube."
        except (RuntimeError,OSError,ValueError):return "Не удалось подтвердить просмотр. Подключите обновлённое расширение и откройте видео YouTube."
    from . import conditional_reminders
    if conditional_reminders.is_request(text):return "Сочетание времени просмотра и другого условия пока не поддерживается. Ничего не запланировано."
    seconds=parse_duration(text)
    if seconds is None:return "Укажите длительность просмотра до двух часов. Ничего не запланировано."
    body=command_body(text);match=list(_TIME.finditer(_outside_quotes(body)))[0]
    message=" ".join((body[:match.start()]+" "+body[match.end():]).split()).strip(" ,;")
    if not message:message="Время просмотра истекло."
    try:
        manager().start(message,seconds,BrowserViewingBackend())
        return "Напоминание сохранено. Считаю только подтверждённое воспроизведение этого видео YouTube; паузы и неподтверждённые интервалы не учитываю."
    except (RuntimeError,OSError,ValueError):return "Не удалось подтвердить активное видео или уже есть напоминание просмотра. Проверьте обновлённое расширение и YouTube. Ничего не запланировано."