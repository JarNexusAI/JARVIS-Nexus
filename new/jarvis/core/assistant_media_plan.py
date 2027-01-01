"""Direct-only current-player guard for approved compound plans.
No native input, raw JS, remembered episode guesses or automatic retry.
"""
from dataclasses import dataclass,replace
import re
from urllib.parse import urlsplit,parse_qsl

MEDIA_OPS=frozenset(("media_pause","media_play","media_fullscreen","spn_next"))
YT=frozenset(("youtube.com","www.youtube.com","m.youtube.com"))
SPN=frozenset(("supernatural-spn.com","www.supernatural-spn.com"))
DOC=re.compile(r"[A-Za-z0-9_-]{16,96}")
SITE_LABEL={"current":"текущий плеер","youtube":"YouTube","spn":"Сверхъестественное"}

def valid_graph_media(steps):
    """One current tab per compound, no intervening arbitrary browser nav."""
    media=[(i,s) for i,s in enumerate(steps) if s.op in MEDIA_OPS]
    if not media:return True
    if len(steps)<2 or any(s.op in ("youtube","search") for s in steps):return False
    if len({s.arg for _,s in media if s.arg!="current"})>1:return False
    previous=None
    for i,step in media:
        if previous is not None and previous not in step.requires:return False
        previous=i
    return True

def media_label(op,arg):
    if op=="spn_next":return "Открыть следующую серию Сверхъестественного (только переход)"
    labels={"media_pause":"Пауза","media_play":"Продолжить воспроизведение","media_fullscreen":"Включить полный экран"}
    return labels[op]+" — "+SITE_LABEL[arg]+" в активной связанной вкладке"

@dataclass(frozen=True)
class Target:
    site:str
    window_id:int
    tab_id:int
    url:str
    identity:object
    document_id:str|None
    episode:tuple|None=None

def _site(raw,spn):
    """A narrow subset of the exact worker media URL policy; never read titles."""
    try:
        if type(raw) is not str or not 1<=len(raw)<=2048 or any(ord(c)<=32 or ord(c)==127 for c in raw):
            return None
        u=urlsplit(raw)
        if u.scheme!="https" or u.username is not None or u.password is not None or u.port not in (None,443) or u.fragment:
            return None
        if u.hostname in SPN and not u.query:
            pos=spn.episode(raw)
            if pos and pos[0] and spn.step(*pos,0)==pos:return "spn",pos
        if u.hostname in YT and u.path=="/watch":
            pairs=parse_qsl(u.query,keep_blank_values=True,strict_parsing=True)
            fields=dict(pairs)
            if len(fields)!=len(pairs) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",fields.get("v","")):return None
            checks={"v":r"[A-Za-z0-9_-]{11}","list":r"[A-Za-z0-9_-]{5,96}",
                    "index":r"\d{1,8}","start":r"\d{1,8}","t":r"[0-9hms]{1,16}"}
            if all(k in checks and re.fullmatch(checks[k],v) for k,v in pairs):return "youtube",None
    except (ValueError,TypeError,IndexError,OverflowError):pass
    return None

_MESSAGES={
 "manual":"Плеер недоступен. Подключите расширение в нужном окне; проверку сайта и разрешение плеера выполните вручную.",
 "target":"Активная подтверждённая вкладка плеера не найдена. Выберите конкретное видео или серию.",
 "stale":"Вкладка или документ изменились. Команда не отправлена повторно.",
 "cancel":"Команда отменена. Проверьте плеер, если действие уже было отправлено.",
 "unconfirmed":"Плеер не подтвердил результат. Проверьте его перед повтором.",
 "last":"Следующей серии нет.",
 "navigation":"Переход к серии не подтверждён. Проверьте вкладку перед повтором.",
}
def failure(code,message=None):
    return {"ok":False,"media_status":code,"message":message if message else _MESSAGES[code]}

def _state_ok(state):
    return type(state) is dict and all(type(state.get(k)) is bool for k in ("paused","fullscreen","ended"))

