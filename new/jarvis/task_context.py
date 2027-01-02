"""Session-only task index. Never reconstruct authority from prose or a model."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math,re
import threading
import time
from types import SimpleNamespace

from .verified_context import Outcome, app_target, plain, READ_ONLY, intent as window_intent
from . import task_cancel
from .youtube_sequence import Sequence

TTL = 120
WATCH_VERIFY = {"проверь текущую вкладку", "проверь текущее видео",
                "какое видео сейчас подтверждено", "проверь текущий ролик",
                "проверь подтвержденное видео", "проверь текущую вкладку youtube"}
PREVIOUS_VERIFY = {"проверь предыдущий ролик", "проверь предыдущее видео",
                   "есть ли предыдущий ролик youtube", "есть ли предыдущее видео youtube",
                   "был ли предыдущий ролик youtube", "проверь предыдущую песню youtube"}
# Strict direct user requests; no inferred player or system-volume target.
MEDIA_VOLUME_READ=frozenset(("какая громкость у этого видео","какая громкость этого видео",
    "какая сейчас громкость у этого видео","какая громкость в плеере youtube",
    "какая сейчас громкость в плеере youtube","какая громкость в плеере ютуб",
    "какая сейчас громкость в плеере ютуб","звук этого видео выключен",
    "выключен ли звук у этого видео"))
MEDIA_VOLUME_CLARIFY=frozenset(("сделай музыку громче","сделай музыку тише"))
_MEDIA_VOLUME_INPUT=re.compile(r"[А-Яа-яЁёA-Za-z ]{1,99}[.!?]?\Z")
_MEDIA_VOLUME_HEADS=frozenset(("какая","звук","выключен","сделай"))
# Exact explicit return wording. The current release can prove a prior
# selection only; it must never execute browser Back or reconstruct a URL.
PREVIOUS_RETURN=frozenset(base+site for base in ("верни предыдущее видео","верни предыдущий ролик","верни предыдущую песню")
                          for site in (""," на ютубе"," на youtube"))
_MEDIA_READ_FRESH=2.0

def media_volume_request(text):
    if type(text) is not str or not 5<=len(text)<=100:return None
    head=text.lstrip(" ").partition(" ")[0].casefold()
    if head not in _MEDIA_VOLUME_HEADS or _MEDIA_VOLUME_INPUT.fullmatch(text) is None:return None
    value=" ".join(text.casefold().replace("ё","е").split()).rstrip(".!?").strip()
    if value in MEDIA_VOLUME_READ:return "media_volume_read"
    if value in MEDIA_VOLUME_CLARIFY:return "media_volume_clarify"
    return None


def media_volume_reservation(text):
    exact=media_volume_request(text)
    if exact is not None:return exact
    if type(text) is not str or not 5<=len(text)<=100:return None
    words=text.lstrip().split(None,1)
    if not words or words[0].casefold() not in _MEDIA_VOLUME_HEADS:return None
    return media_volume_request(phrase(text))


def previous_return_request(text):
    if type(text) is not str or not 5<=len(text)<=100:return None
    if text.lstrip(" ").partition(" ")[0].casefold()!="верни" or _MEDIA_VOLUME_INPUT.fullmatch(text) is None:return None
    value=" ".join(text.casefold().replace("ё","е").split()).rstrip(".!?").strip()
    return "media_previous_return" if value in PREVIOUS_RETURN else None


def direct_media_request(text):
    return media_volume_request(text) or previous_return_request(text)


def direct_media_reservation(text):
    value=media_volume_reservation(text) or previous_return_request(text)
    if value is not None:return value
    if type(text) is not str or not 5<=len(text)<=100:return None
    words=text.lstrip().split(None,1)
    if not words or words[0].casefold()!="верни":return None
    # Near-exact canonical form is reservation for refusal only.
    return previous_return_request(phrase(text))


def media_volume_clarification(text):
    if media_volume_request(text)!="media_volume_clarify":return "Уточните запрос о громкости. Ничего не менял."
    video="тише видео" if "тише" in text.casefold() else "громче видео"
    return f"Уточните: громкость самого видео или всего компьютера? Скажите «{video}» либо, например, «поставь системную громкость на 60». Ничего не менял."


@dataclass(frozen=True,repr=False)
class MediaVolumeReceipt:
    token:tuple
    live:object=field(repr=False)
    peer:object=field(repr=False)
    pin:tuple=field(repr=False)
    deadline:float
    observed_at:float


@dataclass(frozen=True)
class MediaVolumeOutcome(Outcome):
    receipt:MediaVolumeReceipt=field(repr=False)


@dataclass(frozen=True,repr=False)
class PreviousReturnReceipt:
    marker:MediaVolumeReceipt=field(repr=False)
    scope:tuple=field(repr=False)
    first:tuple=field(repr=False)
    last:tuple=field(repr=False)
    sequence_deadline:float


@dataclass(frozen=True)
class PreviousReturnOutcome(Outcome):
    receipt:PreviousReturnReceipt=field(repr=False)


def _media_volume_pin(target):
    # Local, immutable exact target only; never display URL/document/ID.
    return (target.site,target.window_id,target.tab_id,target.url,target.document_id)


def _media_volume_status(state):
    if type(state) is not dict:return None
    v=state.get("volume");mute=state.get("muted")
    if type(v) not in (float,int) or not math.isfinite(v) or not 0<=v<=1 or type(mute) is not bool:return None
    level=int(v*100+.5)
    return f"При контрольной проверке громкость плеера YouTube была {level}%. Режим отключения звука плеера {'включён' if mute else 'выключен'}. Это уровень видео, не системная громкость и не проверка слышимости. Ничего не менял."


RECALL = {"открой то о чем говорил", "открой то о чем я говорил", "открой то о чем мы говорили"}
CONTINUE = {"продолжай", "продолжи"}
NEXT = {"\u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0435\u0435", "\u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0438\u0439"}
PREVIOUS = {"\u0432\u0435\u0440\u043d\u0438 \u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0443\u044e", "\u0432\u0435\u0440\u043d\u0438 \u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0435\u0435", "\u0432\u0435\u0440\u043d\u0438 \u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0438\u0439"}
PAUSE = {"поставь на паузу", "пауза", "поставь видео на паузу"}
REPORT = {"что мы делали", "что уже сделано", "что уже сделал", "что мы сделали", "что ты сделал", "покажи текущую задачу", "что осталось по плану"}
LABELS = {"track":"озвучка сериала","exitFullscreen":"выход из полного экрана","series":"плеер сериала", "fullscreen":"полный экран", "window":"окно", "read":"справка", "search":"поиск YouTube", "video":"видео YouTube",
          "pause":"пауза видео", "play":"воспроизведение", "volume":"громкость",
          "restore":"возврат громкости", "plan":"план", "other":"команда", "reference":"ссылка"}

def phrase(text):
    return plain(text).replace(", ", " ")

class Session:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.RLock()
        self.generation = 0
        self.results = deque(maxlen=8)
        self.blocked = False
        self.link_lost = False
        self._revision=threading.Event()
        self.sequence = Sequence(clock)
        self._clear()

    def _changed(self):
        self._revision.set()
        self._revision=threading.Event()
        if getattr(self,"player",None) is not None:self.link_lost=True

    def _clear(self):
        self._changed()
        self.sequence.clear()
        self.stopped_results = ()
        self.results.clear()
        self.until = 0
        self.goal = self.last = None
        self.status = "unknown"
        self.player = self.peer = None
        self.player_until = 0
        self.ordinal = None
        self._plan_pin = None
        self.paused = False
        self._plan_active = False

    def _expire(self):
        now = self.clock()
        self.sequence.expire(task_cancel.generation())
        if self.until and now >= self.until:
            self.generation += 1
            self._clear()
        elif self.player and now >= self.player_until:
            self._changed()
            self.player = self.peer = None
            self.paused = False

    def stop(self):
        with self.lock:
            self._expire()
            prior = tuple(self.results) if self.status != "cancelled" else self.stopped_results
            deadline = self.until
            self.generation += 1
            self._clear()
            self.stopped_results, self.until = prior, deadline
            self.status = "cancelled"

    def intent(self, text):
        media_request=direct_media_request(text)
        if media_request:return media_request
        value = phrase(text)
        if value in WATCH_VERIFY:return "watch_verify"
        if value in PREVIOUS_VERIFY:return "previous_verify"
        if value in REPORT:return "task_status"
        if value in RECALL:return "recall"
        if value in CONTINUE:return "continue"
        if value in NEXT:return "next"
        if value in PAUSE or value in PREVIOUS:
            with self.lock:
                self._expire()
                if self.blocked and value in PAUSE:return "pause"
                # blocked is deliberately sticky after STOP for media safety;
                # previous is contextual only while verified goal/player remains.
                if self.blocked and value in PREVIOUS and (self.player is not None or self.goal=="search"):
                    return "previous"
        return None

    def ticket(self):
        with self.lock:
            self._expire()
            return (self.generation,task_cancel.generation())

    def valid(self,ticket):
        with self.lock:
            self._expire()
            return ticket==(self.generation,task_cancel.generation()) and task_cancel.admitted() and self.status!="cancelled"

    def begin_plan(self):
        with self.lock:
            if not task_cancel.admitted():return False
            self._expire()
            self._plan_pin=((self.player.target,self.peer,self.player_until,getattr(self.player,"_generation",None))
                            if self.player is not None else None)
            self._changed()
            self.generation+=1
            self.stopped_results=()
            self.player=self.peer=None
            self.paused=False
            self.goal=self.last="plan"
            self.status="unknown"
            self.until=self.clock()+TTL
            self._plan_active=True
            self.sequence.clear()
            return True

    def begin(self, text, *, window_reference=False):
        from . import volume_restore
        value = phrase(text)
        with self.lock:
            self._expire()
            if value in REPORT or not task_cancel.admitted():return
            reference=self.intent(text)
            if self.sequence.state=="selected" and self.player is None:self.sequence.clear()
            self.sequence.begin(value,reference,task_cancel.generation())
            self._plan_pin=None
            self._plan_active=False
            self.stopped_results = ()
            if not reference:self.ordinal=None
            self._changed()
            self.generation += 1
            if "сверхъестествен" in value or "сериал" in value:
                self.blocked = False
                self.link_lost = False
                self.player = self.peer = None
            elif not reference:
                # An unrelated admitted command cannot retain the authority to
                # control a previous video. The blocked marker keeps bare media
                # follow-ups from silently falling through to another player.
                self.player = self.peer = None
                self.paused = False
            if window_reference or window_intent(text):kind = "reference"
            elif app_target(text):kind = "window"
            elif value in READ_ONLY:kind = "read"
            elif volume_restore.is_request(text):kind = "restore" if value == volume_restore.EXPLICIT else "volume"
            elif volume_restore.DIRECT.fullmatch(value) or value in volume_restore.RELATIVE:kind = "volume"
            elif reference:kind = "reference"
            else:kind = "other"
            self.last = kind
            self.status = "unknown"
            self.until = self.clock() + TTL
            if self.goal is None or kind not in ("reference","read"):self.goal = kind

    def confirmed(self, kind, *, expected=None, admission=None, stopped=lambda:False):
        if kind not in LABELS:raise ValueError("task label")
        from . import task_memory_history
        history=task_memory_history.capture() if self is session else None
        with self.lock:
            self._expire()
            if (self.status=="cancelled" or not task_cancel.admitted() or stopped()
                    or expected is not None and expected!=(self.generation,task_cancel.generation())
                    or admission is not None and not task_cancel.current(admission)):
                return False
            self.until = self.clock()+TTL
            if self.goal in (None,"other") or kind == "search":self.goal = kind
            self.stopped_results = ()
            self.last, self.status = kind, "confirmed"
            self.results.append(kind)
            if kind == "search":
                self.link_lost=True
                self.player = self.peer = None
                self.blocked = True
            persist=self is session and not self._plan_active
        if persist:task_memory_history.persist(history,kind)
        return True

    def record_search_evidence(self, tab, query, peer, token, stopped):
        with self.lock:
            if stopped() or not self.valid(token):return False
            return self.sequence.searched(tab,query,peer,task_cancel.generation())

    def probe_selection(self,selected,token,peer,check):
        """Never grant control from a URL, navigation acknowledgement or transcript."""
        from .core.assistant_media_plan import MediaSession
        def revoked():
            check()
            return not self.valid(token) or not task_cancel.owned(token[1]) or peer is None
        try:
            if revoked():return None
            live=MediaSession((SimpleNamespace(op="media_pause",arg="youtube"),))
            live._backend()
            if not live.adapter.enabled():return None
            target=live._tab_target(selected)
            state,error=live._probe(target,revoked)
            if not error and state and not revoked():return live
        except Exception:
            pass
        return None

    def publish_selection(self,live,token,peer,check,index):
        """Second pinned read after attestation. Never refresh a replaced selection."""
        from . import browser_bridge as bridge
        def revoked():
            return (not self.valid(token) or not task_cancel.owned(token[1]) or peer is None
                    or bridge.observation_epoch()!=peer or not live.adapter.enabled())
        try:
            check()
            target=live.target
            if revoked() or target.site!="youtube" or not target.document_id:return False
            state,error=live._probe(target,revoked)
            check()
            if error or not state or live.target!=target or revoked():return False
            if not self.confirmed("video",expected=token,stopped=revoked):return False
            check()
            with self.lock:
                if revoked() or self.player is not None:return False
                self.player,self.peer=live,peer
                self.link_lost=False
                self.player_until=self.until
                self.paused=False
                self.blocked=True
                self.ordinal=index if type(index) is int and 1<=index<=10 else None
                self.sequence.selected(target,peer,task_cancel.generation())
                return True
        except Exception:
            return False

    def bind_video(self, selected, stopped):
        """Keep only an exact, allowlisted watch URL and pinned document in RAM."""
        from . import browser_bridge as bridge
        from .core.assistant_media_plan import MediaSession
        with self.lock:
            if stopped() or not task_cancel.admitted() or self.status=="cancelled":return
            self.blocked = True
            self.player = self.peer = None
            token = self.ticket()
        def revoked():
            return stopped() or not self.valid(token)
        try:
            with bridge.bound_peer():
                peer = bridge.observation_epoch()
                if peer is None or revoked():return
                live = MediaSession((SimpleNamespace(op="media_pause",arg="youtube"),))
                live.bind(revoked)
                if live.problem or live.target is None or not live.target.document_id:return
                target = live.target
                if (target.window_id,target.tab_id,target.url) != (
                        selected.get("windowId"), selected.get("tabId"), selected.get("url")):return
                if bridge.observation_epoch() != peer:return
                if revoked() or not self.confirmed("video",expected=token,stopped=revoked):return
                with self.lock:
                    if revoked():return
                    self.player, self.peer = live, peer
                    self.link_lost=False
                    self.player_until = self.until
                    self.ordinal = None
                    self.paused = False
                    self.sequence.selected(target,peer,task_cancel.generation())
        except Exception:
            # Missing document proof never upgrades a navigation into playback.
            return

    def _media(self,op,*,expected=None,stopped=lambda:False,track=None,expected_player=None):
        from . import browser_bridge as bridge
        stale=Outcome(False,"Вкладка или плеер не подтверждены. Выберите нужное видео явно.")
        reads=("recall","inspect","next","previous")
        if op not in (*reads,"pause","play","fullscreen","exitFullscreen","track"):return stale
        with self.lock:
            self._expire()
            live,peer,token=self.player,self.peer,self.ticket()
            if (expected is not None and token!=expected or stopped() or live is None or peer is None
                    or expected_player is not None and live is not expected_player
                    or op=="play" and expected is None and not self.paused):return stale
            target,position,revision=live.target,self.ordinal,self._revision
            self.player=self.peer=None  # consume before any I/O
            self.link_lost=True
            deadline=self.player_until
        def revoked():
            return (revision.is_set() or stopped() or not self.valid(token) or self.clock()>=deadline
                    or getattr(live,"_generation",token[1])!=token[1]
                    or bridge.observation_epoch()!=peer or not live.adapter.enabled())
        try:
            with bridge.bound_peer():
                if (revoked() or live._tab_target(live.adapter.current()).identity!=target.identity
                        or not target.document_id or revoked()):return stale
                if op in reads:
                    state,error=live._probe(target,revoked)
                    if error or not state or revoked() or live.target!=target:return stale
                    if target.site=="spn":
                        season,number=target.episode
                        msg=f"В активной вкладке подтверждён плеер сериала, сезон {season}, серия {number}."
                    else:
                        msg="Это видео уже открыто в активной вкладке."
                        if position is not None:msg+=f" В поиске YouTube вы выбрали результат №{position}."
                    if op in ("next","previous"):
                        if target.site=="spn":
                            msg+=" Для перехода скажите «следующий эпизод»." if op=="next" else " Для перехода скажите «предыдущий эпизод»."
                        else:
                            msg+=" Очередь не подтверждена. Повторите поиск и назовите номер нужного ролика."
                        msg+=" Ничего не переключал."
                elif op in ("track","exitFullscreen"):
                    from . import action_links
                    if op=="track" and (target.site!="spn" or not track):return stale
                    tab=dict(extension=True,active=True,windowId=target.window_id,tabId=target.tab_id,url=target.url)
                    local=threading.Event()
                    request=("audio-track",track) if op=="track" else "fullscreen_off"
                    with task_cancel.bind(local,token[1]),action_links.require_target(target):
                        if revoked():return stale
                        try:applied=live.media.control(tab,request,cancel_check=revoked,cancel_events=(revision,local))
                        except live.media.MediaUnavailable as problem:
                            return Outcome(False,str(problem))
                    if revoked():return stale
                    if op=="track" and isinstance(applied,str) and applied:msg=applied
                    elif op=="exitFullscreen" and applied is True:msg="Выход из полного экрана плеера подтверждён."
                    else:return stale
                else:
                    local=threading.Event()
                    with task_cancel.bind(local,token[1]):
                        if revoked():return stale
                        applied=live.execute(SimpleNamespace(op="media_"+op,arg=target.site),revoked,
                                             cancel_events=(revision,local))
                    if applied is not True or revoked() or live.target!=target:
                        msg="Результат управления видео не подтверждён. Повторной команды не отправлял."
                        if op=="fullscreen":msg+=" Если браузер требует нажатия, используйте кнопку самого плеера."
                        return Outcome(False,msg)
                    if op!="fullscreen" and not self.confirmed(op,expected=token,stopped=revoked):return stale
                    msg={"pause":"Пауза подтверждена.","play":"Воспроизведение подтверждено.",
                         "fullscreen":"Полноэкранный режим плеера подтверждён."}[op]
                with self.lock:
                    if revoked() or self.player is not None:return stale
                    self.player,self.peer=live,peer
                    self.link_lost=False
                    if op in ("play","pause"):self.paused=op=="pause"
                    elif op in ("fullscreen","exitFullscreen","track"):
                        self.results.append(op)
                        self.status,self.last="confirmed",op
                    self.player_until=deadline  # never turn a read or mutation into an indefinite lease
                return Outcome(op not in ("next","previous"),msg)
        except Exception:
            return stale
        finally:
            with self.lock:
                if self.valid(token) and self.player is None:self.sequence.clear()

    def verify_watch(self, expected, *, stopped=lambda:False, previous=False, volume=False, return_previous=False):
        """Explicit read-only check of an already confirmed YouTube selection.

        No refreshed context TTL, title/URL disclosure, browsing or player action.
        Two fresh .12 document checks and exact existing media proof are separate
        observations, not an atomic or continuous proof across all RPCs.
        """
        from . import browser_bridge as bridge
        missing=Outcome(False,"Нет актуального подтвержденного видео YouTube. Сначала выберите ролик из проверенного поиска. Ничего не менял.")
        stale=Outcome(False,"Не удалось подтвердить прежнее видео и активную вкладку. Возможно, вкладка или документ изменились либо истек срок проверки. Ничего не менял.")
        legacy=Outcome(False,"Расширение 1.0.11 поддерживает прежнее управление, но новая проверка документа доступна только в 1.0.12. Ничего не менял.")
        ok=Outcome(True,"Активная вкладка и документ ранее выбранного видео YouTube совпали при контрольной проверке. Свежая проверка документа тоже прошла. Название не сохранялось. Ничего не менял.")
        if return_previous and (not previous or volume):return Outcome(False,"Уточните запрос о предыдущем видео. Ничего не менял.")
        if volume:
            if previous:return Outcome(False,"Уточните запрос о текущем видео. Ничего не менял.")
            missing=Outcome(False,"Нет актуального подтверждения выбранного видео YouTube для проверки громкости. Сначала выберите ролик из проверенного поиска. Ничего не менял.")
            stale=Outcome(False,"Не удалось подтвердить прежнее видео и его громкость. Возможно, вкладка или документ изменились либо истек срок проверки. Ничего не менял.")
        if previous:
            missing=Outcome(False,"Нет актуального подтверждения предыдущего ролика из того же поиска YouTube. Снова откройте поиск и выберите нужный ролик. Ничего не менял.")
            stale=Outcome(False,"Не удалось перепроверить текущий документ для истории выбора YouTube. Повторите поиск и выберите нужный ролик. Ничего не менял.")
            ok=Outcome(True,"Ранее был подтверждён выбор другого ролика из того же поиска YouTube; текущий документ перепроверен. Название и ссылка предыдущего ролика не сохранены. Для повторного выбора откройте поиск и укажите нужный ролик. Ничего не менял.")
        with self.lock:
            self._expire()
            live,peer,token=self.player,self.peer,self.ticket()
            if stopped() or token!=expected or not self.valid(token) or live is None or peer is None:return missing
            target=live.target
            if target is None or target.site!="youtube" or not target.document_id:return missing
            pin=_media_volume_pin(target) if volume or return_previous else None
            if previous and not self.sequence.available(target,peer,task_cancel.generation()):return missing
            deadline=min(self.player_until,self.sequence.deadline) if previous else self.player_until
            # Do not shorten the existing current-watch context on successful historical read.
            remain_until=self.player_until
            paused=self.paused
            # Copy only existing digest-based evidence. Never store a title,
            # reversible prior ID, raw query or prior URL for this refusal.
            previous_pair=(self.sequence.scope,self.sequence.first,self.sequence.last,self.sequence.deadline) if return_previous else None
        def revoked():
            return (stopped() or not self.valid(token) or self.clock()>=deadline
                    or not live.adapter.enabled() or bridge.observation_epoch()!=peer)
        consumed=False
        try:
            with bridge.bound_peer():
                if revoked():return stale
                if not bridge.supports("youtubeAttest"):
                    report=bridge.connection_status()
                    # Only an exact paired legacy version earns this diagnosis;
                    # no browser RPC and no new attestation claim for it.
                    if (not revoked() and report.get("state")=="connected"
                            and report.get("connected_version")=="1.0.11"
                            and report.get("watch_attestation") is False):return legacy
                    return stale
                with self.lock:
                    if revoked() or self.player is not live or self.peer!=peer:return stale
                    self.player=self.peer=None
                    self.link_lost=True
                    consumed=True
                tab=live.adapter.current()
                if revoked() or live._tab_target(tab).identity!=target.identity:return stale
                state,error=live._probe(target,revoked)
                if error or not state or revoked() or live.target.document_id!=target.document_id:return stale
                proof=live.adapter.attest_youtube_watch(tab)
                if proof is None or revoked():return stale
                if live.adapter.revalidate_youtube_watch(tab,proof) is not True or revoked():return stale
                # Independent final exact media-document readback. No new
                # mutation or fresh authority; original deadline stays fixed.
                state,error=live._probe(target,revoked)
                if error or not state or revoked() or live.target.document_id!=target.document_id:return stale
                with self.lock:
                    if revoked() or self.player is not None:return stale
                    if previous and not self.sequence.available(target,peer,task_cancel.generation()):return stale
                    if return_previous and (previous_pair!=(self.sequence.scope,self.sequence.first,self.sequence.last,self.sequence.deadline)
                                            or _media_volume_pin(live.target)!=pin):return stale
                    self.player,self.peer=live,peer
                    self.link_lost=False
                    self.paused=paused
                    self.player_until=remain_until
                    if volume:
                        # State is from the final pinned read-only probe, not a
                        # prior stored volume or current machine audibility.
                        message=_media_volume_status(state)
                        if not message or _media_volume_pin(live.target)!=pin:
                            return Outcome(False,"Плеер не подтвердил уровень громкости и режим отключения звука. Ничего не менял.")
                        marker=MediaVolumeReceipt(token,live,peer,pin,remain_until,self.clock())
                        return MediaVolumeOutcome(True,message,marker)
                    if return_previous:
                        marker=MediaVolumeReceipt(token,live,peer,pin,remain_until,self.clock())
                        receipt=PreviousReturnReceipt(marker,*previous_pair)
                        return PreviousReturnOutcome(True,"Предыдущий ролик не открывал. Подтверждён только факт прежнего выбора другого ролика из того же поиска YouTube; текущую вкладку и документ перепроверил. Название и ссылка прошлого ролика не сохранены. Повторите поиск и выберите нужный ролик. Ничего не менял.",receipt)
                    return ok
        except Exception:
            return stale
        finally:
            if consumed:
                with self.lock:
                    if self.valid(token) and self.player is None:self.sequence.clear()

    def valid_media_volume_receipt(self,receipt):
        # Guard queued display using existing local session and peer state only;
        # the text describes the last probe, not a continuous measurement.
        from . import browser_bridge as bridge
        if type(receipt) is not MediaVolumeReceipt:return False
        try:
            with self.lock:
                if (not self.valid(receipt.token) or self.player is not receipt.live
                        or self.peer!=receipt.peer or self.player_until!=receipt.deadline
                        or self.clock()>=receipt.deadline
                        or not 0<=self.clock()-receipt.observed_at<=_MEDIA_READ_FRESH
                        or _media_volume_pin(self.player.target)!=receipt.pin
                        or not self.player.adapter.enabled() or bridge.observation_epoch()!=receipt.peer):return False
                return True
        except Exception:return False

    def valid_previous_return_receipt(self,receipt):
        # This is a read-only receipt, not an authority to reopen the prior item.
        if type(receipt) is not PreviousReturnReceipt:return False
        try:
            with self.lock:
                if not self.valid_media_volume_receipt(receipt.marker):return False
                if (self.clock()>=receipt.sequence_deadline
                        or (self.sequence.scope,self.sequence.first,self.sequence.last,self.sequence.deadline)
                        !=(receipt.scope,receipt.first,receipt.last,receipt.sequence_deadline)):return False
                return bool(self.sequence.available(self.player.target,self.peer,task_cancel.generation()))
        except Exception:return False

    def _previous_evidence(self):
        from . import browser_bridge as bridge
        missing=Outcome(False,"Предыдущий ролик не подтверждён. Назовите точное название или повторите поиск YouTube. Ничего не менял.")
        with self.lock:
            self._expire()
            live,peer,token=self.player,self.peer,self.ticket()
            if live is None or not self.sequence.available(live.target,peer,task_cancel.generation()):
                self.sequence.clear();return missing
            deadline=min(self.player_until,self.sequence.deadline)
        def revoked():
            return not self.valid(token) or self.clock()>=deadline or bridge.observation_epoch()!=peer
        success=False
        try:
            with bridge.bound_peer():
                if revoked() or live._tab_target(live.adapter.current()).identity!=live.target.identity:return missing
                state,error=live._probe(live.target,revoked)
                if error or not state or revoked():return missing
                with self.lock:
                    if revoked() or not self.sequence.available(live.target,peer,task_cancel.generation()):return missing
                    success=True
                    return Outcome(False,"Подтверждено: до текущего был выбран другой ролик из того же поиска YouTube. Безопасный возврат на предыдущую страницу пока не доступен. Повторите поиск и выберите ролик. Ничего не менял.")
        except Exception:
            return missing
        finally:
            if not success:
                with self.lock:
                    if self.valid(token):self.sequence.clear()

    def snapshot(self,*,breakdown=False):
        from .core import task_memory
        from . import conversation, volume_restore
        plan = task_memory.session.progress(breakdown=True) if breakdown else task_memory.session.progress()
        window = conversation.context_snapshot()
        volume = volume_restore.session.available()
        with self.lock:
            self._expire()
            return dict(goal="plan" if plan and plan["remaining"] else self.goal,
                        last=self.last, status=plan["status"] if plan and plan["remaining"] else self.status,
                        results=tuple(self.results), prior=self.stopped_results, plan=plan, window=window["state"],
                        video=self.player is not None, volume=volume)

    def perform(self, op, windows):
        if op in ("watch_verify","previous_verify","media_volume_read","media_volume_clarify","media_previous_return"):
            return Outcome(False,"Проверка видео доступна только как отдельный запрос пользователя. Ничего не менял.")
        if op=="previous":
            return self._previous_evidence()
        state = self.snapshot(breakdown=op=="task_status")
        plan = state["plan"]
        if op == "task_status":
            labels = [LABELS[item] for item in state["results"]]
            msg = "Недавние подтверждения: "+", ".join(labels)+"." if labels else "Свежих подтверждений нет."
            if state["status"] == "cancelled" and state["prior"]:
                msg = "Остановлено. До остановки подтверждены: "+", ".join(LABELS[k] for k in state["prior"])+". Выполненные действия не отменены."
            if plan and plan["status"]=="cancelled":
                # Zero remaining means no runnable steps after STOP, not success.
                detail=(f"План остановлен. До остановки подтверждено {plan['confirmed']} из {len(plan['steps'])} шагов. "
                        "Остальные шаги не считаются выполненными. Выполненные действия не отменены. "
                        "Для подробностей скажите «результат последнего плана».")
                msg=(msg+" " if labels or state["prior"] else "")+detail
            elif plan and "counts" in plan:
                skipped,cancelled,uncertain,missing=plan["counts"]
                detail=[f"Итог плана — подтверждено {plan['confirmed']} из {len(plan['steps'])}"]
                for n,label in ((skipped,"пропущено"),(cancelled,"отменено до запуска"),
                                (uncertain,"результат неизвестен"),(missing,"не подтверждено")):
                    if n:detail.append(f"{label} {n}")
                msg=", ".join(detail)+"."
                if uncertain:msg+=" Не повторяю действие с неизвестным результатом."
                if labels and state["goal"]!="plan":msg+=" Другие подтверждения — "+", ".join(labels)+"."
            elif plan:
                msg=f"По плану подтверждено {plan['confirmed']}, без итогового ответа {len(plan['remaining'])}."
            return Outcome(True,msg)
        if op == "pause":return self._media("pause")
        if op == "continue" and not (plan and plan["remaining"]):
            if state["video"] and self.paused:return self._media("play")
        if op == "recall":
            if state["video"] and not state["window"]:return self._media("recall")
            if state["window"] == "minimized" and not state["video"]:return windows.act("верни приложение")
        if op == "next":
            return Outcome(False,"Уточните номер видео из поиска или назовите следующую серию. Автоматический переход не выполняю.")
        return Outcome(False,"Уточните цель и действие. Неподтверждённые шаги не повторяю.")

session = Session()
