"""Bounded native-provider adapter; no platform calls on import.

Only one cursor MOVE within a host-owned fixture is admitted. All clicks, scroll,
keys, text, and automated focus are explicitly NOT_SENT in this stage. Native
observer/actuator and event-only monitor are injectable. No global input is invoked
by this module itself.
"""
from __future__ import annotations
from dataclasses import dataclass,field
from enum import Enum
from typing import Protocol
import math,re,secrets,threading,time
from .desktop_session import (AppKind,ActionKind,BoundRequest,ControlPin,DispatchResult,
    DispatchState,Rect,Snapshot,WindowPin,OBS_TTL)

class NativeError(RuntimeError):pass

@dataclass(frozen=True)
class InputStamp:
    epoch:int
    own_sequence:int
    alive:bool

@dataclass(eq=False)
class _MoveMarker:
    tag:int
    stamp:InputStamp
    done:threading.Event=field(default_factory=threading.Event)
    acknowledged:bool=False

class EventEpoch:
    """Only event counts and one ephemeral own-motion marker; no keys/pixels/points."""
    def __init__(self,*,on_takeover=None):
        self._lock=threading.Lock();self._epoch=0;self._own=0;self._alive=False
        self._pending:_MoveMarker|None=None
        self._on_takeover=on_takeover
    def stamp(self):
        with self._lock:return InputStamp(self._epoch,self._own,self._alive)
    def ready(self):
        with self._lock:
            if self._alive:return False
            self._epoch+=1;self._own=0;self._alive=True;self._pending=None
            return True
    def _external_locked(self,lose=False):
        self._epoch+=1
        if lose:self._alive=False
        if self._pending is not None:self._pending.done.set()
        self._pending=None
    def _signal(self):
        callback=self._on_takeover
        if callback is not None:
            try:callback()
            except Exception:pass # monitor remains fail closed
    def external_event(self):
        with self._lock:
            if not self._alive:return
            self._external_locked()
        self._signal()
    def lost(self):
        with self._lock:
            if not self._alive:return
            self._external_locked(True)
        self._signal()
    def prepare_move(self,stamp,tag):
        if type(stamp) is not InputStamp or type(tag) is not int or not 1<=tag<=2**32-1:return None
        with self._lock:
            if self._pending is not None or not self._alive or stamp!=InputStamp(self._epoch,self._own,self._alive):return None
            marker=_MoveMarker(tag,stamp);self._pending=marker
            return marker
    def permits(self,tag):
        with self._lock:
            p=self._pending
            return (type(tag) is int and p is not None and p.tag==tag and self._alive and self._epoch==p.stamp.epoch and
                    self._own==p.stamp.own_sequence and not p.done.is_set())
    def mouse_event(self,*,move,injected,tag):
        # Never capture/store point, wheel delta, button or keyboard contents.
        with self._lock:
            if not self._alive:return
            p=self._pending
            if (p is not None and move is True and injected is True and type(tag) is int and
                    tag==p.tag and self._epoch==p.stamp.epoch and self._own==p.stamp.own_sequence):
                self._own+=1;p.acknowledged=True;p.done.set();self._pending=None
                return
            self._external_locked()
        self._signal()
    def finish(self,marker):
        if type(marker) is not _MoveMarker:return False
        with self._lock:
            if self._pending is marker:self._pending=None
            return (marker.acknowledged and self._alive and self._epoch==marker.stamp.epoch and
                    self._own==marker.stamp.own_sequence+1)

@dataclass(frozen=True)
class NativeFrame:
    pin:WindowPin=field(repr=False)
    client:Rect=field(repr=False)
    monitors:tuple[Rect,...]=field(repr=False)
    virtual:Rect=field(repr=False)
    dpi:int
    foreground:bool
    last_input_tick:int=field(repr=False)
    cursor:tuple[int,int]|None=field(default=None,repr=False)
    controls:tuple[ControlPin,...]=field(default=(),repr=False)
    focus_key:str|None=field(default=None,repr=False)
    # Actual probe attests safety before reading; no unknown safety states.
    attested:bool=False
    def geometry_key(self):return self.pin,self.client,self.monitors,self.virtual,self.dpi

