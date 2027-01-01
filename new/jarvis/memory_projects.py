"""Bounded relational reads over existing notes. No new store, no action handles."""
import re,time
from . import task_cancel
from . import semantic_memory as mem
from .memory_language import NAME,PROPERTY,entity

_focus=None  # (generation, monotonic limit, name, supporting row id)
def reset():
    global _focus
    _focus=None

def focus_after_write(db,items,generation):
    """No stored handle or instructions. Follow-ups can only read the named subject."""
    global _focus
    if isinstance(items[0],str):items=(items,)
    subjects={}
    for kind,label,value in items:
        _,name,_=info(label,value)
        if name and entity(name):subjects[name]=label
    if len(subjects)!=1:
        reset()
        return
    name,label=next(iter(subjects.items()))
    row=db.execute("SELECT id FROM notes WHERE canonical=?",(label,)).fetchone()
    if row and task_cancel.current(generation):
        _focus=(generation,time.monotonic()+120,name,row[0])

def selector(v):
    if not isinstance(v,str) or len(v)>180:return
    if v in ("а цель","а статус","а язык","а приоритет","а зависимости"):
        return ("зависимость" if v=="а зависимости" else v[2:]),None
    v=re.sub(r"^(?:а |скажи,? |расскажи,? )","",v,1)
    v=re.sub(r"^(?:что ты помнишь |что помнишь )","",v)
    implicit={"на чем он написан":"язык","на каком языке он написан":"язык","какая у него цель":"цель",
              "какой у него статус":"статус","какой у него приоритет":"приоритет","от чего он зависит":"зависимость",
              "что ему нужно":"зависимость","кто от него зависит":"обратно","какие проекты от него зависят":"обратно",
              "что с ним":"все","что о нем известно":"все","его цель":"цель","его статус":"статус","какая у него база данных":"база данных","какой у него язык":"язык","что мы о нем знаем":"все"}
    if v in implicit:return implicit[v],None
    m=re.fullmatch(r"(?:какой|какая|какие) (цвет|версия|срок|сроки|тема|дедлайн) (?:у |для )?проекта "+NAME,v)
    if m and entity(m[2]):return m[1],m[2]
    m=re.fullmatch(r"(?:какие проекты зависят от|что зависит от|кто зависит от|для каких проектов нужен|каким проектам нужен) (?:проекта? )?"+NAME,v)
    if m and entity(m[1]):return "обратно",m[1]
    m=re.fullmatch(r"(?:от чего зависит проект|какие зависимости у проекта|от какого проекта зависит проект|какой проект нужен для проекта|что нужно для проекта|зависимость проекта) "+NAME,v)
    if m and entity(m[1]):return "зависимость",m[1]
    m=re.fullmatch(r"(?:на чем (?:написан|пишем|мы пишем)|на каком языке (?:написан|пишем|мы пишем|разрабатывается)) проект "+NAME,v)
    if m and entity(m[1]):return "язык",m[1]
    m=re.fullmatch(r"(?:(?:какой|какая|каков|какова|какой сейчас|какая сейчас) )?(язык|цель|задача|статус|этап|база данных|редактор|приоритет) (?:у |для )?проекта "+NAME,v)
    if m and entity(m[2]):return ("цель" if m[1]=="задача" else m[1]),m[2]
    m=re.fullmatch(r"(?:что мы обсуждали о проекте|что мы решили по проекту|что (?:ты )?знаешь о проекте|что известно о проекте|что с проектом|сводка по проекту|про проект|о проекте|по проекту|проект) "+NAME,v)
    if m and entity(m[1]):return "все",m[1]

def stems(name):
    # Compare whole names; fold inflected endings only when no exact name exists.
    def stem(word):
        if len(word)<4 or not re.fullmatch("[а-я]+",word):return word
        return re.sub(r"(?:ого|ему|ому|его|ым|им|ом|ем|ая|ую|ой|ый|ий|а|я|ы|и|е|у|ю|ь)$","",word)
    return tuple(stem(w) for w in name.split())

def info(label,value):
    if label=="рабочий проект":return "проект",value,None
    if label=="цель" and " проект " in value:return "цель",value.split(" проект ",1)[1],None
    if label.startswith("проект "):return "факт",label[7:],None
    for key in (*PROPERTY,"цвет","версия","срок","сроки","тема","дедлайн"):
        prefix=key+" проекта "
        if label.startswith(prefix):
            other=value.removeprefix("проект ") if key=="зависимость" else None
            return key,label[len(prefix):],other
    return "",None,None

def read(db,scope,gen):
    global _focus
    field,wanted=scope
    now=time.time()
    data=[];names=set()
    for i,k,l,v,t,src in db.execute("SELECT id,kind,label,value,stamp,source FROM notes WHERE stamp BETWEEN ? AND ? ORDER BY id DESC LIMIT ?",(now-365*86400,now,mem.MAX)):
        if k not in mem.KINDS or k=="предположение" or not isinstance(l,str) or not isinstance(v,str) or not isinstance(t,int):continue
        key,name,other=info(l,v)
        if not name and k in ("задача","связь","обсуждение") and " проект " in v:
            name=v.split(" проект ",1)[1]
            key="упоминание"
        if not name or len(name)>40 or len(l)>64 or len(v)>200:continue
        names.add(name)
        if other and len(other)<=40:names.add(other)
        data.append((key,name,other,(int(src=="user"),i,k,l,v,t)))
    if not wanted:
        ref=_focus
        if not ref or ref[0]!=gen or time.monotonic()>=ref[1] or not any(ref[2] in (name,other) and row[1]==ref[3] for _,name,other,row in data):
            reset()
            return [],"Уточните название проекта."
        wanted=ref[2]
    if wanted not in names:
        root=stems(wanted)
        matches=sorted(n for n in names if stems(n)==root and entity(n))
        if len(matches)>1:
            reset()
            return [],"Уточните проект: "+", ".join(matches[:4])+"."
        if not matches:
            reset()
            return [],"Не нашёл сведений о таком проекте."
        wanted=matches[0]
    selected=[]
    for key,name,other,row in data:
        if field=="обратно":
            if other!=wanted:continue
        elif name!=wanted:continue
        elif field not in ("все",key):
            if key!="факт" or field not in row[4].split():continue
        if entity(name) and mem.safe(row[3]) and mem.safe(row[4]):selected.append(row)
    if not selected:
        # Missing property is not a topic change. Retain only the already proven name.
        evidence=next((row[1] for _,name,other,row in data if wanted in (name,other)),None)
        if evidence and task_cancel.current(gen):_focus=(gen,time.monotonic()+120,wanted,evidence)
        else:reset()
        return [],"По проекту «"+wanted+"» нет такой записи."
    selected.sort(reverse=True)
    if gen==task_cancel.generation():_focus=(gen,time.monotonic()+120,wanted,selected[0][1])
    return selected,""

