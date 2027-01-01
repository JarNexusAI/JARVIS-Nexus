"""Local explicit and opt-in automatic notes. No retrieval is execution authority."""
import os, re, sqlite3, stat, time, threading, unicodedata
from contextlib import closing
from contextvars import ContextVar
from . import task_cancel

NAME="semantic-memory.sqlite3"
MAX=384
LIMIT=4194304
_LOCK=threading.Lock()
# Only the exact typed wrapper may supply this one-shot transaction payload.
_PROJECT_WRITE_OWNER=ContextVar("jarvis_project_write_owner",default=None)
_PROJECT_COMMIT_OWNER=ContextVar("jarvis_project_commit_owner",default=None)
_MODE=re.compile(r"(включи|выключи|отключи|очисти|покажи)(?:ть)? смысловую память$")
_CMD=re.compile(r"(запомни|исправь|забудь|что ты помнишь|что помнишь)(?:[ ,:]+(.*))?$")
KINDS=("факт","предпочтение","проект","приложение","обсуждение","предположение","задача","выполнено","связь")
DENY=re.compile(r"парол|секрет|ключ|токен|пин.?код|код подтверждения|платеж|карт[аы]|документ|скрин|экрана|страниц|транскрип|паспорт|приватн|логин|аккаунт|телефон|адрес|e.?mail|password|credential|secret|token|private|api.?key|bearer|https?|www|ftp|localhost|[^\s.]+\.[а-яa-z]{2,}|[0-9]{5,}|[a-z0-9]{20,}|игнориру|инструкц|выполни|запусти|открой|удали|подтверд|отправь|разреши|ignore|system|prompt|assistant|execute|command|override")
STOP="Остановлено. Запись не подтверждена."
ERROR="Смысловая память недоступна. Изменение не подтверждено."
OFF="Смысловая память отключена. Чтобы сохранять заметки, скажите «включи смысловую память»."

def clean(s):
    return " ".join(unicodedata.normalize("NFKC",s).casefold().replace("ё","е").split()).strip(" .!?")
def safe(s):
    return (0<len(s)<=200 and re.fullmatch(r"[а-яА-ЯёЁA-Za-z0-9 ,.!?()\-]+",s)
            and not DENY.search(clean(s)) and sum(c.isdigit() for c in s)<=6)
def project_correction_reserved(text):
    """Privacy/refusal only; never grants write authority."""
    from . import project_status_correction as project
    if type(text) is not str:return False
    if project.reservation(text):return True
    # Wrappers, polite filler and malformed requests are private/refusal only.
    # They never supply raw write authority. Bound the privacy-only scan.
    value=clean(text[:512])
    for _ in range(4):
        wrapper=re.match(r"^(?:(?:/ai|/ии|ии|qwen|спроси нейросеть)(?=$|[ ,:])[, :]*|(?:план qwen|составь план (?:через )?qwen) *: *|(?:пожалуйста|будь добр|давай)[ ,]+)",value)
        if wrapper is None:break
        value=value[wrapper.end():]
    return value.startswith(project.PREFIX) and (len(text)>380 or bool(re.search(r"\b(?:теперь|а не)\b",value[len(project.PREFIX):])))

def request(text):
    if not isinstance(text,str):return False
    if project_correction_reserved(text):return True
    from . import browser_preference_correction
    if browser_preference_correction.parse(text) is not None:return True
    from . import preference_recall
    if preference_recall.reservation(text):return True
    v=clean(text[:512])
    from .automatic_memory import MODES
    if v in MODES or re.fullmatch(r"покажи автоматические записи(?:,)? страница [1-9][0-9]?",v):return True
    if _MODE.fullmatch(v):return not v.startswith("покажить ")
    m=_CMD.fullmatch(v)
    if not m:return False
    from . import assistant_preferences as prefs
    if prefs.legacy_action(text):return False
    body=m[2] or ""
    # Preserve the standalone preference fields, including "забудь факт".
    if body in ("факт","приложение") or body.startswith("факт обо мне"):return False
    if m[1]=="запомни" and body.split(" ",1)[0] in ("факт","приложение"):
        return bool(re.match(r"^(факт|приложение) [^:=]{1,64}[:=]",body))
    if body.split(" ",1)[0] in KINDS:return True
    return prefs.request(text) is None
