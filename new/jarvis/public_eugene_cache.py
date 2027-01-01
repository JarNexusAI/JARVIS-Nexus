"""Local, explicit-only Eugene prepared bank; no bundled voice recordings."""
from __future__ import annotations
import hashlib, io, json, os, shutil, tempfile, wave
from pathlib import Path
from . import eugene_assets as fixed, tts_worker

MAX_TOTAL=64*1024*1024
MAX_WAV=fixed.MAX_WAV
MAX_FILES=len(fixed.KNOWN_TEXTS)
PRIORITY=("Готово.","Действие выполнено.","Не получилось выполнить команду.","Будильник выключен.","Напоминание отменено.")

def _digest(data):return hashlib.sha256(data).hexdigest()
def _phrase(text,profile):
    return (type(text) is str and fixed._normal(text)==text and text in fixed.KNOWN_TEXTS
            and type(profile) is dict and profile.get("backend")=="silero" and profile.get("token")==fixed.EUGENE_TOKEN)
def _wav(raw):
    if raw is None or not 44<len(raw)<=MAX_WAV:return False
    try:
        with wave.open(io.BytesIO(raw),"rb") as stream:
            n=stream.getnframes();rate=stream.getframerate();ch=stream.getnchannels()
            if (stream.getsampwidth()!=2 or ch not in (1,2) or not 8000<=rate<=48000
                    or stream.getcomptype()!="NONE" or not 0<n<=rate*20):return False
            data=stream.readframes(n)
            return len(data)==n*ch*2 and any(data)
    except (OSError,EOFError,ValueError,wave.Error):return False

def verified_local_wav(folder,text,profile):
    """Read-only known phrase lookup; no mkdir, no generation, no user text."""
    if not _phrase(text,profile):return None
    try:
        folder=Path(folder)
        if not fixed._safe_dir(folder.parent) or not fixed._safe_dir(folder):return None
        key=_digest(text.encode("utf-8"));path=folder/(key+".wav")
        meta=fixed._bounded_read(folder/(key+".json"),1024)
        raw=fixed._bounded_read(path,MAX_WAV)
        if meta is None or not _wav(raw):return None
        info=json.loads(meta.decode("utf-8"))
        expected={"schema":1,"token":"eugene-v5.6","phraseSha":key,"wavSha":_digest(raw),"bytes":len(raw)}
        return path if info==expected else None
    except (OSError,ValueError,TypeError,UnicodeError):return None

def _size(folder):
    total=0;count=0
    for p in folder.iterdir():
        count+=1
        if count>MAX_FILES*2+128:raise OSError("Prepared voice directory has too many entries")
        if p.suffix==".wav":
            st=p.lstat()
            if fixed._reparse(st):raise OSError("Unexpected prepared voice link")
            total+=st.st_size
    return total

def prepare_bank(folder,profile,synthesize,cancelled):
    """One cancellable local worker for exact application-owned phrases only.

    Existing verified clips survive cancellation. No microphone, network,
    playback, dynamic user text, model download, or automatic retries.
    """
    if not callable(synthesize) or not callable(cancelled) or cancelled() or not _phrase("Готово.",profile):return "cancelled"
    folder=Path(folder)
    if not fixed._safe_dir(folder.parent):return "unavailable"
    folder.mkdir(exist_ok=True)
    if not fixed._safe_dir(folder):return "unavailable"
    total=_size(folder)
    ordered=tuple(dict.fromkeys([*PRIORITY,*sorted(fixed.KNOWN_TEXTS)]))
    for text in ordered:
        if cancelled():return "cancelled"
        if not _phrase(text,profile) or verified_local_wav(folder,text,profile):continue
        if total>=MAX_TOTAL or shutil.disk_usage(folder).free<128*1024*1024:return "partial"
        key=_digest(text.encode("utf-8"));temp=Path(tempfile.mkdtemp(prefix=".prepare-",dir=folder))
        output=temp/"audio.wav";meta=temp/"receipt.json";quarantine=False
        try:
            synthesize(text,output)
            if cancelled():return "cancelled"
            raw=fixed._bounded_read(output,MAX_WAV)
            if not _wav(raw):return "unavailable"
            if total+len(raw)>MAX_TOTAL:return "partial"
            info={"schema":1,"token":"eugene-v5.6","phraseSha":key,"wavSha":_digest(raw),"bytes":len(raw)}
            meta.write_text(json.dumps(info,ensure_ascii=True,separators=(",",":")),encoding="utf-8")
            if cancelled():return "cancelled"
            os.replace(output,folder/(key+".wav"))
            os.replace(meta,folder/(key+".json"))
            total+=len(raw)
        except tts_worker.SpeechProcessUnreaped:
            quarantine=True;raise
        finally:
            # Only this exact controlled temporary directory, never recursive
            # deletion of caller/user cache. An unreaped worker owns its temp.
            if not quarantine:
                for p in (output,meta):
                    try:p.unlink(missing_ok=True)
                    except OSError:pass
                try:temp.rmdir()
                except OSError:pass
    return "ready" if not cancelled() else "cancelled"
