"""One-shot foreground inspection. Never expose handles to a model or log the pin."""
from __future__ import annotations
import hashlib,json,os,re,secrets,subprocess,sys,threading,time
from pathlib import Path
from dataclasses import dataclass,field,asdict

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from jarvis import freefall_uia as u,desktop_fixture_launcher as host,task_cancel,vision_activity as activity
else:
    from . import freefall_uia as u,desktop_fixture_launcher as host,task_cancel,vision_activity as activity

APPS={"structure_labels":"Стандартные кнопки выбранного окна","structure":"Структура выбранного окна Windows","calculator":"Калькулятор Windows","paint":"Классический Paint","notepad":"Классический Блокнот","notepad_items":"Классический Блокнот","fixture":"Тестовое окно JARVIS"}
FIXTURE="3ddeee6d7899f807bbc3beaf389eacfcfd7bf7cb1534b0cef39268a9e3f9cb5a"
ROLES={50000:"button",50002:"checkbox",50013:"radio",50019:"tab",50015:"slider",50031:"splitbutton"}
# Only known static captions. Never return arbitrary provider text or a document title.
CAPTIONS=frozenset("Образец A|Образец B|ОК|Отмена|Закрыть|Справка|Масштаб|Вид|Главная|Плюс|Минус|Равно|Очистить|OK|Cancel|Close|Help|View|Home|Plus|Minus|Equals|Clear".split("|"))
STATES={"secure","stale","unsupported","ambiguous","unstable","unavailable","timeout","cancelled","empty","busy","cleanup_unconfirmed","interrupted","activity_unavailable"}
MAX_REPLY=4096

class Refusal(Exception):pass
def require(condition,status="unavailable"):
    if not condition:raise Refusal(status)

@dataclass(frozen=True,repr=False)
class Pin:
    app:str
    hwnd:int
    pid:int
    thread:int
    birth:int
    session:int
    class_name:str

@dataclass(frozen=True)
class Item:
    target_id:str
    role:str
    label:str
    visible:bool=True
    enabled:bool=True

@dataclass(frozen=True)
class Result:
    status:str
    items:tuple[Item,...]=()
    observed:float|None=field(default=None,repr=False,compare=False)
    def public_data(self):
        return {"status":self.status,"items":[asdict(i) for i in self.items]}

@dataclass(frozen=True,repr=False)
class StructurePin(Pin):
    dpi:int
    left:int
    top:int
    right:int
    bottom:int
    style:int
    extended:int


def _native_box(n,h):
    C,W=n.C,n.W
    get=n.u.GetWindowRect
    get.argtypes=[W.HWND,C.POINTER(W.RECT)];get.restype=W.BOOL
    dpi=n.u.GetDpiForWindow
    dpi.argtypes=[W.HWND];dpi.restype=W.UINT
    style=n.u.GetWindowLongW
    style.argtypes=[W.HWND,C.c_int];style.restype=W.LONG
    ctx=n.u.GetThreadDpiAwarenessContext
    ctx.argtypes=[];ctx.restype=W.HANDLE
    same=n.u.AreDpiAwarenessContextsEqual
    same.argtypes=[W.HANDLE,W.HANDLE];same.restype=W.BOOL
    actual=ctx()
    require(bool(actual) and bool(same(actual,C.c_void_p(-4))),"unsupported")
    def bits(index):
        C.set_last_error(0)
        value=style(h,index)
        require(value or not C.get_last_error(),"secure")
        return value&0xffffffff
    r=W.RECT()
    require(get(h,C.byref(r)),"stale")
    return dpi(h),r.left,r.top,r.right,r.bottom,bits(-16),bits(-20)


def _ordinary(box,root):
    dpi,x,y,r,b,style,ex=box
    require(72<=dpi<=768 and 4<=r-x<=16384 and 4<=b-y<=16384,"stale")
    require(style&0x10000000 and not style&0x88000000,"stale")
    require(not ex&0x082800a0,"secure") # no layered, transparent, tool or no-activate
    if root:
        require(not style&0x40000000 and style&0x00c80000==0x00c80000,"unsupported")
    else:require(style&0x40000000,"unsupported")


def _structure_pin(n,p):
    require(p.pid!=os.getpid() and p.class_name not in (
        "ApplicationFrameWindow","Windows.UI.Core.CoreWindow","ConsoleWindowClass",
        "Credential Dialog Xaml Host","Progman","WorkerW","Shell_TrayWnd"),"unsupported")
    C,W=n.C,n.W
    affinity=n.u.GetWindowDisplayAffinity
    affinity.argtypes=[W.HWND,C.POINTER(W.DWORD)];affinity.restype=W.BOOL
    flags=W.DWORD()
    require(affinity(p.hwnd,C.byref(flags)) and flags.value==0,"secure")
    box=_native_box(n,p.hwnd)
    _ordinary(box,True)
    require(n.quick(p),"stale")
    return StructurePin(*asdict(p).values(),*box)


