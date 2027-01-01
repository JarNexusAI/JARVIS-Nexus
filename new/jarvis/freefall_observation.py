"""Freefall-inspired named, read-only current media observation.

No screenshots, raw DOM, generic UI automation, titles, URLs or input.
Only an explicit host request may activate observation. The resulting
closed metadata is not execution authority, a replay token or watch-time
proof; it is a fresh two-sample report from the existing paired extension.
"""
from __future__ import annotations
from dataclasses import dataclass
import re
import threading
import time

APPS={"youtube":"YouTube","ютуб":"YouTube","сверхъестественное":"spn","supernatural":"spn","спн":"spn"}
APP_KEYS=frozenset({"youtube","spn"})
LABELS={"youtube":"YouTube","spn":"Сверхъестественное"}
STATES=frozenset({"confirmed","unavailable","stale","cancelled","unstable","unsupported","timeout","busy"})
PLAYBACK=frozenset({"paused","unpaused","ended"})
DOC=re.compile(r"[A-Za-z0-9_-]{16,96}\Z")
# Exact whole user utterance only. No ambient/implicit observation, aliases,
# multi-action grammar, arbitrary app keys, or model-supplied UI targets.
REQUEST=re.compile(r"(?:проверь состояние плеера|покажи состояние плеера|что сейчас с плеером|проверь плеер|почему не работает плеер) (youtube|ютуб|сверхъестественное|supernatural|спн)\Z",re.I)
TOTAL_SECONDS=8.0
PER_READ_SECONDS=3.0
_STATE_KEYS=frozenset({"paused","ended","currentTime","duration","volume","muted","rate","captions","captionTracks","fullscreen"})
_PUBLIC_FIELDS=("paused","ended","muted","fullscreen","captions")
# Closed local diagnostics. Raw error strings, URL/title, document IDs and
# remote page labels never become diagnostics or user-facing instructions.
_DIAGNOSTIC_STATUS={
    "direct_off":"unavailable","not_paired":"unavailable","version_mismatch":"unavailable",
    "address_hidden":"unsupported","wrong_site":"unsupported",
    "manual_required":"unavailable","provider_permission":"unavailable",
    "provider_missing":"unavailable","provider_ambiguous":"unavailable","provider_unavailable":"unavailable",
    "player_missing":"unavailable","player_ambiguous":"unavailable","player_not_ready":"unavailable",
    "ad_active":"unavailable","challenge_unverified":"unavailable","player_document_unavailable":"unavailable",
}
_UNAVAILABLE_REASONS=frozenset({"player_missing","player_ambiguous","player_not_ready","ad_active","challenge_unverified",
                             "provider_missing","provider_ambiguous","provider_unavailable"})
_SPN_REASONS=frozenset({"provider_missing","provider_ambiguous","provider_unavailable","provider_permission","manual_required"})
_MEDIA_KEYS=frozenset({"windowId","tabId","url","documentId","status"})
_STALE_CODES=frozenset({"STALE_TARGET","STALE_DOCUMENT","STALE_PROVIDER_DOCUMENT","TAB_UNAVAILABLE","WINDOW_UNAVAILABLE"})

@dataclass(frozen=True)
class Observation:
    app_key:str
    status:str
    playback:str|None=None
    muted:bool|None=None
    fullscreen:bool|None=None
    captions:bool|None=None
    diagnostic:str|None=None
    def __post_init__(self):
        if self.app_key not in APP_KEYS or self.status not in STATES:raise ValueError("Invalid observation")
        if self.diagnostic is not None and (type(self.diagnostic) is not str or _DIAGNOSTIC_STATUS.get(self.diagnostic)!=self.status):raise ValueError("Invalid diagnostic")
        if self.diagnostic in _SPN_REASONS and self.app_key!="spn":raise ValueError("Wrong diagnostic site")
        if self.diagnostic=="ad_active" and self.app_key!="youtube":raise ValueError("Wrong diagnostic site")
        if self.status=="confirmed":
            if self.playback not in PLAYBACK or any(type(x) is not bool for x in (self.muted,self.fullscreen,self.captions)):
                raise ValueError("Invalid media state")
        elif any(x is not None for x in (self.playback,self.muted,self.fullscreen,self.captions)):
            raise ValueError("Unconfirmed evidence cannot supply state")
    def public_data(self):
        return {"app_key":self.app_key,"status":self.status,"playback":self.playback,
                "muted":self.muted,"fullscreen":self.fullscreen,"captions":self.captions}