class MoveState(str,Enum):
    NOT_SENT="not_sent"
    SENT="sent"
    UNCERTAIN="uncertain"

class Probe(Protocol):
    def read(self,pin:WindowPin,*,metadata_only:bool,deadline:float,cancel:threading.Event)->NativeFrame:...
    def hit(self,pin:WindowPin,point:tuple[int,int],*,deadline:float,cancel:threading.Event)->bool:...
    def move_once(self,frame:NativeFrame,point:tuple[int,int],tag:int,*,deadline:float,
                  cancel:threading.Event,guard)->MoveState:...
    # Real move_once re-attests immediately before exactly one SendInput MOVE;
    # no mouse button/key, and explicitly not an atomic focus+input primitive.

def normalized_point(point,virtual):
    """Map physical virtual-screen point into Win32's normalized absolute space."""
    if type(virtual) is not Rect or not virtual.valid() or not virtual.point(point) or virtual.w<2 or virtual.h<2:return None
    def axis(v,origin,span):return ((v-origin)*65535+(span-1)//2)//(span-1)
    return axis(point[0],virtual.x,virtual.w),axis(point[1],virtual.y,virtual.h)

class NativeDesktopProvider:
    """Adapter for disconnected controller. Constructor never starts a monitor or OS."""
    def __init__(self,probe:Probe,monitor:EventEpoch,*,clock=time.monotonic):
        if type(monitor) is not EventEpoch:raise ValueError("event monitor required")
        self._probe=probe;self._epoch=monitor;self._clock=clock
        self._lock=threading.Lock()
        self._sample=0;self._rect_revision=0;self._topology_revision=0
        self._rect_key=None;self._topology_key=None
        self._last=None;self._input=None;self._busy=False
    def _guard(self,deadline,cancel,stamp=None):
        if (type(deadline) not in (int,float) or not math.isfinite(deadline) or
                self._clock()>=deadline or cancel.is_set()):return False
        now=self._epoch.stamp()
        return now.alive and (stamp is None or now==stamp)
    def _read(self,pin,metadata,deadline,cancel):
        if type(pin) is not WindowPin or not pin.valid() or not self._guard(deadline,cancel):raise NativeError("unavailable")
        mark=self._epoch.stamp()
        f=self._probe.read(pin,metadata_only=metadata,deadline=deadline,cancel=cancel)
        if (type(f) is not NativeFrame or f.pin!=pin or f.attested is not True or
                type(f.foreground) is not bool or (not metadata and not f.foreground) or
                type(f.last_input_tick) is not int or not 0<=f.last_input_tick<=2**32-1 or
                type(f.virtual) is not Rect or not f.virtual.valid() or not self._guard(deadline,cancel,mark)):
            raise NativeError("stale")
        if (type(f.monitors) is not tuple or not 1<=len(f.monitors)<=16 or
                not all(type(r) is Rect and r.valid() and f.virtual.encloses(r) for r in f.monitors)):
            raise NativeError("geometry")
        # LastInputInfo is a secondary missed-event guard only, not identity.
        # Legitimate own tagged motion may change tick; foreign event epoch must
        # change. If the tick changes without either, invalidate the monitor.
        previous=self._input
        if previous is not None and previous[0]==mark.epoch and previous[1]==mark.own_sequence and previous[2]!=f.last_input_tick:
            self._epoch.lost();raise NativeError("input continuity lost")
        self._input=(mark.epoch,mark.own_sequence,f.last_input_tick)
        return f,mark
    def _snapshot(self,f,mark,metadata):
        rect_key=(f.pin,f.client,f.dpi)
        topology_key=(f.monitors,f.virtual)
        if rect_key!=self._rect_key:self._rect_revision+=1;self._rect_key=rect_key
        if topology_key!=self._topology_key:self._topology_revision+=1;self._topology_key=topology_key
        self._sample+=1
        s=Snapshot(f.pin,f.client,f.monitors,f.dpi,self._rect_revision,self._topology_revision,
                   mark.epoch,self._sample,self._clock(),f.foreground,
                   True,True,False,False,False,False,False,False,True,mark.alive,False,
                   f.controls,f.focus_key,f.cursor)
        if not s.valid(foreground=not metadata,metadata=metadata):raise NativeError("invalid proof")
        return s
    def observe(self,pin,*,metadata_only,deadline,cancel):
        if type(metadata_only) is not bool:raise NativeError("invalid request")
        with self._lock:
            if self._busy:raise NativeError("busy")
            self._busy=True;self._last=None
        try:
            f,mark=self._read(pin,metadata_only,deadline,cancel)
            s=self._snapshot(f,mark,metadata_only)
            with self._lock:self._last=(s,f,mark)
            return s
        finally:
            with self._lock:self._busy=False
    def dispatch(self,request,*,cancel):
        rid=request.request_id if type(request) is BoundRequest and isinstance(request.request_id,str) else ""
        def reply(state):return DispatchResult(rid,state)
        if type(request) is not BoundRequest or not re.fullmatch(r"[0-9a-f]{32}",rid) or type(request.proof) is not Snapshot:
            return reply(DispatchState.NOT_SENT)
        with self._lock:
            last=self._last
            if self._busy or last is None or last[0] is not request.proof:return reply(DispatchState.NOT_SENT)
            self._last=None # even a refused op consumes this exact issued proof
            if (request.kind is not ActionKind.MOVE or request.proof.pin.app is not AppKind.FIXTURE or request.control is not None or
                    type(request.arg) is not tuple or len(request.arg)!=2):return reply(DispatchState.NOT_SENT)
            self._busy=True
        marker=None;boundary=False
        try:
            proof,old,mark=last;point=request.arg;deadline=request.deadline
            if (not self._guard(deadline,cancel,mark) or not 0<=self._clock()-proof.captured_at<OBS_TTL or
                    not proof.client.point(point) or sum(m.point(point) for m in proof.monitors)!=1 or
                    normalized_point(point,old.virtual) is None or old.cursor==point):
                return reply(DispatchState.NOT_SENT)
            fresh,stamp=self._read(proof.pin,False,deadline,cancel)
            if fresh!=old or stamp!=mark or not self._probe.hit(proof.pin,point,deadline=deadline,cancel=cancel):
                return reply(DispatchState.NOT_SENT)
            # One ephemeral tag identifies this motion event, never permission.
            # No own keyboard/button events exist.
            tag=secrets.randbelow(2**32-1)+1
            marker=self._epoch.prepare_move(mark,tag)
            if marker is None or not self._guard(deadline,cancel,mark):return reply(DispatchState.NOT_SENT)
            boundary=True
            result=self._probe.move_once(fresh,point,tag,deadline=deadline,cancel=cancel,
                                         guard=lambda:self._guard(deadline,cancel,mark))
            if result is MoveState.NOT_SENT:return reply(DispatchState.NOT_SENT)
            if result is not MoveState.SENT:return reply(DispatchState.UNCERTAIN)
            # Wait only for the one tagged movement acknowledgement. No retry
            # if no acknowledgement, user input, focus race, timeout or OS error.
            remaining=min(.35,max(0.,deadline-self._clock()))
            marker.done.wait(remaining)
            if not self._epoch.finish(marker):return reply(DispatchState.UNCERTAIN)
            end=self._epoch.stamp()
            if not self._guard(deadline,cancel,end) or end.epoch!=mark.epoch or end.own_sequence!=mark.own_sequence+1:return reply(DispatchState.UNCERTAIN)
            post,post_mark=self._read(proof.pin,False,deadline,cancel)
            if (post_mark!=end or post.geometry_key()!=fresh.geometry_key() or not post.foreground or
                    post.cursor!=point or post.controls!=fresh.controls or post.focus_key!=fresh.focus_key or
                    not self._probe.hit(proof.pin,point,deadline=deadline,cancel=cancel) or not self._guard(deadline,cancel,end)):
                return reply(DispatchState.UNCERTAIN)
            return reply(DispatchState.ACCEPTED)
        except Exception:return reply(DispatchState.UNCERTAIN if boundary else DispatchState.NOT_SENT)
        finally:
            if marker is not None:self._epoch.finish(marker)
            with self._lock:self._busy=False
