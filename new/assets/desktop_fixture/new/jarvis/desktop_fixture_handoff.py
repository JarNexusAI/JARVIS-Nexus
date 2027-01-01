"""Source-only fixture approval handoff, no OS, IPC, native input or model API.

An unarmed offer can survive user focusing the fixture. Only a trusted, matching
local physical click release PLUS an authenticated fixture confirmation permits a
fresh one-shot MOVE rearm. No old-session approval or epoch bypass. Actual monitor/
owned-pipe wiring must be independently proved before this is enabled.
"""
from __future__ import annotations
from dataclasses import dataclass,field,replace
from enum import Enum
import hashlib,json,secrets,threading,time
from .desktop_session import (AppKind,ActionKind,BoundRequest,DesktopSessionController,DispatchResult,
    DispatchState,LocalAction,Scope,Snapshot,Status,WindowPin,OBS_TTL)
from .desktop_native import InputStamp

OFFER_TTL=30.0
CLICK_TTL=1.0
HANDOFF_TTL=5.0

class ClickKind(str,Enum):
    DOWN="left_down"
    UP="left_up"
    OTHER="other_input"

@dataclass(frozen=True)
class FixtureOffer:
    nonce:str
    digest:str
    client_x:int
    client_y:int

@dataclass(frozen=True,eq=False)
class _ClickProof:
    nonce:str
    hwnd:int=field(repr=False)
    epoch:int
    at:float

class PhysicalClickGate:
    """One pending fixture click proof, coarse event-only data, no key/point records.

    The trusted event-only monitor must call event() AFTER incrementing its actual
    external input epoch, for every foreign/physical event. Left down/up are only
    eligible when genuinely non-injected and the selected fixture is foreground;
    keyboard/mouse-motion/wheel events are OTHER (no contents).
    """
    def __init__(self,host,observer_key,clock=time.monotonic):
        if type(host) is not object or type(observer_key) is not object or host is observer_key:raise ValueError("opaque local keys")
        self._host=host;self._observer=observer_key;self._clock=clock;self._lock=threading.Lock()
        self._watch=None;self._down=None;self._proof=None;self._epoch=-1
    def arm(self,key,nonce,hwnd,epoch,expires):
        if key is not self._host or type(hwnd) is not int or hwnd<=0 or type(epoch) is not int:return False
        with self._lock:
            self._watch=(nonce,hwnd,expires);self._down=None;self._proof=None;self._epoch=epoch
            return True
    def target(self,key):
        if key is not self._observer:return None
        with self._lock:
            w=self._watch
            return w[1] if w is not None and self._clock()<w[2] else None
    def stop(self):
        with self._lock:self._watch=None;self._down=None;self._proof=None
    def event(self,key,kind,*,injected,foreground_hwnd,epoch):
        if key is not self._observer:return False
        with self._lock:
            w=self._watch;now=self._clock()
            if w is None or now>=w[2]:self._watch=None;self._down=None;self._proof=None;return False
            # Any skipped/unknown epoch or event invalidates the click sequence.
            if type(epoch) is not int or epoch!=self._epoch+1 or type(kind) is not ClickKind or type(injected) is not bool:
                self._watch=None;self._proof=None;self._down=None;return False
            self._epoch=epoch
            self._proof=None
            if kind is ClickKind.DOWN and injected is False and type(foreground_hwnd) is int and foreground_hwnd==w[1]:
                self._down=(epoch,now);return True
            if (kind is ClickKind.UP and injected is False and type(foreground_hwnd) is int and foreground_hwnd==w[1] and
                    self._down is not None and epoch==self._down[0]+1 and 0<=now-self._down[1]<=CLICK_TTL):
                self._proof=_ClickProof(w[0],w[1],epoch,now);self._down=None;return True
            self._down=None
            return False
    def take(self,key,nonce,epoch):
        if key is not self._host:return None
        with self._lock:
            proof=self._proof;w=self._watch;self._watch=None;self._proof=None;self._down=None
            if (w is None or proof is None or nonce!=proof.nonce or epoch!=proof.epoch or epoch!=self._epoch or
                    not 0<=self._clock()-proof.at<CLICK_TTL or self._clock()>=w[2]):return None
            return proof

@dataclass(frozen=True)
class OwnedFixtureEvent:
    """Trusted local pipe receiver verifies actual process handle/nonce before creating."""
    nonce:str
    digest:str
    pin:WindowPin=field(repr=False)