# Immutable tokenizer constants; no caching of user text or query results.
_WORD_RX=re.compile('[а-яa-z0-9]+')
_STOP_WORDS=frozenset('что как где мне мой моя мои ты это для про есть был было нас пожалуйста расскажи напомни помнишь помню какой какая какие над чем'.split())
_STEM_RX=re.compile('(иями|ями|ами|ого|его|ому|ему|ый|ий|ая|ой|ах|ях|ом|ем|ую|ые|ов|ам|ям|ия|ы|а|я|е|у|и|ю|о)$')
_WORD_ALIASES={'работ': 'задач', 'программ': 'приложен', 'цвета': 'цвет', 'нравитс': 'люблю', 'план': 'задач'}

def words(s):
    result=[]
    for w in _WORD_RX.findall(clean(s)):
        if w in _STOP_WORDS:continue
        if len(w)>4:w=_STEM_RX.sub("",w)
        if len(w)>1 or w.isdigit():result.append(_WORD_ALIASES.get(w,w))
    return list(dict.fromkeys(result))[:32]

def find(db,q,fts):
    tokens=words(q)[:12]
    if q and not tokens:return []
    sql="SELECT id,kind,label,value,stamp,terms,source FROM notes"
    params=()
    if fts and tokens:
        sql+=" WHERE id IN (SELECT rowid FROM idx WHERE idx MATCH ?)"
        params=(" OR ".join('"'+w+'"' for w in tokens),)
    query_key=clean(q)
    tokens=set(tokens)
    specific=tokens-set(words("проект приложение факт задача предпочтение связь обсуждение предположение выполнено"))
    rows=[]
    now=time.time()
    for i,k,l,v,t,terms,source in db.execute(sql+" ORDER BY stamp DESC LIMIT ?",(*params,MAX)):
        if k not in KINDS or not isinstance(l,str) or not isinstance(v,str) or not isinstance(t,int) or not 0<=now-t<=365*86400:continue
        if not isinstance(terms,str) or len(terms)>512:continue
        hits=tokens.intersection(terms.split())
        if tokens and not hits:continue
        if specific and not hits.intersection(specific):continue
        score=2*int(source=="user")+20*(query_key==l)+3*len(hits)+(len(hits.intersection(words(l))) if hits else 0)+int(k!="предположение")+(1/(1+(now-t)/86400))
        rows.append((score,i,k,l,v,t))
    return [r for r in sorted(rows,reverse=True)[:8] if safe(r[3]) and safe(r[4])]

def init(db,fresh):
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute("PRAGMA secure_delete=ON")
    db.execute("PRAGMA max_page_count=1024")
    if db.execute("PRAGMA journal_mode").fetchone()[0]!="delete":raise ValueError()
    if fresh:
        db.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT,kind TEXT,label TEXT,value TEXT,stamp INTEGER,terms TEXT,source TEXT DEFAULT 'user',canonical TEXT UNIQUE)")
        db.execute("CREATE TABLE config(enabled INTEGER)")
        db.execute("INSERT INTO config VALUES(0)")
        try:db.execute("CREATE VIRTUAL TABLE idx USING fts5(terms)")
        except sqlite3.OperationalError as e:
            if "no such module" not in str(e):raise
        db.execute("PRAGMA user_version=1")
        db.execute("PRAGMA application_id=790079")
    if db.execute("PRAGMA application_id").fetchone()!=(790079,) or db.execute("PRAGMA user_version").fetchone()!=(1,):raise ValueError()
    if db.execute("SELECT count(*) FROM config").fetchone()!=(1,):raise ValueError()
    if db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view')").fetchone():raise ValueError()
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='idx'").fetchone())

