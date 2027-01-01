"""Explicit offline watchlist. No network, browser, model or inferred titles."""
from __future__ import annotations
import json, os, re, tempfile, threading, unicodedata
from dataclasses import dataclass
from pathlib import Path
from .schedule_storage import read_bounded, strict_json
from .privacy_metadata import private_response

MAX_ITEMS=100
MAX_TITLE=120
MAX_BYTES=64_000
_LABEL={"фильм":"фильм","сериал":"сериал"}
_SPACE=r"\s+"
# Broader reservation only to clarify malformed requests, never to execute them.
_INTENT=re.compile(r"^(?:пожалуйста\s+)?(?:добавь|добавить|запиши|убери|удали|удалить|покажи|показать|перечисли|не\s+(?:добавь|добавляй|удаляй|удали|убирай|записывай)|отмени)\b.*\bспис(?:ок|ка|ке)\s+просмотра\b",re.I|re.S)
_ADD=re.compile(r"^(?:пожалуйста\s+)?(?:добавь|добавить|запиши)\s+(фильм|сериал)\s+(.+?)\s+в\s+(?:мой\s+)?список\s+просмотра$",re.I)
_REMOVE=re.compile(r"^(?:пожалуйста\s+)?(?:убери|удали|удалить)\s+из\s+(?:моего\s+)?списка\s+просмотра\s+(фильм|сериал)\s+(.+)$",re.I)
_REMOVE_ALT=re.compile(r"^(?:пожалуйста\s+)?(?:убери|удали|удалить)\s+(фильм|сериал)\s+(.+?)\s+из\s+(?:моего\s+)?списка\s+просмотра$",re.I)
_SHOW=re.compile(r"^(?:пожалуйста\s+)?(?:покажи|показать|перечисли)\s+(?:мой\s+)?список\s+просмотра$",re.I)
_SENSITIVE=re.compile(r"\b(?:парол[ьяю]|секретн\w*\s+ключ|токен|api\s*key|password|passwd|credential|access[_ -]?token)\b|https?://|www\.|@|(?:\d[ -]?){13,}",re.I)
_REFERENCE=re.compile(r"^(?:перв(?:ый|ое|ую)|втор(?:ой|ую|ое)|трет(?:ий|ье|ью)|последн(?:ий|ее|юю)|этот|это|тот|его|её|ее|все|всё|каждый|любой|\d+)(?:\s+(?:фильм|сериал|номер))?$",re.I)
# Unquoted text with independent control syntax is not a title. Quoting
# deliberately admits literal titles with e.g. "и" or "или".
_AMBIGUOUS=re.compile(r"(?:\b(?:и|или|либо|кроме|если|затем|потом|открой|запусти|удали|добавь|включи|выключи|напомни|стоп|отмени)\b|[;\n\r])",re.I)

def _body(text):
    return text.strip().rstrip(".!?").rstrip() if isinstance(text,str) else ""

def is_request(text):
    return isinstance(text,str) and bool(_INTENT.search(_body(text)))

def title_value(raw):
    if type(raw) is not str or len(raw)>MAX_TITLE+2:return None
    raw=raw.strip()
    quoted=len(raw)>=2 and (raw[0],raw[-1]) in (('"','"'),('«','»'),('“','”'))
    if quoted:raw=raw[1:-1]
    elif _AMBIGUOUS.search(raw):return None
    if any(unicodedata.category(c).startswith("C") for c in raw):return None
    title=unicodedata.normalize("NFC"," ".join(raw.split()))
    if (not 1<=len(title)<=MAX_TITLE or not any(c.isalpha() or c.isdigit() for c in title)
            or any(c in title for c in '<>\\/={}"«»“”') or _SENSITIVE.search(title)
            or _REFERENCE.fullmatch(title)):
        return None
    return title

def title_key(value):
    return unicodedata.normalize("NFC",value).casefold()

@dataclass(frozen=True)
class Request:
    op:str
    kind:str=""
    title:str=""

def parse(text):
    if not is_request(text):return None
    body=_body(text)
    if _SHOW.fullmatch(body):return Request("show")
    for op,rx in (("add",_ADD),("remove",_REMOVE),("remove",_REMOVE_ALT)):
        hit=rx.fullmatch(body)
        if hit:
            title=title_value(hit[2])
            if title:return Request(op,hit[1].lower(),title)
    return Request("clarify")

