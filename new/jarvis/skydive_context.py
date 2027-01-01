"""Local, read-only foreground context contract. No OS/input/network implementation.

Only the trusted application host may call begin() after explicit per-task
permission. Model output is untrusted proposal data, never consent or authority.
This prototype intentionally has no real provider, capture, execution or overlay.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import secrets
import threading
import time
from types import MappingProxyType
from typing import Protocol

MAX_CONTROLS = 64
MAX_LABEL = 80
MAX_TTL = 300
_TOKEN = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
_APP = re.compile(r"[a-z][a-z0-9_-]{0,47}\Z")
_ROLES = frozenset({"button", "checkbox", "radio", "tab", "menuitem", "listitem", "combobox", "scrollbar", "slider", "window"})
_PATTERNS = frozenset({"invoke", "toggle", "select", "expand", "scroll", "focus", "range"})
_SENSITIVE = re.compile(r"password|passcode|credential|secret|token|\botp\b|api.key|парол|секрет|код доступа|банковск|@|https?://",re.I)


class ContextError(RuntimeError):
    """A fixed error code, never provider exception text or screen content."""
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class WindowIdentity:
    hwnd: int
    pid: int
    process_instance: str = field(repr=False)
    window_instance: str = field(repr=False)
    app_key: str = ""


@dataclass(frozen=True)
class ForegroundState:
    identity: WindowIdentity
    tree_revision: str = field(repr=False)
    foreground: bool = False
    visible: bool = False
    minimized: bool = True
    private: bool = True
    secure: bool = True


@dataclass(frozen=True)
class RawControl:
    """Trusted adapter metadata only; no value, document content or coordinates."""
    locator: str = field(repr=False)
    instance: str = field(repr=False)
    role: str = ""
    visible: bool = False
    enabled: bool = False
    offscreen: bool = True
    private: bool = True
    password: bool = True
    patterns: tuple[str, ...] = ()
    # Only statically catalogued labels may be exposed, not screen/user content.
    static_label: bool = False
    label: str = field(default="",repr=False)
    capability_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ControlBatch:
    identity: WindowIdentity
    tree_revision: str = field(repr=False)
    controls: tuple[RawControl, ...] = field(repr=False)


class ContextProvider(Protocol):
    """Two-stage provider: identity only before consent-bound semantic reads.

    Implementations MUST check cancel and expected identity/revision within the
    provider before reading UI metadata, never read hidden/private/password
    controls, never request values/documents, and obey limit. A provider that
    cannot establish this must reject. No actual implementation in prototype.
    """
    def foreground(self, *, cancel: threading.Event) -> ForegroundState | None: ...
    def visible_controls(self, *, expected: WindowIdentity, revision: str,
                         limit: int, include_labels: bool, cancel: threading.Event) -> ControlBatch: ...


@dataclass(frozen=True)
class TaskConsent:
    """Trusted host's explicit user opt-in for ONE foreground app instance.

    allowed_labels comes from a static adapter catalogue, never copied from the
    observed screen or model. Empty catalogue means no labels leave the session.
    """
    enabled: bool
    app_key: str
    ttl_seconds: int = 120
    max_controls: int = 40
    allowed_labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class Capability:
    key: str
    effect: str
    roles: frozenset[str]
    required_pattern: str | None
    proposal_supported: bool
    existing_adapter: str
    app_keys: frozenset[str] | None = None


_CAPS = (
    Capability("context.inspect_control","read",_ROLES,None,True,"future local accessibility metadata adapter"),
    Capability("context.highlight_control","annotation_preview",_ROLES,None,True,"future overlay; no geometry in this contract"),
    Capability("browser.focus_tab","requires_user_confirmation",frozenset({"tab"}),"select",True,"browser.focus / extension activate, exact tab identity adapter required",frozenset({"browser"})),
    Capability("browser.pause_media","requires_user_confirmation",frozenset({"button"}),"invoke",True,"YouTube exact native tab/video action, adapter required",frozenset({"browser"})),
    Capability("browser.resume_media","requires_user_confirmation",frozenset({"button"}),"invoke",True,"YouTube exact native tab/video action, adapter required",frozenset({"browser"})),
    Capability("app.focus_existing","requires_user_confirmation",frozenset({"window"}),"focus",True,"apps._chat_focus / browser._native_front; exact identity adapter required",frozenset({"discord","rustcord","browser"})),
    Capability("app.open_registered","requires_user_confirmation",frozenset(),None,False,"apps.launch_exact_cached; registered-app identity required"),
    Capability("workflow.run_saved","requires_user_confirmation",frozenset(),None,False,"workflows.execute; validated saved graph and admission required"),
    Capability("system.stop","host_only",frozenset(),None,False,"main.stop_home_activity; host stop is not model authority"),
)
CAPABILITIES = MappingProxyType({c.key:c for c in _CAPS})
_ALWAYS = frozenset({"context.inspect_control","context.highlight_control"})


@dataclass(frozen=True)
class SemanticTarget:
    target_id: str
    role: str
    label: str | None
    enabled: bool
    capabilities: tuple[str, ...]


@dataclass(frozen=True)
class Snapshot:
    session_id: str
    snapshot_id: str
    app_key: str
    targets: tuple[SemanticTarget, ...]

    def model_data(self):
        """No process IDs, window handles, native locators, revision or values."""
        return {"session_id":self.session_id,"snapshot_id":self.snapshot_id,"app_key":self.app_key,
                "targets":[{"target_id":x.target_id,"role":x.role,"label":x.label,
                            "enabled":x.enabled,"capabilities":list(x.capabilities)} for x in self.targets],
                "screen_labels_are_untrusted_data":True}


@dataclass(frozen=True)
class ActionProposal:
    session_id: str
    snapshot_id: str
    target_id: str
    capability: str


@dataclass(frozen=True)
class ValidatedProposal:
    proposal: ActionProposal
    requires_user_confirmation: bool
    execution_allowed: bool = field(default=False,init=False)
    # There is no executor or authorization token. This is a bounded proposal.


def _valid_token(value):
    return type(value) is str and bool(_TOKEN.fullmatch(value))


def parse_proposal(raw: str) -> ActionProposal:
    """Strict model-facing JSON, exact keys, no coordinate/input/shell payload."""
    if type(raw) is not str or len(raw) > 2048:
        raise ContextError("invalid_proposal")
    def pairs(items):
        result={}
        for key,value in items:
            if key in result:
                raise ContextError("invalid_proposal")
            result[key]=value
        return result
    try:
        data=json.loads(raw,object_pairs_hook=pairs)
    except (ValueError,TypeError,RecursionError):
        raise ContextError("invalid_proposal") from None
    keys={"session_id","snapshot_id","target_id","capability"}
    if type(data) is not dict or set(data)!=keys or not all(_valid_token(data[k]) for k in keys):
        raise ContextError("invalid_proposal")
    cap=CAPABILITIES.get(data["capability"])
    if cap is None or not cap.proposal_supported:
        raise ContextError("unsupported_capability")
    return ActionProposal(**data)


def _static_label(label):
    return (type(label) is str and 0 < len(label) <= MAX_LABEL and
            label == label.strip() and all(ord(ch)>=32 and not 127<=ord(ch)<=159 for ch in label)
            and not _SENSITIVE.search(label))


def _valid_consent(consent):
    return (type(consent) is TaskConsent and consent.enabled is True
            and type(consent.app_key) is str and bool(_APP.fullmatch(consent.app_key))
            and type(consent.ttl_seconds) is int and 1<=consent.ttl_seconds<=MAX_TTL
            and type(consent.max_controls) is int and 1<=consent.max_controls<=MAX_CONTROLS
            and type(consent.allowed_labels) is tuple and len(consent.allowed_labels)<=MAX_CONTROLS
            and all(_static_label(x) for x in consent.allowed_labels))


def _public_state(state, app_key):
    if type(state) is not ForegroundState or type(state.identity) is not WindowIdentity:
        return False
    x=state.identity
    return (type(x.hwnd) is int and x.hwnd>0 and type(x.pid) is int and x.pid>0
            and _valid_token(x.process_instance) and _valid_token(x.window_instance)
            and type(x.app_key) is str and x.app_key==app_key and _valid_token(state.tree_revision)
            and state.foreground is True and state.visible is True and state.minimized is False
            and state.private is False and state.secure is False)


def _eligible(raw):
    return (type(raw) is RawControl and _valid_token(raw.locator) and _valid_token(raw.instance)
            and type(raw.role) is str and raw.role in _ROLES
            and raw.visible is True and raw.offscreen is False and raw.private is False
            and raw.password is False and type(raw.enabled) is bool
            and type(raw.patterns) is tuple and len(raw.patterns)<=len(_PATTERNS)
            and all(type(x) is str and x in _PATTERNS for x in raw.patterns)
            and type(raw.capability_ids) is tuple and len(raw.capability_ids)<=len(CAPABILITIES)
            and all(type(x) is str and x in CAPABILITIES for x in raw.capability_ids))


def _target_caps(raw,app_key):
    caps=set(_ALWAYS)
    if raw.enabled:
        for key in raw.capability_ids:
            cap=CAPABILITIES[key]
            if (cap.proposal_supported and raw.role in cap.roles and (cap.app_keys is None or app_key in cap.app_keys)
                    and (cap.required_pattern is None or cap.required_pattern in raw.patterns)):
                caps.add(key)
    return tuple(sorted(caps))


def _fingerprint(raw,app_key):
    # No label or screen content retained, only current exact semantic identity.
    return (raw.locator,raw.instance,raw.role,raw.enabled,tuple(sorted(raw.patterns)),_target_caps(raw,app_key))


@dataclass(frozen=True)
class _Ticket:
    session_id: str
    generation: int
    identity: WindowIdentity
    consent: TaskConsent
    deadline: float
    cancel: threading.Event = field(repr=False,compare=False)


class ContextSession:
    """Ephemeral, stop-revocable single-window session; no polling or writes."""
    def __init__(self, provider: ContextProvider, *, clock=time.monotonic):
        self._provider=provider
        self._clock=clock
        self._lock=threading.RLock()
        self._generation=0
        self._ticket=None
        self._cancel=None
        self._snapshot=None
        self._revision=None
        self._targets={}
        self._starting=False
        self._observe_serial=0

    def _stop_locked(self):
        self._generation+=1
        if self._cancel is not None:self._cancel.set()
        self._ticket=None;self._cancel=None;self._snapshot=None;self._revision=None;self._targets.clear();self._starting=False

    def stop(self):
        """Trusted host STOP; immediately discards state, never waits for provider."""
        with self._lock:self._stop_locked()

    def _revoke(self,ticket):
        with self._lock:
            if self._ticket is ticket:self._stop_locked()

    def _active(self,ticket):
        with self._lock:
            if self._ticket is not ticket or ticket.cancel.is_set():
                raise ContextError("session_stopped")
            if self._clock()>=ticket.deadline:
                self._stop_locked()
                raise ContextError("session_expired")

    def _get_ticket(self):
        with self._lock:
            ticket=self._ticket
            if ticket is None:raise ContextError("not_opted_in")
            self._active(ticket)
            return ticket

    def begin(self,consent: TaskConsent):
        """Called only by trusted host on explicit permission; model cannot call."""
        if not _valid_consent(consent):
            self.stop()
            raise ContextError("consent_required")
        with self._lock:
            self._stop_locked()
            generation=self._generation
            cancel=threading.Event();self._cancel=cancel;self._starting=True
            deadline=self._clock()+consent.ttl_seconds
        try:
            state=self._provider.foreground(cancel=cancel)
        except Exception:
            with self._lock:
                if generation==self._generation:self._stop_locked()
            raise ContextError("provider_unavailable") from None
        with self._lock:
            if generation!=self._generation or cancel.is_set() or not self._starting:
                raise ContextError("session_stopped")
            if self._clock()>=deadline:
                self._stop_locked();raise ContextError("session_expired")
            if not _public_state(state,consent.app_key):
                self._stop_locked();raise ContextError("foreground_not_permitted")
            ticket=_Ticket(secrets.token_hex(16),generation,state.identity,consent,deadline,cancel)
            self._ticket=ticket;self._starting=False
            return ticket.session_id

    def _state(self,ticket):
        self._active(ticket)
        try:state=self._provider.foreground(cancel=ticket.cancel)
        except Exception:
            self._revoke(ticket);raise ContextError("provider_unavailable") from None
        self._active(ticket)
        if not _public_state(state,ticket.consent.app_key) or state.identity!=ticket.identity:
            self._revoke(ticket);raise ContextError("foreground_changed")
        return state

    def _read(self,ticket,*,include_labels):
        before=self._state(ticket)
        self._active(ticket)
        try:
            batch=self._provider.visible_controls(expected=ticket.identity,revision=before.tree_revision,
                limit=ticket.consent.max_controls,include_labels=include_labels,cancel=ticket.cancel)
        except Exception:
            self._revoke(ticket);raise ContextError("provider_unavailable") from None
        self._active(ticket)
        after=self._state(ticket)
        if (type(batch) is not ControlBatch or batch.identity!=ticket.identity
                or batch.tree_revision!=before.tree_revision or after.tree_revision!=before.tree_revision
                or type(batch.controls) is not tuple or len(batch.controls)>ticket.consent.max_controls):
            self._revoke(ticket);raise ContextError("unstable_snapshot")
        seen=set();rows=[]
        for raw in batch.controls:
            if not _eligible(raw):continue
            if raw.locator in seen:
                self._revoke(ticket);raise ContextError("ambiguous_target")
            seen.add(raw.locator);rows.append(raw)
        return before.tree_revision,rows

    def observe(self) -> Snapshot:
        ticket=self._get_ticket()
        with self._lock:
            self._active(ticket)
            self._observe_serial+=1;serial=self._observe_serial
            self._snapshot=None;self._revision=None;self._targets.clear()
        revision,rows=self._read(ticket,include_labels=bool(ticket.consent.allowed_labels))
        targets=[];mapping={}
        for raw in rows:
            key=secrets.token_hex(12)
            label=raw.label if (raw.static_label is True and _static_label(raw.label)
                                and raw.label in ticket.consent.allowed_labels) else None
            caps=_target_caps(raw,ticket.consent.app_key)
            targets.append(SemanticTarget(key,raw.role,label,raw.enabled,caps))
            mapping[key]=_fingerprint(raw,ticket.consent.app_key)
        result=Snapshot(ticket.session_id,secrets.token_hex(16),ticket.consent.app_key,tuple(targets))
        with self._lock:
            self._active(ticket)
            if serial!=self._observe_serial:raise ContextError("stale_snapshot")
            self._snapshot=result;self._revision=revision;self._targets=mapping
        return result

    def validate(self,proposal: ActionProposal) -> ValidatedProposal:
        """Live recheck and proposal classification ONLY, no action execution."""
        if type(proposal) is not ActionProposal or not all(_valid_token(getattr(proposal,k)) for k in ("session_id","snapshot_id","target_id","capability")):
            raise ContextError("invalid_proposal")
        cap=CAPABILITIES.get(proposal.capability)
        if cap is None or not cap.proposal_supported:raise ContextError("unsupported_capability")
        ticket=self._get_ticket()
        with self._lock:
            self._active(ticket)
            snapshot=self._snapshot;revision=self._revision
            if snapshot is None or proposal.session_id!=ticket.session_id or proposal.snapshot_id!=snapshot.snapshot_id:
                raise ContextError("stale_snapshot")
            fingerprint=self._targets.get(proposal.target_id)
            if fingerprint is None or proposal.capability not in fingerprint[-1]:
                raise ContextError("target_not_permitted")
        # Do not request or compare labels during validation; the semantic
        # identity and adapter capability are what authorize a proposal.
        observed_revision,rows=self._read(ticket,include_labels=False)
        matches=[raw for raw in rows if raw.locator==fingerprint[0]]
        with self._lock:
            self._active(ticket)
            if self._snapshot is not snapshot:
                raise ContextError("stale_snapshot")
            if observed_revision!=revision or len(matches)!=1 or _fingerprint(matches[0],ticket.consent.app_key)!=fingerprint:
                self._snapshot=None;self._revision=None;self._targets.clear()
                raise ContextError("target_changed")
            return ValidatedProposal(proposal,cap.effect=="requires_user_confirmation")