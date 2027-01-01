"""Strict per-user SPN preferred audio; no default, no URLs/history/auto-learning."""
from __future__ import annotations
import json,os,re,tempfile
from .paths import data_path
from . import task_cancel

_FILE="spn_audio_preference.json"
_PROVIDER="cdnvideohub"
_LABEL=re.compile(r"[a-z\u0430-\u044f0-9][a-z\u0430-\u044f0-9 -]{0,63}\Z")

def valid_label(label):
    return type(label) is str and bool(_LABEL.fullmatch(label)) and label==" ".join(label.split()) and not label.endswith("-")

def load():
    try:
        file=data_path(_FILE)
        if not file.is_file() or file.stat().st_size>512:return None
        with file.open("rb") as stream:raw=stream.read(513)
        if len(raw)>512:return None
        record=json.loads(raw.decode("utf8"))
        if (type(record) is not dict or set(record)!={"schema","provider","label"}
                or type(record["schema"]) is not int or record["schema"]!=1 or record["provider"]!=_PROVIDER):return None
        label=record["label"]
        return label if valid_label(label) else None
    except (OSError,ValueError,UnicodeError,TypeError):return None

def write(label,*,generation,stopped):
    """Label must come from verified receipt; None is an explicit reset.

    The private host supplies a current bound owner and fresh STOP/peer guard.
    Writes are atomic; only a committed mutation counts as saved.
    """
    if (label is not None and not valid_label(label)) or not callable(stopped):return "invalid"
    temporary=None
    try:
        if not task_cancel.owned(generation) or stopped():return "cancelled"
        file=data_path(_FILE)
        raw=json.dumps({"schema":1,"provider":_PROVIDER,"label":label},ensure_ascii=True,separators=(",",":")).encode("utf8")
        with tempfile.NamedTemporaryFile(mode="wb",prefix=".spn-audio-",suffix=".tmp",dir=file.parent,delete=False) as stream:
            temporary=stream.name;stream.write(raw);stream.flush();os.fsync(stream.fileno())
        if stopped() or not task_cancel.owned(generation):return "cancelled"
        if not task_cancel.commit_owned(generation,lambda:os.replace(temporary,file)):return "cancelled"
        temporary=None
        return "stored"
    except (OSError,ValueError,TypeError,RuntimeError):return "unavailable"
    finally:
        if temporary is not None:
            try:os.unlink(temporary)
            except OSError:pass
