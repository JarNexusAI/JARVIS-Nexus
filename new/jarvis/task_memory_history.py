"""Opt-in local history of verified task categories, never execution authority."""
from __future__ import annotations
from contextlib import contextmanager
from datetime import date,timedelta
import json
import os
import re
import secrets
from pathlib import Path
import stat
import tempfile
import threading

NAME="task_memory_history.json"
LOCK_NAME="task_memory_history.lock"
MAX_ROWS=32
DAYS=30
MAX_BYTES=8192
LABELS={"window":"Окно приложения", "read":"Проверенная справка", "search":"Поиск YouTube",
        "video":"Открытие видео", "pause":"Пауза видео","play":"Воспроизведение видео",
        "volume":"Изменение громкости","restore":"Восстановление громкости","plan":"План"}
REQUESTS={"включи память задач":"enable","покажи память задач":"show","очисти память задач":"clear",
          "отключи память задач":"disable","покажи историю памяти задач":"show"}
ERROR="Память задач недоступна. Запись не подтверждена. Никакие команды не выполнялись."
def intent(text):
    if type(text) is not str or len(text)>120 or any(c in text for c in "\r\n\t"):return None
    clean=" ".join(text.casefold().replace("ё","е").split()).strip(" .!?")
    clean=re.sub(r"^(?:ии|qwen)[,:]? +","",clean,count=1)
    return REQUESTS.get(clean)
def is_request(text):return intent(text) is not None

def _plain_file(path,*,missing=False):
    try:s=path.lstat()
    except FileNotFoundError:
        if missing:return None
        raise
    if not stat.S_ISREG(s.st_mode) or getattr(s,"st_file_attributes",0)&0x400:raise OSError("unsafe file")
    return s

def _plain_parent(path):
    s=path.parent.lstat()
    if not stat.S_ISDIR(s.st_mode) or getattr(s,"st_file_attributes",0)&0x400:raise OSError("unsafe parent")

def _same(a,b):
    return a.st_dev==b.st_dev and a.st_ino==b.st_ino

