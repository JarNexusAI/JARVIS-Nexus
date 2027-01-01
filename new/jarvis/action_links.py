"""Exact user continuations. No model/history-derived target and no navigation."""
from contextvars import ContextVar
from contextlib import contextmanager
from dataclasses import replace
import re
from types import SimpleNamespace

from . import task_cancel
from .verified_context import Outcome

_EXACT={
    "это видео":"inspect", "этот ролик":"inspect", "то же видео":"inspect",
    "какое видео мы открыли":"inspect", "какой ролик мы открыли":"inspect",
    "какое по счету видео мы открыли":"inspect", "какой результат я выбрал":"inspect",
    "какое видео я выбрал":"inspect", "какая серия у нас открыта":"episode","эта серия":"episode","какая сейчас серия":"episode",
    "поставь его на паузу":"pause","поставь это видео на паузу":"pause",
    "поставь там на паузу":"pause","останови это видео":"pause",
    "продолжи его":"continue","продолжи этот ролик":"continue",
    "продолжи там":"continue","сними его с паузы":"continue",
    "разверни его на весь экран":"fullscreen","разверни этот ролик на весь экран":"fullscreen",
    "прошлое":"previous","прошлый":"previous","предыдущее":"previous",
    "предыдущий":"previous","прошлое видео":"previous","прошлый ролик":"previous",
    "первый":"ordinal","первое":"ordinal","второе":"ordinal","второй":"ordinal",
    "третье":"ordinal","третий":"ordinal",
    "верни прежнее":"restore","верни как раньше":"restore",
    "там":"clarify","его":"clarify","этот":"clarify",
}
# Existing explicit no-context routes remain unchanged. If an exact target
# exists, these phrases may not silently switch to a different player.
_PINNED={"на весь экран":"fullscreen","в полноэкранном режиме":"fullscreen","в полный экран":"fullscreen","выйди из полного экрана":"exitFullscreen","пауза":"pause","поставь на паузу":"pause",
         "поставь видео на паузу":"pause","продолжи":"continue","продолжай":"continue",
         "следующее":"next","следующий":"next","продолжи это видео":"continue",
         "включи это видео":"play","воспроизведи это видео":"play"}
_SAFE=re.compile(r"[а-яёА-ЯЁ ]{2,90}[.!?]?")
_MISSING="Уточните цель. Выберите конкретный ролик YouTube или серию в активной вкладке. Ничего не менял."
def phrase(raw):
    if type(raw) is not str or len(raw)>96 or not _SAFE.fullmatch(raw.strip(" ")):return ""
    return " ".join(raw.casefold().replace("ё","е").strip(" .!?").split())

def intent(raw,session):
    value=phrase(raw)
    from . import spn_direct_episode as aliases
    if aliases.fast_step_direction(raw) is not None:
        with session.lock:
            if session.player is not None or session.link_lost:return "episode_step"
    if value in _EXACT:return _EXACT[value]
    if value in ("следующая серия","следующий эпизод","предыдущая серия","предыдущий эпизод","прошлая серия","прошлый эпизод"):
        with session.lock:
            if session.player is not None or session.link_lost:return "episode_step"
    if value in _PINNED:
        with session.lock:
            # If the old proof just expired, still reserve this utterance.
            if session.player is not None or session.link_lost:return _PINNED[value]
    if type(raw) is str and len(raw)<=128 and ("озвучк" in raw.casefold() or "аудиодорожк" in raw.casefold()):
        from . import spn_direct_episode as aliases
        if isinstance(aliases.parse(raw),aliases.AudioAlias):
            with session.lock:
                if session.player is not None or session.link_lost:return "track"
    # Exact generic playback aliases must not switch sites after an old proof.
    if "видео" in value or "фильм" in value or "плеер" in value:
        from . import spn_direct_episode as aliases
        match=aliases.parse(raw)
        if isinstance(match,aliases.ContextMediaAlias):
            with session.lock:
                if session.player is not None or session.link_lost:
                    return match.action if match.action in ("play","pause","fullscreen","exitFullscreen") else "clarify"

_EXTERNAL_FINAL={
    "pause":"Пауза подтверждена.",
    "continue":"Воспроизведение подтверждено.",
    "play":"Воспроизведение подтверждено.",
    "fullscreen":"Полноэкранный режим плеера подтверждён.",
    "exitFullscreen":"Выход из полного экрана плеера подтверждён.",
}
_EXTERNAL_INSPECT=re.compile(r"Это видео уже открыто в активной вкладке\.(?: В поиске YouTube вы выбрали результат №(?:[1-9]|1[0-9]|20)\.)?")

_EXTERNAL_EPISODE=re.compile(r"В активной вкладке подтверждён плеер сериала, сезон (?:[1-9]|1[0-5]), серия (?:[1-9]|1[0-9]|2[0-3])\.")

