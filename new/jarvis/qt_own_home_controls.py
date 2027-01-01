"""Read-only explicit questions about static controls on the real NEXUS Home.
Only exact host-owned NativeHome objects, not chat/history/fields or a model.
No screenshots, external title/content, coordinates in output, input or actions.
"""
from __future__ import annotations
from dataclasses import dataclass,field
import math,re,time
from . import screen_intelligence as screen,task_cancel

# Attribute, fixed public accessible label, painted text, icon, icon size,
# logical host-owned box, bounded human-friendly location. No dynamic fields.
SPEC={
    'mic':('Микрофон','',14,20,(449,704,44,44),'слева от поля команды'),
    'stop':('Стоп','Стоп',None,18,(1065,704,76,44),'справа от поля команды'),
    'send':('Отправить','',15,22,(1147,704,44,44),'справа от кнопки «Стоп»'),
    'ai_button':('Выбрать режим ИИ','ИИ    ',None,18,(1086,52,104,44),'на верхней панели'),
    'flip':('Сменить тему','',13,18,(1198,52,44,44),'на верхней панели'),
    'system':('Система','Система   ',None,18,(1250,52,104,44),'на верхней панели'),
}
_LIST=frozenset(('какие кнопки на главном экране jar','какие кнопки на главной странице jar','покажи кнопки управления на главной странице jar'))
_ALIASES={
    'микрофон':'mic','микрофона':'mic','стоп':'stop','остановки':'stop','отправить':'send','отправки':'send',
    'выбрать режим ии':'ai_button','режима ии':'ai_button','режим ии':'ai_button','сменить тему':'flip',
    'смены темы':'flip','темы':'flip','система':'system','системы':'system',
}
_SAFE=re.compile(r'[А-Яа-яЁёJjAaRr .!?]{1,90}\Z')
_FIND=re.compile(r'(?:где|где находится) кнопка ([а-яё ]{1,25}) в jar\Z')
_MAX_AGE=.50

def parse(text):
    if type(text) is not str or _SAFE.fullmatch(text) is None:return None
    clean=' '.join(text.casefold().split())
    if clean[-1:] in '.!?':clean=clean[:-1].rstrip()
    if clean in _LIST:return ('list',None)
    m=_FIND.fullmatch(clean)
    if m is None:return None
    key=_ALIASES.get(m.group(1))
    return ('find',key) if key in SPEC else None

@dataclass(frozen=True)
class Item:
    key:str
    instance:int=field(repr=False)
    rect:tuple[int,int,int,int]=field(repr=False)

@dataclass(frozen=True)
class Observation:
    owner:int=field(repr=False)
    native:int=field(repr=False)
    generation:int=field(repr=False)
    items:tuple[Item,...]
    observed:float=field(compare=False,repr=False)


