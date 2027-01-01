"""Bounded extractive local retrieval. No generation, network, action or persistence."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import re
import threading
import unicodedata
import uuid

from .assistant_learning import LearningError, guard_local_parent
from .command_catalog import build_catalog
from .schedule_storage import read_bounded
from .local_ai import MAX_REFERENCE_EVIDENCE

MAX_DOCS=4
MAX_DOC_BYTES=128*1024
MAX_DOC_PASSAGES=512
MAX_PASSAGE=540
MAX_HITS=5
_STOP=frozenset("как что где для мне надо нужно хочу можно ли и в на с со о об по из к это этот эта эти у я ты jar джарвис".split())


# Explicit read-only chat route; no generic "найди" or inferred intent.
_REQUEST=re.compile(r"^(?:найди\s+в\s+базе\s+знаний|поиск\s+по\s+базе\s+знаний)(?:\s*[:,—–-]\s*|\s+|[.!?]\s*$|$)",re.I)
_PREFIX=re.compile(r"^(?:/ai|/ии|ии|qwen|спроси нейросеть|чат с ии)(?=$|[ ,:])[, :]*",re.I)


_EXPLAIN=re.compile(r"^объясни\s+по\s+справочнику\s+jarvis(?:\s*[:,—–-]\s*|\s+|[.!?]\s*$|$)",re.I)

def explain_query(raw):
    if not isinstance(raw,str):return None
    text=raw.strip()
    prefix=_PREFIX.match(text)
    if prefix:text=text[prefix.end():].strip()
    match=_EXPLAIN.match(text)
    return text[match.end():].strip() if match else None


def chat_query(raw):
    """None: another command; empty string: explicit query missing its terms."""
    if not isinstance(raw,str):return None
    text=raw.strip()
    prefix=_PREFIX.match(text)
    if prefix:text=text[prefix.end():].strip()
    match=_REQUEST.match(text)
    return text[match.end():].strip() if match else explain_query(text)


@dataclass(frozen=True, slots=True)
class Passage:
    source: str   # "catalog", "manual" or an explicitly selected document id
    title: str
    location: str
    text: str


@dataclass(frozen=True, slots=True)
class Document:
    id: str
    title: str
    passages: tuple


def _words(text):
    return tuple(re.findall(r"[\w]+",text.casefold().replace("ё","е")))


def _query(query):
    if (type(query) is not str or not query.strip() or len(query)>180 or
            any(unicodedata.category(c).startswith("C") for c in query)):
        raise LearningError("invalid_text")
    all_words=_words(query)
    return tuple(dict.fromkeys(w for w in all_words if w not in _STOP))[:24] or all_words[:24]


def _plain(raw):
    try:
        text=raw.decode("utf-8-sig",errors="strict")
    except UnicodeError as exc:
        raise LearningError("invalid_document") from exc
    if any(unicodedata.category(c).startswith("C") and c not in "\r\n\t" for c in text):
        raise LearningError("invalid_document")
    return text


def _chunks(source,title,text,limit):
    result=[]
    buffer=[]
    first=last=0
    size=0
    def flush():
        if buffer:
            result.append(Passage(source,title,f"строки {first}–{last}","\n".join(buffer)))
    for line_no,line in enumerate(text.splitlines(),1):
        line=line.rstrip()
        if not line.strip():
            if buffer:
                flush();buffer=[];size=0
            if len(result)>limit:break
            continue
        pieces=[]
        while len(line)>MAX_PASSAGE:
            cut=line.rfind(" ",MAX_PASSAGE//2,MAX_PASSAGE)
            cut=cut+1 if cut!=-1 else MAX_PASSAGE
            pieces.append(line[:cut]);line=line[cut:]
        if line:pieces.append(line)
        for piece in pieces:
            if buffer and size+1+len(piece)>MAX_PASSAGE:
                flush();buffer=[];size=0
            if len(result)>limit:break
            if not buffer:first=line_no
            last=line_no;size+=len(piece)+(1 if buffer else 0);buffer.append(piece)
        if len(result)>limit:break
    if buffer and len(result)<=limit:flush()
    if len(result)>limit:
        raise LearningError("document_capacity")
    return tuple(result)


def _safe_text_file(path,max_bytes):
    path=guard_local_parent(path)
    if path.suffix.lower() not in (".txt",".md"):
        raise LearningError("invalid_document")
    try:
        raw=read_bounded(path,max_bytes)
    except OSError as exc:
        raise LearningError("invalid_document") from exc
    if not raw:
        raise LearningError("invalid_document")
    return _plain(raw)


def _score(tokens,passage):
    title=set(_words(passage.title))
    content=set(_words(passage.text))
    hits=weight=0
    for token in tokens:
        if token in content:
            hits+=1;weight+=3+(2 if token in title else 0)
        elif len(token)>=4 and any(len(word)>=4 and
                     (word.startswith(token) or token.startswith(word)) for word in content):
            hits+=1;weight+=1
        elif passage.source=="catalog" and token in title:
            hits+=1;weight+=2
    return hits,weight


class KnowledgeBase:
    """App reference + explicit session-only plain-text selections."""
    def __init__(self,*,include_manual=True):
        rows=[]
        for e in build_catalog(()):
            title=f"{e.category}: {e.title}"
            body="\n".join(x for x in (("Команда по справочнику: "+e.command) if e.command else "",
                                      e.description) if x)
            if body:
                rows.append(Passage("catalog",title,e.id,body[:MAX_PASSAGE]))
        if include_manual:
            # Fixed installed app resource, never a directory scan.
            path=Path(__file__).resolve().parents[1]/"JARVIS_commands.txt"
            try:
                text=_safe_text_file(path,MAX_DOC_BYTES)
                rows.extend(_chunks("manual","JARVIS_commands.txt (справочные сведения)",text,MAX_DOC_PASSAGES))
            except LearningError:
                pass  # catalog remains available; no external fallback
        self._app=tuple(rows)
        self._docs=[]
        self._lock=threading.RLock()
        self._revision=0

    def documents(self):
        with self._lock:
            return tuple((doc.id,doc.title) for doc in self._docs)

    def add_file(self,path):
        with self._lock:
            if len(self._docs)>=MAX_DOCS:
                raise LearningError("document_capacity")
            revision=self._revision
        path=guard_local_parent(path)
        title=path.name
        if len(title)>160 or any(unicodedata.category(c).startswith("C") for c in title):
            raise LearningError("invalid_document")
        text=_safe_text_file(path,MAX_DOC_BYTES)
        doc_id="local:"+uuid.uuid4().hex[:12]
        passages=_chunks(doc_id,title,text,MAX_DOC_PASSAGES)
        if not passages:
            raise LearningError("invalid_document")
        with self._lock:
            if revision!=self._revision:raise LearningError("stale_knowledge")
            if len(self._docs)>=MAX_DOCS:
                raise LearningError("document_capacity")
            self._docs.append(Document(doc_id,title,passages))
            self._revision+=1
        return doc_id,len(passages)

    def remove_document(self,doc_id):
        with self._lock:
            self._docs=[d for d in self._docs if d.id!=doc_id]
            self._revision+=1

    def clear_documents(self):
        with self._lock:
            self._docs.clear()
            self._revision+=1

    def search(self,query,limit=MAX_HITS):
        # Compatibility for the original dialog API.
        with self._lock:
            corpus=(*self._app,*(p for d in self._docs for p in d.passages))
        return self._rank(query,corpus,limit)

    def search_chat(self,query,*,allow_documents=False,limit=MAX_HITS):
        """Selected documents only when explicitly allowed; otherwise fixed reference.
        Never fall back to broad app results when selected documents have no hit.
        """
        with self._lock:
            revision=self._revision
            corpus=(tuple(p for d in self._docs for p in d.passages)
                    if allow_documents and self._docs else self._app)
        hits=self._rank(query,corpus,limit)
        with self._lock:
            if revision!=self._revision:raise LearningError("stale_knowledge")
        return hits

    def search_reference(self,query):
        # Fixed installed catalog/manual only. No private document search, ever.
        return self._rank(query,self._app,3)

    @staticmethod
    def _rank(query,corpus,limit):
        if type(limit) is not int or not 1<=limit<=MAX_HITS:
            raise LearningError("invalid_value")
        tokens=_query(query)
        ranked=[]
        for index,passage in enumerate(corpus):
            hits,weight=_score(tokens,passage)
            if hits:
                ranked.append((-hits,-weight,index,passage))
        ranked.sort(key=lambda x:x[:3])
        return tuple(item[3] for item in ranked[:limit])


def compact_reference(hits):
    """One complete top-ranked, built-in passage. Never truncate qualifications.
    Oversize top passage means exact extracts only, not a lower-ranked guess.
    """
    if not hits:return None
    hit=hits[0]
    # The fixed catalog has bounded self-contained command/description rows.
    # Manual splitting can leave a continuation of a long line, so retain
    # manual hits as exact displayed extracts only, never compact prompts.
    if hit.source!="catalog":return None
    text=f"{hit.source}:{hit.location}\n{hit.text}"
    return text if len(text)<=MAX_REFERENCE_EVIDENCE and hit.text.strip() else None


def format_hits(hits):
    """Fixed plain-text citation framing. Source text is quoted verbatim only."""
    if not hits:return "Совпадений в доступных источниках нет."
    rows=[]
    for hit in hits[:MAX_HITS]:
        # Distinguish same-basename selections without reading/revealing paths.
        source=hit.title
        if hit.source.startswith("local:"):source+=f" [док. {hit.source[6:12]}]"
        rows.append(f"Источник: {source} ({hit.location})\n«{hit.text}»")
    return "\n\n".join(rows)
