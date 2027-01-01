"""One explicitly selected local image, bounded crop, offline OCR.

No screen/clipboard capture, model, automatic path discovery or persistence.
The only path capability is the exact file returned by a user picker.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import PureWindowsPath
import ctypes,json,math,os,re,stat,struct,threading,time,unicodedata
from . import vision_ocr as ocr,task_cancel

MAX_FILE=8*1024*1024
MAX_DIM=4096
MAX_PIXELS=8_000_000
MAX_CROP=(1024,576)
MAX_TEXT=512
_REDIRECTED_ATTRS=0x400|0x1000|0x40000|0x400000 # reparse/offline/recall-open/recall-data
_load_gate=threading.Lock()

class Refusal(Exception):pass

def _require(ok):
    if not ok:raise Refusal("unavailable")

def _file_kind(path):
    _require(type(path) is str and 4<=len(path)<=1024 and "\x00" not in path)
    p=PureWindowsPath(path)
    _require(p.is_absolute() and re.fullmatch(r"[A-Za-z]:",p.drive) and not any(":" in part or part==".." for part in p.parts[1:]))
    ext=p.suffix.casefold()
    _require(ext in (".png",".jpg",".jpeg"))
    return p,"png" if ext==".png" else "jpeg"

def read_local_selection(path,*,cancelled=None):
    """Strict local fixed/removable drive, no reparse component, one bounded read.

    Explicit user path only. No directory lists or arbitrary path resolution.
    Final handle path and attributes rechecked; no fallback on failure.
    """
    def live():_require(cancelled is None or not cancelled.is_set())
    live();_require(os.name=="nt")
    p,kind=_file_kind(path)
    import msvcrt
    from ctypes import wintypes as W
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    drive=k.GetDriveTypeW;drive.argtypes=[W.LPCWSTR];drive.restype=W.UINT
    _require(drive(p.anchor) in (2,3))
    # Reject junctions, cloud placeholders, symlinks and redirected directories.
    for n in range(1,len(p.parts)+1):
        live();probe=str(PureWindowsPath(*p.parts[:n]))
        s=os.lstat(probe)
        attrs=getattr(s,"st_file_attributes",None)
        _require(type(attrs) is int and not attrs&_REDIRECTED_ATTRS)
        _require(stat.S_ISREG(s.st_mode) if n==len(p.parts) else stat.S_ISDIR(s.st_mode))
    _require(0<s.st_size<=MAX_FILE)
    create=k.CreateFileW
    create.argtypes=[W.LPCWSTR,W.DWORD,W.DWORD,W.LPVOID,W.DWORD,W.DWORD,W.HANDLE];create.restype=W.HANDLE
    close=k.CloseHandle;close.argtypes=[W.HANDLE];close.restype=W.BOOL
    # Read sharing only, no open-file write/delete, final leaf not followed.
    live();handle=create(str(p),0x80000000,1,None,3,0x00200000|0x08000000,None)
    _require(handle and handle!=ctypes.c_void_p(-1).value)
    try:
        final=k.GetFinalPathNameByHandleW
        final.argtypes=[W.HANDLE,W.LPWSTR,W.DWORD,W.DWORD];final.restype=W.DWORD
        buf=ctypes.create_unicode_buffer(32768);n=final(handle,buf,len(buf),0)
        _require(0<n<len(buf) and buf.value.startswith("\\\\?\\") and not buf.value.startswith("\\\\?\\UNC\\"))
        _require(os.path.normcase(buf.value[4:])==os.path.normcase(str(p)))
        file_type=k.GetFileType;file_type.argtypes=[W.HANDLE];file_type.restype=W.DWORD
        _require(file_type(handle)==1)
        fd=msvcrt.open_osfhandle(int(handle),os.O_RDONLY|os.O_BINARY);handle=None
        with os.fdopen(fd,"rb") as f:
            before=os.fstat(f.fileno())
            _require(stat.S_ISREG(before.st_mode) and not getattr(before,"st_file_attributes",_REDIRECTED_ATTRS)&_REDIRECTED_ATTRS and 0<before.st_size<=MAX_FILE)
            # Verify same leaf identity as preflight.
            _require((before.st_dev,before.st_ino)==(s.st_dev,s.st_ino))
            live();data=f.read(MAX_FILE+1);live()
            after=os.fstat(f.fileno())
            _require(len(data)==before.st_size and len(data)<=MAX_FILE and (after.st_size,after.st_mtime_ns,after.st_dev,after.st_ino)==(before.st_size,before.st_mtime_ns,before.st_dev,before.st_ino))
        return data,kind
    finally:
        if handle is not None:close(handle)

def decode_image(data,kind):
    from PySide6.QtCore import QBuffer,QByteArray,QIODevice
    from PySide6.QtGui import QImageReader
    _require(type(data) is bytes and 0<len(data)<=MAX_FILE and kind in ("png","jpeg"))
    _require(data.startswith(b"\x89PNG\r\n\x1a\n") if kind=="png" else data.startswith(b"\xff\xd8\xff"))
    b=QBuffer();b.setData(QByteArray(data));_require(b.open(QIODevice.ReadOnly))
    try:
        reader=QImageReader(b,kind.encode("ascii"))
        reader.setAutoTransform(False)
        size=reader.size();w,h=size.width(),size.height()
        _require(1<=w<=MAX_DIM and 1<=h<=MAX_DIM and w*h<=MAX_PIXELS)
        _require(not reader.supportsAnimation() or reader.imageCount()==1)
        image=reader.read()
        _require(not image.isNull() and (image.width(),image.height())==(w,h))
        return image
    finally:b.close()

def crop_packet(image,rect):
    """User-selected rectangle in source pixels, aspect-preserving letterbox."""
    from PySide6.QtCore import QBuffer,QIODevice,Qt
    from PySide6.QtGui import QImage,QPainter,QColor
    _require(type(rect) is tuple and len(rect)==4 and all(type(x) is int for x in rect))
    x,y,w,h=rect
    _require(0<=x and 0<=y and 24<=w<=MAX_CROP[0] and 16<=h<=MAX_CROP[1] and x+w<=image.width() and y+h<=image.height())
    selected=image.copy(x,y,w,h)
    # Avoid upscaling/downscaling beyond this fixed local OCR transport.
    selected=selected.scaled(256,144,Qt.KeepAspectRatio,Qt.SmoothTransformation)
    result=QImage(256,144,QImage.Format_RGB888);result.fill(QColor("white"))
    painter=QPainter(result)
    try:painter.drawImage((256-selected.width())//2,(144-selected.height())//2,selected)
    finally:painter.end()
    b=QBuffer();_require(b.open(QIODevice.WriteOnly))
    try:_require(result.save(b,"PNG"));png=bytes(b.data())
    finally:b.close()
    _require(24<=len(png)<=ocr.MAX_BYTES)
    ocr.validate_visual(png,"Explicit user-selected local image crop",("S1",))
    return png,result

def _bounded_text(raw):
    _require(type(raw) is bytes and len(raw)<=ocr.MAX_OUTPUT)
    data=json.loads(raw.decode("utf8"),object_pairs_hook=ocr._unique_object,parse_constant=ocr._bad_constant)
    _require(type(data) is dict and set(data)=={"words"} and type(data["words"]) is list and len(data["words"])<=64)
    words=[]
    for item in data["words"]:
        _require(type(item) is dict and set(item)=={"text","x","y","w","h"})
        t=item["text"]
        _require(type(t) is str and 1<=len(t)<=64 and all(not unicodedata.category(ch).startswith("C") and ch not in "\u2028\u2029" for ch in t))
        _require(all(type(item[k]) in (int,float) and math.isfinite(item[k]) for k in ("x","y","w","h")))
        x,y,w,h=(item[k] for k in ("x","y","w","h"))
        _require(x>=0 and y>=0 and w>0 and h>0 and x+w<=256 and y+h<=144)
        words.append(t)
    result=" ".join(words)
    _require(len(result)<=MAX_TEXT)
    return result

@dataclass(frozen=True,repr=False)
class OcrResult:
    status:str
    text:str=""

def read_crop(png,event,*,runner=None,timeout=8.0,language="ru"):
    """Local OCR output is inert text. Never call chat/model/command pipeline."""
    if type(language) is not str or language not in ("ru","en-US"):return OcrResult("invalid")
    if runner is None:
        runner=ocr._run if language=="ru" else lambda png,event,deadline:ocr._run(png,event,deadline,language="en-US")
    if type(timeout) not in (int,float) or not .1<=timeout<=8:return OcrResult("invalid")
    if event.is_set():return OcrResult("cancelled")
    try:
        _require(type(png) is bytes and 24<=len(png)<=ocr.MAX_BYTES and struct.unpack("!II",png[16:24])==(256,144))
        ocr.validate_visual(png,"Explicit user-selected local image crop",("S1",))
    except Exception:return OcrResult("invalid")
    if not ocr._gate.acquire(False):return OcrResult("busy")
    try:
        if ocr._poisoned:return OcrResult("ownership")
        deadline=time.monotonic()+timeout
        if event.is_set():return OcrResult("cancelled")
        status,raw=runner(png,event,deadline)
        if status=="ownership":ocr._poisoned=True;return OcrResult(status)
        if event.is_set():return OcrResult("cancelled")
        if time.monotonic()>=deadline:return OcrResult("timeout")
        if status!="ok":return OcrResult(status if status in ("cancelled","timeout","unavailable") else "unavailable")
        text=_bounded_text(raw)
        if event.is_set():return OcrResult("cancelled")
        return OcrResult("confirmed",text) if text else OcrResult("empty")
    except Exception:return OcrResult("unknown")
    finally:ocr._gate.release()

class ImageJob:
    def __init__(self,path,event,*,admission=None,ready=None):
        self.event=event;self.done=threading.Event();self.value=None
        self.admission=task_cancel.generation() if admission is None else admission
        self.ready=ready
        threading.Thread(target=self._work,args=(path,),daemon=True,name="jar-local-image-preview").start()
    def _work(self,path):
        try:
            with task_cancel.bind(self.event,self.admission):
                if self.event.is_set() or (self.ready is not None and not self.ready.wait(2)):return
                if self.event.is_set() or not task_cancel.current(self.admission):return
                if not _load_gate.acquire(False):return
                try:
                    if self.event.is_set() or not task_cancel.current(self.admission):return
                    data,kind=read_local_selection(path,cancelled=self.event)
                    if not self.event.is_set() and task_cancel.current(self.admission):self.value=decode_image(data,kind)
                    if self.event.is_set() or not task_cancel.current(self.admission):self.value=None
                finally:_load_gate.release()
        except Exception:self.value=None
        finally:self.done.set()
    def take(self):
        if not self.done.is_set():return False,None
        result=self.value if not self.event.is_set() and task_cancel.current(self.admission) else None
        self.value=None
        return True,result

class CropJob:
    def __init__(self,png,event,*,language="ru",admission=None,ready=None):
        self.event=event;self.done=threading.Event();self.value=None
        self.admission=task_cancel.generation() if admission is None else admission
        self.ready=ready
        threading.Thread(target=self._work,args=(png,language),daemon=True,name="jar-user-image-ocr").start()
    def _work(self,png,language):
        try:
            with task_cancel.bind(self.event,self.admission):
                if self.event.is_set() or (self.ready is not None and not self.ready.wait(2)):return
                if self.event.is_set() or not task_cancel.current(self.admission):return
                self.value=read_crop(png,self.event,language=language)
        finally:self.done.set()
    def take(self):
        if not self.done.is_set():return False,None
        result=self.value if not self.event.is_set() and task_cancel.current(self.admission) else OcrResult("cancelled")
        self.value=None
        return True,result