def observe(ui,adapter,*,consent):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QRegion
    from .qt_native_home import NativeHome,Control
    if getattr(ui,"_private_text_dialog",None) is not None:raise screen.Refused("private_pending")
    serial=task_cancel.generation();host,root=adapter._root(consent=consent)
    if host is not ui or ui.page!='home' or ui.stack.currentWidget() is not ui.home:raise screen.Refused('not_home')
    _,surface=adapter._table(host,root)
    n=ui.native_home
    if surface!='native_home' or type(n) is not NativeHome or n.home is not True or not n.active:raise screen.Refused('unsupported')
    k=n.scale;dx=n.dx;dy=n.dy
    if (type(k) not in (float,int) or not .25<=k<=8 or not all(type(x) in (float,int) and math.isfinite(x) for x in (k,dx,dy))):raise screen.Refused('unsupported')
    buttons=[getattr(n,key,None) for key in SPEC]
    if len(set(map(id,buttons)))!=len(SPEC):raise screen.Refused('ambiguous')
    items=[]
    for key,button in zip(SPEC,buttons):
        if getattr(ui,"_private_text_dialog",None) is not None:raise screen.Refused("private_pending")
        label,paint,icon,size,box,_=SPEC[key]
        if type(button) is not Control:raise screen.Refused('unsupported')
        # AI mode accessibility has only fixed host-rendered variants. Validate
        # the label pair, but do not expose or infer provider/mode state.
        if key=='ai_button':
            allowed={("Выбрать режим ИИ","ИИ    ")}
            for name,shown in (("Авто","ИИ Авто"),("Команды","ИИ"),("Диалог","ИИ Чат")):
                for suffix in (""," · внешний API"):allowed.add(("ИИ · "+name+suffix,shown+"    "))
            text_ok=(getattr(button,'accessibleName',lambda:None)(),getattr(button,'label',None)) in allowed
        else:text_ok=(getattr(button,'accessibleName',lambda:None)()==label and getattr(button,'label',None)==paint)
        if (type(button) is not Control or button.parentWidget() is not n or button.window() is not root
                or button.screen is not n or n.controls.count(button)!=1 or n.boxes.get(button)!=box
                or button in n.nav_controls.values() or not text_ok
                or button.icon_id!=icon or button.icon_size!=size or button.left is not False or button.text()!=''):
            raise screen.Refused('unsupported')
        if not adapter._visible(button,root):continue
        # Exact renderer geometry; no coordinate from model and no output of it.
        x,y,w,h=box;expected=(round(dx+x*k),round(dy+y*k),round(w*k),round(h*k))
        if button.geometry().getRect()!=expected:raise screen.Refused('stale')
        if not QRegion(button.rect()).subtracted(button.visibleRegion()).isEmpty():continue
        origin=button.mapTo(root,QPoint(0,0));rect=(origin.x(),origin.y(),button.width(),button.height())
        if min(rect[:2])<0 or min(rect[2:])<10 or rect[0]+rect[2]>root.width() or rect[1]+rect[3]>root.height():continue
        hit=root.childAt(rect[0]+rect[2]//2,rect[1]+rect[3]//2)
        if hit is not button:continue
        items.append(Item(key,id(button),rect))
    if not items or not task_cancel.current(serial) or getattr(ui,"_private_text_dialog",None) is not None:raise screen.Refused("stale")
    return Observation(id(root),id(n),serial,tuple(items),time.monotonic())


def _same(a,b):
    return type(a) is Observation and type(b) is Observation and a==b and 0<=b.observed-a.observed<=_MAX_AGE and 0<=time.monotonic()-a.observed<=_MAX_AGE and task_cancel.current(a.generation)


def _available(items,req):
    if req==('list',None):
        return ('На главной странице Jar вижу: '+', '.join(SPEC[i.key][0] for i in items)+'. Ничего не нажимал.')
    item=next((i for i in items if i.key==req[1]),None)
    if item is None:return 'Не удалось подтвердить, что эта кнопка сейчас видна на главной странице Jar. Ничего не нажимал.'
    label,*_,location=SPEC[item.key]
    return 'Вижу кнопку «'+label+'» '+location+'. Ничего не нажимал.'


def route(ui,text):
    req=parse(text)
    if req is None:return False
    serial=task_cancel.generation();mode=getattr(ui,'_vision_mode',None)
    def plain(msg):ui.say('jarvis',msg,guard=lambda:task_cancel.current(serial))
    if not mode or not mode.active:
        plain('Сначала включи режим зрения Jar.');return True
    gen=mode.generation
    def same_mode():return getattr(ui,"_vision_mode",None) is mode and mode.active and mode.generation==gen and task_cancel.current(serial)
    def pending():
        # Private editor marker is authoritative even before a Qt modal exists.
        dialog=getattr(ui,"local_dialog",None)
        return (getattr(ui,"_private_text_dialog",None) is not None
                or any(getattr(ui,k,None) is not None for k in ("_image_ocr_attempt","_screen_vision_timer","_external_anchor_attempt","_external_vision_attempt","_external_observation_attempt","_own_navigation_attempt"))
                or bool(getattr(ui,"busy",False) or getattr(dialog,"busy",False) or getattr(dialog,"running",False)
                        or getattr(getattr(mode,"hotkey",None),"task",None)))
    def mode_ok():return same_mode() and not pending()
    if pending():
        plain('Другая задача Jar уже выполняется. Заверши её или скажи STOP.');return True
    if getattr(ui,'page',None)!='home':plain('Открой главную страницу Jar, чтобы проверить её кнопки.');return True
    try:
        adapter=getattr(ui,'_screen_adapter',None)
        if adapter is None:adapter=screen.QtScreenAdapter(ui);ui._screen_adapter=adapter
        if not mode_ok():return True
        a=observe(ui,adapter,consent=True)
        if not mode_ok():return True
        b=observe(ui,adapter,consent=True)
        if not mode_ok() or not _same(a,b):raise screen.Refused('stale')
        msg=_available(b.items,req)
        def display_guard():
            try:
                if not mode_ok():return False
                current=observe(ui,adapter,consent=True)
                return mode_ok() and _same(a,current)
            except Exception:return False
        # Guarded say is ephemeral under existing qt_ui.say, not recent history.
        # Revalidate before queued display and do not log request or model tap.
        ui.say('jarvis',msg,guard=display_guard)
    except Exception:
        if mode_ok():plain('Не удалось однозначно подтвердить кнопки главной страницы Jar. Ничего не нажимал.')
    return True


