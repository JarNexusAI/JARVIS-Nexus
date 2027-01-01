"""Explicit single-file local image selection/crop/OCR path.

Custom drop/path selection dialog: QFileDialog 6.8 persists history and
lastVisited through QSettings; this dialog does not enumerate files or retain
paths. OCR text is inert in a transient plain text dialog, never sent to chat.
"""
from __future__ import annotations
import threading,time,math
from dataclasses import dataclass
from PySide6.QtCore import QTimer,Qt,QRect,Signal
from PySide6.QtGui import QColor,QImage,QPainter,QPen,QPixmap
from PySide6.QtWidgets import QDialog,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QPushButton,QPlainTextEdit
from . import task_cancel,vision_image_ocr as image

_COMMAND="\u043f\u0440\u043e\u0447\u0438\u0442\u0430\u0439 \u0442\u0435\u043a\u0441\u0442 \u043d\u0430 \u0438\u0437\u043e\u0431\u0440\u0430\u0436\u0435\u043d\u0438\u0438"
def parse(text):
    if type(text) is not str or len(text)>90 or any(ord(c)<32 or 127<=ord(c)<160 for c in text):return None
    clean=" ".join(text.casefold().split()).rstrip(".!?").strip()
    if clean==_COMMAND:return "image_ocr"
    if clean in (_COMMAND+" на английском", "прочитай английский текст на изображении"):
        return "image_ocr_en"
    return None

def pending(ui):return getattr(ui,"_image_ocr_attempt",None) is not None

class Picker(QDialog):
    chosen=Signal(str)
    def __init__(self,parent):
        super().__init__(parent);self.setWindowTitle("Jar - \u0432\u044b\u0431\u043e\u0440 \u0438\u0437\u043e\u0431\u0440\u0430\u0436\u0435\u043d\u0438\u044f")
        self.setWindowModality(Qt.WindowModal);self.setAcceptDrops(True);self.resize(490,180)
        lay=QVBoxLayout(self)
        note=QLabel("\u041f\u0435\u0440\u0435\u0442\u0430\u0449\u0438\u0442\u0435 \u043e\u0434\u0438\u043d \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u044b\u0439 PNG/JPEG \u0438\u0437 \u041f\u0440\u043e\u0432\u043e\u0434\u043d\u0438\u043a\u0430 \u0438\u043b\u0438 \u0443\u043a\u0430\u0436\u0438\u0442\u0435 \u043f\u043e\u043b\u043d\u044b\u0439 \u043f\u0443\u0442\u044c. \u041d\u0435 \u0432\u044b\u0431\u0438\u0440\u0430\u0439\u0442\u0435 \u0444\u0430\u0439\u043b\u044b \u0441 \u043f\u0430\u0440\u043e\u043b\u044f\u043c\u0438 \u0438 \u043b\u0438\u0447\u043d\u044b\u043c\u0438 \u0434\u0430\u043d\u043d\u044b\u043c\u0438.")
        note.setWordWrap(True);lay.addWidget(note)
        self.path=QLineEdit();self.path.setMaxLength(1024);self.path.setAcceptDrops(False)
        self.path.setPlaceholderText("C:\\...\\image.png");lay.addWidget(self.path)
        buttons=QHBoxLayout();lay.addLayout(buttons)
        self.proceed=QPushButton("\u041e\u0442\u043a\u0440\u044b\u0442\u044c \u0434\u043b\u044f \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u0430");self.proceed.setEnabled(False)
        close=QPushButton("\u041e\u0442\u043c\u0435\u043d\u0430");close.clicked.connect(self.reject);close.setDefault(True)
        buttons.addWidget(close);buttons.addWidget(self.proceed)
        self.path.textChanged.connect(self._check);self.proceed.clicked.connect(self._choose)
    def _check(self,path):
        try:image._file_kind(path);self.proceed.setEnabled(True)
        except Exception:self.proceed.setEnabled(False)
    def _local_drop(self,event):
        if not event.mimeData().hasUrls():return None
        urls=event.mimeData().urls()
        if len(urls)!=1 or not urls[0].isLocalFile():return None
        path=urls[0].toLocalFile()
        try:image._file_kind(path);return path
        except Exception:return None
    def dragEnterEvent(self,event):
        if self._local_drop(event) is not None:event.acceptProposedAction()
        else:event.ignore()
    def dropEvent(self,event):
        path=self._local_drop(event)
        if path is None:event.ignore();return
        self.path.setText(path);event.acceptProposedAction() # no read until button
    def _choose(self):
        path=self.path.text()
        try:image._file_kind(path)
        except Exception:return
        self.path.setText("");self.chosen.emit(path);self.accept()
    def clear(self):self.path.setText("")