def parse_request(text):
    if type(text) is not str or len(text)>110 or any(ord(c)<32 or 127<=ord(c)<160 for c in text):return None
    clean=" ".join(text.strip().casefold().replace("ё","е").split()).rstrip(".!?").strip()
    m=REQUEST.fullmatch(clean)
    if not m:return None
    return "youtube" if APPS[m[1]]=="YouTube" else "spn"

def is_request(text):return parse_request(text) is not None

class _Abort(RuntimeError):
    def __init__(self,status,diagnostic=None):self.status=status;self.diagnostic=diagnostic

def _require(condition,status):
    if condition is not True:raise _Abort(status)

class PairedMediaObserver:
    """Only fixed typed current/probe operations; no native fallback.

    BrowserBridge already attests peer version and authenticates each request.
    Its internal epoch additionally prevents mixing different pairings in
    this multi-read observation. The media transport checks active exact tab,
    URL, and provider document before/after each probe. No player identifier
    exists for generic probe, so we report matching point-in-time flags only.
    """
    def __init__(self,*,adapter=None,bridge=None,media=None,site_resolver=None,clock=time.monotonic):
        if adapter is None:
            from . import browser_extension_adapter as adapter
        if bridge is None:
            from . import browser_bridge as bridge
        if media is None:
            from . import browser_extension_media as media
        if site_resolver is None:
            from .core.assistant_media_plan import _site
            from . import spn
            site_resolver=lambda url:_site(url,spn)
        self.adapter=adapter;self.bridge=bridge;self.media=media;self.site_resolver=site_resolver;self.clock=clock
    def _observation(self,app_key,stopped):
        end=self.clock()+TOTAL_SECONDS
        epoch=None
        def fail(diagnostic):
            raise _Abort(_DIAGNOSTIC_STATUS[diagnostic],diagnostic)
        def guard():
            if stopped():raise _Abort("cancelled")
            if self.clock()>=end:raise _Abort("timeout")
            if self.adapter.enabled() is not True:fail("direct_off")
            if not self.bridge.connected():
                # Read only closed local bridge state, not a remote message.
                report=self.bridge.connection_status()
                if type(report) is dict and report.get("state") in ("version_mismatch","protocol_mismatch","legacy","expected_unavailable"):
                    fail("version_mismatch")
                fail("not_paired")
            if epoch is not None and self.bridge.observation_epoch()!=epoch:raise _Abort("stale")
        def request(op,**args):
            guard();left=end-self.clock()
            if left<.05:raise _Abort("timeout")
            try:raw=self.bridge.request(op,timeout=min(PER_READ_SECONDS,left),**args)
            except self.bridge.BridgeError as exc:
                guard()
                code=getattr(exc,"code",None)
                if op=="media":
                    if code in _STALE_CODES:raise _Abort("stale")
                    if code=="PLAYER_UNAVAILABLE":fail("player_document_unavailable")
                    if code=="UNSUPPORTED_MEDIA_SITE":fail("wrong_site")
                    if app_key=="spn":
                        if code=="PROVIDER_PERMISSION_REQUIRED":fail("provider_permission")
                        if code=="PROVIDER_AMBIGUOUS_OR_UNAVAILABLE":fail("provider_unavailable")
                        if code=="PROVIDER_UNAVAILABLE":fail("provider_unavailable")
                raise _Abort("unavailable")
            guard();return raw
        guard();epoch=self.bridge.observation_epoch()
        if type(epoch) is not bytes or len(epoch)!=32:fail("not_paired")
        # Lock request scope to the existing authenticated peer; no path or
        # version inference, and both supported extension versions retain
        # their original read-only media probe capability.
        with self.bridge.bound_peer():
            guard()
            raw=request("current")
            common={"windowId","tabId","url","active"}
            if type(raw) is not dict or set(raw) not in (common,common|{"anchorKey"}):raise _Abort("stale")
            if "anchorKey" in raw and (raw.get("url") is not None or type(raw["anchorKey"]) is not str or not DOC.fullmatch(raw["anchorKey"])):
                raise _Abort("stale")
            tab=self.adapter._tab(raw)
            if tab.get("active") is not True:raise _Abort("stale")
            # A redacted address is never probed or guessed. The opaque
            # optional anchor token is deliberately unused.
            if tab.get("url") is None:fail("address_hidden")
            if not tab.get("url"):raise _Abort("stale")
            identity=self.adapter.pin(tab)
            if type(identity) is not dict or set(identity)!={"windowId","tabId","expectedUrl"}:raise _Abort("stale")
            site=self.site_resolver(identity["expectedUrl"])
            if not site or site[0]!=app_key:fail("wrong_site")
            def probe(doc=None):
                args={**identity,"action":"probe"}
                if doc is not None:args["documentId"]=doc
                raw=request("media",**args)
                if type(raw) is not dict or not _MEDIA_KEYS<=set(raw):raise _Abort("unavailable")
                observed=raw["documentId"]
                if (type(raw["windowId"]) is not int or type(raw["tabId"]) is not int
                        or raw["windowId"]!=identity["windowId"] or raw["tabId"]!=identity["tabId"]
                        or raw["url"]!=identity["expectedUrl"] or type(observed) is not str
                        or not DOC.fullmatch(observed) or doc is not None and observed!=doc):raise _Abort("stale")
                if raw["status"]!="ok":
                    keys=set(raw)
                    if keys not in (_MEDIA_KEYS,_MEDIA_KEYS|{"reason"}):raise _Abort("unavailable")
                    status=raw["status"];reason=raw.get("reason")
                    # Only exact status/reason pairs allowed for this site.
                    # No diagnosis from a malformed reply or player action.
                    if status=="stale" and keys==_MEDIA_KEYS:raise _Abort("stale")
                    if app_key=="spn" and status=="manual_required" and keys==_MEDIA_KEYS:fail("manual_required")
                    if app_key=="spn" and status=="provider_required" and (keys==_MEDIA_KEYS or reason=="provider_permission"):fail("provider_permission")
                    if (status=="unavailable" and type(reason) is str and reason in _UNAVAILABLE_REASONS
                            and (reason not in _SPN_REASONS or app_key=="spn") and (reason!="ad_active" or app_key=="youtube")):fail(reason)
                    raise _Abort("unavailable")
                if set(raw)!=_MEDIA_KEYS|{"state"}:raise _Abort("unavailable")
                observed,state=self.media._result(raw,identity,doc)
                if type(observed) is not str or not DOC.fullmatch(observed) or (doc is not None and observed!=doc):raise _Abort("stale")
                if type(state) is not dict or set(state)!=_STATE_KEYS or any(type(state[k]) is not bool for k in _PUBLIC_FIELDS):raise _Abort("unavailable")
                return observed,tuple(state[k] for k in _PUBLIC_FIELDS)
            doc,one=probe();guard()
            second,two=probe(doc);guard()
            if second!=doc:raise _Abort("stale")
            if one!=two:raise _Abort("unstable")
            paused,ended,muted,fullscreen,captions=two
            return Observation(app_key,"confirmed","ended" if ended else "paused" if paused else "unpaused",muted,fullscreen,captions)
    def observe(self,app_key,*,consent=False,stopped=lambda:False):
        if app_key not in APP_KEYS:raise ValueError("Unsupported named observation")
        if consent is not True:return Observation(app_key,"unsupported")
        try:return self._observation(app_key,stopped)
        except _Abort as exc:
            cancelled=stopped()
            return Observation(app_key,"cancelled" if cancelled else exc.status,diagnostic=None if cancelled else exc.diagnostic)
        except Exception:
            return Observation(app_key,"cancelled" if stopped() else "unavailable")