def external_final(action,result):
    """Only exact non-sensitive successful final messages; no diagnostics,
    title, URL, voice-track preference or underlying receipt escapes chat."""
    message=getattr(result,"message",None)
    if getattr(result,"ok",None) is not True or type(message) is not str:return False
    return (action in _EXTERNAL_FINAL and _EXTERNAL_FINAL[action]==message
            or action=="inspect" and _EXTERNAL_INSPECT.fullmatch(message) is not None
            or action in ("episode","inspect") and _EXTERNAL_EPISODE.fullmatch(message) is not None)


def dispatch(raw,cmd,source,ticket,*,session,collision,pending,closed,answer,step=None,final_feedback=None):
    action=intent(raw,session)
    normalized=intent(cmd,session)
    if not (action or normalized):return False
    if collision(cmd) or (type(raw) is str and collision(raw)):return False
    generation=task_cancel.generation()
    def lost():
        return (not task_cancel.owned(generation) or closed()
                or (ticket is not None and ticket.is_set()))
    if source not in ("chat","voice") or lost():return True
    if pending():
        answer("Сначала завершите или отмените ожидающее подтверждение. Ничего не менял.")
        return True
    track=None
    if action=="track" and normalized=="track":
        from . import spn_direct_episode as aliases
        requested=aliases.parse(raw)
        if requested==aliases.parse(cmd):track=requested.value
    if action is None or normalized!=action or phrase(raw)!=phrase(cmd) or action=="track" and track is None:
        answer(_MISSING)
        return True
    from . import conversation
    from .core import task_memory
    if action=="restore":
        answer("Что вернуть — окно, громкость или видео? Ничего не менял.")
        return True
    if action=="ordinal":
        answer("Уточните выбор. Для результата YouTube скажите, например, «открой второе видео». Ничего не открывал.")
        return True
    if action=="clarify":
        answer(_MISSING)
        return True
    plan=task_memory.session.progress()
    if (plan and plan["remaining"]) or conversation.context_snapshot()["state"]:
        answer("Уточните, о каком окне, плеере или шаге плана идёт речь. Ничего не менял.")
        return True
    def stopped():return lost() or pending()
    with session.lock:
        if stopped():return True
        session._expire()
        if session.player is None or session._plan_active:
            result=Outcome(False,_MISSING)
        elif action in ("episode","track","episode_step") and session.player.target.site!="spn":
            result=Outcome(False,"Серия не подтверждена. Выберите вкладку с сериалом.")
        elif action=="continue" and not session.paused:
            result=Outcome(False,"Нет подтверждённой паузы JARVIS. Уточните, какое видео включить.")
        else:
            result=None
        token=session.ticket()
    if result is None and action=="episode_step":
        # Explicit single step only. Reuse the existing active-only handler, never saved history.
        result=session._media("inspect",expected=token,stopped=stopped)
        if result.ok and not stopped():
            with session.lock:
                if token!=session.ticket() or session.player is None:return True
                prior=session.player.target
                peer=session.peer
                deadline=session.player_until
            from . import spn_direct_episode as aliases
            direction=aliases.fast_step_direction(raw)
            if direction is None:direction=1 if phrase(raw).startswith("\u0441\u043b\u0435\u0434\u0443\u044e\u0449") else -1
            alias="следующий эпизод" if direction>0 else "предыдущий эпизод"
            if collision(alias):
                answer(_MISSING)
                return True
            if step is None:return True
            with require_episode(prior,peer,deadline,session.clock,stopped):
                step(alias)
            return True
    if result is None:
        op={"continue":"play","episode":"inspect"}.get(action,action)
        result=session._media(op,expected=token,stopped=stopped,track=track)
    if not stopped() and token==session.ticket():
        answer(result.message)
        if callable(final_feedback) and external_final(action,result) and not stopped():
            # No new permission or I/O. Retain the exact finished context
            # only for queued visual display; STOP, expiry, another action,
            # or peer change revoke it before the GUI can paint.
            with session.lock:
                player,peer,deadline,revision=session.player,session.peer,session.player_until,session._revision
            def delivery_current():
                try:
                    from . import browser_bridge as bridge
                    if (not task_cancel.current(generation) or closed() or pending()
                            or (ticket is not None and ticket.is_set()) or player is None or peer is None
                            or revision.is_set() or session.clock()>=deadline
                            or bridge.observation_epoch()!=peer):return False
                    with session.lock:
                        return (session.valid(token) and session.player is player and session.peer==peer
                                and session.player_until==deadline and session._revision is revision)
                except Exception:return False
            try:
                if delivery_current():final_feedback(result.message,delivery_current)
            except Exception:pass  # presentation is optional; never retry actions
    return True

