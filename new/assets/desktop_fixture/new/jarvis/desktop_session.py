"""Disconnected local desktop session controller.

No native provider, UI/input hook, screenshot, OS, network or model integration.
Only a trusted local host may possess the opaque host key. The injectable provider
must independently attest each exact target, enforce deadlines/cancellation and
never dispatch unverified input. This module is not itself a Windows security
boundary. No automatic use or standing consent.
"""
from __future__ import annotations

from dataclasses import dataclass,field,replace
from enum import Enum
from typing import Protocol
import math
import re
import secrets
import threading
import time
import unicodedata

SESSION_TTL=120.0
OBS_TTL=1.0
APPROVAL_TTL=10.0
READ_TTL=2.0
ACTION_TTL=4.0
MAX_ACTIONS=8
MAX_CONTROLS=32

class AppKind(str,Enum):
    FIXTURE="fixture"
    CALCULATOR="calculator"

# Calculator remains observation-only until reviewed native control patterns.
_APP_IDENTITIES={AppKind.FIXTURE:"jarvis.synthetic.fixture.v1",
                 AppKind.CALCULATOR:"Microsoft.WindowsCalculator_8wekyb3d8bbwe"}

class ActionKind(str,Enum):
    FOCUS="focus"
    MOVE="move"
    CLICK="click"
    SCROLL="scroll"
    KEY="key"
    TEXT="text"

class Scope(str,Enum):
    OBSERVE="observe"
    MOVE="move"
    CLICK="click"
    SCROLL="scroll"
    KEY="key"
    TEXT="text"

class Role(str,Enum):
    BUTTON="button"
    SCROLL="scroll"
    NAVIGATION="navigation"
    DRAFT="draft"
    READONLY="readonly"

_SCOPE={ActionKind.MOVE:Scope.MOVE,ActionKind.CLICK:Scope.CLICK,
        ActionKind.SCROLL:Scope.SCROLL,ActionKind.KEY:Scope.KEY,ActionKind.TEXT:Scope.TEXT}
_KEYS=frozenset(("left","right","up","down"))
_ROLE_FOR={ActionKind.CLICK:Role.BUTTON,ActionKind.SCROLL:Role.SCROLL,
           ActionKind.KEY:Role.NAVIGATION,ActionKind.TEXT:Role.DRAFT}

def _integer(v,lo=0,hi=2**63-1):return type(v) is int and lo<=v<=hi
def _time(v):return type(v) in (int,float) and math.isfinite(v)
def _nonce():return secrets.token_hex(16)

@dataclass(frozen=True)
class WindowPin:
    app:AppKind
    app_identity:str=field(repr=False)
    hwnd:int=field(repr=False)
    pid:int=field(repr=False)
    birth:int=field(repr=False)
    thread:int=field(repr=False)
    session:int=field(repr=False)
    desktop:str=field(repr=False)
    klass:str=field(repr=False)
    def valid(self):
        return (type(self.app) is AppKind and self.app_identity==_APP_IDENTITIES.get(self.app) and
                all(_integer(x,1) for x in (self.hwnd,self.pid,self.birth,self.thread,self.session)) and
                self.desktop=="Default" and isinstance(self.klass,str) and 0<len(self.klass)<=127 and
                self.klass not in ("#32770","ApplicationFrameHost"))

@dataclass(frozen=True)
class Rect:
    x:int;y:int;w:int;h:int
    def valid(self):
        return _integer(self.x,-100000,100000) and _integer(self.y,-100000,100000) and _integer(self.w,1,32768) and _integer(self.h,1,32768)
    def point(self,p):
        return self.valid() and type(p) is tuple and len(p)==2 and all(type(v) is int for v in p) and self.x<=p[0]<self.x+self.w and self.y<=p[1]<self.y+self.h
    def encloses(self,r):
        return type(r) is Rect and r.valid() and self.point((r.x,r.y)) and self.point((r.x+r.w-1,r.y+r.h-1))
    def intersects(self,r):
        return type(r) is Rect and self.valid() and r.valid() and self.x<r.x+r.w and r.x<self.x+self.w and self.y<r.y+r.h and r.y<self.y+self.h
    def physical_client_point(self,p):
        if type(p) is not tuple or len(p)!=2 or not _integer(p[0],0,self.w-1) or not _integer(p[1],0,self.h-1):return None
        return self.x+p[0],self.y+p[1]

