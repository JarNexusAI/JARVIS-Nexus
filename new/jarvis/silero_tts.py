"""Explicit local Silero SAPI integration. No install, network or implicit fallback."""
import base64
from pathlib import Path
import subprocess
import wave
from . import tts_worker

RELEASE_URL = "https://github.com/snakers4/silero-models/releases/tag/v5.6"
PREF_KEY = "tts_profile"
DEFAULT = {"backend": "silero", "token": ""}
LICENSE_URL = "https://github.com/snakers4/silero-models/blob/v5.6/LICENSE"
NOTICE = "Silero: выбранный голос недоступен. Проверьте установленный Silero TTS в настройках."
_silero_worker = tts_worker.SpeechWorker(idle_seconds=120., timeout=90., startup_timeout=12.)
import atexit
atexit.register(_silero_worker.close)

class Unavailable(RuntimeError):
    pass

def profile(value):
    if isinstance(value, dict) and value.get("backend") == "silero":
        # Preserve explicit intent even when settings were corrupted: never
        # silently revert to system speech.
        token = value.get("token")
        from .eugene_assets import EUGENE_TOKEN
        return {"backend":"silero", "token": token if token==EUGENE_TOKEN else ""}
    return dict(DEFAULT)

def installed(root, *, run=subprocess.run):
    helper = Path(root) / "SileroSpeech.exe"
    if not helper.is_file():
        raise Unavailable(NOTICE)
    try:
        result=run([str(helper),"--list"],capture_output=True,timeout=12,check=True,
                   creationflags=0x08000000)
        if len(result.stdout)>16384:
            raise ValueError
        voices=[]
        for line in result.stdout.decode("ascii").splitlines():
            token,name=(base64.b64decode(v,validate=True).decode("utf8") for v in line.split("\t"))
            if not token or len(token)>512 or not name or len(name)>100:
                raise ValueError
            if any(t==token or n==name for t,n in voices):
                raise ValueError
            voices.append((token,name))
        return voices
    except (OSError,ValueError,UnicodeError,subprocess.SubprocessError) as exc:
        raise Unavailable(NOTICE) from exc

def synthesize(root,text,path,token,validate,cancel_event=None):
    tts_worker.check_cancel(cancel_event)
    helper=Path(root)/"SileroSpeech.exe"
    if not token or not helper.is_file():
        raise Unavailable(NOTICE)
    # Native helper validates exact installed SAPI token + registered Silero
    # engine before every request. Failure never tries Windows/default voice.
    def pcm16(path):
        if not validate(path): return False
        try:
            with wave.open(str(path),"rb") as wav:
                return wav.getsampwidth()==2 and wav.getnchannels() in (1,2) and 8000<=wav.getframerate()<=48000
        except (OSError,ValueError,EOFError,wave.Error): return False
    if not _silero_worker.synthesize(helper,text,path,pcm16,cancel_event,voice_token=token):
        raise Unavailable(NOTICE)
    tts_worker.check_cancel(cancel_event)