# One synchronous user-initiated observation at a time. STOP invalidates
# the result and prevents subsequent reads; nothing is queued or persisted.
_lock=threading.Lock()
_active=None

def cancel_existing():
    with _lock:
        if _active is None:return False
        _active.set();return True

def observe_named(app_key,*,consent=False,backend=None):
    global _active
    from . import task_cancel
    generation=task_cancel.generation()
    if app_key not in APP_KEYS:raise ValueError("Unsupported named observation")
    if consent is not True:return Observation(app_key,"unsupported")
    if not task_cancel.admitted():return Observation(app_key,"cancelled")
    with _lock:
        if _active is not None:return Observation(app_key,"busy")
        event=threading.Event();_active=event
    try:
        observer=backend if backend is not None else PairedMediaObserver()
        def stopped():return event.is_set() or not task_cancel.admitted() or not task_cancel.current(generation)
        reply=observer.observe(app_key,consent=True,stopped=stopped)
        if stopped():return Observation(app_key,"cancelled")
        if type(reply) is not Observation or reply.app_key!=app_key:return Observation(app_key,"unavailable")
        return reply
    except Exception:return Observation(app_key,"cancelled" if event.is_set() or not task_cancel.admitted() or not task_cancel.current(generation) else "unavailable")
    finally:
        with _lock:
            if _active is event:_active=None

