"""Closed grammar, no inference, no arbitrary text capture or action dispatch."""
import re,threading
from . import task_cancel
from . import semantic_memory as mem

MODES={
    "включи автоматическую память":"on","включить автоматическую память":"on",
    "выключи автоматическую память":"off","выключить автоматическую память":"off",
    "отключи автоматическую память":"off","отключить автоматическую память":"off",
    "покажи состояние автоматической памяти":"status","статус автоматической памяти":"status",
    "покажи автоматическую память":"list","покажи автоматические записи":"list",
    "очисти автоматические записи":"clear","удали автоматические записи":"clear",
    "очисти автоматическую память":"clear","очистить автоматические записи":"clear"}
QUESTIONS={
    "какое оформление мне нравится":"оформление","какую тему я предпочитаю":"оформление",
    "каким браузером я пользуюсь":"браузер","какой у меня браузер":"браузер",
    "каким браузером я обычно пользуюсь":"браузер","чем я обычно пользуюсь":"браузер",
    "над каким проектом мы работаем":"рабочий проект","над каким проектом я работаю":"рабочий проект",
    "какая у меня цель":"цель","какой у меня проект":"рабочий проект"}
from .memory_language import parse,batch
from . import memory_projects

QUESTIONS.update({
    "какие ответы мне нравятся":"стиль ответов","какие ответы я предпочитаю":"стиль ответов",
    "как я люблю получать ответы":"стиль ответов","в каком стиле мне отвечать":"стиль ответов",
    "какой редактор я использую":"редактор","в каком редакторе я работаю":"редактор",
    "какой браузер я предпочитаю":"браузер","какой мой основной браузер":"браузер",
    "какая тема мне нравится":"оформление","какое оформление я предпочитаю":"оформление",
    "какая моя цель":"цель","с каким проектом я работаю":"рабочий проект"})
_DUB_KEY="озвучка сериала"
_DUB_QUESTIONS=("какую озвучку я предпочитаю","какая моя любимая озвучка","какая озвучка мне нравится")
QUESTIONS.update(dict.fromkeys(_DUB_QUESTIONS,_DUB_KEY))
_DUB_NAMES={"кравец":"Кравец","lostfilm":"LostFilm","лостфильм":"LostFilm",
            "лост фильм":"LostFilm","кубик в кубе":"Кубик в Кубе"}
_DUB=re.compile(r"(?:я предпочитаю озвучку|мне нравится озвучка|моя любимая озвучка(?: [—-])?|я обычно смотрю сериалы в озвучке) ([а-яa-z ]{3,24})")

def audio_request(raw):
    if type(raw) is not str or not 5<=len(raw)<=96:return None
    if not re.fullmatch(r"[а-яА-ЯёЁa-zA-Z —-]+[.!?]?",raw.strip(" ")):return None
    value=" ".join(raw.casefold().replace("ё","е").strip(" .!?").split())
    if value in _DUB_QUESTIONS:return ("read",_DUB_KEY)
    if raw.rstrip(" ").endswith("?"):return None
    match=_DUB.fullmatch(value)
    if match and match[1] in _DUB_NAMES:
        return ("write",("предпочтение",_DUB_KEY,_DUB_NAMES[match[1]]))

def audio_answer(request,stamp,stopped):
    if stamp!=ticket() or stopped():return ""
    try:
        if request[0]=="write":
            result=mem.run("auto-write",(stamp,(request[1],)),stamp[1])
            if result in ("",mem.OFF):return "Предпочтение не записано. Проверьте, включена ли автоматическая память."
        else:
            result=mem.run("что помнишь",_DUB_KEY,stamp[1])
            if not result or result in (mem.OFF,"Подходящих заметок нет."):return "Сохранённая озвучка не найдена или память выключена."
        if stopped() or stamp!=ticket() or result==mem.STOP:return ""
        if result!=mem.ERROR:return result+" Наличие дорожки в плеере не проверял. Озвучку не переключал."
    except Exception:pass
    return "Не удалось проверить запись об озвучке. Повторной записи не делал."

def query(v):
    if v in QUESTIONS:return QUESTIONS[v]
    if memory_projects.selector(v):return v

def private(text):
    return bool(audio_request(text) or batch(text) or (isinstance(text,str) and len(text)<=180 and query(mem.clean(text))))

def filtered(text,prefs):
    items=batch(text)
    if not items:return
    if isinstance(prefs,dict):
        blocked=set()
        if prefs.get("browser"):blocked.add("браузер")
        if prefs.get("style"):blocked.add("стиль ответов")
        if any(note[1] in blocked for note in items):return
    return items or None

_epoch=0
_slots=threading.BoundedSemaphore(2)
def ticket():return (_epoch,task_cancel.generation())
def invalidate():
    global _epoch
    _epoch+=1
    memory_projects.reset()

def submit(note,stamp,*,conflict=None):
    if not note or stamp!=ticket() or not _slots.acquire(False):return
    def job():
        try:
            result=remember(note,stamp)
            if result.startswith("Есть другая") and conflict and stamp==ticket():conflict(result)
        finally:_slots.release()
    try:threading.Thread(target=job,name="JarvisNote",daemon=True).start()
    except RuntimeError:_slots.release()