@dataclass(frozen=True)
class ControlPin:
    """Provider-local, attested stable control; no text/accessibility name exposed."""
    key:str=field(repr=False)
    owner:WindowPin=field(repr=False)
    role:Role
    rect:Rect=field(repr=False)
    visible:bool
    enabled:bool
    password:bool
    # Closed capabilities. Actual native implementation must use an app-specific
    # reviewed pattern allowlist; the fixture only can be mutated in this release.
    reviewed:bool=False
    toggled:bool|None=None
    offset:int|None=None
    nav:int|None=None
    draft:str|None=field(default=None,repr=False)
    def valid(self,pin):
        return (isinstance(self.key,str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,96}",self.key)) and
                self.owner==pin and type(self.role) is Role and type(self.rect) is Rect and self.rect.valid() and
                all(type(v) is bool for v in (self.visible,self.enabled,self.password,self.reviewed)) and
                self.password is False and (self.toggled is None or type(self.toggled) is bool) and
                (self.offset is None or _integer(self.offset,-100000,100000)) and
                (self.nav is None or _integer(self.nav,-100000,100000)) and
                (self.draft is None or pin.app is AppKind.FIXTURE and isinstance(self.draft,str) and len(self.draft)<=120))

@dataclass(frozen=True)
class Snapshot:
    """Fresh provider attestation; never placed in history or a model prompt."""
    pin:WindowPin=field(repr=False)
    client:Rect=field(repr=False)
    monitors:tuple[Rect,...]=field(repr=False)
    dpi:int=field(repr=False)
    rect_revision:int=field(repr=False)
    topology_revision:int=field(repr=False)
    input_epoch:int=field(repr=False)
    sample:int=field(repr=False)
    captured_at:float=field(repr=False)
    foreground:bool
    visible:bool
    enabled:bool
    iconic:bool
    cloaked:bool
    modal:bool
    secure:bool
    elevated:bool
    ui_access:bool
    same_user:bool
    monitor_ok:bool
    protected:bool
    controls:tuple[ControlPin,...]=field(default=(),repr=False)
    focus_key:str|None=field(default=None,repr=False)
    cursor:tuple[int,int]|None=field(default=None,repr=False)
    def valid(self,*,foreground,metadata):
        flags=(self.foreground,self.visible,self.enabled,self.iconic,self.cloaked,self.modal,self.secure,self.elevated,
               self.ui_access,self.same_user,self.monitor_ok,self.protected)
        if (type(self.pin) is not WindowPin or not self.pin.valid() or type(self.client) is not Rect or not self.client.valid() or
                not _integer(self.dpi,96,384) or not all(_integer(x,1) for x in (self.rect_revision,self.topology_revision,self.sample)) or
                not _integer(self.input_epoch) or not _time(self.captured_at) or not all(type(x) is bool for x in flags)):
            return False
        if not (self.visible and self.enabled and self.same_user and self.monitor_ok and not any(
                (self.iconic,self.cloaked,self.modal,self.secure,self.elevated,self.ui_access,self.protected))):return False
        if foreground and not self.foreground:return False
        if (type(self.monitors) is not tuple or not 1<=len(self.monitors)<=16 or
                not all(type(r) is Rect and r.valid() for r in self.monitors)):return False
        # Conservative first phase: exact client entirely on one nonoverlapping
        # monitor, including negative virtual-screen origins; no clipping/guessing.
        if sum(r.encloses(self.client) for r in self.monitors)!=1 or sum(r.intersects(self.client) for r in self.monitors)!=1:return False
        if type(self.controls) is not tuple or len(self.controls)>MAX_CONTROLS:return False
        if metadata:return not self.controls and self.focus_key is None and self.cursor is None
        if not all(type(c) is ControlPin and c.valid(self.pin) for c in self.controls):return False
        keys={c.key for c in self.controls}
        if len(keys)!=len(self.controls):return False
        if self.focus_key is not None and (type(self.focus_key) is not str or self.focus_key not in keys):return False
        if self.cursor is not None and (type(self.cursor) is not tuple or len(self.cursor)!=2 or not all(_integer(x,-100000,100000) for x in self.cursor)):return False
        return True
    def scope_key(self):
        return (self.pin,self.client,self.monitors,self.dpi,self.rect_revision,self.topology_revision,self.input_epoch)
    def state_key(self):
        return (self.scope_key(),self.foreground,self.visible,self.enabled,self.iconic,self.cloaked,self.modal,self.secure,
                self.elevated,self.ui_access,self.same_user,self.monitor_ok,self.protected,self.controls,self.focus_key,self.cursor)
    def eligible(self):
        # Readonly Calculator controls may be described by role only, never
        # approved for an action by this disconnected controller.
        return tuple(c for c in self.controls if c.visible and c.enabled and self.client.encloses(c.rect))