def _role(cls,style):
    if cls=="Button":
        # Only standard text-independent button families. No owner-drawn controls.
        return {0:"button",1:"button",2:"checkbox",3:"checkbox",4:"radio",
                5:"checkbox",6:"checkbox",9:"radio"}.get(style&15)
    if cls=="ScrollBar" and not style&0x18:return "scrollbar"
    if cls=="ToolbarWindow32":return "toolbar"
    return None


def _structure_sample(p,n):
    require(type(p) is StructurePin,"secure")
    verify(p)
    result=_native_role_body(p,n)
    verify(p)
    return result


def _native_role_body(p,n,*,guard=None):
    # Existing callers retain the original two full verify(p) fences.
    require(type(p) is StructurePin,"secure")
    if guard is not None:require(guard() is True,"cancelled")
    C,W=n.C,n.W
    hit=n.u.WindowFromPoint
    hit.argtypes=[W.POINT];hit.restype=W.HWND
    real=n.u.RealGetWindowClassW
    real.argtypes=[W.HWND,W.LPWSTR,W.UINT];real.restype=W.UINT
    seen=set();shape=[];rows=[]
    child=n.owner(p.hwnd,5)
    while child:
        if guard is not None:require(guard() is True,"cancelled")
        require(n.quick(p) and child not in seen and len(seen)<48,"ambiguous")
        seen.add(child)
        require(n.ancestor(child,1)==p.hwnd and n.ancestor(child,2)==p.hwnd
                and n._pid(child)==(p.pid,p.thread),"secure")
        cls=n._name(child)
        # Reject unknown children. Never descend, read names/values or query UIA.
        require(cls in ("Button","ScrollBar","ToolbarWindow32","Static"),"unsupported")
        name=C.create_unicode_buffer(128)
        require(0<real(child,name,128)<127 and name.value==cls,"secure")
        require(not n.owner(child,5),"unsupported")
        require(n.visible(child) and n.enabled(child),"stale")
        box=_native_box(n,child)
        _ordinary(box,False)
        dpi,x,y,r,b,style,ex=box
        require(dpi==p.dpi and p.left<=x<r<=p.right and p.top<=y<b<=p.bottom,"stale")
        shape.append((child,cls,box))
        if cls!="Static":
            role=_role(cls,style)
            require(role and len(rows)<24,"unsupported")
            for a in (x+1,(x+r)//2,r-2):
                for j in (y+1,(y+b)//2,b-2):
                    if guard is not None:require(guard() is True,"cancelled")
                    require(hit(W.POINT(a,j))==child,"stale")
            rows.append((role,""))
        require(n.quick(p) and n._pid(child)==(p.pid,p.thread),"stale")
        child=n.owner(child,2)
    if guard is not None:require(guard() is True,"cancelled")
    require(rows,"empty")
    return shape,rows


def _structure_read(p,n):
    a,rows=_structure_sample(p,n)
    b,again=_structure_sample(p,n)
    require(a==b and rows==again,"unstable")
    return rows




# Standard Win32 dialog button IDs plus exact localized static UIA Name.
# IDs alone never prove a caption. Unknown IDs are not sent to UIA.
_LABELS_BY_ID={
    1:frozenset(("OK","\u041e\u041a")),
    2:frozenset(("Cancel","\u041e\u0442\u043c\u0435\u043d\u0430")),
    4:frozenset(("Retry","\u041f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u044c")),
    6:frozenset(("Yes","\u0414\u0430")),
    7:frozenset(("No","\u041d\u0435\u0442")),
    9:frozenset(("Help","\u0421\u043f\u0440\u0430\u0432\u043a\u0430")),
}
_STATIC_LABELS=frozenset(label for values in _LABELS_BY_ID.values() for label in values)
_STRUCTURAL_APPS=frozenset(("structure","structure_labels"))

def _standard_button_candidates(p,n,shape,*,guard=None):
    get=n.u.GetDlgCtrlID
    get.argtypes=[n.W.HWND];get.restype=n.C.c_int
    out=[];ids=set()
    for child,cls,box in shape:
        if guard is not None:require(guard() is True,"cancelled")
        # Standard text pushbutton only: no edit/list/password, checkbox,
        # owner-drawn, icon/bitmap or unknown native control query.
        if cls!="Button" or box[5]&15 not in (0,1) or box[5]&0xc0:continue
        require(n.quick(p) and n._pid(child)==(p.pid,p.thread),"stale")
        ident=get(child)
        if ident not in _LABELS_BY_ID:continue
        require(ident not in ids and len(out)<6,"ambiguous")
        ids.add(ident);out.append((child,ident,box))
    if guard is not None:require(guard() is True,"cancelled")
    require(out,"empty")
    return tuple(out)

def _static_labels_read(p,n,api):
    """Only after two complete native scans; no UIA enumeration or actions.
    UIA Name is transient inside owned worker; only exact known ID/name
    pairs can be returned. A nonstandard result is refused in its entirety.
    """
    require(type(p) is StructurePin and p.app=="structure_labels","secure")
    baseline,roles=_structure_sample(p,n)
    again,again_roles=_structure_sample(p,n)
    require(baseline==again and roles==again_roles,"unstable")
    candidates=_standard_button_candidates(p,n,baseline)
    def prop(el,key,typ):
        require(n.quick(p),"stale")
        value=api.property(el,key)
        require(type(value) is typ,"secure")
        return value
    def sample():
        rows=[];signature=[];refs=[];seen=set()
        require(n.quick(p),"stale")
        for child,ident,box in candidates:
            require(n.quick(p) and n._pid(child)==(p.pid,p.thread)
                    and n.ancestor(child,1)==p.hwnd and n.visible(child) and n.enabled(child),"stale")
            el=api.root(child)
            require(el is not None,"stale")
            # Exact native handle, provider process, standard button role and
            # explicit non-password, enabled, visible, Win32 framework.
            require(prop(el,u.PID,int)==p.pid and prop(el,u.NATIVE_HWND,int)==child,"stale")
            require(prop(el,u.CONTROL,int)==50000 and prop(el,30024,str)=="Win32","unsupported")
            require(prop(el,u.IS_PASSWORD,bool) is False,"secure")
            require(prop(el,u.IS_OFFSCREEN,bool) is False and prop(el,30010,bool) is True,"stale")
            rid=tuple(el.GetRuntimeId())
            require(1<=len(rid)<=24 and all(type(x) is int for x in rid) and rid not in seen,"ambiguous")
            seen.add(rid)
            # Only Name of the already confirmed direct standard-ID button.
            # No other text property, value, descendants, document, title.
            current,current_roles=_structure_sample(p,n)
            require(current==baseline and current_roles==roles
                    and _standard_button_candidates(p,n,current)==candidates,"unstable")
            raw=prop(el,30005,str)
            require(len(raw)<=24 and raw in _LABELS_BY_ID[ident],"unsupported")
            label=next(x for x in _LABELS_BY_ID[ident] if x==raw)
            rows.append(("button",label));signature.append((child,ident,box,rid,label));refs.append(el)
        require(n.quick(p),"stale")
        return rows,signature,refs
    first,a,refs=sample()
    second,b,other=sample()
    end,end_roles=_structure_sample(p,n)
    require(end==baseline and end_roles==roles
            and _standard_button_candidates(p,n,end)==candidates,"unstable")
    require(first==second and a==b and len(refs)==len(other)
            and all(api.same(x,y) for x,y in zip(refs,other)),"unstable")
    verify(p)
    return second

def pin_now(app,hwnd,pid):
    require(app in APPS and all(type(x) is int and x>0 for x in (hwnd,pid)),"unsupported")
    n=u.NativeCalculator()
    require(n.fg()==hwnd,"stale")
    n._desktop()
    actual,thread=n._pid(hwnd)
    require(actual==pid,"stale")
    cls=n._shape(hwnd)
    if app=="calculator":
        birth,session=n._birth_package(pid)
    else:
        h=n.open_process(0x1000,False,pid)
        require(h,"secure")
        try:
            C,W=n.C,n.W
            length=W.DWORD(32768);buf=C.create_unicode_buffer(length.value)
            require(n.image(h,0,buf,C.byref(length)),"secure")
            exe=Path(buf.value)
            if app in _STRUCTURAL_APPS:
                require(exe.is_absolute() and exe.suffix.casefold()==".exe","unsupported")
            elif app=="paint":
                require(exe==Path(host._system_root())/"System32"/"mspaint.exe" and cls=="MSPaintApp","unsupported")
            elif app in ("notepad","notepad_items"):
                require(exe==Path(host._system_root())/"System32"/"notepad.exe" and cls=="Notepad","unsupported")
            else:
                require(exe.name=="JarvisInspectionFixture.exe" and cls.startswith("WindowsForms10.Window."),"unsupported")
                host._fixed_drive(exe)
                with exe.open("rb") as f:
                    require(hashlib.sha256(f.read(262145)).hexdigest()==FIXTURE,"unsupported")
            session=n._same_user_session_safe(h)
            times=[W.FILETIME() for _ in range(4)]
            require(n.times(h,*(C.byref(x) for x in times)))
            birth=times[0].dwHighDateTime<<32|times[0].dwLowDateTime
            code=W.DWORD()
            require(birth and n.exitcode(h,C.byref(code)) and code.value==259,"stale")
        finally:n.close(h)
    if app in ("notepad","notepad_items"):n._single_visible(pid,hwnd)
    pin=Pin(app,hwnd,pid,thread,birth,session,cls)
    require(n.quick(pin),"stale")
    return _structure_pin(n,pin) if app in _STRUCTURAL_APPS else pin

def verify(p):
    require(pin_now(p.app,p.hwnd,p.pid)==p,"stale")

def scan(p,api,native):
    """Read a strict subset. No edit, password, document, data or value patterns."""
    seen=set();descriptors=[];out=[]
    def guard():
        require(native.quick(p),"stale")
    def prop(el,key,typ):
        guard()
        value=api.property(el,key)
        require(type(value) is typ,"secure")
        return value
    def visit(el,depth):
        guard()
        require(depth<=7 and len(seen)<96,"ambiguous")
        require(prop(el,u.PID,int)==p.pid,"stale")
        require(not prop(el,u.IS_PASSWORD,bool),"secure")
        role=prop(el,u.CONTROL,int)
        require(role not in (50003,50004,50030,50029,50028),"secure")
        if depth and role in (50037,50009,50010,50022,50020,50006,50005,50007,50008):
            # No navigation into caption bars, menus, text, lists, images or links.
            descriptors.append((depth,role,None))
            seen.add(("skip",len(descriptors)))
            return
        require(not prop(el,u.IS_OFFSCREEN,bool) and prop(el,30010,bool),"stale")
        hwnd=prop(el,u.NATIVE_HWND,int)
        if not depth:
            require(role==50032 and hwnd==p.hwnd,"stale")
            require(not prop(el,u.IS_MODAL,bool) and not prop(el,u.IS_DIALOG,bool),"secure")
        elif hwnd:
            require(native.control_state(p,hwnd)=="visible" and native.enabled(hwnd),"stale")
        rid=tuple(el.GetRuntimeId())
        require(1<=len(rid)<=24 and all(type(x) is int for x in rid) and rid not in seen,"ambiguous")
        seen.add(rid)
        label="";fingerprint=None
        if depth and role in ROLES:
            require(len(out)<24,"ambiguous")
            if role==50000:
                raw=prop(el,30005,str)
                require(len(raw)<=64,"secure")
                fingerprint=hashlib.sha256(raw.encode("utf8")).digest()
                if raw in CAPTIONS:
                    require(all(existing!=raw for _,existing in out),"ambiguous")
                    label=raw
            out.append((ROLES[role],label))
        else:
            require(not depth or role in (50021,50026,50033),"unsupported")
            if depth:require(not prop(el,u.IS_DIALOG,bool),"secure")
        descriptors.append((depth,role,hwnd,rid,label,fingerprint))
        if role in ROLES:return
        guard()
        child=api.first_child(el)
        while child is not None:
            visit(child,depth+1)
            guard()
            child=api.next_sibling(child)
    root=api.root(p.hwnd)
    require(root is not None,"stale")
    visit(root,0)
    guard()
    require(out,"empty")
    return root,descriptors,out

def _paint_chain(p,n):
    """Only the native Ribbon island of classic Paint, never MSPaintView."""
    require(p.app=="paint" and p.class_name=="MSPaintApp" and n.quick(p),"stale")
    W=n.W
    get=n.u.GetWindow
    get.argtypes=[W.HWND,W.UINT];get.restype=W.HWND
    parent=p.hwnd
    chain=[]
    for cls in ("UIRibbonCommandBarDock","UIRibbonCommandBar","UIRibbonWorkPane","NUIPane","NetUIHWND"):
        child=get(parent,5) # GW_CHILD
        found=[]
        for _ in range(32):
            if not child:break
            require(n.quick(p) and n.ancestor(child,1)==parent,"stale")
            if n.visible(child):
                require(n._pid(child)==(p.pid,p.thread),"secure")
                if n._name(child)==cls:found.append(child)
            child=get(child,2) # GW_HWNDNEXT
        require(not child and len(found)==1,"ambiguous")
        parent=found[0]
        require(n.control_state(p,parent)=="visible" and n.enabled(parent),"stale")
        chain.append(parent)
    return tuple(chain)


def _paint_ribbon(p,api,n):
    # The legacy ribbon's virtual buttons expose neither RuntimeId nor
    # AutomationId. Never descend into them, synthesize IDs or infer labels.
    chain=_paint_chain(p,n)
    C,W=n.C,n.W
    getrect=n.u.GetWindowRect
    getrect.argtypes=[W.HWND,C.POINTER(W.RECT)];getrect.restype=W.BOOL
    ids=set();signature=[];refs=[]
    def guard():
        require(n.quick(p),"stale")
    def prop(el,key,t):
        guard()
        value=api.property(el,key)
        require(type(value) is t,"secure")
        return value
    for hwnd,cls in zip(chain[1:],("UIRibbonCommandBar","UIRibbonWorkPane","NUIPane","NetUIHWND")):
        guard()
        el=api.root(hwnd)
        require(el is not None and prop(el,u.PID,int)==p.pid,"stale")
        require(prop(el,u.IS_PASSWORD,bool) is False,"secure")
        require(prop(el,u.CONTROL,int)==50033 and prop(el,u.NATIVE_HWND,int)==hwnd,"stale")
        require(prop(el,30012,str)==cls,"unsupported")
        require(prop(el,30010,bool) and not prop(el,u.IS_OFFSCREEN,bool),"stale")
        guard()
        rid=tuple(el.GetRuntimeId())
        require(0<len(rid)<=24 and all(type(i) is int for i in rid) and rid not in ids,"ambiguous")
        ids.add(rid)
        box=W.RECT()
        require(getrect(hwnd,C.byref(box)) and box.left<box.right and box.top<box.bottom,"stale")
        guard()
        b=el.CurrentBoundingRectangle
        rect=(box.left,box.top,box.right,box.bottom)
        require(rect==(b.left,b.top,b.right,b.bottom),"stale")
        signature.append((hwnd,rid,rect))
        refs.append(el)
    require(_paint_chain(p,n)==chain,"stale")
    return (chain,signature),refs


def _paint_read(p,api,n):
    x,first=_paint_ribbon(p,api,n)
    y,second=_paint_ribbon(p,api,n)
    require(x==y and len(first)==len(second)==4,"unstable")
    for a,b in zip(first,second):
        require(n.quick(p) and api.same(a,b),"unstable")
    require(_paint_chain(p,n)==x[0],"stale")
    return [("ribbon","Лента Paint")]




_NOTEPAD_LABEL="Строка меню Блокнота"

def _notepad_menu(p,n):
    """Read only a native menu-bar structure, never menu captions or edit text.

    Win32 GetMenuBarInfo returns geometry and menu identity, not document
    contents. Exact classic five-item menubar only; no special cases for
    modern/UWP Notepad or unknown UI. Signatures never leave the worker.
    """
    require(p.app in ("notepad","notepad_items") and p.class_name=="Notepad" and n.quick(p),"stale")
    C,W=n.C,n.W
    menu_fn=n.u.GetMenu
    menu_fn.argtypes=[W.HWND];menu_fn.restype=W.HMENU
    is_menu=n.u.IsMenu
    is_menu.argtypes=[W.HMENU];is_menu.restype=W.BOOL
    count_fn=n.u.GetMenuItemCount
    count_fn.argtypes=[W.HMENU];count_fn.restype=C.c_int
    rect_fn=n.u.GetWindowRect
    rect_fn.argtypes=[W.HWND,C.POINTER(W.RECT)];rect_fn.restype=W.BOOL
    class MenuInfo(C.Structure):
        _fields_=[("cbSize",W.DWORD),("rcBar",W.RECT),("hMenu",W.HMENU),("hwndMenu",W.HWND),
                  ("fBarFocused",W.BOOL,1),("fFocused",W.BOOL,1)]
    info_fn=n.u.GetMenuBarInfo
    info_fn.argtypes=[W.HWND,W.LONG,W.LONG,C.POINTER(MenuInfo)];info_fn.restype=W.BOOL
    menu=menu_fn(p.hwnd)
    require(bool(menu) and is_menu(menu),"unsupported")
    count=count_fn(menu)
    require(count==5,"unsupported")
    require(n.quick(p),"stale")
    info=MenuInfo();info.cbSize=C.sizeof(info)
    require(info_fn(p.hwnd,-3,0,C.byref(info)),"unsupported") # OBJID_MENU
    rect=(info.rcBar.left,info.rcBar.top,info.rcBar.right,info.rcBar.bottom)
    bounds=W.RECT()
    require(rect_fn(p.hwnd,C.byref(bounds)),"stale")
    require(info.hMenu==menu and not info.fBarFocused and not info.fFocused,"stale")
    require(bounds.left<=rect[0]<rect[2]<=bounds.right and bounds.top<=rect[1]<rect[3]<=bounds.bottom,"stale")
    require(n.quick(p),"stale")
    return int(menu),count,rect

def _notepad_read(p,n):
    first=_notepad_menu(p,n);second=_notepad_menu(p,n)
    require(first==second,"unstable")
    require(n.quick(p),"stale")
    return [("menubar",_NOTEPAD_LABEL)]


_NOTEPAD_MENU_LOCALES={
    "ru":("Файл","Правка","Формат","Вид","Справка"),
    "en":("File","Edit","Format","View","Help"),
}

def _notepad_item_label(raw,count):
    require(type(raw) is str and type(count) is int and 1<=count<=32 and len(raw)==count,"unsupported")
    # Native mnemonic syntax: exactly zero or one ampersand; escaped or
    # trailing markers and other punctuation are rejected, not repaired.
    if "&" in raw:
        require(raw.count("&")==1 and not raw.endswith("&"),"unsupported")
        raw=raw.replace("&","")
    require(any(raw in labels for labels in _NOTEPAD_MENU_LOCALES.values()),"unsupported")
    return raw

def _notepad_item_scan(pin,deadline,n):
    def guard():
        require(time.monotonic()<deadline,"timeout")
        require(n.quick(pin),"stale")
    guard()
    band=_notepad_menu(pin,n)
    menu,count,bar=band
    require(type(menu) is int and menu>0 and count==5,"unsupported")
    C,W=n.C,n.W
    class Info(C.Structure):
        _fields_=[("cbSize",W.UINT),("fMask",W.UINT),("fType",W.UINT),("fState",W.UINT),("wID",W.UINT),
                  ("hSubMenu",W.HMENU),("hbmpChecked",W.HBITMAP),("hbmpUnchecked",W.HBITMAP),
                  ("dwItemData",C.c_size_t),("dwTypeData",W.LPWSTR),("cch",W.UINT),("hbmpItem",W.HBITMAP)]
    get=n.u.GetMenuItemInfoW
    get.argtypes=[W.HMENU,W.UINT,W.BOOL,C.POINTER(Info)];get.restype=W.BOOL
    rect_fn=n.u.GetMenuItemRect
    rect_fn.argtypes=[W.HWND,W.HMENU,W.UINT,C.POINTER(W.RECT)];rect_fn.restype=W.BOOL
    is_menu=n.u.IsMenu
    is_menu.argtypes=[W.HMENU];is_menu.restype=W.BOOL
    seen=set();labels=[];rows=[];prev_right=bar[0]
    for pos in range(5):
        guard()
        buf=C.create_unicode_buffer(64)
        info=Info();info.cbSize=C.sizeof(info)
        # MIIM_STATE | MIIM_ID | MIIM_SUBMENU | MIIM_STRING | MIIM_FTYPE.
        # No item data, bitmap queries, popup contents or document traversal.
        info.fMask=0x147
        info.dwTypeData=C.cast(buf,W.LPWSTR);info.cch=len(buf)
        require(get(menu,pos,True,C.byref(info)),"unsupported")
        require(info.fType==0 and info.fState==0 and bool(info.hSubMenu),"unsupported")
        submenu=int(info.hSubMenu)
        require(submenu!=menu and submenu not in seen and bool(is_menu(submenu)),"ambiguous")
        seen.add(submenu)
        label=_notepad_item_label(buf.value,int(info.cch))
        labels.append(label)
        guard()
        rect=W.RECT()
        require(rect_fn(pin.hwnd,menu,pos,C.byref(rect)),"stale")
        box=(rect.left,rect.top,rect.right,rect.bottom)
        # Strict left-to-right, non-overlapping, wholly inside attested band.
        require(bar[0]<=prev_right<=box[0]<box[2]<=bar[2] and bar[1]<=box[1]<box[3]<=bar[3],"stale")
        prev_right=box[2]
        rows.append((submenu,int(info.wID),box))
    local=[lang for lang,expected in _NOTEPAD_MENU_LOCALES.items() if tuple(labels)==expected]
    require(len(local)==1,"unsupported")
    guard()
    require(_notepad_menu(pin,n)==band,"unstable")
    guard()
    lang=local[0]
    # Native identities/rectangles remain private to this worker.
    return band,lang,tuple(rows)

def _notepad_items_read(p,n):
    require(p.app=="notepad_items" and p.class_name=="Notepad","unsupported")
    # Existing supervisor owns cancellation and kills the bounded worker.
    # Never publish raw provider text, geometry, submenu IDs or native handles.
    deadline=time.monotonic()+5.0
    first=_notepad_item_scan(p,deadline,n)
    second=_notepad_item_scan(p,deadline,n)
    require(first==second,"unstable")
    require(time.monotonic()<deadline,"timeout")
    require(n.quick(p),"stale")
    _,lang,_=second
    return [("menuitem",label) for label in _NOTEPAD_MENU_LOCALES[lang]]


def double_read(p,api,native):
    if p.app=="paint":return _paint_read(p,api,native)
    if p.app=="notepad":return _notepad_read(p,native)
    if p.app=="notepad_items":return _notepad_items_read(p,native)
    a,x,rows=scan(p,api,native)
    b,y,again=scan(p,api,native)
    require(api.same(a,b) and x==y and rows==again,"unstable")
    require(native.quick(p),"stale")
    return rows

def status(exc):
    code=getattr(exc,"status",None) or (str(exc) if isinstance(exc,Refusal) else "")
    return code if code in STATES else "unavailable"

def worker():
    try:
        raw=sys.stdin.buffer.readline(1025)
        require(0<len(raw)<=1024 and raw.endswith(b"\n"))
        payload=json.loads(raw)
        require(type(payload) is dict)
        if payload.get("app") in _STRUCTURAL_APPS:
            p=StructurePin(**payload)
            n=u.NativeCalculator()
            # Sole disposable owned worker; never change GUI or other process context.
            context=n.u.SetThreadDpiAwarenessContext
            context.argtypes=[n.W.HANDLE];context.restype=n.W.HANDLE
            require(context(n.C.c_void_p(-4)),"unsupported")
        else:p=Pin(**payload)
        verify(p)
        if p.app=="structure":
            rows=_structure_read(p,n)
            observed=time.monotonic()
        elif p.app=="structure_labels":
            with u.ComRoleUIA() as api:rows=_static_labels_read(p,n,api)
            observed=time.monotonic()
        elif p.app in ("notepad","notepad_items"):
            # Native structural reader needs no COM or document traversal.
            rows=double_read(p,None,u.NativeCalculator())
        else:
            with u.ComRoleUIA() as api:
                verify(p)
                rows=double_read(p,api,u.NativeCalculator())
        verify(p)
        data=["confirmed",[observed,rows] if p.app in _STRUCTURAL_APPS else rows]
    except Exception as e:data=[status(e),[]]
    sys.stdout.buffer.write(json.dumps(data,ensure_ascii=False).encode("utf8"))
    sys.stdout.buffer.flush()

def launch():
    root=host._system_root()
    return subprocess.Popen([str(host._python_host()),"-I","-B",str(Path(__file__).resolve())],
        cwd=Path(__file__).parent,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,bufsize=0,shell=False,creationflags=subprocess.CREATE_NO_WINDOW,
        env={"SystemRoot":root,"WINDIR":root,"PATH":str(Path(root)/"System32")})

def decode(raw,app=None):
    require(0<len(raw)<=MAX_REPLY)
    code,rows=json.loads(raw)
    if code!="confirmed":
        require(code in STATES and rows==[])
        return Result(code)
    if app in _STRUCTURAL_APPS:
        require(type(rows) is list and len(rows)==2)
        observed,rows=rows
        require(type(observed) is float and 0<=time.monotonic()-observed<=0.5,"stale")
    require(type(rows) is list and 1<=len(rows)<=24)
    if app=="structure":
        require(all(type(row) is list and len(row)==2 and row[0] in ("button","checkbox","radio","scrollbar","toolbar") and row[1]=="" for row in rows))
        return Result(code,tuple(Item(secrets.token_hex(16),row[0],"") for row in rows),observed)
    if app=="structure_labels":
        require(1<=len(rows)<=6 and all(type(row) is list and len(row)==2 and row[0]=="button" and type(row[1]) is str and row[1] in _STATIC_LABELS for row in rows))
        require(len({row[1] for row in rows})==len(rows),"ambiguous")
        return Result(code,tuple(Item(secrets.token_hex(16),"button",row[1]) for row in rows),observed)
    if app=="paint":
        require(rows==[["ribbon","Лента Paint"]])
        return Result(code,(Item(secrets.token_hex(16),"ribbon","Лента Paint"),))
    if app=="notepad":
        require(rows==[["menubar",_NOTEPAD_LABEL]])
        return Result(code,(Item(secrets.token_hex(16),"menubar",_NOTEPAD_LABEL),))
    if app=="notepad_items":
        require(any(rows==[["menuitem",label] for label in labels] for labels in _NOTEPAD_MENU_LOCALES.values()))
        return Result(code,tuple(Item(secrets.token_hex(16),"menuitem",row[1]) for row in rows))
    result=[]
    for row in rows:
        require(type(row) is list and len(row)==2)
        role,label=row
        require(role in ROLES.values() and (label=="" or role=="button" and label in CAPTIONS))
        result.append(Item(secrets.token_hex(16),role,label))
    return Result(code,tuple(result))

_gate=threading.Lock()
_blocked=threading.Event()
def supervise(pin,event,expiry,*,activity_fence=None):
    if activity_fence is None:return Result("activity_unavailable")
    if not _gate.acquire(False):return Result("busy")
    if _blocked.is_set():
        _gate.release()
        return Result("cleanup_unconfirmed")
    lease=runner=job=proc=None
    attempted=attached=False
    result=Result("unavailable")
    deadline=min(expiry,time.monotonic()+7)
    def guard():
        require(not event.is_set(),"cancelled")
        require(time.monotonic()<deadline,"timeout")
        problem=activity_fence.problem()
        require(problem is None,problem or "activity_unavailable")
    try:
        guard();verify(pin);guard()
        lease=host._bundle()
        runner=host._runner(lease)
        job=runner._OwnedJob()
        guard()
        attempted=True
        proc=launch()
        attached=job.attach(proc) is True
        require(attached)
        guard();verify(pin);guard()
        msg=json.dumps(asdict(pin)).encode("ascii")+b"\n"
        require(len(msg)<=1024 and proc.stdin.write(msg)==len(msg))
        proc.stdin.close()
        monitor=u.NativeCalculator() if pin.app in _STRUCTURAL_APPS else None
        while proc.poll() is None:
            guard()
            if monitor is not None:require(monitor.quick(pin),"stale")
            event.wait(.02)
        guard()
        require(proc.returncode==0)
        result=decode(proc.stdout.read(MAX_REPLY+1),pin.app)
    except Exception as exc:result=Result(status(exc))
    finally:
        try:
            clean=host.DesktopFixtureLauncher()._cleanup(runner,job,proc,attached,
                    proc is not None and proc.poll() is None,attempted)
            if proc is not None:proc.stdout.close()
            if clean and lease is not None:clean=lease.close()
            if not clean:_blocked.set()
        except Exception:_blocked.set()
        finally:_gate.release()
    if _blocked.is_set():return Result("cleanup_unconfirmed")
    if event.is_set():return Result("cancelled")
    if result.status=="confirmed":
        try:guard();verify(pin);guard()
        except Exception as exc:return Result(status(exc))
    return result

class Selection:
    """One instance per explicit selection. Never accept a model-provided object."""
    def __init__(self,app,hwnd,pid):
        self._lock=threading.Lock()
        self._generation=task_cancel.generation()
        self._stop=threading.Event()
        self._pin=pin_now(app,hwnd,pid)
        self._until=time.monotonic()+30
        self._phase="new"
        self._activity=None
    def _close_activity(self):
        fence=self._activity
        if fence is not None:fence.close()
        self._activity=None
    def cancel(self):
        self._stop.set()
        self._close_activity()
    def _valid(self):
        return not self._stop.is_set() and task_cancel.current(self._generation) and time.monotonic()<self._until
    def confirm(self,parent):
        from PySide6.QtWidgets import QMessageBox
        from PySide6.QtCore import QTimer
        with self._lock:
            if not self._valid() or self._phase!="new":return False
            self._phase="asking"
        p=self._pin
        box=QMessageBox(parent)
        box.setWindowTitle("JARVIS · Однократное чтение")
        prompt=("Проверить только видимость ленты Paint один раз? " if p.app=="paint" else "Проверить видимые кнопки и типы элементов один раз? ")
        if p.app=="notepad":prompt="Проверить только строку меню классического Блокнота один раз? "
        if p.app=="notepad_items":prompt="Проверить только пять стандартных верхних пунктов меню классического Блокнота один раз? "
        if p.app=="structure":prompt="Один раз проверить типы видимых стандартных элементов без чтения текста? "
        if p.app=="structure_labels":prompt="Разрешить одну проверку только стандартных надписей кнопок OK, Cancel, Yes, No, Retry, Help? "
        box.setText(f"{APPS[p.app]} · PID {p.pid} · окно {p.hwnd:X}\n"
                    +prompt+
                    "Без действий, снимков и содержимого документов. После согласия вернитесь к выбранному окну.")
        yes=box.addButton("Разрешить",QMessageBox.AcceptRole)
        no=box.addButton("Отмена",QMessageBox.RejectRole)
        box.setDefaultButton(no);box.setEscapeButton(no)
        timer=QTimer(box);timer.timeout.connect(lambda:None if self._valid() else box.reject())
        timer.start(80)
        try:box.exec()
        finally:timer.stop()
        return self._approve(box.clickedButton() is yes)
    def _approve(self,allowed):
        with self._lock:
            if self._phase!="asking":return False
            self._phase="ready" if allowed is True and self._valid() else "closed"
            self._until=min(self._until,time.monotonic()+12)
            return self._phase=="ready"
    def arm_activity(self):
        # Call only after approval and return to the exact foreground window.
        # Keep the same initial tick even if a caller enters read() afterward.
        with self._lock:
            require(self._phase=="ready" and self._valid(),"cancelled")
            if self._activity is None:
                verify(self._pin)
                require(self._valid(),"cancelled")
                fence=activity.ActivityFence.begin()
                try:
                    verify(self._pin)
                    require(self._valid(),"cancelled")
                    problem=fence.problem()
                    require(problem is None,problem or "activity_unavailable")
                    self._activity=fence
                    require(self._valid(),"cancelled")
                except Exception:
                    fence.close()
                    if self._activity is fence:self._activity=None
                    raise
            else:
                problem=self._activity.problem()
                require(problem is None,problem or "activity_unavailable")
    def read(self):
        with self._lock:
            if self._phase!="ready" or not self._valid():return Result("cancelled")
        try:self.arm_activity()
        except Exception as exc:
            with self._lock:
                if self._phase!="ready" or not self._valid():
                    self._close_activity();return Result("cancelled")
                self._phase="closed"
                self._until=min(self._until,time.monotonic()+0.75)
                self._result=Result(status(exc))
                self._close_activity()
                return self._result
        with self._lock:
            if self._phase!="ready" or not self._valid() or self._activity is None:
                self._close_activity();return Result("cancelled")
            self._phase="reading"
            fence=self._activity
        with task_cancel.bind(self._stop,self._generation):
            result=supervise(self._pin,self._stop,self._until,activity_fence=fence)
        with self._lock:
            self._phase="closed"
            self._until=min(self._until,time.monotonic()+0.75)
            self._result=result if self._valid() else Result("cancelled")
            if self._result.status!="confirmed":self._close_activity()
            return self._result
    def publish(self,result):
        """Revalidate once at UI delivery. IDs are ephemeral, never executable."""
        with self._lock:
            if self._phase!="closed" or not isinstance(result,Result) or result is not getattr(self,"_result",None) or not self._valid():
                if not self._valid():self._close_activity()
                return Result("cancelled").public_data()
            self._phase="used"
            fence=self._activity
        try:
            if result.status=="confirmed":
                require(fence is not None,"activity_unavailable")
                problem=fence.problem()
                require(problem is None,problem or "activity_unavailable")
                verify(self._pin)
                if self._pin.app in _STRUCTURAL_APPS:
                    require(type(result.observed) is float and 0<=time.monotonic()-result.observed<=0.5,"stale")
                problem=fence.problem()
                require(problem is None,problem or "activity_unavailable")
            return (result if self._valid() else Result("cancelled")).public_data()
        except Exception as exc:
            return Result(status(exc) if self._valid() else "cancelled").public_data()
        finally:self._close_activity()


if __name__=="__main__":worker()



