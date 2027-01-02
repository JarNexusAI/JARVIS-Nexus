"""RAM-only evidence of two confirmed YouTube selections; no replay authority."""
from __future__ import annotations
import hashlib
import re
from urllib.parse import parse_qsl, urlsplit

TTL = 120.0
# Same exact search syntax already admitted by the direct search route.
SEARCH = re.compile(r"(?:\u043e\u0442\u043a\u0440\u043e\u0439|\u043d\u0430\u0439\u0434\u0438|\u043f\u043e\u0438\u0449\u0438|\u043f\u043e\u043a\u0430\u0436\u0438) (?:\u043c\u043d\u0435 )?\u0432 (?:\u044e\u0442\u0443\u0431\u0435?|youtube) .+")
def digest(value):
    return hashlib.sha256(value.encode("utf-8")).digest()

def scope(tab,query,peer):
    if (type(tab) is not dict or tab.get("active") is not True or tab.get("extension") is not True
            or any(type(tab.get(k)) is not int or tab[k]<0 for k in ("windowId","tabId"))
            or type(query) is not str or not 1<=len(query)<=180 or peer is None):
        return None
    try:
        from .browser_bridge import _youtube_search_match
        if not _youtube_search_match(tab.get("url"),query):return None
        return (peer,tab["windowId"],tab["tabId"],digest(query))
    except (ValueError,TypeError,UnicodeError):return None

def video(target):
    try:
        from .core.assistant_media_plan import DOC
        if target.site!="youtube" or type(target.document_id) is not str or not DOC.fullmatch(target.document_id):return None
        u=urlsplit(target.url)
        # Store only a digest of the verified video ID, not the original URL.
        # Reject playlist/queue/seek parameters rather than infer history.
        fields=parse_qsl(u.query,keep_blank_values=True,strict_parsing=True)
        if (u.scheme!="https" or u.hostname not in ("youtube.com","www.youtube.com","m.youtube.com")
                or u.username is not None or u.password is not None or u.port not in (None,443)
                or u.path!="/watch" or u.fragment or len(fields)!=1 or fields[0][0]!="v"
                or not re.fullmatch(r"[A-Za-z0-9_-]{11}",fields[0][1])):return None
        return (target.window_id,target.tab_id,digest(fields[0][1]),digest(target.document_id))
    except (AttributeError,ValueError,TypeError,UnicodeError):return None

class Sequence:
    """Session lock is held by the owner; no I/O, no history retrieval API."""
    def __init__(self,clock):
        self.clock=clock;self.clear()
    def clear(self):
        self.scope=None;self.first=None;self.last=None;self.deadline=0
        self.generation=None;self.state="empty"
    def expire(self,generation):
        if self.generation is not None and (generation!=self.generation or self.clock()>=self.deadline):
            self.clear()
    def begin(self,text,reference,generation):
        self.expire(generation)
        # Only a new explicit search, then an explicit selection, or benign
        # existing contextual read/player reference may retain evidence.
        from .youtube_result_intent import parse
        from . import youtube_search_intent
        play=youtube_search_intent.playback_request(text)
        if (SEARCH.fullmatch(text) or youtube_search_intent.ordinal_request(text)
                or play is not None and play.query is not None
                or youtube_search_intent.host_search_action(text)
                or (youtube_search_intent.is_short_search(text)
                                    and youtube_search_intent.query(text) is not None)):
            if self.state=="await_search":self.clear()
            self.state="await_search"
        elif reference in ("previous","pause","continue","recall","task_status"):
            if self.state!="selected":self.clear()
        else:
            r=parse(text)
            if self.state!="search" or not (play is not None and play.query is None or r and r.kind in ("ordinal","title","deictic_ordinal")):
                self.clear()
        if self.generation is None and self.state!="empty":
            self.generation=generation;self.deadline=self.clock()+TTL
    def searched(self,tab,query,peer,generation):
        self.expire(generation)
        candidate=scope(tab,query,peer)
        if candidate is None or self.state!="await_search":
            self.clear();return False
        if self.scope!=candidate:
            self.first=self.last=None
            self.deadline=self.clock()+TTL
        self.scope=candidate;self.generation=generation;self.state="search"
        return True
    def selected(self,target,peer,generation):
        self.expire(generation)
        item=video(target)
        if self.state!="search" or self.scope is None or item is None or (peer,*item[:2])!=self.scope[:3]:
            self.clear();return False
        # A same-video repeat is not a previous item; a third distinct item
        # drops older evidence. Exactly the immediately preceding different
        # confirmed selection is retained, only in this scope.
        self.first=self.last if self.last is not None and self.last[2]!=item[2] else None
        self.last=item;self.state="selected"
        return True
    def available(self,target,peer,generation):
        self.expire(generation)
        item=video(target)
        return (self.state=="selected" and self.scope is not None and self.first is not None
                and self.last==item and (peer,*item[:2])==self.scope[:3])
