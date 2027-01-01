"""Prototype-only static classic Notepad anchor stream. Never invokes input."""
from __future__ import annotations
from contextlib import contextmanager
import json,math,time
from . import vision_reader as v

AGE=.20
MAX_LINE=192
MENU_CAPTIONS={"Файл":("ru","file",0),"Правка":("ru","edit",1),
               "File":("en","file",0),"Edit":("en","edit",1)}
clock=time.monotonic
require=v.require

def caption_scope(caption):
    require(type(caption) is str and caption in MENU_CAPTIONS,"unsupported")
    return MENU_CAPTIONS[caption]

def valid_box(box):
    return (type(box) in (tuple,list) and len(box)==4
            and all(type(i) is int and abs(i)<=1000000 for i in box)
            and 0<box[2]-box[0]<=16384 and 0<box[3]-box[1]<=16384)

def contains(outer,inner):
    return outer[0]<=inner[0]<inner[2]<=outer[2] and outer[1]<=inner[1]<inner[3]<=outer[3]

def _fn(n,name,restype,*argtypes):
    f=getattr(n.u,name);f.restype=restype;f.argtypes=list(argtypes);return f

def require_pmv2(n):
    """Verify exact context; never change GUI thread DPI."""
    C,W=n.C,n.W
    actual=_fn(n,"GetThreadDpiAwarenessContext",W.HANDLE)()
    expected=C.c_void_p(-4)
    same=_fn(n,"AreDpiAwarenessContextsEqual",W.BOOL,W.HANDLE,W.HANDLE)
    require(bool(actual) and bool(same(actual,expected)),"unsupported")

@contextmanager
def own_worker_pmv2(n):
    """Only inside dedicated bounded worker process, before any geometry read."""
    C,W=n.C,n.W
    set_ctx=_fn(n,"SetThreadDpiAwarenessContext",W.HANDLE,W.HANDLE)
    old=set_ctx(C.c_void_p(-4))
    require(bool(old),"unsupported")
    try:
        require_pmv2(n)
        yield
    finally:
        require(bool(set_ctx(old)),"unsupported")

def root_geometry(pin,n):
    C,W=n.C,n.W
    require(n.quick(pin),"stale")
    r=W.RECT()
    get_rect=_fn(n,"GetWindowRect",W.BOOL,W.HWND,C.POINTER(W.RECT))
    require(get_rect(pin.hwnd,C.byref(r)),"stale")
    box=(r.left,r.top,r.right,r.bottom)
    dpi=_fn(n,"GetDpiForWindow",W.UINT,W.HWND)(pin.hwnd)
    require(valid_box(box) and type(dpi) is int and 48<=dpi<=768 and n.quick(pin),"stale")
    return box,dpi

def sample(pin,caption,n,deadline):
    """Full current private menu signature, selected static key and physical rect."""
    require(type(pin) is v.Pin and pin.app=="notepad_items" and pin.class_name=="Notepad","unsupported")
    lang,key,index=caption_scope(caption)
    require(clock()<deadline,"timeout")
    require_pmv2(n)
    root_before=root_geometry(pin,n)
    v.verify(pin)
    band,actual_lang,rows=v._notepad_item_scan(pin,deadline,n)
    require(actual_lang==lang and len(rows)==5,"unsupported")
    box=rows[index][2]
    root_after=root_geometry(pin,n)
    v.verify(pin)
    require(root_before==root_after and contains(root_after[0],band[2]) and contains(band[2],box),"stale")
    require(valid_box(box) and clock()<deadline and n.quick(pin),"stale")
    # No private handles/IDs leave worker. Complete signature remains private.
    return ((band,actual_lang,rows,root_after),key,box,root_after[0],root_after[1])

def encode_packet(stamp,snapshot):
    _,key,box,win,dpi=snapshot
    packet=json.dumps([stamp,"notepad_menu",key,box,win,dpi],ensure_ascii=True,separators=(",",":"))+"\n"
    require(len(packet.encode("ascii"))<=MAX_LINE,"unavailable")
    return packet

def decode_packet(line,caption,*,previous=None,now=None):
    """Exact bounded parent-side protocol. Output keeps legacy timestamp slot."""
    _,expected,_=caption_scope(caption)
    require(type(line) is bytes and 0<len(line)<=MAX_LINE and line.endswith(b"\n"),"unavailable")
    data=json.loads(line)
    require(type(data) is list and len(data)==6,"unavailable")
    stamp,kind,key,box,win,dpi=data
    now=clock() if now is None else now
    require(type(stamp) is float and math.isfinite(stamp) and 0<=now-stamp<=AGE,"stale")
    require(kind=="notepad_menu" and type(key) is str and key==expected,"unsupported")
    require(valid_box(box) and valid_box(win) and contains(win,box) and box[2]-box[0]>=12 and box[3]-box[1]>=12,"stale")
    require(type(dpi) is int and 48<=dpi<=768,"unsupported")
    current=(stamp,0,tuple(box),tuple(win),dpi)
    require(previous is None or (type(previous) is tuple and len(previous)==5 and previous[1:]==current[1:]
            and 0<stamp-previous[0]<=AGE),"unstable")
    return current

def stream(pin,caption,*,emit):
    """Dedicated worker: fixed max time/packet count, no model or GUI thread."""
    n=v.u.NativeCalculator()
    with own_worker_pmv2(n):
        deadline=clock()+2.5
        first=sample(pin,caption,n,deadline)
        for _ in range(25):
            if clock()>=deadline:return
            stamp=clock()
            current=sample(pin,caption,n,deadline)
            require(current==first,"unstable")
            require(0<=clock()-stamp<=AGE,"stale")
            emit(encode_packet(stamp,current))
            time.sleep(.09)

