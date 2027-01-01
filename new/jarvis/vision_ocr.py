"""Offline OCR verification for the trusted 256x144 own-Jar navigation packet.

Read both printed, host-verified Cyrillic labels in their exact row rectangles.
The returned opaque ID comes from the immutable host row map (not marker OCR).
Caller must revalidate the original current snapshot; no input/action capability.
Pixel/word data remain transient. A mismatch, timeout or STOP returns no ID.
"""
from __future__ import annotations
from dataclasses import dataclass
import base64
import ctypes
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import threading
import time

from .local_ai import validate_visual
from .qwen_runtime import containment

MAX_BYTES=131072
MAX_OUTPUT=16384
DEFAULT_TIMEOUT=6.0
_CODES=frozenset(("Q7","T2","K4","M1","R5","V3","W6"))
_LABELS=frozenset(("\u0413\u043b\u0430\u0432\u043d\u0430\u044f","\u041d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0438","\u041f\u043b\u0430\u043d\u0438\u0440\u043e\u0432\u0430\u043d\u0438\u0435","\u0421\u0446\u0435\u043d\u0430\u0440\u0438\u0438","\u041a\u043e\u043c\u0430\u043d\u0434\u044b","\u0414\u0438\u0430\u0433\u043d\u043e\u0441\u0442\u0438\u043a\u0430","\u0421\u043f\u0440\u0430\u0432\u043a\u0430"))
# Product-generated labels only; the immutable map order corresponds to these rects.
_RECTS=((68,20,250,68),(68,90,250,138))
_gate=threading.Lock()
_poisoned=False  # fail closed for this process after unconfirmed child cleanup
_PS=r"""
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
[Console]::InputEncoding=[System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.DataWriter,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapPixelFormat,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapAlphaMode,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$asTask=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -like 'IAsyncOperation*' } | Select-Object -First 1
function Await-WinRT($op,[Type]$type) {
  $task=$asTask.MakeGenericMethod($type).Invoke($null,@($op))
  if(-not $task.Wait(4000)){throw 'operation timeout'}
  return $task.Result
}
$b64=[Console]::ReadLine()
if($null -eq $b64 -or $b64.Length -gt 174764){throw 'input limit'}
$bytes=[Convert]::FromBase64String($b64)
if($bytes.Length -gt 131072){throw 'byte limit'}
$stream=[Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
$writer=[Windows.Storage.Streams.DataWriter]::new($stream.GetOutputStreamAt(0))
$writer.WriteBytes($bytes)
$null=Await-WinRT ($writer.StoreAsync()) ([UInt32])
$null=Await-WinRT ($writer.FlushAsync()) ([Boolean])
$null=$writer.DetachStream()
$writer.Dispose()
$stream.Seek(0)
$decoder=Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
if($decoder.PixelWidth -ne 256 -or $decoder.PixelHeight -ne 144){throw 'dimension limit'}
$bitmap=Await-WinRT ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,[Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('ru'))
if($null -eq $engine){throw 'language unavailable'}
$r=Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$words=@()
foreach($line in $r.Lines){foreach($word in $line.Words){
    if($words.Count -ge 64 -or $word.Text.Length -gt 64){throw 'word limit'}
    $rect=$word.BoundingRect
    $words+=@{text=$word.Text;x=$rect.X;y=$rect.Y;w=$rect.Width;h=$rect.Height}
}}
$bitmap.Dispose();$stream.Dispose()
@{words=$words} | ConvertTo-Json -Compress -Depth 5
"""
@dataclass(frozen=True,slots=True)
class OcrReply:
    status: str
    target_id: str|None=None
    evidence: str|None=None
    elapsed_ms: int=0