def remember(note,stamp):
    if not note or stamp!=ticket():return ""
    try:
        result=mem.run("auto-write",(stamp,note),stamp[1])
        return result if result.startswith(("Учёл","Есть другая")) else ""
    except Exception:return ""

def receipt(rows,stamp):
    names={"open":"открытие приложения","minimize":"сворачивание окна","close":"закрытие окна",
        "youtube":"переход на ютуб","search":"переход к результатам поиска","volume":"изменение громкости",
        "media_play":"воспроизведение","media_pause":"пауза видео","spn_next":"переход к серии"}
    if rows and all(row.confirmed for row in rows):
        ops=[names[x.op] for x in rows if x.op in names]
        if ops:submit(("выполнено","итог плана "+ops[-1],"подтверждено шагов "+str(len(rows))),stamp)

def mode(db,create=False):
    if not create and not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='auto_policy'").fetchone():return False
    if create:db.execute("CREATE TABLE IF NOT EXISTS auto_policy(id INTEGER PRIMARY KEY CHECK(id=1),active INTEGER NOT NULL)")
    if create:db.execute("INSERT OR IGNORE INTO auto_policy VALUES(1,0)")
    return db.execute("SELECT active FROM auto_policy WHERE id=1").fetchone()==(1,)

def control(db,op,q,fts):
    active=mode(db,op=="on")
    if op=="on":
        db.execute("UPDATE config SET enabled=1")
        db.execute("UPDATE auto_policy SET active=1")
        return "Автоматическая память включена. Локально сохраняю явные предпочтения, проекты, цели, связи и подтверждённые итоги планов. До 384 записей вместе с ручными. Просмотр — «покажи автоматические записи».",False
    if op=="off":
        if not active:return "Автоматическая память выключена.",False
        db.execute("UPDATE auto_policy SET active=0")
        return "Автосбор выключен. Записи сохранены. Для удаления скажите «очисти автоматические записи».",False
    if op=="status":
        count=db.execute("SELECT count(*) FROM notes WHERE source LIKE 'auto:%'").fetchone()[0]
        return ("Автоматическая память включена." if active else "Автоматическая память выключена.")+f" Автоматических записей: {count}.",False
    if op=="clear":
        if fts:db.execute("DELETE FROM idx WHERE rowid IN (SELECT id FROM notes WHERE source LIKE 'auto:%')")
        db.execute("DELETE FROM notes WHERE source LIKE 'auto:%'")
        return "Автоматические записи удалены. Ручные записи сохранены.",True
    if op=="list":
        import time
        offset=int(q or 0)
        rows=db.execute("SELECT id,kind,label,value,stamp,source FROM notes WHERE source LIKE 'auto:%' ORDER BY id DESC LIMIT 5 OFFSET ?",(offset,))
        return "\n".join(f"№{i} · {time.strftime('%d.%m.%Y',time.localtime(t))} · {k} · {l}: {v}" for i,k,l,v,t,s in rows if k in mem.KINDS and mem.safe(l) and mem.safe(v)) or "Автоматических записей нет.",False
    if not active or db.execute("SELECT enabled FROM config").fetchone()!=(1,):return "",False
    stamp,items=q
    if not isinstance(items,tuple) or not 1<=len(items)<=4:return "",False
    if type(items[0]) is str:items=(items,)
    if len({item[1] for item in items})!=len(items):return "",False
    # One utterance, one transaction. Never silently keep a partial correction.
    db.execute("SAVEPOINT utterance")
    inserted=[]
    for note in items:
        result,_=store_one(db,stamp,note,fts)
        if not result.startswith("Учёл"):
            db.execute("ROLLBACK TO utterance")
            db.execute("RELEASE utterance")
            return result,False
        if "№" in result:inserted.append(result.split("№")[-1].rstrip("."))
    db.execute("RELEASE utterance")
    if len(items)==1 or not inserted:return result,False
    return "Учёл в автоматической памяти. Новые записи №"+", ".join(inserted)+".",False

def store_one(db,stamp,note,fts):
    kind,label,value=note
    if stamp!=ticket() or kind not in mem.KINDS or not mem.safe(label) or not mem.safe(value):return "",False
    if len(label)>64:return "",False
    row=db.execute("SELECT id,value,source,stamp FROM notes WHERE canonical=?",(label,)).fetchone()
    if row:
        if row[1]==value:
            if row[2].startswith("auto:"):
                import time
                now=int(time.time())
                if now-row[3]>=86400:db.execute("UPDATE notes SET stamp=? WHERE id=?",(now,row[0]))
            return "Учёл ранее.",False
        return f"Есть другая запись №{row[0]}. Оставил её без изменений. Для замены скажите «исправь запись {row[0]}: новый текст».",False
    if db.execute("SELECT count(*) FROM notes").fetchone()[0]>=mem.MAX:return "",False
    import time
    terms=" ".join(mem.words(label+" "+value+" "+kind))
    source="auto:receipt:verified" if kind=="выполнено" else "auto:user:high"
    i=db.execute("INSERT INTO notes(kind,label,value,stamp,terms,source,canonical) VALUES(?,?,?,?,?,?,?)",(kind,label,value,int(time.time()),terms,source,label)).lastrowid
    if fts:db.execute("INSERT INTO idx(rowid,terms) VALUES(?,?)",(i,terms))
    return f"Учёл в автоматической памяти. Заметка №{i}.",False

