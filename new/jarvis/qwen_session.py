"""One opt-in assistant, one worker and one response. No disk or action hooks."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import threading
import time

from . import conversation, task_cancel
from .local_ai import MAX_INPUT, MAX_REFERENCE_EVIDENCE, _bounded_text, Reply
from .qwen_runtime import Failure, OwnedRuntime, DEFAULT_MEMORY, VISION_ADMISSION, MIB

# External replies are text only and remain bounded independently of backend.
MAX_API_OUTPUT=8192
_API_ERRORS=frozenset(("disabled","missing","auth","rate_limit","timeout","unavailable",
                       "invalid_response","invalid_input","cancelled","busy"))


_MODEL_STATUS_INTENTS=frozenset((
    "какую нейросеть ты используешь","какая у тебя нейросеть","какая нейросеть у тебя",
    "какая нейросеть сейчас выбрана","какая модель сейчас выбрана","какая модель выбрана",
    "какую модель ты используешь","какую модель ии ты используешь","какая модель у тебя",
    "какая у тебя модель ии","какая у тебя языковая модель","какая модель ии выбрана",
    "какой ии сейчас выбран","какой ии ты используешь",
    "какая версия нейросети у тебя","на какой модели ты работаешь","на какой нейросети ты работаешь",
))
def model_status_intent(text):
    from .core.assistant_plan import normalize
    return type(text) is str and 1<=len(text)<=120 and text.isprintable() and normalize(text) in _MODEL_STATUS_INTENTS

@dataclass(frozen=True,repr=False)
class AppliedModelStatus:
    message:str
    snapshot:object
    fields:tuple

def _describe_applied(fields):
    invalid,initialized,mode,provider,model,enabled,state,local_enabled=fields
    if invalid or not initialized:
        return "Применённая конфигурация ИИ в этой сессии не подтверждена. Проверьте настройки."
    if mode=="local" and provider=="local" and model=="Qwen3.5 2B":
        prefix="В этой сессии выбрана локальная Qwen3.5-2B (Q4_K_M, CPU). "
        if not enabled or not local_enabled:status="Локальный ИИ отключён."
        elif state=="cold":status="Состояние сессии: модель не загружена."
        elif state=="ready":status="Состояние сессии: готова."
        elif state in ("checking","loading","starting","thinking"):status="Состояние сессии: подготовка или обработка."
        elif state in ("memory","integrity","runtime","timeout","unavailable"):status="Последнее состояние сессии: модель недоступна."
        else:status="Состояние запуска не подтверждено."
        return prefix+status+" Для этого ответа модель не запускалась."
    if mode=="api":
        from .api_ai import _model
        providers={"openai":"OpenAI","openrouter":"OpenRouter","deepseek":"DeepSeek"}
        if provider not in providers or not _model(model):
            return "Применённая конфигурация внешнего ИИ не подтверждена. Проверьте настройки."
        status="API разрешён настройками." if enabled else "API отключён или не настроен."
        return f"В этой сессии выбран внешний ИИ: {providers[provider]}, модель {model}. {status} Подключение не проверялось."
    return "Применённая конфигурация ИИ в этой сессии не подтверждена. Проверьте настройки."


def resource_policy(seconds):
    # Existing three UI selections; same fixed 2 CPU threads and 2048 context.
    # Long retention and economy modes preserve additional RAM headroom.
    if type(seconds) not in (int,float) or (type(seconds) is float and not math.isfinite(seconds)):
        seconds = 90
    idle = min(600, max(.1, seconds))
    if idle == 15:
        return ("economy",idle,(4096*MIB,2048*MIB))
    if idle == 600:
        return ("warm",idle,(4096*MIB,2048*MIB))
    return ("balanced",idle,DEFAULT_MEMORY)


@dataclass
class Turn:
    text: str = field(repr=False)
    profile: dict = field(repr=False)
    history: tuple = field(repr=False)
    folder: str = field(repr=False)
    cancel: threading.Event = field(default_factory=threading.Event)
    result: tuple | None = field(default=None,repr=False)
    delivered: bool = False
    partial: str = field(default="",repr=False)
    prepare_only: bool = False
    is_visual: bool = False
    began: float = field(default_factory=time.monotonic,repr=False)
    phase: str = field(default="starting",repr=False)
    phase_at: float = field(default_factory=time.monotonic,repr=False)
    timings: dict = field(default_factory=dict,repr=False)
    reused: bool = False
    used_memory: bool = False
    provider: str = "local"
    provider_revision: str | None = field(default=None,repr=False)
    prepared_receipt: object | None = field(default=None,repr=False)
    memory_stamp: tuple | None = field(default=None,repr=False)


def memory_turn_current(turn):
    # Ordinary turns retain their old behavior and need no memory import.
    # A fact-bearing turn must bind the exact pre-recall opt-in/STOP epoch.
    if getattr(turn,"used_memory",False) is not True:return True
    stamp=getattr(turn,"memory_stamp",None)
    if type(stamp) is not tuple or len(stamp)!=2:return False
    try:
        from . import automatic_memory,semantic_memory
        # Existing memory transactions hold this lock through commit and epoch
        # invalidation. Never wait for SQLite: a busy boundary conservatively
        # refuses only this memory-tainted turn. Release before any model/GUI/
        # speech operation (a later commit may still race an admitted action).
        if not semantic_memory._LOCK.acquire(False):return False
        try:return stamp==automatic_memory.ticket()
        finally:semantic_memory._LOCK.release()
    except Exception:return False


@dataclass(frozen=True, repr=False)
class PendingPrepared:
    """Immutable local text question. No action/tool/voice/visual/API scope."""
    text: str
    name: str
    preferences: tuple
    history: tuple
    folder: str
    prepare: Turn
    provider_snapshot: tuple
    policy: tuple
    generation: int
    began: float
    cancel: threading.Event=field(default_factory=threading.Event)

    @property
    def profile(self):
        # GUI badge compatibility only; never expose pending private data.
        return {}


class QwenSession:
    def __init__(self, settings=None, *, factory=OwnedRuntime, idle_seconds=90, api_backend=None):
        config = settings if isinstance(settings,dict) else {}
        self.local_enabled = config.get("enabled") is True
        self.enabled = self.local_enabled
        self.folder = config["folder"] if isinstance(config.get("folder"),str) else ""
        self._factory = factory
        self._policy = resource_policy(idle_seconds)
        self._diagnostic = {}
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._history = []
        self._expires = 0
        self._worker = self._turn = self._latest = None
        self._pending_prepared = None
        self._retained = None  # exact owned runtime whose cleanup was unconfirmed
        self._closed = self._unload = False
        self.provider_mode="local"
        self.provider="local"
        self.provider_model="Qwen3.5 2B"
        self._provider_snapshot=None
        self._provider_initialized=False
        self._provider_revision=None
        self._provider_invalid=False
        self._api_inflight=None
        if api_backend is None:
            try:from . import api_ai as api_backend
            except ImportError:api_backend=None
        self._api_backend=api_backend
        self.state = "cold" if self.enabled else "disabled"
        self.refresh_provider(force=False)

    def _read_provider(self):
        if self._api_backend is None:return ("local","","",False,"local")
        try:
            snapshot=getattr(self._api_backend,"session_snapshot",None)
            if callable(snapshot):
                value=snapshot()
                if type(value) is not tuple or len(value)!=2:return None
                data,revision=value
            else:
                # Compatibility for injected/older backends. Exact same
                # guard; do not retry or fall back if a snapshot helper fails.
                revision=self._api_backend.request_revision()
                data=self._api_backend.get_settings()
                if revision!=self._api_backend.request_revision():return None
            if (type(data) is not dict or set(data)!={"mode","provider","model","has_key"}
                    or data["mode"] not in ("local","api") or type(data["has_key"]) is not bool
                    or any(type(data[k]) is not str or len(data[k])>160 or not data[k].isprintable() and data[k]!=""
                           for k in ("provider","model"))
                    or type(revision) is not str or not 1<=len(revision)<=128 or not revision.isprintable()):return None
            return data["mode"],data["provider"],data["model"],data["has_key"],revision
        except Exception:
            return None

    def _idle_state(self):
        if self._provider_invalid:return "api_config"
        if self.provider_mode=="api":return "ready" if self.enabled else "api_missing"
        return "cold" if self.enabled else "disabled"

    def refresh_provider(self, *, force=True):
        """Explicit settings mutation invalidates even a same-provider key."""
        with self._lock:
            snapshot=self._read_provider()
            if not force and self._provider_initialized:
                if snapshot is not None and snapshot==self._provider_snapshot and not self._provider_invalid:
                    return self.provider_mode
                # A config replaced outside the explicit settings callback
                # must not silently change provider or bill a newly loaded key.
                self.clear()
                self._provider_invalid=True
                self.enabled=False
                self.state="api_config"
                return self.provider_mode
            self._provider_initialized=True
            self.clear()
            self._provider_snapshot=snapshot
            self._provider_invalid=snapshot is None
            if snapshot is None:
                self.enabled=False  # never silently fall back on invalid settings
                self._provider_revision=None
            else:
                mode,provider,model,has_key,revision=snapshot
                self.provider_mode=mode
                self.provider=provider if mode=="api" else "local"
                self.provider_model=model if mode=="api" else "Qwen3.5 2B"
                self._provider_revision=revision
                self.enabled=self.local_enabled if mode=="local" else bool(has_key and provider and model)
            self.state=self._idle_state()
            return self.provider_mode

    @property
    def busy(self):
        with self._lock:
            return self._turn is not None or self._pending_prepared is not None or self._api_inflight is not None

    def configure(self, enabled, folder):
        with self._lock:
            self.local_enabled = enabled is True
            self.folder = folder
            self.clear()
            if self.provider_mode=="local":self.enabled=self.local_enabled and not self._provider_invalid
            self.state=self._idle_state()

    def set_idle(self, seconds):
        with self._lock:
            policy=resource_policy(seconds)
            if policy!=self._policy and (self._pending_prepared is not None or
                    self._turn is not None and self._turn.prepared_receipt is not None):
                self.cancel(unload=True)
            self._policy=policy
            self._wake.set()

    def _memory_limits(self):
        with self._lock:
            return self._policy[2]

    def resource_snapshot(self):
        """Bounded RAM-only metrics; no prompt, answer, model path or system identity."""
        with self._lock:
            name, idle, (admission, reserve) = self._policy
            turn=self._turn if self._turn and not self._turn.result else None
            return {"profile":name,"idle_seconds":idle,"admission_mib":admission//MIB,
                    "reserve_mib":reserve//MIB,"threads":2,"context":2048,
                    "state":self.state, "provider_mode":self.provider_mode, "local_enabled":self.local_enabled,
                    "last":dict(self._diagnostic),
                    "elapsed_ms":round((time.monotonic()-turn.began)*1000) if turn else None}

    def _model_fields(self):
        return (self._provider_invalid,self._provider_initialized,self.provider_mode,self.provider,
                self.provider_model,self.enabled,self.state,self.local_enabled)
    def applied_model_status(self):
        """Read only last-applied metadata in this session; no settings IO,
        key, runtime startup, provider request or claim about remote state."""
        with self._lock:
            fields=self._model_fields()
            return AppliedModelStatus(_describe_applied(fields),self._provider_snapshot,fields)
    def model_status_current(self,status):
        with self._lock:
            return (type(status) is AppliedModelStatus and not self._closed
                    and status.snapshot is self._provider_snapshot and status.fields==self._model_fields())

    def _finish_metrics(self, turn, status):
        now=time.monotonic()
        data=dict(turn.timings)
        data[turn.phase]=round((now-turn.phase_at)*1000)
        self._diagnostic={"kind":"api_question" if turn.provider=="api" else "prepare" if turn.prepare_only else "visual" if "_visual" in turn.profile else "proposal" if turn.profile.get("_proposal") else "question",
                          "status": status, "reused":turn.reused,
                          "total_ms":round((now-turn.began)*1000),
                          **{key+"_ms":data[key] for key in ("starting","checking","loading","thinking","waiting_prepare") if key in data}}

    def submit(self, question, *, planning=False, stream=False, preferences=None):
        try:
            text = _bounded_text(question, MAX_INPUT)
        except ValueError:
            return None, "invalid_input"
        self.refresh_provider(force=False)
        if planning and self.provider_mode=="api":return None,"api_local_only"
        if planning:
            from .core.qwen_multigraph import compile_review
            if planning is not True or stream or preferences is not None:return None,"invalid_input"
            if compile_review(text) is None:return None,"clarify"
        with self._lock:
            if self.provider_mode=="api":
                if planning:return None,"api_local_only"
                if self._closed or not self.enabled:return None,self._idle_state() if not self._closed else "disabled"
                if self._turn is not None or self._api_inflight is not None:return None,"busy"
                # No conversation context, history, preferences, documents,
                # model tools or local diagnostic data enter an API turn.
                turn=Turn(text,{},(),"",provider="api",provider_revision=self._provider_revision)
                return (turn,"working") if self._enqueue(turn) else (None,self.state)
            if not self.enabled or self._closed:
                return None, "disabled"
            if self._turn is not None or self._api_inflight is not None:
                return None, "busy"
            if time.monotonic() >= self._expires:
                self._history.clear()
            turn = Turn(text,{"_plan":True},(),self.folder) if planning else Turn(text, conversation.model_context(), tuple(self._history[-1:]), self.folder)
            if not planning and stream:
                turn.profile["_preview"]=lambda text:setattr(turn,"partial",text)
                turn.profile["_preferences"]=dict(preferences or {})
            if not self._enqueue(turn):
                return None, self.state
            return turn, "working"

    def submit_proposal(self, question, *, explicit=False):
        """Explicit opt-in, text-only suggestion; no action hooks or memory."""
        self.refresh_provider(force=False)
        if self.provider_mode=="api":return None,"api_local_only"
        from .core.qwen_proposal import compile_proposal, MAX_PROPOSAL_INPUT
        try:
            text=_bounded_text(question,MAX_PROPOSAL_INPUT)
        except ValueError:
            return None,"invalid_input"
        if type(explicit) is not bool:return None,"invalid_input"
        if compile_proposal(text,explicit=explicit) is None:return None,"clarify"
        with self._lock:
            if self.provider_mode=="api":return None,"api_local_only"
            if not self.enabled or self._closed:return None,"disabled"
            if self._turn is not None or self._api_inflight is not None:return None,"busy"
            profile={"_proposal":True,"_proposal_explicit":True} if explicit else {"_proposal":True}
            turn=Turn(text,profile,(),self.folder)
            if not self._enqueue(turn):return None,self.state
            return turn,"working"

    def submit_reference(self, question, evidence):
        self.refresh_provider(force=False)
        if self.provider_mode=="api":return None,"api_local_only"
        # Isolated text-only turn. Never supplies history, profile, preferences,
        # executable capabilities or previous user documents to the model.
        try:
            text=_bounded_text(question,180)
            sources=_bounded_text(evidence,MAX_REFERENCE_EVIDENCE)
        except ValueError:
            return None,"invalid_input"
        with self._lock:
            if self.provider_mode=="api":return None,"api_local_only"
            if not self.enabled or self._closed:return None,"disabled"
            if self._turn is not None or self._api_inflight is not None:return None,"busy"
            turn=Turn(text,{"_reference":sources},(),self.folder)
            if not self._enqueue(turn):return None,self.state
            return turn,"working"

    def submit_visual(self, image_png, prompt, candidates):
        """Explicit consent must be checked by caller; local-only isolated UI proposal."""
        from .local_ai import validate_visual
        try:
            image_png, prompt, candidates = validate_visual(image_png, prompt, candidates)
        except ValueError:
            return None, "invalid_input"
        self.refresh_provider(force=False)
        with self._lock:
            if self.provider_mode!="local":return None,"api_local_only"
            if not self.enabled or self._closed:return None,"disabled"
            if self._turn is not None or self._api_inflight is not None:return None,"busy"
            turn=Turn(prompt,{"_visual":(image_png,candidates)},(),self.folder,is_visual=True)
            return (turn,"working") if self._enqueue(turn) else (None,self.state)

    def cancel_visual(self, turn):
        """Cancel exactly this still-current visual turn, never a later text request."""
        with self._lock:
            if turn is None or self._turn is not turn or not turn.is_visual or not self.valid(turn):
                return False
            return self.cancel(unload=True)

    def release_visual(self, turn):
        """Request cleanup of the most recently taken visual turn, not a newer request."""
        with self._lock:
            if (not isinstance(turn,Turn) or not turn.is_visual or not turn.result
                    or self._turn is not None or self._api_inflight is not None
                    or self._latest is not turn.cancel or not self.valid(turn)):
                return False
            # The exact worker retains the owned runtime; cleanup is asynchronous.
            # Under this lock no newer turn can be enqueued between check and request.
            self.cancel(unload=True)
            return True

    def take_visual(self, turn):
        """Only the owner of the exact visual turn can take its non-executable result."""
        with self._lock:
            if turn is None or self._turn is not turn or "_visual" not in turn.profile or not turn.result or not self.valid(turn):
                return None
            status,reply=turn.result
            self._turn=None
            turn.profile.clear()
            return status,reply.text if status=="ok" and reply and reply.kind=="visual" and reply.text!="none" else None

    def _enqueue(self, turn):
        # Caller owns _lock; only one worker and exact owned runtime.
        self._turn = turn
        self._latest = turn.cancel
        self.state = "starting"
        if self._worker is None:
            self._worker = threading.Thread(target=self._loop,daemon=True,name="JARVIS-Qwen")
            try:
                self._worker.start()
            except RuntimeError:
                self._worker = self._latest = self._turn = None
                self.state = "runtime"
                return False
        self._wake.set()
        return True

    def prepare(self):
        """Only a deliberate UI request; no prompt, context, history or model output."""
        self.refresh_provider(force=False)
        with self._lock:
            if self.provider_mode=="api":return False,"api_local_only"
            if not self.enabled or self._closed:
                return False, "disabled"
            if self._turn is not None or self._api_inflight is not None:
                return False, "busy"
            if self.state == "ready":
                return True, "ready"
            turn = Turn("", {}, (), self.folder, prepare_only=True)
            return (True, "working") if self._enqueue(turn) else (False, self.state)

    def preparing(self):
        with self._lock:
            turn=self._turn
            return bool(turn is not None and turn.prepare_only and not turn.result
                        and self.valid(turn) and self._pending_prepared is None)

    def queue_after_prepare(self, question, *, preferences=None, typed=False):
        """One typed local chat request during deliberate Prepare. No implicit start."""
        from .assistant_preferences import validated, PreferenceError
        if typed is not True:return None,"invalid_input"
        try:
            text=_bounded_text(question,MAX_INPUT)
            if preferences is not None and type(preferences) is not dict:raise ValueError
            prefs=tuple(sorted(validated(preferences or {}).items()))
            name=conversation.model_context().get("assistant_name","")
            if type(name) is not str or len(name)>100:raise ValueError
        except (ValueError,TypeError,PreferenceError):
            return None,"invalid_input"
        generation=task_cancel.generation()
        if not task_cancel.admitted():return None,"cancelled"
        self.refresh_provider(force=False)
        with self._lock:
            prep=self._turn
            if not self.enabled or self._closed or self.provider_mode!="local":return None,"disabled"
            if self._pending_prepared is not None:return None,"busy"
            if (prep is None or not prep.prepare_only or prep.result is not None or
                    not self.valid(prep) or self._api_inflight is not None or
                    time.monotonic()-prep.began>=120):
                return None,"not_preparing"
            if not task_cancel.admitted() or not task_cancel.current(generation):return None,"cancelled"
            if time.monotonic()>=self._expires:self._history.clear()
            receipt=PendingPrepared(text,name,prefs,tuple(self._history[-1:]),self.folder,prep,
                                    self._provider_snapshot,self._policy,generation,time.monotonic())
            self._pending_prepared=receipt
            return receipt,"waiting_prepare"

    def prepared_receipt_active(self, receipt):
        with self._lock:
            if type(receipt) is not PendingPrepared:return False
            active=(self._pending_prepared is receipt or self._turn is not None and
                    self._turn.prepared_receipt is receipt)
            if active and not self._receipt_current(receipt):
                self.cancel(unload=True)
                return False
            return active

    def _receipt_current(self, receipt):
        return (not receipt.cancel.is_set() and self.enabled and not self._closed and
                self.provider_mode=="local" and self._provider_snapshot==receipt.provider_snapshot and
                self.folder==receipt.folder and self._policy==receipt.policy and
                task_cancel.current(receipt.generation) and time.monotonic()-receipt.began<120)

    def _prepared_turn(self, receipt):
        turn=Turn(receipt.text,{"assistant_name":receipt.name},receipt.history,receipt.folder,
                  cancel=receipt.cancel,began=receipt.began,prepared_receipt=receipt)
        turn.profile["_preview"]=lambda text:setattr(turn,"partial",text)
        turn.profile["_preferences"]=dict(receipt.preferences)
        turn.timings["waiting_prepare"]=round((time.monotonic()-receipt.began)*1000)
        return turn

    def _finish_prepare(self, prep, status, server):
        """Worker alone promotes after exact same verified, live text runtime."""
        with self._lock:
            if not self.valid(prep):return
            receipt=self._pending_prepared
            if receipt is None:
                self._finish_metrics(prep,status)
                self.state="ready" if status=="ok" else status
                self._turn=self._latest=None
                return
        live=self._read_provider() if status=="ok" else receipt.provider_snapshot
        if status=="ok":
            import psutil
            if server is None or not server.alive() or getattr(server,"visual",False):
                status="runtime"
            elif psutil.virtual_memory().available<receipt.policy[2][1]:
                status="memory"
        with self._lock:
            if not self.valid(prep) or self._pending_prepared is not receipt:return
            self._pending_prepared=None
            if receipt.prepare is not prep or not self._receipt_current(receipt) or live!=receipt.provider_snapshot:
                receipt.cancel.set()
                self.cancel(unload=True)
                if live!=receipt.provider_snapshot:
                    self._provider_invalid=True;self.enabled=False;self.state="api_config"
                return
            self._finish_metrics(prep,status)
            turn=self._prepared_turn(receipt)
            self._turn=turn;self._latest=turn.cancel
            self.state="thinking" if status=="ok" else status
            if status!="ok":
                self._finish_metrics(turn,status)
                turn.result=(status,None)
                self._unload=True

    def valid(self, turn):
        with self._lock:
            if not (self.enabled and not self._closed and self._latest is turn.cancel
                    and not turn.cancel.is_set() and self.provider_mode==turn.provider):return False
            if not memory_turn_current(turn):
                # The exact still-owned recall turn is revoked. Do not block
                # global STOP on a model/SQLite lock or resurrect an old reply.
                self.cancel(unload=True)
                turn.partial=""
                if not turn.delivered:turn.result=None
                return False
            if turn.prepared_receipt is not None:
                receipt=turn.prepared_receipt
                if not self._receipt_current(receipt):
                    self.cancel(unload=True)
                    return False
                try:current=self._api_backend.request_revision() if self._api_backend is not None else "local"
                except Exception:current=None
                if current!=receipt.provider_snapshot[-1]:
                    self.cancel(unload=True)
                    self._provider_invalid=True;self.enabled=False;self.state="api_config"
                    return False
            if turn.provider=="api":
                try:current=self._api_backend.request_revision()
                except Exception:current=None
                if current!=turn.provider_revision:
                    self.cancel(unload=True)
                    return False
            return True

    def take(self):
        """Only delivered turns may enter memory. Poll from the GUI thread."""
        with self._lock:
            turn = self._turn
            if not turn or "_visual" in turn.profile or not turn.result or not self.valid(turn):
                return None
            self._turn = None
            return turn, *turn.result

    def delivered(self, turn):
        """Commit memory only after a still-authorized GUI update has rendered."""
        with self._lock:
            if not self.valid(turn) or turn.delivered or not turn.result:
                return
            turn.delivered = True
            status, reply = turn.result
            if status=="ok" and not turn.used_memory and turn.provider=="local" and not turn.profile.get("_plan") and "_reference" not in turn.profile and "_proposal" not in turn.profile and not turn.is_visual:
                self._history.append((turn.text, reply.text))
                self._history = self._history[-2:]
                while sum(len(q)+len(a) for q,a in self._history)>900:
                    self._history.pop(0)
                self._expires = time.monotonic()+300

    def cancel(self, *, unload=False):
        with self._lock:
            active = self._turn is not None or self._pending_prepared is not None
            receipt=self._pending_prepared
            self._pending_prepared=None
            if receipt is not None:receipt.cancel.set()
            if self._latest:
                if self._turn and not self._turn.result:
                    self._finish_metrics(self._turn,"cancelled")
                self._latest.set()
                self._latest = self._turn = None
            if active or unload:
                self._unload = True
                self.state = self._idle_state()
                self._wake.set()
                if self._retained is not None and self._worker is None:
                    self._worker = threading.Thread(target=self._loop,daemon=True,name="JARVIS-Qwen-cleanup")
                    try:
                        self._worker.start()
                    except RuntimeError:
                        self._worker = None
                        self.state = "runtime"
            return active

    def clear(self):
        with self._lock:
            self._history.clear()
            self._expires = 0
            self.cancel(unload=True)
            self._diagnostic.clear()

    def shutdown(self):
        with self._lock:
            self._closed = True
            self.clear()
            worker = self._worker
        if worker:
            worker.join(timeout=4)

    def _progress(self, turn, value):
        with self._lock:
            if self.valid(turn):
                now=time.monotonic()
                turn.timings[turn.phase]=round((now-turn.phase_at)*1000)
                turn.phase,turn.phase_at=value,now
                self.state = value

    def _answer(self, server, turn):
        import psutil
        turn.reused=server.alive()
        if not turn.reused:
            if turn.prepared_receipt is not None:raise Failure("runtime")
            server.start(turn.folder, turn.cancel, lambda state:self._progress(turn,state))
        if not self.valid(turn):
            raise Failure("cancelled")
        if psutil.virtual_memory().available < self._memory_limits()[1]:
            raise Failure("memory")
        if turn.prepare_only:
            return None  # no inference, no request sent to the model
        self._progress(turn,"thinking")
        client = server.client
        profile=turn.profile
        if turn.provider=="local" and not any(k in profile for k in ("_plan","_reference","_proposal","_review","_visual")):
            from . import semantic_memory,automatic_memory
            stamp=automatic_memory.ticket()
            try:fact=semantic_memory.context(turn.text)
            except Exception:fact=""
            if fact:
                # Snapshot before retrieval, not after it: clear/forget/disable
                # may commit as a previously read fact is returned.
                with self._lock:
                    turn.memory_stamp=stamp
                    turn.used_memory=True
                if not self.valid(turn):raise Failure("cancelled")
                profile=dict(profile,_local_recall=fact[:420])
        if not self.valid(turn):raise Failure("cancelled")
        ticket,status = client.submit(turn.text, profile=profile,history=turn.history)
        if ticket is None:
            raise Failure(status)
        wait_result=getattr(client,"wait_result",None)
        while not turn.cancel.is_set():
            # Completion wakes the worker immediately; still check cancellation,
            # ownership and RAM at most every 80 ms while generation is running.
            if callable(wait_result):wait_result(ticket,.08)
            else:turn.cancel.wait(.08)  # compatibility with injected legacy clients
            if turn.cancel.is_set():break
            if turn.used_memory and not self.valid(turn):break
            if not server.alive():
                raise Failure("runtime")
            if psutil.virtual_memory().available < self._memory_limits()[1]:
                raise Failure("memory")
            status,reply = client.poll(ticket)
            if status=="ok":
                if turn.used_memory and not self.valid(turn):break
                if turn.profile.get("_plan"):
                    from .core.qwen_multigraph import verify_plan,CLARIFY_TEXT
                    from .local_ai import _loads
                    try:
                        if reply.kind=="plan":verify_plan(turn.text,_loads(reply.text))
                        elif reply.kind!="clarify" or reply.text!=CLARIFY_TEXT:
                            raise ValueError("review response")
                    except (AttributeError,TypeError,ValueError):
                        raise Failure("invalid_response")
                if turn.profile.get("_proposal"):
                    from .core.qwen_proposal import suggested_steps, CLARIFY_TEXT
                    try:
                        if reply.kind=="proposal":
                            suggested_steps(turn.text,reply.text,explicit=turn.profile.get("_proposal_explicit") is True)
                        elif reply.kind!="clarify" or reply.text!=CLARIFY_TEXT:
                            raise ValueError("proposal response")
                    except (AttributeError,TypeError,ValueError):
                        raise Failure("invalid_response")
                return reply
            if status!="working":
                raise Failure(status)
        client.cancel()
        raise Failure("cancelled")

    def _answer_api(self,turn):
        if not self.valid(turn):raise Failure("cancelled")
        with self._lock:
            if self._api_inflight is not None:raise Failure("api_busy")
            self._api_inflight=turn.cancel
        try:
            self._progress(turn,"thinking")
            if turn.cancel.is_set():raise Failure("cancelled")
            try:
                value=self._api_backend.complete(turn.text,cancel=turn.cancel,expected_revision=turn.provider_revision)
            except Exception as exc:
                error_type=getattr(self._api_backend,"APIError",None)
                code=getattr(exc,"code",None) if isinstance(error_type,type) and isinstance(exc,error_type) else None
                raise Failure("api_"+code if type(code) is str and code in _API_ERRORS else "api_unavailable")
            if not self.valid(turn):raise Failure("cancelled")
            try:return Reply("answer",_bounded_text(value,MAX_API_OUTPUT))
            except ValueError:raise Failure("api_invalid_response")
        finally:
            with self._lock:
                if self._api_inflight is turn.cancel:self._api_inflight=None
                self._wake.set()

    def _loop(self):
        last_used = 0
        with self._lock:
            # Thread.start can raise after enqueue. A stale worker must not
            # steal the exact retained runtime from a subsequent worker.
            if self._worker is not threading.current_thread():
                return
            server,self._retained = self._retained,None
        try:
            if server is not None:
                # Before any new model launch, prove the prior owned runtime
                # is gone. A failed cleanup leaves its exact handle retained.
                server.close()
                server = None
            while True:
                with self._lock:
                    if self._worker is not threading.current_thread() or self._closed:
                        return
                    self._wake.clear()
                    turn = self._turn
                    if turn and turn.result:
                        turn = None
                    unload, self._unload = self._unload, False
                    if self._history and time.monotonic() >= self._expires:
                        self._history.clear()
                        self._latest = None if not self._turn else self._latest
                if server:import psutil
                if server and (unload or not server.alive() or time.monotonic()-last_used >= self._policy[1]
                               or psutil.virtual_memory().available < self._memory_limits()[1]):
                    server.close()
                    server = None
                    with self._lock:
                        if self.state=="ready":
                            self.state=self._idle_state()
                if not turn:
                    if not server and not self._history:
                        with self._lock:
                            if not self._turn or self._turn.result:
                                self._worker=None
                                return
                    self._wake.wait(.5)
                    continue
                status, reply = "ok", None
                try:
                    if turn.provider=="api":
                        if server is not None:
                            server.close()
                            server=None
                        reply=self._answer_api(turn)
                    else:
                        if turn.prepared_receipt is not None:
                            if (server is None or not server.alive() or getattr(server,"visual",False) or
                                    not self.valid(turn)):raise Failure("cancelled" if turn.cancel.is_set() else "runtime")
                        if server is not None and hasattr(server,"set_visual_mode") and server.visual!=turn.is_visual:
                            # One runtime only: no projector resident for ordinary text.
                            server.close()
                            server=None
                            if turn.is_visual:
                                # On Windows, reclaimed pages can lag process exit. Wait
                                # at most 3s, never weaken the model admission reserve.
                                deadline=time.monotonic()+3
                                admission=max(VISION_ADMISSION,self._memory_limits()[0])
                                while psutil.virtual_memory().available<admission and time.monotonic()<deadline:
                                    if not self.valid(turn) or turn.cancel.wait(.1):
                                        raise Failure("cancelled")
                        if server is None:
                            server = self._factory()
                            if hasattr(server,"set_visual_mode"):
                                server.set_visual_mode(turn.is_visual)
                            if hasattr(server,"set_memory_policy"):
                                server.set_memory_policy(self._memory_limits)
                        if turn.prepared_receipt is not None:
                            with task_cancel.bind(turn.cancel,expected=turn.prepared_receipt.generation):
                                if not self.valid(turn):raise Failure("cancelled")
                                reply=self._answer(server,turn)
                        else:reply = self._answer(server,turn)
                        last_used = time.monotonic()
                except Failure as exc:
                    status = str(exc)
                except Exception:
                    status = "runtime"
                if status!="ok":
                    if server:
                        server.close()
                    server = None
                if turn.prepare_only:
                    self._finish_prepare(turn,status,server)
                else:
                    with self._lock:
                        if self.valid(turn):
                            self._finish_metrics(turn,status)
                            self.state = "ready" if status=="ok" else status
                            turn.result = (status,reply)
                        elif self._turn is turn and turn.prepared_receipt is not None:
                            self.cancel(unload=True)
        except Exception:
            # A runtime ownership/cleanup failure is reported as a fixed
            # status below, without leaking a subprocess exception to the UI.
            pass
        finally:
            retained = None
            try:
                if server is not None:
                    server.close()
            except Exception:
                retained = server
            finally:
                with self._lock:
                    if self._worker is threading.current_thread():
                        self._retained = retained
                        self._worker = None
                        if self._pending_prepared is not None:
                            self._pending_prepared.cancel.set();self._pending_prepared=None
                        if self._turn and not self._turn.result:
                            self._finish_metrics(self._turn,"runtime")
                            if self._turn.prepare_only:
                                self._turn = self._latest = None
                            else:
                                self._turn.result = ("runtime",None)
                            self.state = "runtime"
                        if retained is not None:
                            self.state = "runtime"