class Store:
    """Bounded schema, same-directory atomic replacement under interprocess lock.

    Directory is the existing app-owned per-user profile (inherited ACL).
    No new path from user/model and no privileges. Disabled cache is fail-safe:
    another instance enabling history does not enable this instance silently.
    An enabled instance re-reads under lock before any write.
    """
    def __init__(self,path,today=date.today):
        self.path=Path(path)
        self.today=today
        self._lock=threading.RLock()
        self._enabled=None
        self._revision=None
    def _empty(self,enabled=False):
        return {"version":1,"enabled":enabled,"revision":"0"*32,"rows":[]}
    def _load(self,*,prune=True):
        _plain_parent(self.path)
        before=_plain_file(self.path,missing=True)
        if before is None:return self._empty()
        if before.st_size>MAX_BYTES:raise ValueError("size")
        with self.path.open("rb") as f:
            if not _same(before,os.fstat(f.fileno())):raise OSError("changed")
            raw=f.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:raise ValueError("size")
        def pairs(items):
            out={}
            for k,v in items:
                if k in out:raise ValueError("duplicate")
                out[k]=v
            return out
        data=json.loads(raw.decode("utf-8"),object_pairs_hook=pairs)
        if type(data) is not dict or set(data)!={"version","enabled","revision","rows"} or type(data["version"]) is not int or data["version"]!=1 or type(data["enabled"]) is not bool or type(data["rows"]) is not list or len(data["rows"])>MAX_ROWS:raise ValueError("schema")
        if type(data["revision"]) is not str or not re.fullmatch(r"[0-9a-f]{32}",data["revision"]):raise ValueError("revision")
        if not data["enabled"] and data["rows"]:raise ValueError("disabled rows")
        cutoff=self.today()-timedelta(days=DAYS-1);rows=[]
        for row in data["rows"]:
            if type(row) is not dict or set(row)!={"kind","day","confirmed","total"} or type(row["kind"]) is not str or row["kind"] not in LABELS or type(row["confirmed"]) is not int or type(row["total"]) is not int or not 1<=row["confirmed"]<=row["total"]<=10 or (row["kind"]!="plan" and (row["confirmed"],row["total"])!=(1,1)):raise ValueError("row")
            if type(row["day"]) is not str:raise ValueError("day")
            day=date.fromisoformat(row["day"])
            if day.isoformat()!=row["day"] or day>self.today():raise ValueError("day")
            if not prune or day>=cutoff:rows.append(row)
        return {"version":1,"enabled":data["enabled"],"revision":data["revision"],"rows":rows}
    @contextmanager
    def _write_lock(self):
        _plain_parent(self.path)
        lock_path=self.path.with_name(LOCK_NAME)
        prior=_plain_file(lock_path,missing=True)
        flags=os.O_RDWR|os.O_CREAT|getattr(os,"O_NOFOLLOW",0)
        fd=os.open(lock_path,flags,0o600)
        locked=False
        try:
            actual=os.fstat(fd);path_stat=_plain_file(lock_path)
            if not _same(actual,path_stat) or (prior is not None and not _same(prior,actual)):raise OSError("lock changed")
            if os.name=="nt":
                import msvcrt
                os.lseek(fd,0,os.SEEK_SET);msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            locked=True
            yield
        finally:
            if locked:
                try:
                    if os.name=="nt":
                        os.lseek(fd,0,os.SEEK_SET);msvcrt.locking(fd,msvcrt.LK_UNLCK,1)
                    else:fcntl.flock(fd,fcntl.LOCK_UN)
                except OSError:pass
            os.close(fd)
    def _save(self,data):
        _plain_parent(self.path);_plain_file(self.path,missing=True)
        raw=(json.dumps(data,ensure_ascii=True,separators=(",",":"))+"\n").encode("utf-8")
        if len(raw)>MAX_BYTES:raise ValueError("size")
        fd,temp=tempfile.mkstemp(prefix=".task_memory_history-",suffix=".tmp",dir=self.path.parent)
        try:
            with os.fdopen(fd,"wb") as f:
                f.write(raw);f.flush();os.fsync(f.fileno())
            _plain_parent(self.path);_plain_file(self.path,missing=True)
            os.replace(temp,self.path)
        finally:
            try:os.unlink(temp)
            except FileNotFoundError:pass
    def ticket(self):
        """Opaque write generation. Clear/re-enable fences a delayed receipt."""
        with self._lock:
            try:
                if self._enabled is None:
                    data=self._load();self._enabled=data["enabled"];self._revision=data["revision"]
                return self._revision if self._enabled else None
            except (OSError,ValueError,TypeError,OverflowError,RecursionError):
                self._enabled=False;self._revision=None
                return None
    def record(self,kind,confirmed=1,total=1,*,expected=None):
        if type(kind) is not str or kind not in LABELS or type(confirmed) is not int or type(total) is not int or not 1<=confirmed<=total<=10 or (kind!="plan" and (confirmed,total)!=(1,1)):return False
        expected=self.ticket() if expected is None else expected
        if type(expected) is not str:return False
        with self._lock:
            try:
                if not self._enabled or self._revision!=expected:return False
                with self._write_lock():
                    data=self._load()
                    self._enabled=data["enabled"];self._revision=data["revision"]
                    if not self._enabled or self._revision!=expected:return False
                    data["rows"]=(data["rows"]+[{"kind":kind,"day":self.today().isoformat(),"confirmed":confirmed,"total":total}])[-MAX_ROWS:]
                    self._save(data)
                    return True
            except (OSError,ValueError,TypeError,OverflowError,RecursionError):
                # Never overwrite a damaged store during automatic recording.
                self._enabled=False;self._revision=None
                return False
    def handle(self,op):
        if op not in ("enable","show","clear","disable"):return ERROR
        with self._lock:
            try:
                if op=="show":
                    data=self._load(prune=False)
                    self._enabled=data["enabled"];self._revision=data["revision"]
                    if self._enabled and any(date.fromisoformat(row["day"])<self.today()-timedelta(days=DAYS-1) for row in data["rows"]):
                        with self._write_lock():
                            data=self._load();self._save(data)
                            self._enabled=data["enabled"];self._revision=data["revision"]
                    if not data["enabled"]:return "Долговременная память задач выключена. Скажите «включи память задач», чтобы сохранять только подтверждённые категории на этом ПК."
                    if not data["rows"]:return "Память задач включена. Подтверждённых записей за последние 30 дней нет."
                    lines=["Память задач — исторические подтверждения, не текущее состояние и не разрешение на действия:"]
                    for row in reversed(data["rows"]):
                        suffix=f": подтверждено {row['confirmed']} из {row['total']}" if row["kind"]=="plan" else ""
                        lines.append(f"{row['day']} — {LABELS[row['kind']]}{suffix}.")
                    lines.append("До 32 записей за 30 дней. «Очисти память задач» или «отключи память задач» (удаляет записи).")
                    return "\n".join(lines)
                with self._write_lock():
                    repaired=False
                    try:data=self._load()
                    except (ValueError,TypeError,OverflowError,RecursionError):
                        if op not in ("clear","disable"):raise
                        data=self._empty();repaired=True
                    if op=="enable":
                        data["enabled"]=True
                        message="Память задач включена: до 32 подтверждённых категорий за 30 дней только на этом ПК. Тексты, адреса, имена окон и разрешения не сохраняются."
                    elif op=="clear":
                        data["rows"]=[]
                        message="Повреждённая память задач очищена и выключена." if repaired else "Записи памяти задач удалены. Настройка записи не изменена."
                    else:
                        data=self._empty()
                        message="Память задач выключена; сохранённые записи удалены."
                    data["revision"]=secrets.token_hex(16)
                    self._save(data);self._enabled=data["enabled"];self._revision=data["revision"]
                    return message
            except (OSError,ValueError,TypeError,OverflowError,RecursionError):
                self._enabled=False;self._revision=None
                return ERROR
_service=None
_service_lock=threading.Lock()
def service():
    global _service
    with _service_lock:
        if _service is None:
            from .paths import data_path
            _service=Store(data_path(NAME))
        return _service

def capture():
    """Capture a write revision outside action locks; never enables storage."""
    try:
        store=service();ticket=store.ticket()
        return (store,ticket) if ticket is not None else None
    except (OSError,ValueError):return None

def persist(captured,kind,confirmed=1,total=1):
    if captured is None:return False
    store,ticket=captured
    try:return store.record(kind,confirmed,total,expected=ticket)
    except (OSError,ValueError):return False