@dataclass(frozen=True)
class HandoffOutcome:
    status:Status
    reason:str
    may_have_run:bool

@dataclass(frozen=True)
class _Pending:
    offer:FixtureOffer
    before:Snapshot=field(repr=False)
    expires:float=field(repr=False)

def _geometry(s):
    return (s.pin,s.client,s.monitors,s.dpi,s.rect_revision,s.topology_revision)

def _digest(nonce,s,point):
    p=s.pin;r=s.client
    data=(nonce,p.app.value,p.app_identity,p.hwnd,p.pid,p.birth,p.thread,p.session,p.desktop,p.klass,
          (r.x,r.y,r.w,r.h),tuple((m.x,m.y,m.w,m.h) for m in s.monitors),s.dpi,s.rect_revision,
          s.topology_revision,s.input_epoch,point)
    return hashlib.sha256(json.dumps(data,separators=(",",":"),ensure_ascii=True).encode("ascii")).hexdigest()

class _OneShotProvider:
    """Narrow additional binding: all observations and sole MOVE use click epoch."""
    def __init__(self,provider,scope,point,expires,stop,clock):
        self._provider=provider;self._scope=scope;self._point=point;self._expires=expires;self._stop=stop;self._clock=clock
        self._lock=threading.Lock();self._used=False
    def _valid(self,cancel):
        return not self._stop.is_set() and not cancel.is_set() and self._clock()<self._expires
    def observe(self,pin,*,metadata_only,deadline,cancel):
        if metadata_only or pin!=self._scope[0] or not self._valid(cancel):raise RuntimeError("handoff")
        s=self._provider.observe(pin,metadata_only=False,deadline=min(deadline,self._expires),cancel=cancel)
        if (type(s) is not Snapshot or not s.valid(foreground=True,metadata=False) or s.scope_key()!=self._scope or
                not self._valid(cancel)):raise RuntimeError("stale_handoff")
        return s
    def dispatch(self,request,*,cancel):
        rid=request.request_id if type(request) is BoundRequest else ""
        with self._lock:
            if self._used:return DispatchResult(rid,DispatchState.NOT_SENT)
            self._used=True # one request, including a refused/invalid one
            if (not self._valid(cancel) or type(request) is not BoundRequest or
                    request.kind is not ActionKind.MOVE or type(request.proof) is not Snapshot or request.control is not None or request.arg!=self._point or
                    request.proof.scope_key()!=self._scope):
                return DispatchResult(rid,DispatchState.NOT_SENT)
        # Underlying exact native provider must independently recheck proof/STOP.
        return self._provider.dispatch(replace(request,deadline=min(request.deadline,self._expires)),cancel=cancel)