def format_result(result):
    if type(result) is not Observation:raise ValueError("Invalid observation")
    label=LABELS[result.app_key]
    if result.status!="confirmed":
        explanations={
            "direct_off":"Прямой режим браузера выключен. В настройках JARVIS подключите расширение вручную.",
            "not_paired":"Расширение не подключено. В настройках JARVIS выберите «Подключить расширение» и подтвердите код в расширении.",
            "version_mismatch":"Расширение сообщает несовместимую версию или протокол. Проверьте версию и выполните ручное подключение; 1.0.11 поддерживает базовые проверки плеера, 1.0.12 не требуется для этой команды.",
            "address_hidden":"Адрес текущей вкладки скрыт. Самостоятельно выберите вкладку с нужным видео и повторите проверку.",
            "wrong_site":"Активная вкладка не является подтвержденной страницей нужного плеера. Выберите страницу видео или серии в браузере.",
            "manual_required":"На странице требуется ручная проверка «Антибот». Пройдите ее самостоятельно в браузере, затем повторите проверку.",
            "provider_permission":"Для встроенного VK-плеера требуется отдельное разрешение. Откройте меню расширения JARVIS, проверьте видеоплеер и подтвердите доступ к нему вручную.",
            "provider_missing":"Встроенный плеер не найден. Дождитесь загрузки нужной серии и повторите проверку.",
            "provider_ambiguous":"Найдено несколько видимых встроенных плееров. Выберите нужную серию и повторите проверку.",
            "provider_unavailable":"Встроенный плеер не подтвержден. Проверьте загрузку серии и разрешение на доступ к плееру.",
            "player_missing":"Видимый плеер не найден. Откройте нужное видео или серию и дождитесь загрузки.",
            "player_ambiguous":"Найдено несколько видимых плееров. Выберите нужное видео и повторите проверку.",
            "player_not_ready":"Плеер найден, но не готов. Дождитесь загрузки; при необходимости нажмите Play вручную.",
            "ad_active":"Сейчас активна реклама. Дождитесь ее завершения и повторите проверку.",
            "challenge_unverified":"Не удалось однозначно проверить состояние страницы. Если сайт требует проверку «Антибот», выполните ее самостоятельно.",
            "player_document_unavailable":"Расширение не подтвердило документ плеера. Проверьте активную вкладку и дождитесь загрузки страницы.",
        }
        if result.diagnostic is not None:return explanations[result.diagnostic]+" Ничего не переключал."
        return {"cancelled":"Наблюдение отменено.","busy":"Уже выполняется наблюдение.","unstable":"Состояние плеера изменилось во время проверки. Ничего не переключал.","stale":"Подтверждение текущего документа устарело. Ничего не переключал.","timeout":"Проверка не успела завершиться. Ничего не переключал.","unsupported":"Откройте нужный плеер в активной вкладке. Ничего не переключал.","unavailable":"Не удалось подтвердить состояние плеера. Подключите совместимое расширение, выберите нужную вкладку; разрешения или проверку сайта выполняйте вручную. Ничего не переключал."}[result.status]
    state={"paused":"пауза","ended":"завершено","unpaused":"пауза снята"}[result.playback]
    return (f"{label}: {state}; звук {'выключен' if result.muted else 'не заглушён'}, "
            f"полный экран {'включён' if result.fullscreen else 'выключен'}, субтитры {'включены' if result.captions else 'выключены'}. "
            "По двум свежим проверкам. Это не измерение фактического просмотра; ничего не переключал.")

def handle_request(text,*,backend=None):
    app_key=parse_request(text)
    if app_key is None:return None
    return format_result(observe_named(app_key,consent=True,backend=backend))