@dataclass(frozen=True)
class _CropTransform:
    target:tuple
    source:tuple
    widget:tuple
    image_id:int
    dpr:float
    physical:tuple
    scale:float
    offset:tuple


def _painted_transform(target,source,widget,image_id,dpr,matrix):
    """Exact axis-aligned painted physical pixel grid, never a screen read.

    Fractional DPI is allowed only when the actual painted target lands on
    integral device-pixel edges. Ambiguous partially painted edge refuses.
    """
    try:
        x,y,w,h=target;sx,sy,dx,dy=matrix.m11(),matrix.m22(),matrix.dx(),matrix.dy()
        if (not all(math.isfinite(v) for v in (sx,sy,dx,dy,dpr)) or not .5<=dpr<=8 or sx!=dpr or sy!=dpr
                or matrix.m12()!=0 or matrix.m21()!=0 or matrix.m13()!=0 or matrix.m23()!=0 or matrix.m33()!=1):return None
        edges=(x*sx+dx,y*sy+dy,(x+w)*sx+dx,(y+h)*sy+dy)
        if not all(math.isfinite(v) and v==int(v) for v in edges):return None
        left,top,right,bottom=map(int,edges)
        if right<=left or bottom<=top:return None
        return _CropTransform(target,source,widget,image_id,dpr,(left,top,right-left,bottom-top),sx,(dx,dy))
    except (RuntimeError,TypeError,ValueError,OverflowError):return None