@dataclass(frozen=True)
class LocalAction:
    kind:ActionKind
    index:int|None=None
    arg:object=field(default=None,repr=False)

@dataclass(frozen=True,eq=False)
class View:
    revision:int
    roles:tuple[tuple[int,Role],...]
    app:AppKind

@dataclass(frozen=True,eq=False)
class Approval:
    operation:ActionKind
    revision:int
    # Solely the exact local object instance represents a pending preview.
    # No callable/model-provided approval token or serialized grant.

@dataclass(frozen=True)
class Inspection:
    app:AppKind
    foreground:bool

class DispatchState(str,Enum):
    NOT_SENT="not_sent"
    ACCEPTED="accepted"
    UNCERTAIN="uncertain"

@dataclass(frozen=True)
class DispatchResult:
    request_id:str
    state:DispatchState

@dataclass(frozen=True)
class BoundRequest:
    """Internal typed provider request, never serialized into the model/history."""
    request_id:str
    session_id:str=field(repr=False)
    kind:ActionKind
    proof:Snapshot=field(repr=False)
    control:ControlPin|None=field(default=None,repr=False)
    arg:object=field(default=None,repr=False)
    deadline:float=field(default=0.,repr=False)

class DesktopProvider(Protocol):
    def observe(self,pin:WindowPin,*,metadata_only:bool,deadline:float,cancel:threading.Event)->Snapshot:...
    def dispatch(self,request:BoundRequest,*,cancel:threading.Event)->DispatchResult:...
    # Contract: observe is read-only. dispatch must independently prove exact
    # foreground/identity/geometry/input epoch/control and enforce the deadline
    # and cancellation at the admission boundary. No blind retries or fallback.
    # A focus request is a separate single attempt; never force focus.
    # No actual implementation is supplied in this isolated module.

class Status(str,Enum):
    REFUSED="refused"
    CONFIRMED="confirmed"
    UNCERTAIN="uncertain"

@dataclass(frozen=True)
class Receipt:
    request_id:str
    operation:ActionKind|None
    status:Status
    reason:str
    may_have_run:bool

@dataclass
class _Ticket:
    generation:int
    deadline:float
    cancel:threading.Event=field(default_factory=threading.Event)

@dataclass
class _Session:
    identity:str
    pin:WindowPin
    scope_key:tuple
    scopes:frozenset[Scope]
    expires:float
    used:int=0

@dataclass(frozen=True)
class _Observed:
    view:View
    snapshot:Snapshot
    expires:float

@dataclass(frozen=True)
class _Pending:
    approval:Approval
    pin:WindowPin
    action:LocalAction
    proof:Snapshot
    bound:tuple
    expires:float
    session_id:str|None

def _safe_text(v):
    if not isinstance(v,str) or not 1<=len(v)<=120 or not v.strip() or any(unicodedata.category(c).startswith("C") for c in v):return False
    try:
        if len(v.encode("utf-16-le"))>240:return False
    except UnicodeError:return False
    return not re.search(r"https?://|www\.|@|\b(?:password|token|secret|pin|пароль|токен|секрет|ключ)\b",v,re.I)