def _validate(png,rows,wanted):
    if (type(png) is not bytes or len(png)>MAX_BYTES or len(png)<24
            or struct.unpack("!II",png[16:24])!=(256,144)):
        raise ValueError("compact image")
    if type(rows) is not tuple or len(rows)!=2 or any(type(r) is not tuple or len(r)!=2 for r in rows):
        raise ValueError("row map")
    ids=tuple(row[0] for row in rows);labels=tuple(row[1] for row in rows)
    if (any(type(x) is not str or x not in _CODES for x in ids) or len(set(ids))!=2
            or any(type(x) is not str or x not in _LABELS for x in labels) or len(set(labels))!=2
            or type(wanted) is not str or wanted not in labels):
        raise ValueError("row identity")
    validate_visual(png,"Verify two static annotation labels",ids)
    return rows

def _unique_object(pairs):
    d={}
    for k,v in pairs:
        if k in d:raise ValueError("duplicate key")
        d[k]=v
    return d
def _bad_constant(_):
    raise ValueError("nonfinite")

def _select_rows(raw,rows,wanted):
    """No OCR-text normalization, fuzzy matching, inferred marker or weak row match."""
    if not isinstance(raw,bytes) or len(raw)>MAX_OUTPUT:raise ValueError("OCR response")
    data=json.loads(raw.decode("utf8"),object_pairs_hook=_unique_object,parse_constant=_bad_constant)
    if type(data) is not dict or set(data)!={"words"} or type(data["words"]) is not list or len(data["words"])>64:
        raise ValueError("OCR word list")
    found=[[],[]]
    for item in data["words"]:
        if (type(item) is not dict or set(item)!={"text","x","y","w","h"}
                or type(item["text"]) is not str or not 1<=len(item["text"])<=64
                or any(type(item[k]) not in (float,int) or not math.isfinite(item[k]) for k in ("x","y","w","h"))):
            raise ValueError("OCR word")
        x,y,w,h=(item[k] for k in ("x","y","w","h"))
        if x<0 or y<0 or w<=0 or h<=0 or x+w>256 or y+h>144:
            raise ValueError("OCR bounds")
        for i,(left,top,right,bottom) in enumerate(_RECTS):
            intersects=(x<right and x+w>left and y<bottom and y+h>top)
            if not intersects:continue
            if x<left or y<top or x+w>right or y+h>bottom: return None
            found[i].append(item["text"])
    if any(words!=[rows[i][1]] for i,words in enumerate(found)):
        return None
    return next(code for code,label in rows if label==wanted)

def _windows_ps():
    if os.name!="nt":raise OSError("unavailable")
    buf=ctypes.create_unicode_buffer(32768)
    n=ctypes.windll.kernel32.GetSystemDirectoryW(buf,len(buf))
    if not 0<n<len(buf):raise OSError("unavailable")
    exe=Path(buf.value)/"WindowsPowerShell"/"v1.0"/"powershell.exe"
    if not exe.is_file():raise OSError("unavailable")
    return exe