class FixtureHandoff:
    """No active session while waiting for the user's explicit fixture click."""
    def __init__(self,provider,stamp,host_key,observer_key,receiver_key,*,clock=time.monotonic):
        keys=(host_key,observer_key,receiver_key)
        if any(type(k) is not object for k in keys) or len({id(k) for k in keys})!=3:raise ValueError("local capabilities")
        self._provider=provider;self._stamp=stamp;self._host=host_key;self._receiver=receiver_key;self._clock=clock
        self.clicks=PhysicalClickGate(host_key,observer_key,clock)
        self._lock=threading.RLock();self._pending=None;self._active=None;self._busy=None
        self._generation=0;self._stop=threading.Event()
    def stop(self):
        with self._lock:
            self._generation+=1;self._stop.set();self._pending=None;self.clicks.stop()
            if self._active is not None:self._active.stop()
    def takeover(self):
        # Awaiting approval is NOT armed. Physical input only advances epoch
        # and click proof. Once approval is consumed/rearm begins, any takeover
        # revokes all stages; no generic physical-event exemption.
        with self._lock:
            if self._busy=="approve" or self._active is not None:self.stop()
    def _stamp_now(self):
        try:
            s=self._stamp()
            return s if type(s) is InputStamp and s.alive is True and type(s.epoch) is int and s.epoch>=0 and type(s.own_sequence) is int and s.own_sequence>=0 else None
        except Exception:return None
    def _metadata(self,pin,cancel,deadline):
        if cancel.is_set() or self._clock()>=deadline:return None
        try:
            s=self._provider.observe(pin,metadata_only=True,deadline=deadline,cancel=cancel)
            return s if not cancel.is_set() and self._clock()<deadline and type(s) is Snapshot and s.pin==pin and s.valid(foreground=False,metadata=True) and 0<=self._clock()-s.captured_at<OBS_TTL else None
        except Exception:return None
    def prepare(self,key,pin,point,*,confirmed_read=False):
        """Explicit literal user MOVE proposal; reads only selected fixture metadata."""
        if (key is not self._host or confirmed_read is not True or type(pin) is not WindowPin or pin.app is not AppKind.FIXTURE or
                not pin.valid() or type(point) is not tuple or len(point)!=2 or any(type(x) is not int for x in point)):return None
        with self._lock:
            if self._busy is not None:return None
            self.stop();self._stop=threading.Event();ticket=self._generation;cancel=self._stop;self._busy="prepare"
        try:
            s=self._metadata(pin,cancel,self._clock()+2.)
            if s is None:return None
            stamp=self._stamp_now();physical=s.client.physical_client_point(point)
            if stamp is None or stamp.epoch!=s.input_epoch or physical is None or sum(m.point(physical) for m in s.monitors)!=1:return None
            nonce=secrets.token_hex(16);offer=FixtureOffer(nonce,_digest(nonce,s,point),*point)
            expires=self._clock()+OFFER_TTL
            with self._lock:
                if ticket!=self._generation or cancel.is_set():return None
                if not self.clicks.arm(key,nonce,pin.hwnd,s.input_epoch,expires):return None
                self._pending=_Pending(offer,s,expires)
                return offer
        finally:
            with self._lock:self._busy=None
    def approve(self,receiver,event):
        """Authenticated owned fixture UI event + one physical click proof, never text 'yes'."""
        refused=lambda why:HandoffOutcome(Status.REFUSED,why,False)
        if receiver is not self._receiver or type(event) is not OwnedFixtureEvent or type(event.pin) is not WindowPin or type(event.nonce) is not str or type(event.digest) is not str:return refused("source")
        with self._lock:
            if self._busy is not None:return refused("busy")
            p=self._pending;self._pending=None;self._busy="approve";ticket=self._generation;cancel=self._stop
        controller=None
        try:
            if (p is None or cancel.is_set() or self._clock()>=p.expires or event.pin!=p.before.pin or
                    event.nonce!=p.offer.nonce or event.digest!=p.offer.digest):return refused("offer")
            now=self._stamp_now()
            if now is None:return refused("monitor")
            proof=self.clicks.take(self._host,p.offer.nonce,now.epoch)
            if proof is None or proof.hwnd!=p.before.pin.hwnd or proof.epoch<=p.before.input_epoch:return refused("physical_confirmation")
            expires=min(p.expires,proof.at+HANDOFF_TTL)
            fresh=self._metadata(p.before.pin,cancel,expires)
            current=self._stamp_now()
            if (fresh is None or not fresh.foreground or fresh.sample<=p.before.sample or
                    _geometry(fresh)!=_geometry(p.before) or fresh.input_epoch!=proof.epoch or
                    current is None or current.epoch!=proof.epoch or self._clock()>=expires or cancel.is_set()):
                return refused("changed_after_click")
            point=(p.offer.client_x,p.offer.client_y)
            physical=fresh.client.physical_client_point(point)
            if physical is None:return refused("point")
            wrapper=_OneShotProvider(self._provider,fresh.scope_key(),physical,expires,cancel,self._clock)
            controller=DesktopSessionController(wrapper,self._host,clock=self._clock)
            with self._lock:
                if ticket!=self._generation or cancel.is_set():return refused("stopped")
                self._active=controller
            controller.set_enabled(self._host,True,confirmed=True)
            if cancel.is_set() or not controller.start(self._host,p.before.pin,frozenset({Scope.OBSERVE,Scope.MOVE}),confirmed=True):
                return refused("fresh_session")
            view=controller.observe(self._host)
            if view is None:return refused("fresh_view")
            approval=controller.preview(self._host,view,LocalAction(ActionKind.MOVE,arg=point))
            if approval is None or cancel.is_set():return refused("fresh_approval")
            r=controller.execute(self._host,approval,confirmed=True)
            return HandoffOutcome(r.status,r.reason,r.may_have_run)
        finally:
            if controller is not None:controller.stop()
            self.clicks.stop()
            with self._lock:self._active=None;self._busy=None