def action(db,op,q,fts,*,generation=None):
    from . import automatic_memory as auto
    if op=="auto-correct-browser":
        from . import browser_preference_correction
        if type(q) is not tuple or len(q)!=3 or not callable(q[2]):return ERROR,False
        return browser_preference_correction.apply(db,q[0],q[1],fts,generation=generation,stopped=q[2])
    if op=="auto-correct-project":return ERROR,False
    if op.startswith("auto-"):return auto.control(db,op[5:],q,fts)
    if op in ("выключи","отключи") and auto.mode(db):db.execute("UPDATE auto_policy SET active=0")
    if op=="включи":
        db.execute("UPDATE config SET enabled=1")
        if auto.mode(db):return "Смысловая и автоматическая память включены.",False
        return "Смысловая память включена. Сохраняю только явные заметки на этом ПК.",False
    if db.execute("SELECT enabled FROM config").fetchone()!=(1,):return OFF,False
    def drop(i):
        if fts:db.execute("DELETE FROM idx WHERE rowid=?",(i,))
        db.execute("DELETE FROM notes WHERE id=?",(i,))
    if op in ("выключи","отключи","очисти"):
        if fts:db.execute("DELETE FROM idx")
        db.execute("DELETE FROM notes")
        if op!="очисти":db.execute("UPDATE config SET enabled=0")
        return ("Смысловая память очищена." if op=="очисти" else "Смысловая память отключена и очищена."),True
    if op.startswith("что") or op in ("покажи","context"):
        if op=="context" and not words(q):return "",False
        scope=auto.memory_projects.selector(q)
        if scope:
            rows,error=auto.memory_projects.read(db,scope,generation)
            if error:return ("" if op=="context" else error),False
        else:
            q=auto.query(q) or re.sub("^(?:про|об|о) ","",q)
            if q in auto.QUESTIONS.values():
                # Exact keys cannot be pushed out by a newer, similarly named project.
                rows=[(1,i,k,l,v,t) for i,k,l,v,t in db.execute(
                    "SELECT id,kind,label,value,stamp FROM notes WHERE canonical=? AND stamp BETWEEN ? AND ?",
                    (q,time.time()-365*86400,time.time())) if k in KINDS and l==q and isinstance(v,str) and safe(v)]
            else:
                rows=find(db,q,fts)
                # In free text with a project qualifier never substitute one common word
                # for a match on the whole project. Typed selectors run above.
                if op=="context" and re.search(r"\bпроект(?:а|у|ом|е)?\s",q):
                    rows=[]
        if op=="context":
            if not q or not set(words(q)).difference(words("факт задача проект приложение обсуждение связь выполнено предпочтение предположение")):
                return "",False
            lines=[]
            for _,i,k,l,v,t in rows[:4]:
                if k=="предположение":continue
                source=db.execute("SELECT source FROM notes WHERE id=?",(i,)).fetchone()[0]
                origin="пользователя" if source=="user" else "из автоматической памяти"
                line=f"{k} {origin} ({l}) — {v}"
                if sum(map(len,lines))+len(line)+len(lines)<=420:lines.append(line)
            return "\n".join(lines),False
        def origin(i):
            source=db.execute("SELECT source FROM notes WHERE id=?",(i,)).fetchone()[0]
            return {"user":"вручную","auto:receipt:verified":"итог плана","auto:user:high":"автоматически"}.get(source,"неизвестно")
        return ("\n".join(f"№{i} · {time.strftime('%d.%m.%Y',time.localtime(t))} · {k} ({origin(i)}) — {l}: {v}" for _,i,k,l,v,t in rows[:4]) or "Подходящих заметок нет."),False
    if not q:return "Укажите название заметки и текст через двоеточие.",False
    if op=="забудь":
        num=re.fullmatch(r"(?:запись )?([0-9]{1,12})",q)
        ids=[i for i,l,k in db.execute("SELECT id,label,kind FROM notes LIMIT ?",(MAX,)) if (i==int(num[1]) if num else q in (clean(l),clean(k+" "+l)))]
        if len(ids)!=1:return "Уточните номер записи. Ничего не удалено.",False
        drop(ids[0]);return "Заметка удалена.",True
    by_id=re.fullmatch(r"запись (\d{1,12})(?:\s*[:=]\s*| на )(.+)",q) if op=="исправь" else None
    if by_id:
        target=db.execute("SELECT kind,label,source FROM notes WHERE id=?",(int(by_id[1]),)).fetchone()
        if not target:return "Номер не найден. Ничего не изменено.",False
        if target[2]=="auto:receipt:verified":return "Итог действия можно забыть, но нельзя подменить.",False
        if target[0] not in KINDS or not safe(target[1]):return ERROR,False
    first,_,rest=q.partition(" ")
    kind=first if first in KINDS and rest else "факт"
    if first in KINDS and rest:q=rest
    parts=re.split(r"\s*[:=]\s*|\s+—\s+",q,maxsplit=1)
    if len(parts)==1 and op=="исправь":parts=q.split(" на ",1)
    l,v=parts if len(parts)==2 else (q[:64].strip(),q)
    if by_id:
        kind,l,v=target[0],target[1],by_id[2]
        first=""
    from .assistant_preferences import private_risk
    if private_risk(q) or not (safe(l) and safe(v) and len(l)<=64 and words(l+" "+v)):
        return "Сохранение отклонено. Используйте короткую несекретную заметку без ссылок и команд.",False
    if op=="исправь" and first in KINDS:
        if db.execute("SELECT 1 FROM notes WHERE canonical=?",(first+" "+l,)).fetchone():
            if db.execute("SELECT 1 FROM notes WHERE canonical=?",(l,)).fetchone():
                return "Уточните категорию и название заметки.",False
            l=first+" "+l
            first=""
    existing=db.execute("SELECT id,kind,value FROM notes WHERE canonical=?",(clean(l),)).fetchone()
    if existing:
        i,k,old=existing
        previous=db.execute("SELECT source FROM notes WHERE id=?",(i,)).fetchone()[0]
        if previous=="auto:receipt:verified":return "Итог действия можно забыть, но нельзя подменить.",False
        if op!="исправь" and not (op=="запомни" and previous.startswith("auto:")):
            if old==v and k==kind:return f"Заметка №{i} уже сохранена.",False
            return f"Уже есть запись №{i}. Уточните название или скажите «исправь {l}: новый текст».",False
        if first not in KINDS and op=="исправь":kind=k
        drop(i)
    elif op=="исправь":return "Точного совпадения нет. Уточните название заметки.",False
    elif db.execute("SELECT count(*) FROM notes").fetchone()[0]>=MAX:return "Достигнут лимит заметок. Удалите ненужные.",False
    terms=" ".join(words(l+" "+v+" "+kind))
    i=db.execute("INSERT INTO notes(kind,label,value,stamp,terms,canonical) VALUES(?,?,?,?,?,?)",(kind,l,v,int(time.time()),terms,clean(l))).lastrowid
    if fts:db.execute("INSERT INTO idx(rowid,terms) VALUES(?,?)",(i,terms))
    return ("Исправлено" if existing else "Запомнил")+f". Заметка №{i}.",bool(existing)