class CropView(QWidget):
    selected=Signal(tuple)
    def __init__(self,img,parent=None):
        super().__init__(parent);self.img=img;self.start=None;self.rect_px=None;self.setMinimumSize(320,200);self.target=QRect();self._painted=None
    def _layout_target(self):
        if self.img is None:return QRect()
        width=self.width();height=self.height()
        scale=min(width/self.img.width(),height/self.img.height())
        w=max(1,int(self.img.width()*scale));h=max(1,int(self.img.height()*scale))
        return QRect((width-w)//2,(height-h)//2,w,h)
    def _transform(self):
        # Use the exact currently painted target, not inferred screen geometry.
        # A resize awaiting paint cannot authorize a drag on a stale transform.
        if self.img is None or not self.target.isValid() or self.target!=self._layout_target():return None
        p=self._painted
        if (p is None or p.target!=self.target.getRect() or p.source!=(self.img.width(),self.img.height())
                or p.widget!=(self.width(),self.height()) or p.image_id!=id(self.img) or p.dpr!=float(self.devicePixelRatioF())):return None
        return p
    @staticmethod
    def _display_pixel(pos,transform):
        if transform is None:return None
        x,y,w,h=transform.target;left,top,dw,dh=transform.physical;dx,dy=transform.offset
        px,py=pos.x(),pos.y()
        if not (math.isfinite(px) and math.isfinite(py) and x<=px<x+w and y<=py<y+h):return None
        # Use actual device-pixel transform, including fractional logical
        # mouse positions; QPointF.toPoint rounding cannot admit an edge.
        qx,qy=px*transform.scale+dx,py*transform.scale+dy
        if not (left<=qx<left+dw and top<=qy<top+dh):return None
        return math.floor(qx)-left,math.floor(qy)-top
    @staticmethod
    def _source_footprint(first,last,transform):
        # One visible display pixel covers a half-open interval of source
        # pixels. Include only the source pixels contributing to the selected
        # inclusive display rectangle, without a guessed padding/margin.
        _,_,dw,dh=transform.physical;iw,ih=transform.source
        ax,ay=first;bx,by=last
        left=min(ax,bx)*iw//dw;top=min(ay,by)*ih//dh
        right=((max(ax,bx)+1)*iw+dw-1)//dw;bottom=((max(ay,by)+1)*ih+dh-1)//dh
        if not (0<=left<right<=iw and 0<=top<bottom<=ih):return None
        return left,top,right-left,bottom-top
    def paintEvent(self,_):
        if self.img is None:return
        self.target=self._layout_target();self._painted=None
        painter=QPainter(self)
        try:
            painter.fillRect(self.rect(),QColor("#16191f"))
            painter.drawImage(self.target,self.img)
            self._painted=_painted_transform(self.target.getRect(),(self.img.width(),self.img.height()),(self.width(),self.height()),id(self.img),float(self.devicePixelRatioF()),painter.deviceTransform())
            if self.rect_px:
                x,y,rw,rh=self.rect_px;dw,dh=self.target.width(),self.target.height();iw,ih=self.img.width(),self.img.height()
                left=x*dw//iw;top=y*dh//ih;right=((x+rw)*dw+iw-1)//iw;bottom=((y+rh)*dh+ih-1)//ih
                rect=QRect(self.target.x()+left,self.target.y()+top,max(1,right-left),max(1,bottom-top))
                painter.setPen(QPen(QColor("#53d9ff"),2));painter.drawRect(rect)
        finally:painter.end()
    def mousePressEvent(self,event):
        if self.img is None:return
        if event.button()==Qt.LeftButton:
            transform=self._transform();pixel=self._display_pixel(event.position(),transform)
            self.start=(pixel,transform) if pixel is not None else None
            self.rect_px=None;self.selected.emit(());self.update()
    def mouseReleaseEvent(self,event):
        if self.img is None or self.start is None or event.button()!=Qt.LeftButton:return
        first,transform=self.start;self.start=None
        current=self._transform()
        if current!=transform:return
        last=self._display_pixel(event.position(),current)
        if last is None:return
        rect=self._source_footprint(first,last,current)
        if rect is None:return
        self.rect_px=rect;self.selected.emit(rect);self.update()
    def clear(self):self.img=None;self.rect_px=None;self.start=None;self._painted=None;self.update()

class Preview(QDialog):
    consented=Signal(bytes)
    def __init__(self,parent,img,*,language="ru"):
        super().__init__(parent);self.setWindowTitle("Jar - \u0432\u044b\u0434\u0435\u043b\u0438\u0442\u0435 \u0442\u0435\u043a\u0441\u0442")
        self.setWindowModality(Qt.WindowModal);self.resize(680,530);self.png=None
        lay=QVBoxLayout(self);note=QLabel("\u0412\u044b\u0434\u0435\u043b\u0438\u0442\u0435 \u043c\u044b\u0448\u044c\u044e \u043d\u0435\u0431\u043e\u043b\u044c\u0448\u0443\u044e \u043e\u0431\u043b\u0430\u0441\u0442\u044c \u0442\u0435\u043a\u0441\u0442\u0430. \u041d\u0438\u0436\u0435 \u0431\u0443\u0434\u0435\u0442 \u0432\u0438\u0434\u043d\u0430 \u0442\u043e\u0447\u043d\u0430\u044f \u043e\u0431\u043b\u0430\u0441\u0442\u044c \u0434\u043b\u044f \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u043e\u0433\u043e OCR.")
        note.setWordWrap(True);lay.addWidget(note);self.view=CropView(img);lay.addWidget(self.view,1)
        self.exact=QLabel();self.exact.setMinimumSize(256,144);self.exact.setAlignment(Qt.AlignCenter);lay.addWidget(self.exact)
        self.status=QLabel("");lay.addWidget(self.status)
        buttons=QHBoxLayout();lay.addLayout(buttons)
        close=QPushButton("\u041e\u0442\u043c\u0435\u043d\u0430");close.clicked.connect(self.reject);close.setDefault(True)
        self.whole=QPushButton("\u0412\u044b\u0431\u0440\u0430\u0442\u044c \u0432\u0441\u0451");self.whole.setEnabled(img.width()<=image.MAX_CROP[0] and img.height()<=image.MAX_CROP[1])
        self.whole.clicked.connect(self._whole)
        self.go=QPushButton("\u0420\u0430\u0437\u0440\u0435\u0448\u0430\u044e \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u043e\u0435 OCR");self.go.setEnabled(False);self.go.clicked.connect(self._consent)
        if language=="en-US":self.go.setText(self.go.text()+" (English)")
        buttons.addWidget(close);buttons.addWidget(self.whole);buttons.addWidget(self.go)
        self.view.selected.connect(self._select)
    def _whole(self):
        current=self.view.img
        if current is not None:self._select((0,0,current.width(),current.height()))
    def _select(self,rect):
        self.png=None;self.exact.clear();self.go.setEnabled(False)
        if not rect or self.view.img is None:return
        try:
            png,crop=image.crop_packet(self.view.img,rect)
            self.png=png;self.view.rect_px=rect;self.view.update()
            self.exact.setPixmap(QPixmap.fromImage(crop));self.go.setEnabled(True)
            self.status.setText("256 x 144 px")
        except Exception:self.status.setText("\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u043e\u0431\u043b\u0430\u0441\u0442\u044c 24x16 - 1024x576 px.")
    def _consent(self):
        payload=self.png
        if payload is None:return
        self.clear();self.consented.emit(payload);self.accept()
    def clear(self):
        self.png=None;self.exact.clear();self.view.clear();self.go.setEnabled(False)
        # No closure retains the original source QImage.


class ResultDialog(QDialog):
    def __init__(self,parent,text):
        super().__init__(parent);self.setWindowTitle("Jar - \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442 OCR");self.setWindowModality(Qt.WindowModal)
        self.resize(500,280);lay=QVBoxLayout(self)
        self.output=QPlainTextEdit();self.output.setReadOnly(True);self.output.setPlainText(text);lay.addWidget(self.output)
        button=QPushButton("\u0417\u0430\u043a\u0440\u044b\u0442\u044c");button.clicked.connect(self.accept);lay.addWidget(button)
    def clear(self):self.output.setPlainText("")

def _fresh(ui,mode,window,serial,generation):
    # Vision mode itself owns the original task admission. A STOP must not
    # be reinterpreted as a new receipt on a still-visible old mode.
    return (mode is not None and getattr(ui,"_vision_mode",None) is mode
            and getattr(ui,"window",None) is window and mode.active
            and mode.generation==generation and mode.admission==serial
            and task_cancel.current(serial))

def _blocked(ui,mode,owner=None):
    # Every competing owner must remain unchanged through construction and open.
    dialog=getattr(ui,"local_dialog",None)
    active=getattr(ui,"_image_ocr_attempt",None)
    timer=getattr(ui,"_screen_vision_timer",None);abort=getattr(ui,"_screen_vision_abort",None)
    if active is not owner:return True
    if owner is None or not owner.started:
        if timer is not None or abort is not None:return True
    elif timer is not owner.timer or abort is not owner.abort:return True
    return (any(getattr(ui,k,None) is not None for k in ("_external_observation_attempt","_external_anchor_attempt","_external_vision_attempt","_own_navigation_attempt"))
            or getattr(dialog,"busy",False) or getattr(dialog,"running",False)
            or getattr(getattr(dialog,"session",None),"busy",False)
            or bool(getattr(getattr(mode,"hotkey",None),"task",None)))

class Attempt:
    def __init__(self,ui,mode,window,serial,generation,*,language="ru"):
        self.language=language;self.ui=ui;self.mode=mode;self.window=window;self.gen=generation;self.serial=serial
        self.event=threading.Event();self.closed=False;self.started=False;self.phase="pick";self.dialog=None;self.job=None
        self.deadline=time.monotonic()+120
        self.timer=QTimer(window);self.timer.setInterval(80);self.timer.timeout.connect(self.poll)
        self.abort=self.cancel
    def valid(self):
        return (not self.closed and not self.event.is_set()
                and getattr(self.ui,"_image_ocr_attempt",None) is self
                and _fresh(self.ui,self.mode,self.window,self.serial,self.gen)
                and not _blocked(self.ui,self.mode,self))
    def say(self,msg):
        self.ui.say("jarvis",msg,guard=lambda:_fresh(self.ui,self.mode,self.window,self.serial,self.gen))
    def _dialog(self,d):
        if not self.valid():
            d.clear();d.hide();d.deleteLater();self.cancel();return False
        self.dialog=d;d.rejected.connect(lambda:self._dismiss(d))
        if not self.valid():self.cancel();return False
        # No Qt or modal operations under task_cancel's lock. GUI STOP is
        # serialized; a concurrent host STOP inside open is cleared on return.
        d.open()
        if not self.valid():self.cancel();return False
        return True
    def _dismiss(self,d):
        if self.dialog is d:self.cancel()
    def _clear_dialog(self):
        d=self.dialog;self.dialog=None
        if d is not None:
            d.clear();d.hide();d.deleteLater()
    def start(self):
        if not self.valid():self.cancel();return
        self.ui._screen_vision_timer=self.timer;self.ui._screen_vision_abort=self.abort;self.started=True
        if not self.valid():self.cancel();return
        picker=Picker(self.window)
        if not self.valid():picker.clear();picker.hide();picker.deleteLater();self.cancel();return
        picker.chosen.connect(self.chosen)
        if self._dialog(picker) and self.valid():self.timer.start()
        else:self.cancel()
    def _launch(self,factory,payload,**kwargs):
        # A constructor may re-enter or race STOP. The worker is not allowed
        # to touch its payload until this exact UI owner has been rechecked.
        ready=threading.Event()
        try:
            with task_cancel.bind(self.event,self.serial):
                if not self.valid():self.cancel();return
                job=factory(payload,self.event,admission=self.serial,ready=ready,**kwargs)
                if not self.valid():self.cancel();return
                self.job=job;self.mode.working(True)
                if not self.valid():self.cancel();return
        except Exception:self.cancel()
        finally:ready.set()
    def chosen(self,path):
        if not self.valid() or self.phase!="pick":self.cancel();return
        self._clear_dialog()
        if not self.valid():self.cancel();return
        self.phase="decode";self.deadline=time.monotonic()+12
        self._launch(image.ImageJob,path)
    def crop(self,png):
        if not self.valid() or self.phase!="preview":self.cancel();return
        self._clear_dialog()
        if not self.valid():self.cancel();return
        self.phase="ocr";self.deadline=time.monotonic()+12
        self._launch(image.CropJob,png,language=self.language)
    def poll(self):
        if not self.valid() or time.monotonic()>=self.deadline:self.cancel();return
        if self.phase not in ("decode","ocr"):return
        try:
            done,result=self.job.take()
            if not done:return
            self.job=None
            if not self.valid():self.cancel();return
            self.mode.working(False)
            if not self.valid():self.cancel();return
            if self.phase=="decode":
                if result is None:self.say("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043e\u0442\u043a\u0440\u044b\u0442\u044c \u0432\u044b\u0431\u0440\u0430\u043d\u043d\u043e\u0435 \u043b\u043e\u043a\u0430\u043b\u044c\u043d\u043e\u0435 \u0438\u0437\u043e\u0431\u0440\u0430\u0436\u0435\u043d\u0438\u0435.");self.cancel();return
                self.phase="preview";self.deadline=time.monotonic()+120
                d=Preview(self.window,result,language=self.language);d.consented.connect(self.crop);self._dialog(d);return
            if type(result) is not image.OcrResult or result.status!="confirmed":
                self.say("\u0422\u0435\u043a\u0441\u0442 \u043e\u0431\u043b\u0430\u0441\u0442\u0438 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d.");self.cancel();return
            # Never pass actual OCR text to say/history/model/command pipeline.
            self.phase="result";self.deadline=time.monotonic()+120
            d=ResultDialog(self.window,result.text);d.accepted.connect(lambda:self._dismiss(d));self._dialog(d)
        except Exception:self.cancel()
    def cancel(self):
        if self.closed:return
        self.closed=True;self.event.set()
        self.timer.stop();self.timer.deleteLater();self._clear_dialog();self.job=None
        owns=getattr(self.ui,"_image_ocr_attempt",None) is self
        if owns:self.ui._image_ocr_attempt=None
        if getattr(self.ui,"_screen_vision_timer",None) is self.timer:self.ui._screen_vision_timer=None
        if getattr(self.ui,"_screen_vision_abort",None) is self.abort:self.ui._screen_vision_abort=None
        if (owns and getattr(self.ui,"_vision_mode",None) is self.mode
                and self.mode.active and self.mode.generation==self.gen
                and not _blocked(self.ui,self.mode)):self.mode.working(False)

def route(ui,text):
    serial=task_cancel.generation();mode=getattr(ui,"_vision_mode",None)
    generation=getattr(mode,"generation",None);window=getattr(ui,"window",None)
    variant=parse(text)
    if variant is None:return False
    def say(msg):ui.say("jarvis",msg,guard=lambda:task_cancel.current(serial))
    if not mode or not mode.active:
        say("\u0421\u043d\u0430\u0447\u0430\u043b\u0430 \u0432\u043a\u043b\u044e\u0447\u0438\u0442\u0435 \u0440\u0435\u0436\u0438\u043c \u0437\u0440\u0435\u043d\u0438\u044f Jar.");return True
    if not _fresh(ui,mode,window,serial,generation):return True
    if pending(ui) or _blocked(ui,mode):
        say("\u0414\u0440\u0443\u0433\u0430\u044f \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u0443\u0436\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u044f\u0435\u0442\u0441\u044f.");return True
    if not _fresh(ui,mode,window,serial,generation):return True
    a=Attempt(ui,mode,window,serial,generation,language="en-US" if variant=="image_ocr_en" else "ru")
    if (pending(ui) or _blocked(ui,mode) or not _fresh(ui,mode,window,serial,generation)):
        a.cancel();return True
    ui._image_ocr_attempt=a
    try:a.start()
    except Exception:a.cancel()
    return True