class Watchlist:
    def __init__(self,path):
        self.path=Path(path)
        self._io=threading.Lock()
        self._boundary=threading.Lock()
        self._generation=0

    def ticket(self):
        with self._boundary:return self._generation

    def stop(self):
        with self._boundary:self._generation+=1

    def _read(self):
        raw=read_bounded(self.path,MAX_BYTES)
        if raw is None:return raw,[]
        value=strict_json(raw)
        if type(value) is not dict or set(value)!={"version","items"} or type(value["version"]) is not int or value["version"]!=1 or type(value["items"]) is not list or len(value["items"])>MAX_ITEMS:
            raise ValueError("invalid watchlist")
        keys=set()
        for item in value["items"]:
            if type(item) is not dict or set(item)!={"kind","title"} or type(item["kind"]) is not str or item["kind"] not in _LABEL or type(item["title"]) is not str or title_value('"'+item["title"]+'"')!=item["title"]:
                raise ValueError("invalid watchlist item")
            key=(item["kind"],title_key(item["title"]))
            if key in keys:raise ValueError("duplicate watchlist")
            keys.add(key)
        return raw,value["items"]

    def _commit(self,raw,items,ticket):
        payload=json.dumps({"version":1,"items":items},ensure_ascii=False,indent=2).encode("utf8")
        if len(payload)>MAX_BYTES:raise ValueError("watchlist too large")
        temp=None
        try:
            with tempfile.NamedTemporaryFile(mode="wb",prefix=self.path.name+".",suffix=".tmp",dir=self.path.parent,delete=False) as stream:
                temp=Path(stream.name)
                stream.write(payload);stream.flush();os.fsync(stream.fileno())
            if read_bounded(self.path,MAX_BYTES)!=raw:raise OSError("watchlist changed")
            with self._boundary:
                if ticket!=self._generation:return False
                os.replace(temp,self.path)
                return True
        finally:
            if temp is not None:
                try:temp.unlink(missing_ok=True)
                except OSError:pass

    def handle(self,request,ticket):
        if type(request) is not Request or request.op not in ("show","add","remove","clarify"):
            return "Уточните команду списка просмотра."
        if request.op=="clarify":return "Укажите точное название одного фильма или сериала. Например: добавь фильм «Интерстеллар» в список просмотра. Ничего не изменено."
        if request.op!="show" and (type(request.kind) is not str or request.kind not in _LABEL or type(request.title) is not str or title_value('"'+request.title+'"')!=request.title):
            return "Укажите допустимое точное название. Ничего не изменено."
        with self._io:
            if type(ticket) is not int or ticket!=self.ticket():return "Команда списка просмотра отменена."
            try:
                raw,items=self._read()
                if type(ticket) is not int or ticket!=self.ticket():return "Команда списка просмотра отменена."
                if request.op=="show":
                    if not items:return "Список просмотра пуст."
                    return private_response("Список просмотра ("+str(len(items))+"): "+ "\n".join(f"{n}. {item['kind']}: {item['title']}" for n,item in enumerate(items,1)))
                key=(request.kind,title_key(request.title))
                matches=[n for n,item in enumerate(items) if (item["kind"],title_key(item["title"]))==key]
                if request.op=="add":
                    if matches:return "Уже есть в списке просмотра."
                    if len(items)>=MAX_ITEMS:return "Список просмотра заполнен (100 названий)."
                    items.append({"kind":request.kind,"title":request.title})
                else:
                    if len(matches)!=1:return "Точного совпадения нет. Ничего не удалено."
                    items.pop(matches[0])
                if not self._commit(raw,items,ticket):return "Команда списка просмотра отменена."
                return "Добавлено в список просмотра." if request.op=="add" else "Удалено из списка просмотра."
            except (OSError,ValueError,TypeError,KeyError,RecursionError):
                return "Не удалось безопасно прочитать или сохранить список просмотра. Проверьте файл списка; исходные данные не перезаписаны."

_service=None
_service_lock=threading.Lock()
def service():
    global _service
    with _service_lock:
        if _service is None:
            from .paths import data_path
            _service=Watchlist(data_path("watchlist.json"))
        return _service

def stop():
    # No creation of profile data merely because STOP was called.
    with _service_lock:
        if _service is not None:_service.stop()