def _run(png,cancelled,deadline,*,language="ru"):
    # Exact allowlist; never interpolate a user-provided tag into PowerShell.
    if type(language) is not str or language not in ("ru","en-US"):
        return "unavailable",None
    script=_PS if language=="ru" else _PS.replace("Language]::new('ru')","Language]::new('en-US')",1)
    exe=_windows_ps()
    env={k:v for k,v in os.environ.items() if k.upper() in ("SYSTEMROOT","WINDIR","TEMP","TMP","NUMBER_OF_PROCESSORS","PROCESSOR_ARCHITECTURE")}
    args=[str(exe),"-NoProfile","-NonInteractive","-EncodedCommand",base64.b64encode(script.encode("utf-16-le")).decode("ascii")]
    proc=None;release=None;io=None;outputs=[];failure=[];status="unavailable";raw=None
    try:
        if cancelled.is_set():return "cancelled",None
        if time.monotonic()>=deadline:return "timeout",None
        proc=subprocess.Popen(args,executable=args[0],cwd=str(exe.parent),env=env,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        release=containment(proc)
        wire=base64.b64encode(png)+b"\n"
        def communicate():
            try: outputs.append(proc.communicate(input=wire))
            except (OSError,ValueError):failure.append(True)
        io=threading.Thread(target=communicate,daemon=True,name="JARVIS-OCR-IO")
        io.start()
        # Supervise even a blocked stdin write/WinRT call; no GUI thread waits here.
        while io.is_alive():
            if cancelled.is_set():status="cancelled";break
            remain=deadline-time.monotonic()
            if remain<=0:status="timeout";break
            io.join(min(.05,remain))
        else:
            if cancelled.is_set():status="cancelled"
            elif time.monotonic()>=deadline:status="timeout"
            elif not failure and outputs and proc.poll()==0 and len(outputs[0][0])<=MAX_OUTPUT:
                status,raw="ok",outputs[0][0]
    except Exception:
        status,raw="unavailable",None
    finally:
        # Kill/reap only this exact owned worker and its job, never by process name.
        if proc is not None and proc.poll() is None:
            try:proc.terminate()
            except OSError:pass
        if release is not None:
            try:release()
            except Exception:status,raw="ownership",None
        if proc is not None:
            try:
                proc.wait(timeout=1)
            except (OSError,subprocess.TimeoutExpired):
                try:
                    if proc.poll() is None:proc.kill()
                    proc.wait(timeout=1)
                except (OSError,subprocess.TimeoutExpired):status,raw="ownership",None
        if io is not None:
            io.join(timeout=1)
            if io.is_alive():status,raw="ownership",None
        if proc is not None and proc.poll() is None:status,raw="ownership",None
    return status,raw

def recognize(png,rows,wanted,cancelled,*,timeout=DEFAULT_TIMEOUT,runner=_run):
    """Blocking worker entry point. Caller owns explicit consent and fresh widget verification."""
    global _poisoned
    started=time.monotonic()
    def result(status,code=None):
        return OcrReply(status,code,"ocr_verified_label_row" if code is not None else None,round((time.monotonic()-started)*1000))
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not .1<=timeout<=8.0:
        return result("invalid_input")
    if cancelled.is_set():return result("cancelled")
    try:rows=_validate(png,rows,wanted)
    except (ValueError,TypeError,struct.error):return result("invalid_input")
    if not _gate.acquire(blocking=False):return result("busy")
    try:
        if _poisoned:return result("ownership")
        try:status,raw=runner(png,cancelled,started+timeout)
        except Exception:return result("unavailable")
        if status=="ownership":
            _poisoned=True
            return result(status)
        if cancelled.is_set():return result("cancelled")
        if status!="ok":
            return result(status if status in ("cancelled","timeout","unavailable") else "unavailable")
        if time.monotonic()>=started+timeout:return result("timeout")
        try:code=_select_rows(raw,rows,wanted)
        except (ValueError,TypeError,UnicodeError,RecursionError,OverflowError):return result("unknown")
        if cancelled.is_set():return result("cancelled")
        return result("ok",code) if code else result("unknown")
    finally:_gate.release()

class OcrJob:
    """Asynchronous one-shot handle; no answer until exact child cleanup completes."""
    def __init__(self,png,rows,wanted,*,timeout=DEFAULT_TIMEOUT):
        self._cancel=threading.Event();self._done=threading.Event();self._reply=None
        self._thread=threading.Thread(target=self._work,args=(png,rows,wanted,timeout),daemon=True,name="JARVIS-OCR")
        self._thread.start()
    def _work(self,png,rows,wanted,timeout):
        try:self._reply=recognize(png,rows,wanted,self._cancel,timeout=timeout)
        except Exception:self._reply=OcrReply("unavailable")
        finally:self._done.set()
    def cancel(self):
        self._cancel.set()
    def poll(self):
        if not self._done.is_set():return None
        if self._cancel.is_set() and self._reply.status!="ownership":
            return OcrReply("cancelled",elapsed_ms=self._reply.elapsed_ms)
        return self._reply
    def wait(self,seconds):
        return self._done.wait(seconds)