class DesktopSessionController:
    """One local per-window session; injectable provider, no OS side effects itself."""
    def __init__(self,provider:DesktopProvider,host_key:object,*,clock=time.monotonic):
        if type(host_key) is not object:raise ValueError("opaque local host object required")
        self._provider=provider;self._host=host_key;self._clock=clock
        self._lock=threading.RLock()
        self._enabled=False;self._generation=0;self._last_sample=0;self._revision=0
        self._busy:_Ticket|None=None
        self._session:_Session|None=None
        self._observed:_Observed|None=None
        self._pending:_Pending|None=None
    def _host_ok(self,key):return key is self._host
    def _revoke_locked(self):
        self._generation+=1
        if self._busy is not None:self._busy.cancel.set()
        self._session=None;self._observed=None;self._pending=None
    def stop(self):
        """Emergency revocation is intentionally always available; it cannot arm."""
        with self._lock:self._revoke_locked()
    def takeover(self):self.stop() # monitor invokes this on physical/foreign input or lost monitor
    def set_enabled(self,key,enabled,*,confirmed=False):
        if not self._host_ok(key) or type(enabled) is not bool:return False
        with self._lock:
            self._revoke_locked()
            self._enabled=enabled is True and confirmed is True
            return self._enabled==enabled
    def active(self):
        with self._lock:
            return self._current_session() is not None
    def _current_session(self):
        s=self._session
        if s is not None and (not self._enabled or self._clock()>=s.expires or (s.used>=MAX_ACTIONS and self._busy is None)):
            self._revoke_locked();return None
        return s
    def _reserve_locked(self,seconds):
        if not self._enabled or self._busy is not None:return None
        t=_Ticket(self._generation,self._clock()+seconds)
        self._busy=t
        return t
    def _alive_locked(self,t):
        return self._busy is t and t.generation==self._generation and not t.cancel.is_set() and self._enabled and self._clock()<t.deadline
    def _release(self,t):
        with self._lock:
            if self._busy is t:self._busy=None
    def _revoke_if_current(self,t):
        with self._lock:
            if t.generation==self._generation:self._revoke_locked()
    def _read(self,t,pin,*,metadata,foreground):
        with self._lock:
            if not self._alive_locked(t):return None
        try:
            s=self._provider.observe(pin,metadata_only=metadata,deadline=t.deadline,cancel=t.cancel)
            now=self._clock()
            if (type(s) is not Snapshot or not s.valid(foreground=foreground,metadata=metadata) or s.pin!=pin or
                    not 0<=now-s.captured_at<OBS_TTL):return None
        except Exception:return None
        with self._lock:
            if not self._alive_locked(t) or s.sample<=self._last_sample:return None
            self._last_sample=s.sample
        return s
    def _pair(self,t,pin,*,metadata,foreground):
        a=self._read(t,pin,metadata=metadata,foreground=foreground)
        if a is None:return None
        b=self._read(t,pin,metadata=metadata,foreground=foreground)
        return b if b is not None and a.state_key()==b.state_key() else None
    def inspect(self,key,pin,*,confirmed=False):
        """Nonactivated, explicitly consented metadata only; no session/authority."""
        if not self._host_ok(key) or confirmed is not True or type(pin) is not WindowPin or not pin.valid():return None
        with self._lock:
            if self._current_session() is not None:return None
            t=self._reserve_locked(READ_TTL)
            if t is None:return None
            self._pending=None
        try:
            s=self._pair(t,pin,metadata=True,foreground=False)
            with self._lock:
                return Inspection(pin.app,s.foreground) if s is not None and self._alive_locked(t) else None
        finally:self._release(t)
    def start(self,key,pin,scopes,*,confirmed=False):
        """Explicit new foreground session after local user consent and manual focus."""
        if (not self._host_ok(key) or confirmed is not True or type(pin) is not WindowPin or not pin.valid() or
                type(scopes) is not frozenset or not scopes or not all(type(s) is Scope for s in scopes) or Scope.OBSERVE not in scopes):return False
        # Only the synthetic fixture can mutate. Calculator remains read-only.
        if pin.app is not AppKind.FIXTURE and scopes!=frozenset({Scope.OBSERVE}):return False
        with self._lock:
            if self._current_session() is not None:return False
            t=self._reserve_locked(READ_TTL)
            if t is None:return False
            self._pending=None;self._observed=None
        try:
            s=self._pair(t,pin,metadata=False,foreground=True)
            with self._lock:
                if s is None or not self._alive_locked(t):return False
                self._session=_Session(_nonce(),pin,s.scope_key(),scopes,self._clock()+SESSION_TTL)
                return True
        finally:self._release(t)
    def observe(self,key):
        if not self._host_ok(key):return None
        with self._lock:
            session=self._current_session()
            if session is None:return None
            t=self._reserve_locked(READ_TTL)
            if t is None:return None
            self._pending=None;self._observed=None
        try:
            s=self._pair(t,session.pin,metadata=False,foreground=True)
            with self._lock:
                if s is None or not self._alive_locked(t) or self._session is not session or s.scope_key()!=session.scope_key:
                    if t.generation==self._generation:self._revoke_locked()
                    return None
                self._revision+=1
                v=View(self._revision,tuple((i,c.role) for i,c in enumerate(s.eligible(),1)),s.pin.app)
                self._observed=_Observed(v,s,min(s.captured_at+OBS_TTL,session.expires))
                return v
        finally:self._release(t)
    @staticmethod
    def _bind(action,proof):
        if type(action) is not LocalAction or type(action.kind) is not ActionKind or proof.pin.app is not AppKind.FIXTURE:return None
        if action.kind is ActionKind.MOVE:
            if action.index is not None:return None
            p=proof.client.physical_client_point(action.arg)
            if p is None or sum(m.point(p) for m in proof.monitors)!=1:return None
            return None,p
        role=_ROLE_FOR.get(action.kind);controls=proof.eligible()
        if role is None or not _integer(action.index,1,len(controls)):return None
        c=controls[action.index-1]
        if not c.reviewed or c.role is not role:return None
        if action.kind is ActionKind.CLICK and action.arg is None and type(c.toggled) is bool:return c,None
        if action.kind is ActionKind.SCROLL and type(action.arg) is int and action.arg in (-1,1) and type(c.offset) is int:return c,action.arg
        if action.kind is ActionKind.KEY and type(action.arg) is str and action.arg in _KEYS and proof.focus_key==c.key and type(c.nav) is int:return c,action.arg
        if action.kind is ActionKind.TEXT and proof.focus_key==c.key and c.draft is not None and _safe_text(action.arg):return c,action.arg
        return None
    def preview(self,key,view,action):
        """Host selected explicit literal action — no model/remote source API."""
        if not self._host_ok(key):return None
        with self._lock:
            if self._busy is not None:return None
            self._pending=None
            session=self._current_session();obs=self._observed
            if (session is None or obs is None or obs.view is not view or self._clock()>=obs.expires or
                    type(action) is not LocalAction or type(action.kind) is not ActionKind or _SCOPE.get(action.kind) not in session.scopes):return None
            bound=self._bind(action,obs.snapshot)
            if bound is None:return None
            approval=Approval(action.kind,view.revision)
            self._pending=_Pending(approval,session.pin,action,obs.snapshot,bound,min(self._clock()+APPROVAL_TTL,session.expires),session.identity)
            return approval
    def preview_focus(self,key,pin,*,confirmed_read=False):
        """Separate explicit focus mutation preview; no session or live control."""
        if (not self._host_ok(key) or confirmed_read is not True or type(pin) is not WindowPin or not pin.valid()):return None
        # Until a separately reviewed fixture focus adapter exists, only the
        # synthetic app may be asked to focus by this candidate.
        if pin.app is not AppKind.FIXTURE:return None
        with self._lock:
            if self._current_session() is not None:return None
            t=self._reserve_locked(READ_TTL)
            if t is None:return None
            self._pending=None
        try:
            s=self._pair(t,pin,metadata=True,foreground=False)
            with self._lock:
                if s is None or s.foreground or not self._alive_locked(t):return None
                self._revision+=1;approval=Approval(ActionKind.FOCUS,self._revision)
                self._pending=_Pending(approval,pin,LocalAction(ActionKind.FOCUS),s,(None,None),self._clock()+APPROVAL_TTL,None)
                return approval
        finally:self._release(t)
    def execute(self,key,approval,*,confirmed=False):
        """One-shot local approval; no retry; uncertainty after dispatch boundary."""
        request_id=_nonce()
        if not self._host_ok(key):return Receipt(request_id,None,Status.REFUSED,"host",False)
        with self._lock:
            if self._busy is not None:return Receipt(request_id,None,Status.REFUSED,"busy",False)
            p=self._pending;self._pending=None
            if p is None or p.approval is not approval or confirmed is not True:
                return Receipt(request_id,None,Status.REFUSED,"approval",False)
            op=p.action.kind
            if self._clock()>=p.expires:return Receipt(request_id,op,Status.REFUSED,"expired",False)
            session=self._current_session()
            if op is ActionKind.FOCUS:
                if session is not None:return Receipt(request_id,op,Status.REFUSED,"active_session",False)
            elif session is None or session.identity!=p.session_id:
                return Receipt(request_id,op,Status.REFUSED,"session",False)
            t=self._reserve_locked(ACTION_TTL)
            if t is None:return Receipt(request_id,op,Status.REFUSED,"disabled",False)
            self._observed=None
        metadata=op is ActionKind.FOCUS
        try:
            before=self._pair(t,p.pin,metadata=metadata,foreground=not metadata)
            with self._lock:
                if (before is None or before.state_key()!=p.proof.state_key() or self._clock()>=p.expires or
                        not self._alive_locked(t) or (not metadata and (self._session is not session or
                        before.scope_key()!=session.scope_key or self._clock()>=session.expires or session.used>=MAX_ACTIONS))):
                    self._revoke_if_current(t)
                    return Receipt(request_id,op,Status.REFUSED,"stale_before",False)
                bound=(None,None) if metadata else self._bind(p.action,before)
                if bound is None or bound!=p.bound:
                    self._revoke_if_current(t)
                    return Receipt(request_id,op,Status.REFUSED,"target_changed",False)
                if session is not None:session.used+=1
                req=BoundRequest(request_id,p.session_id or _nonce(),op,before,*bound,min(t.deadline,session.expires if session else t.deadline))
            # Independent native provider must recheck cancel/deadline/exact
            # proof at its dispatch boundary. A race after this check remains
            # uncertain, not a promise of no side effect.
            if t.cancel.is_set() or self._clock()>=req.deadline:
                self._revoke_if_current(t)
                return Receipt(request_id,op,Status.REFUSED,"cancelled_before",False)
            try:result=self._provider.dispatch(req,cancel=t.cancel)
            except Exception:
                self._revoke_if_current(t)
                return Receipt(request_id,op,Status.UNCERTAIN,"provider_error",True)
            if (type(result) is not DispatchResult or result.request_id!=request_id or type(result.state) is not DispatchState or
                    result.state is DispatchState.UNCERTAIN):
                self._revoke_if_current(t)
                return Receipt(request_id,op,Status.UNCERTAIN,"provider_unknown",True)
            with self._lock:
                if not self._alive_locked(t):
                    self._revoke_if_current(t)
                    return Receipt(request_id,op,Status.UNCERTAIN,"cancelled_after",True)
            after=self._pair(t,p.pin,metadata=metadata,foreground=(not metadata or result.state is DispatchState.ACCEPTED))
            with self._lock:
                if (after is None or not self._alive_locked(t) or self._clock()>=req.deadline or
                        after.scope_key()!=before.scope_key() or (session is not None and self._session is not session)):
                    self._revoke_if_current(t)
                    return Receipt(request_id,op,Status.UNCERTAIN,"post_scope",True)
                if result.state is DispatchState.NOT_SENT:
                    unchanged=after.state_key()==before.state_key()
                    self._revoke_if_current(t)
                    return Receipt(request_id,op,Status.REFUSED if unchanged else Status.UNCERTAIN,
                                   "provider_refused" if unchanged else "post_changed",not unchanged)
                if not self._verified(op,before,after,bound):
                    self._revoke_if_current(t)
                    return Receipt(request_id,op,Status.UNCERTAIN,"postcondition",True)
                # Focus never starts a session; user explicitly starts one separately.
                if session is not None and session.used>=MAX_ACTIONS:
                    self._session=None;self._pending=None;self._observed=None
                return Receipt(request_id,op,Status.CONFIRMED,"postcondition",True)
        finally:self._release(t)
    @staticmethod
    def _verified(op,before,after,bound):
        c,arg=bound
        if op is ActionKind.FOCUS:
            return not before.foreground and after.foreground and replace(after,foreground=False).state_key()==before.state_key()
        if op is ActionKind.MOVE:
            return after.cursor==arg and replace(after,cursor=before.cursor).state_key()==before.state_key()
        hits=[x for x in after.eligible() if x.key==c.key and x.role is c.role and x.rect==c.rect and x.reviewed]
        if len(hits)!=1:return False
        x=hits[0]
        if op is ActionKind.CLICK:
            ok=type(x.toggled) is bool and x.toggled is not c.toggled
        elif op is ActionKind.SCROLL:
            ok=type(x.offset) is int and x.offset==c.offset+arg
        elif op is ActionKind.KEY:
            ok=after.focus_key==c.key and type(x.nav) is int and x.nav==c.nav+(-1 if arg in ("left","up") else 1)
        elif op is ActionKind.TEXT:
            ok=after.focus_key==c.key and x.draft==arg
        else:return False
        if not ok:return False
        # The fixture postcondition must show only the exact expected field
        # change, with every other control/cursor/focus unchanged.
        field_name={ActionKind.CLICK:"toggled",ActionKind.SCROLL:"offset",ActionKind.KEY:"nav",ActionKind.TEXT:"draft"}[op]
        if replace(x,**{field_name:getattr(c,field_name)})!=c:return False
        restored=tuple(c if row.key==c.key else row for row in after.controls)
        return replace(after,controls=restored).state_key()==before.state_key()