# This sink exists only during a synchronous direct host episode command.
# No media receipt can be produced by chat, an unverified response, or a plan.
_sink=ContextVar("direct_media_receipt",default=None)

@contextmanager
def capture(session,stopped):
    from . import browser_bridge as bridge
    token=session.ticket()
    peer=bridge.observation_epoch()
    observations=[]
    def record(identity,doc,op):
        if (peer is None or not task_cancel.owned(token[1]) or stopped() or not session.valid(token)
                or bridge.observation_epoch()!=peer or len(observations)>2):return
        observations.append((dict(identity),doc,op))
    marker=_sink.set(record)
    def commit():
        if not observations or len(observations)>2:return
        identity,doc,op=observations[-1]
        if any((i,d)!=(identity,doc) for i,d,_ in observations):return
        from .core.assistant_media_plan import MediaSession,DOC
        if type(doc) is not str or not DOC.fullmatch(doc):return
        live=MediaSession((SimpleNamespace(op="media_pause",arg="current"),))
        live._backend()
        tab=dict(extension=True,active=True,windowId=identity["windowId"],tabId=identity["tabId"],url=identity["expectedUrl"])
        target=live._tab_target(tab)
        if target.identity!=identity or target.site not in ("youtube","spn"):return
        live.target=replace(target,document_id=doc)
        with session.lock:
            if (stopped() or not session.valid(token) or not task_cancel.owned(token[1])
                    or bridge.observation_epoch()!=peer or session.player is not None):return
            session.sequence.clear()
            session.player,session.peer=live,peer
            session.player_until=session.until
            session.ordinal=None
            session.paused=op=="pause"
            session.blocked=True
            session.link_lost=False
            session.goal=session.last="series" if target.site=="spn" else "video"
            session.results.append(session.last)
            session.status="confirmed"
    def publish():
        try:commit()
        except Exception:pass  # optional evidence cannot turn an applied action into a retry
        finally:observations.clear()
    try:yield publish
    finally:_sink.reset(marker)

def observed(identity,doc,op):
    callback=_sink.get()
    if callback is not None and op in ("play","pause","fullscreen","exitFullscreen","audioTrack"):
        try:callback(identity,doc,op)
        except Exception:pass


# The normal SPN audio controller verifies the menu and result itself. Require
# its initial probe to match the evidence pinned before this continuation.
_required=ContextVar("media_expected_target",default=None)
@contextmanager
def require_target(target):
    marker=_required.set(target)
    try:yield
    finally:_required.reset(marker)

def matches(identity,doc):
    target=_required.get()
    return target is None or (target.identity==identity and target.document_id==doc)


# Scope for an exact episode command. The worker's existing navigation
# contract pins window/tab/URL, not an atomic documentId compare-and-swap.
_episode=ContextVar("episode_step_proof",default=None)
@contextmanager
def require_episode(prior,peer,deadline,clock,stopped):
    marker=_episode.set((prior,peer,deadline,clock,stopped))
    try:yield
    finally:_episode.reset(marker)

def episode_guard(tab,check_direct):
    evidence=_episode.get()
    if evidence is None:return None
    prior,peer,deadline,clock,stopped=evidence
    from . import browser_bridge as bridge,browser_extension_adapter as adapter,browser_extension_media as media
    def check():
        check_direct()
        if (stopped() or clock()>=deadline or peer is None or peer!=bridge.observation_epoch()
                or prior.site!="spn" or tab.get("active") is not True or adapter.pin(tab)!=prior.identity):
            from .spn import _DirectScopeStopped
            raise _DirectScopeStopped("episode target changed")
    def before_send():
        check()
        from .spn import _DirectScopeStopped
        try:doc,state=media._request(dict(prior.identity),"probe",prior.document_id)
        except Exception as exc:raise _DirectScopeStopped("episode probe expired") from exc
        if doc!=prior.document_id or not state:raise _DirectScopeStopped("episode document changed")
        check()
    check()
    return before_send

def arrived(tab):
    prior,peer,deadline,clock,stopped=_episode.get()
    from . import browser_bridge as bridge,browser_extension_media as media
    if (stopped() or clock()>=deadline or bridge.observation_epoch()!=peer or not tab.get("active")
            or (tab.get("windowId"),tab.get("tabId"))!=(prior.window_id,prior.tab_id)):
        from .spn import _DirectScopeStopped
        raise _DirectScopeStopped("episode not confirmed")
    # The already completed navigation is never repeated, even if the next
    # player isn't loaded. Only a separate valid observation can bind it.
    try:
        identity,doc,state=media.probe(tab)
        if state and doc!=prior.document_id and not stopped() and clock()<deadline and bridge.observation_epoch()==peer:
            receipt=_sink.get()
            if receipt:receipt(identity,doc,"episode")
    except Exception:pass