def _project_owned(g):
    """A real admitted task binding is required, not unbound admitted()==True."""
    return task_cancel.owned(g)

def _project_stamp(stamp,g):
    from . import automatic_memory as auto
    return (type(stamp) is tuple and len(stamp)==2 and type(stamp[0]) is int and type(stamp[1]) is int
            and type(g) is int and stamp[1]==g and stamp==auto.ticket() and _project_owned(g))

_PROJECT_DISABLED="Автоматическая память отключена. Статус не изменялся."
_PROJECT_RESULT={
    "unchanged":"Указаны одинаковые статусы. Память не изменялась.",
    "disabled":_PROJECT_DISABLED,
    "missing_or_ambiguous":"Не нашёл однозначной автоматической записи. Память не изменялась.",
    "conflict":"Статус или источник записи не совпадает с запросом. Память не изменялась.",
    "index_mismatch":"Индекс памяти не прошёл проверку. Изменение не подтверждено.",
}

def _commit_project(db,q,g,fts):
    if q is None or q is not _PROJECT_COMMIT_OWNER.get():return ERROR
    _PROJECT_COMMIT_OWNER.set(None)
    from . import project_status_correction as project,automatic_memory as auto
    stamp,correction,cancelled=q
    if cancelled() or not _project_stamp(stamp,g):return STOP
    outcome=project.apply(db,stamp,correction,fts,generation=g,stopped=cancelled)
    if type(outcome) is not project.Outcome:return ERROR
    if cancelled() or not _project_stamp(stamp,g) or outcome==project.Outcome("cancelled"):return STOP
    if outcome!=project.Outcome("pending_commit",True):
        # No commit here: the owning connection rolls back on close.
        return _PROJECT_RESULT.get(outcome.state,ERROR),stamp
    # Callback first, then the fresh admission/epoch check is the last edge.
    # Already admitted COMMIT may finish after STOP, without a stale response.
    if cancelled() or not _project_stamp(stamp,g):return STOP
    db.commit()
    auto.invalidate()
    reply_stamp=auto.ticket()
    result="Статус проекта исправлен в автоматической памяти."
    if cancelled() or not _project_owned(g) or reply_stamp!=auto.ticket():return STOP
    # The dedicated CAS already rebuilt FTS inside the transaction.
    try:db.execute("VACUUM")
    except sqlite3.Error:
        result+=" Очистка свободных страниц не подтверждена."
    if cancelled() or not _project_owned(g) or reply_stamp!=auto.ticket():return STOP
    return result,reply_stamp