class MediaSession:
    """Bound to the active exact player after plan confirmation.
    A successful explicit same-tab episode navigation is the only allowed
    change of URL. A new document is then bound by a read-only player probe.
    """
    def __init__(self,steps,*,adapter=None,media=None,spn=None):
        from jarvis import task_cancel
        self._generation=task_cancel.generation()
        self.expected=next((s.arg for s in steps if s.op in MEDIA_OPS and s.arg!="current"),"current")
        self.target=None
        self.problem=None
        self.adapter,self.media,self.spn=adapter,media,spn

    def _backend(self):
        if self.adapter is None:
            from .. import browser_extension_adapter
            self.adapter=browser_extension_adapter
        if self.media is None:
            from .. import browser_extension_media
            self.media=browser_extension_media
        if self.spn is None:
            from .. import spn
            self.spn=spn

    def _exception(self,exc,code="unconfirmed"):
        # Existing direct player adapter supplies fixed, localized errors.
        # Never include arbitrary/native exception text or a private URL.
        typ=getattr(self.media,"MediaUnavailable",None)
        if typ is not None and type(exc) is typ:
            message=str(exc)
            if 1<=len(message)<=420 and message.isprintable() and not re.search(r"https?://|[A-Za-z]:\\",message):
                return failure(code,message)
        return failure(code)

    def _tab_target(self,tab):
        if type(tab) is not dict or tab.get("extension") is not True or tab.get("active") is not True:
            raise ValueError("current target")
        identity=self.adapter.pin(tab)
        if (type(identity) is not dict or set(identity)!={"windowId","tabId","expectedUrl"}
                or type(identity["windowId"]) is not int or identity["windowId"]<0
                or type(identity["tabId"]) is not int or identity["tabId"]<0
                or identity["windowId"]!=tab.get("windowId") or identity["tabId"]!=tab.get("tabId")
                or identity["expectedUrl"]!=tab.get("url")):raise ValueError("invalid pin")
        found=_site(identity["expectedUrl"],self.spn)
        if found is None:raise ValueError("unsupported player")
        site,pos=found
        if self.expected!="current" and site!=self.expected:raise ValueError("wrong player")
        return Target(site,identity["windowId"],identity["tabId"],identity["expectedUrl"],
                      dict(identity),None,pos)

    def _probe(self,target,stopped):
        if stopped():return None,failure("cancel")
        try:
            # Existing worker checks exact active tab, URL and optional pinned
            # document, including provider frame grants and manual challenges.
            doc,state=self.media._request(dict(target.identity),"probe",target.document_id)
            if stopped():return None,failure("cancel")
            if (type(doc) is not str or not DOC.fullmatch(doc) or not _state_ok(state)
                    or target.document_id is not None and target.document_id!=doc):
                return None,failure("stale")
            self.target=replace(target,document_id=doc)
            return state,None
        except Exception as exc:
            return None,failure("cancel") if stopped() else self._exception(exc,"manual" if target.document_id is None else "stale")

    def bind(self,stopped):
        """Read-only first target. Called once after the displayed plan is approved."""
        if stopped():self.problem=failure("cancel");return
        try:
            self._backend()
            if self.adapter.enabled() is not True or self.media.enabled() is not True:
                self.problem=failure("manual");return
            tab=self.adapter.current()
            if stopped():self.problem=failure("cancel");return
            self.target=self._tab_target(tab)
            _,problem=self._probe(self.target,stopped)
            self.problem=problem
        except Exception as exc:
            typ=getattr(self.adapter,"ExtensionUnavailable",None)
            code="manual" if typ is not None and type(exc) is typ else "target"
            self.problem=failure("cancel") if stopped() else self._exception(exc,code)

    def execute(self,step,stopped,*,cancel_events=None):
        if cancel_events is not None:
            from jarvis import task_cancel
            import threading
            if (type(cancel_events) is not tuple or len(cancel_events)!=2
                    or cancel_events[0] is cancel_events[1]
                    or not all(isinstance(event,threading.Event) for event in cancel_events)):
                return failure("cancel")
            owner_stopped=stopped
            stopped=lambda:(not task_cancel.current(self._generation) or not task_cancel.admitted() or owner_stopped())
        if stopped():return failure("cancel")
        if step.op not in MEDIA_OPS or step.arg not in SITE_LABEL:return failure("target")
        if self.problem is not None:return self.problem
        target=self.target
        if target is None or (step.arg!="current" and step.arg!=target.site):return failure("target")
        state,problem=self._probe(target,stopped)
        if problem:return problem
        target=self.target # pinned document, never retarget a stale document
        if step.op=="spn_next":
            return self._next(target,stopped)
        desired={"media_pause":("pause","paused",True),"media_play":("play","paused",False),
                 "media_fullscreen":("fullscreen","fullscreen",True)}.get(step.op)
        if desired is None:return failure("target")
        action,field,want=desired
        if state[field] is want and (action!="play" or not state["ended"]):
            return not stopped() # no unnecessary mutation
        if stopped():return failure("cancel")
        try:
            # One exact typed mutation, carrying the very same document ID.
            if cancel_events is None:
                doc,after=self.media._request(dict(target.identity),action,target.document_id)
            else:
                doc,after=self.media._request_guarded(dict(target.identity),action,target.document_id,
                    cancel_check=stopped,cancel_events=cancel_events)
            if stopped():return failure("cancel")
            if (doc!=target.document_id or not _state_ok(after) or after[field] is not want
                    or action=="play" and after["ended"]):
                return failure("unconfirmed")
            return True
        except Exception as exc:
            return failure("cancel") if stopped() else self._exception(exc)

    def _next(self,target,stopped):
        if target.site!="spn" or target.episode is None:return failure("target")
        pos=self.spn.step(*target.episode,1)
        if pos is None:return failure("last")
        url=self.spn.address(*pos)
        if _site(url,self.spn)!=("spn",pos):return failure("navigation")
        if stopped():return failure("cancel")
        anchor={"extension":True,"active":True,"windowId":target.window_id,"tabId":target.tab_id,"url":target.url}
        try:
            # Read-only exact active anchor before one typed navigation; worker
            # rechecks same tab and old URL at send, confirms episode alias commit.
            current=self._tab_target(self.adapter.current())
            if stopped():return failure("cancel")
            if (current.window_id,current.tab_id,current.url)!=(target.window_id,target.tab_id,target.url):
                return failure("stale")
            result=self.adapter.open_url(url,new_tab=False,anchor=anchor)
            if stopped():return failure("cancel")
            new=self._tab_target(result)
            if ((new.window_id,new.tab_id)!=(target.window_id,target.tab_id)
                    or new.site!="spn" or new.episode!=pos or new.url==target.url):
                return failure("navigation")
            # A navigation changes the document. Next dependent player command
            # must independently prove the exact new episode's player; do not
            # auto-play/provision, and do not claim playback from navigation.
            self.target=new
            return {"ok":True,"readback":"episode_navigation","value":f"Переход к сезону {pos[0]}, серии {pos[1]} подтверждён. Команду воспроизведения JARVIS не отправлял."}
        except Exception as exc:
            return failure("cancel") if stopped() else self._exception(exc,"navigation")
