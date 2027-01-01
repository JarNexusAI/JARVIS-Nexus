"""One bounded structural capability snapshot; fixed read-only suggestions.

No process image, title, UIA, caption, text, pixels, history or action.
The known native role walk is checked before each child/hit/ID and kept
inside the same exact consented foreground and activity/deadline fence.
"""
import time
from . import foreground_context as fc,vision_reader as v,vision_activity
from .qt_external_vision_route import ForegroundAttempt,CAPABILITY_QUESTIONS as QUESTIONS

PROMPT=("Один раз проверить типы простых стандартных элементов и возможность отдельных проверок в выбранном окне? "
        "Без чтения имён, надписей, документов, содержимого и снимков. "
        "После разрешения вернитесь в выбранное окно.")
ROLES={"button":"кнопки","radio":"переключатели","checkbox":"флажки",
       "scrollbar":"полосы прокрутки","toolbar":"панели инструментов"}
LIMIT=.75

def structural_pin(pin):
    return v.Pin("capabilities",pin.hwnd,pin.pid,pin.thread,pin.birth,pin.session,pin.class_name)

def verify_root(n,pin,root,valid):
    fc.require(valid() is True,"cancelled")
    result=fc.snapshot(n,valid,expected=pin)
    fc.require(result==(pin,None),"stale")
    fc.require(v._structure_pin(n,structural_pin(pin))==root and valid() is True,"stale")
    # Check again after geometry acquisition, including original live identity.
    result=fc.snapshot(n,valid,expected=pin)
    fc.require(result==(pin,None) and valid() is True,"stale")

def sample(n,pin,valid):
    result=fc.snapshot(n,valid,expected=pin)
    fc.require(result==(pin,None),"stale")
    root=v._structure_pin(n,structural_pin(pin))
    try:
        shape,rows=v._native_role_body(root,n,guard=valid)
    except v.Refusal as exc:
        if str(exc) not in ("unsupported","empty"):raise
        verify_root(n,pin,root,valid)
        return root,(),(),()
    fc.require(valid() is True,"cancelled")
    try:ids=v._standard_button_candidates(root,n,shape,guard=valid)
    except v.Refusal as exc:
        if str(exc)!="empty":raise
        ids=()
    fc.require(type(rows) in (list,tuple) and 1<=len(rows)<=24
               and all(type(row) is tuple and len(row)==2 and row[0] in ROLES and row[1]=="" for row in rows),"secure")
    # Unlike the previous draft, also re-pin exact DPI/style/geometry after
    # the bounded walk, not just HWND/process identity.
    verify_root(n,pin,root,valid)
    return root,tuple(shape),tuple(rows),ids

def summary(data):
    _,_,rows,ids=data
    if not rows:
        return ("На момент проверки доступные типы элементов в этом окне не подтверждены. "
                "Отдельно можно попробовать команду «прочитай текст на изображении» "
                "и самостоятельно выбрать изображение. Ничего не выполнялось.")
    roles=[word for key,word in ROLES.items() if (key,"") in rows]
    text=("На момент проверки обнаружены типы элементов: "+", ".join(roles)+
          ". Можно отдельно запросить повторную проверку типов командой «осмотри структуру активного окна».")
    if ids:
        text+=(" Найдены стандартные идентификаторы кнопок. Надписи не проверялись. "
               "Можно отдельно попробовать команду «осмотри стандартные кнопки активного окна».")
    return text+" Для каждой проверки нужно отдельное разрешение. Ничего не нажимал."

class CapabilityAttempt(ForegroundAttempt):
    prompt=PROMPT
    denied_message="Проверка возможностей выбранного окна не разрешена."
    def __init__(self,ui,mode,*,native_factory=None):
        super().__init__(ui,mode,native_factory=native_factory)
        self.fence=None;self.delivered=False
    def valid(self):
        # Manual private editor can open outside the vision route. Never
        # inspect it or publish a previously queued capability receipt.
        return super().valid() and getattr(self.ui,"_private_text_dialog",None) is None
    def cancel(self):
        if self.fence is not None:
            self.fence.close();self.fence=None
        super().cancel()
    def poll(self):
        if not self.valid():self.cancel();return
        if time.monotonic()>=self.end:
            if not self.delivered:self.say("Не дождался завершения проверки выбранного окна.")
            self.cancel();return
        if self.delivered:return
        try:
            if self.native.fg()!=self.pin.hwnd:return
            fc.require(self.native.quick(self.pin),"stale")
            self.fence=vision_activity.ActivityFence.begin()
            self.end=min(self.end,time.monotonic()+LIMIT)
            def valid():
                return (self.valid() and time.monotonic()<self.end and self.fence is not None
                        and self.fence.problem() is None)
            first=sample(self.native,self.pin,valid)
            second=sample(self.native,self.pin,valid)
            fc.require(first==second and valid() is True,"stale")
            root=second[0];message=summary(second)
            # Raw shape/child IDs are discarded now. The queued result is a
            # historical snapshot, not an authority to act; verify the exact
            # identity and root geometry again, not another full GUI walk.
            del first,second
            self.delivered=True
            def publish():
                try:
                    if not valid():return False
                    verify_root(self.native,self.pin,root,valid)
                    return valid() is True
                except Exception:return False
                finally:self.cancel()
            self.ui.say("jarvis",message,guard=publish)
        except Exception:
            if self.valid():self.say("Не удалось подтвердить возможности выбранного окна. Проверка остановлена.")
            self.cancel()