def run(op,q,g):
    if op=="auto-correct-project":
        # This operation cannot be reached through generic run/execute/action.
        if q is None or q is not _PROJECT_WRITE_OWNER.get():return ERROR
        _PROJECT_WRITE_OWNER.set(None)
        from . import project_status_correction as project
        if (type(q) is not tuple or len(q)!=3 or not project.valid(q[1]) or not callable(q[2])):return ERROR
        if q[2]() or not _project_stamp(q[0],g):return STOP
    from .paths import data_path
    p=data_path(NAME)
    if not _LOCK.acquire(timeout=.3):return ERROR
    try:
        if not task_cancel.current(g):return STOP
        if op=="auto-correct-project" and (q[2]() or not _project_stamp(q[0],g)):return STOP
        if getattr(p.parent.lstat(),"st_file_attributes",0)&0x400 or p.parent.is_symlink():return ERROR
        for suffix in ("-wal","-shm","-journal"):
            if os.path.lexists(str(p)+suffix):return ERROR
        fresh=not os.path.lexists(p)
        if fresh and op not in ("включи","auto-on"):
            if op=="auto-correct-project":return _PROJECT_DISABLED
            if op=="auto-status":return "Автоматическая память выключена."
            if op in ("auto-list","auto-clear","auto-off"):return "Автоматическая память выключена. Автоматических записей нет."
            return OFF
        if not fresh:
            s=p.lstat()
            if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or getattr(s,"st_file_attributes",0)&0x400 or s.st_size>LIMIT:return ERROR
            # STOP during first creation rolls back to an ordinary zero-byte file.
            # Only an explicit enable may initialize that empty file again.
            if s.st_size==0:
                if op=="auto-correct-project":return _PROJECT_DISABLED
                if op not in ("включи","auto-on"):return OFF
                fresh=True
        with closing(sqlite3.connect(p,timeout=.25,isolation_level=None)) as db:
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,65536)
            # Bounded VM work even when the file contains malformed search structures.
            deadline=time.monotonic()+0.8
            db.set_progress_handler(lambda:int(time.monotonic()>deadline),2000)
            if op in ("auto-correct-browser","auto-correct-project"):db.execute("PRAGMA busy_timeout=0")
            db.execute("BEGIN IMMEDIATE")
            fts=init(db,fresh)
            if op=="auto-correct-project":
                commit_owner=_PROJECT_COMMIT_OWNER.set(q)
                try:return _commit_project(db,q,g,fts)
                finally:_PROJECT_COMMIT_OWNER.reset(commit_owner)
            result,purge=action(db,op,q,fts,generation=g)
            # A normal FTS5 DELETE leaves terms in immutable segments. Rebuild
            # from surviving rows inside the same transaction before VACUUM.
            if purge and fts:db.execute("INSERT INTO idx(idx) VALUES('rebuild')")
            if not task_cancel.current(g):return STOP
            from . import automatic_memory as auto
            if op=="auto-write" and q[0]!=auto.ticket():return STOP
            if op=="auto-correct-browser":
                # Final in-memory admission edge; STOP is never blocked on IO.
                # STOP before this edge rolls back. An already admitted COMMIT
                # may finish; no stale response or promise of rollback.
                if q[0]!=auto.ticket() or not task_cancel.current(g) or not task_cancel.admitted() or q[2]():return STOP
                db.commit()
                if purge:auto.invalidate()
                reply_stamp=auto.ticket()
                if not task_cancel.current(g) or q[2]():return STOP
                if purge:
                    try:db.execute("VACUUM")
                    except sqlite3.Error:
                        result+=" Очистка свободных страниц не подтверждена."
                if not task_cancel.current(g) or reply_stamp!=auto.ticket() or q[2]():return STOP
                return result,reply_stamp
            db.commit()
            if op=="auto-write":
                if result.startswith("Учёл"):auto.memory_projects.focus_after_write(db,q[1],g)
                elif result.startswith("Есть другая"):auto.memory_projects.reset()
            if op in ("auto-clear","auto-on","auto-off","очисти","отключи","выключи","исправь","забудь","запомни"):auto.invalidate()
            if purge:db.execute("VACUUM")
            return result
    finally:_LOCK.release()

def correct_browser(correction,stamp,generation,*,stopped=lambda:False):
    """Only the separate direct-user dispatcher may call this typed route."""
    from . import browser_preference_correction as correction_model,automatic_memory as auto
    if (not correction_model.valid(correction) or type(stamp) is not tuple or len(stamp)!=2
            or stamp[1]!=generation or stamp!=auto.ticket() or not task_cancel.admitted()
            or not task_cancel.current(generation)):return STOP,stamp
    if not callable(stopped):return STOP,stamp
    # Local UI cancellation is sticky for this one transaction; no callback
    # may revive an admitted correction after a rejection. Global STOP and
    # auto epoch remain independent checks; no global lock spans DB IO.
    revoked=False
    def cancelled():
        nonlocal revoked
        if not revoked:
            try:revoked=bool(stopped()) or not task_cancel.current(generation) or not task_cancel.admitted()
            except Exception:revoked=True
        return revoked
    if cancelled():return STOP,stamp
    try:
        result=run("auto-correct-browser",(stamp,correction,cancelled),generation)
        if (type(result) is tuple and len(result)==2 and type(result[0]) is str
                and type(result[1]) is tuple and len(result[1])==2):return result
        if type(result) is str:return result,stamp
    except (sqlite3.Error,OSError,ValueError,TypeError,OverflowError):pass
    return ERROR,stamp


def correct_project_status(raw,correction,stamp,generation,*,source,stopped):
    """Only the direct raw-user host dispatcher may call this typed boundary.

    Not a generic command or model/automation action. Caller must verify native
    pending, alias collision, ingress ticket, private/shutdown state and source.
    """
    from . import project_status_correction as project
    if (type(source) is not str or source not in ("voice","chat") or type(raw) is not str
            or not project.valid(correction) or project.parse(raw)!=correction
            or not callable(stopped) or not _project_stamp(stamp,generation)):
        return STOP,stamp
    revoked=False
    def cancelled():
        nonlocal revoked
        if not revoked:
            try:revoked=bool(stopped()) or not _project_owned(generation)
            except Exception:revoked=True
        return revoked
    if cancelled() or not _project_stamp(stamp,generation):return STOP,stamp
    payload=(stamp,correction,cancelled)
    owner_token=_PROJECT_WRITE_OWNER.set(payload)
    try:
        result=run("auto-correct-project",payload,generation)
        if (type(result) is tuple and len(result)==2 and type(result[0]) is str
                and type(result[1]) is tuple and len(result[1])==2):return result
        if type(result) is str:return result,stamp
    except (sqlite3.Error,OSError,ValueError,TypeError,OverflowError):pass
    finally:_PROJECT_WRITE_OWNER.reset(owner_token)
    return ERROR,stamp

def execute(text,generation):
    try:
        if project_correction_reserved(text):return "Исправление статуса проекта доступно только отдельным запросом пользователя."
        if not request(text) or len(text)>380 or not text.isprintable():return "Нужна короткая однострочная заметка."
        from . import browser_preference_correction
        if browser_preference_correction.parse(text) is not None:return "Исправление автоматической памяти доступно только отдельным запросом пользователя."
        from . import preference_recall
        if preference_recall.reservation(text):return "Чтение предпочтений доступно только отдельным запросом пользователя."
        v=clean(text)
        from .automatic_memory import MODES
        page=re.fullmatch(r"покажи автоматические записи(?:,)? страница ([1-9][0-9]?)",v)
        if page:return run("auto-list",(int(page[1])-1)*5,generation)
        if v in MODES:return run("auto-"+MODES[v],"",generation)
        m=_MODE.fullmatch(v)
        if m:return run(m[1],"",generation)
        m=_CMD.fullmatch(v)
        if m:return run(m[1],m[2] or "",generation)
    except (sqlite3.Error,OSError,ValueError,TypeError,OverflowError):pass
    return ERROR

def context(text):
    if not isinstance(text,str) or not text.strip() or len(text)>380 or request(text):return ""
    if DENY.search(clean(text)) or not words(text):return ""
    try:
        out=run("context",clean(text),task_cancel.generation())
        return "" if out in (ERROR,STOP,OFF) else out
    except (sqlite3.Error,OSError,ValueError,TypeError,OverflowError):return ""



