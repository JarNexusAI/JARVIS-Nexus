"""Opt-in external text-only AI. No model output can enter command execution.

Only an explicit current question and fixed system text leave the machine.
Credentials are provider-bound, current-user DPAPI ciphertext; no plaintext
settings, logs, environment variables, redirects, proxies or retries.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import tempfile
import threading
import time
from types import MappingProxyType

PROVIDERS=MappingProxyType({
    "openai":("api.openai.com","/v1","max_completion_tokens"),
    "openrouter":("openrouter.ai","/api/v1","max_tokens"),
    "deepseek":("api.deepseek.com","","max_tokens"),
})
ERROR_CODES=frozenset(("disabled","missing","auth","rate_limit","timeout","unavailable",
                       "invalid_response","invalid_input","cancelled","busy"))
MODEL_RE=re.compile(r"[A-Za-z0-9._:-]+(?:/[A-Za-z0-9._:-]+){0,4}\Z")
_REVISION_RE=re.compile(r"[0-9a-f]{64}\Z")
_SECRET_RE=re.compile(r"(?i)(?:\bsk-[a-z0-9_-]{12,}|\bbearer\s+[a-z0-9._~-]{12,}|\b(?:api[_ -]?key|пароль|токен)\s*[:=]\s*\S+)")
SYSTEM_TEXT=("Отвечай по-русски, кратко и честно. Ты не управляешь компьютером и не выполняешь "
             "действия. Не утверждай, что что-либо выполнено или проверено. Если не знаешь, скажи об этом.")
MAX_CONFIG=65_536
MAX_CIPHER=8192
MAX_KEY=512
MAX_QUESTION=4000
MAX_QUESTION_BYTES=16_000
MAX_MODELS=1000
MAX_MODEL_BYTES=4*1024*1024
MAX_RESPONSE_BYTES=256*1024
MAX_OUTPUT_CHARS=8192
MAX_TOKENS=512
LIST_TIMEOUT=20.0
COMPLETE_TIMEOUT=30.0
_LOCK=threading.RLock()
_REQUEST=threading.Lock()

class APIError(RuntimeError):
    """Only a fixed code is ever observable, never provider body/key/exception."""
    def __init__(self,code):
        self.code=code if type(code) is str and code in ERROR_CODES else "unavailable"
        super().__init__(self.code)


def _provider(value):
    return type(value) is str and value in PROVIDERS


def _model(value,allow_empty=False):
    return type(value) is str and ((allow_empty and value=="") or
           (1<=len(value)<=160 and MODEL_RE.fullmatch(value) is not None and not _SECRET_RE.search(value)))


def _key(value):
    return type(value) is str and 8<=len(value)<=MAX_KEY and all(33<=ord(c)<=126 for c in value)


def _settings_path():
    from .paths import data_path
    return Path(data_path("api_ai.json"))


def _default():
    return {"version":1,"revision":"","mode":"local","provider":"openai","model":"","keys":{}}


def _pairs(items):
    out={}
    for k,v in items:
        if k in out:raise ValueError("duplicate")
        out[k]=v
    return out


def _invalid_constant(_):
    raise ValueError("invalid number")


def _decode(raw):
    return json.loads(raw.decode("utf-8"),object_pairs_hook=_pairs,parse_constant=_invalid_constant)


def _reparse(st):
    return bool(getattr(st,"st_file_attributes",0)&0x400) or stat.S_ISLNK(st.st_mode)


def _cipher(encoded):
    if type(encoded) is not str or not 1<=len(encoded)<=((MAX_CIPHER+2)//3)*4:
        raise ValueError("cipher")
    raw=base64.b64decode(encoded.encode("ascii"),validate=True)
    if not 1<=len(raw)<=MAX_CIPHER:raise ValueError("cipher")
    return raw


def _validate_state(data):
    if (type(data) is not dict or set(data)!={"version","revision","mode","provider","model","keys"}
            or type(data["version"]) is not int or data["version"]!=1
            or type(data["revision"]) is not str or re.fullmatch(r"[0-9a-f]{32}",data["revision"]) is None
            or type(data["mode"]) is not str or data["mode"] not in ("local","api")
            or not _provider(data["provider"]) or not _model(data["model"],allow_empty=True)
            or type(data["keys"]) is not dict or any(not _provider(k) for k in data["keys"])):
        raise ValueError("schema")
    if data["mode"]=="api" and (not data["model"] or data["provider"] not in data["keys"]):
        raise ValueError("incomplete")
    for value in data["keys"].values():_cipher(value)
    return data


def _load():
    # Strict bounded file parsing; malformed/reparse files are never overwritten.
    try:
        path=_settings_path()
        if path.parent.exists() and _reparse(path.parent.lstat()):raise ValueError("reparse")
        try:st=path.lstat()
        except FileNotFoundError:return _default(),None
        if _reparse(st) or not stat.S_ISREG(st.st_mode) or st.st_size>MAX_CONFIG:raise ValueError("file")
        with path.open("rb") as stream:
            actual=os.fstat(stream.fileno())
            if _reparse(actual) or not stat.S_ISREG(actual.st_mode):raise ValueError("file")
            raw=stream.read(MAX_CONFIG+1)
        if not 1<=len(raw)<=MAX_CONFIG:raise ValueError("size")
        return _validate_state(_decode(raw)),raw
    except (OSError,ValueError,TypeError,UnicodeError,RecursionError):
        raise APIError("unavailable") from None


def _revision(raw):
    return hashlib.sha256(b"JARVIS-api-config-v1\x00"+(raw if raw is not None else b"<absent>")).hexdigest()


def request_revision():
    """Opaque storage revision, not a key; for queued-turn cancellation."""
    with _LOCK:
        _,raw=_load()
        return _revision(raw)


def _save(data,expected):
    tmp=None
    fd=None
    try:
        data=_validate_state(data)
        path=_settings_path()
        _,current=_load()
        if current!=expected:raise APIError("cancelled")
        raw=(json.dumps(data,ensure_ascii=True,sort_keys=True,separators=(",",":"))+"\n").encode("utf-8")
        if len(raw)>MAX_CONFIG:raise ValueError("size")
        fd,name=tempfile.mkstemp(prefix=".api-ai-",suffix=".tmp",dir=path.parent)
        tmp=Path(name)
        with os.fdopen(fd,"wb") as stream:
            fd=None
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        # Do not overwrite a changed or untrusted file after staging.
        _,current=_load()
        if current!=expected:raise APIError("cancelled")
        os.replace(tmp,path)
        tmp=None
    except APIError:raise
    except (OSError,ValueError,TypeError,UnicodeError):
        raise APIError("unavailable") from None
    finally:
        if fd is not None:
            try:os.close(fd)
            except OSError:pass
        if tmp is not None:
            try:tmp.unlink()
            except OSError:pass


def _dpapi(raw,provider,protect):
    """Current Windows user only, with distinct per-provider optional entropy.

    The transient native input/output buffers are zeroed when possible.
    Python strings/bytes cannot be guaranteed erased from process memory.
    """
    if os.name!="nt" or not _provider(provider) or type(raw) is not bytes or not raw:
        raise APIError("unavailable")
    import ctypes
    from ctypes import wintypes
    PTR=ctypes.POINTER(ctypes.c_ubyte)
    class BLOB(ctypes.Structure):
        _fields_=[("cbData",wintypes.DWORD),("pbData",PTR)]
    def blob(data):
        buf=(ctypes.c_ubyte*len(data)).from_buffer_copy(data)
        return buf,BLOB(len(data),ctypes.cast(buf,PTR))
    source=None
    entropy=None
    result=BLOB()
    local_free=None
    try:
        source,in_blob=blob(raw)
        entropy,entropy_blob=blob(("JARVIS/api-key/v1/"+provider).encode("ascii"))
        crypt=ctypes.WinDLL("crypt32.dll",use_last_error=True,winmode=0x00000800)
        kernel=ctypes.WinDLL("kernel32.dll",use_last_error=True,winmode=0x00000800)
        local_free=kernel.LocalFree
        local_free.argtypes=[ctypes.c_void_p];local_free.restype=ctypes.c_void_p
        flags=1  # CRYPTPROTECT_UI_FORBIDDEN; never CRYPTPROTECT_LOCAL_MACHINE.
        if protect:
            fn=crypt.CryptProtectData
            fn.argtypes=[ctypes.POINTER(BLOB),wintypes.LPCWSTR,ctypes.POINTER(BLOB),
                         ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(BLOB)]
        else:
            fn=crypt.CryptUnprotectData
            fn.argtypes=[ctypes.POINTER(BLOB),ctypes.c_void_p,ctypes.POINTER(BLOB),
                         ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(BLOB)]
        fn.restype=wintypes.BOOL
        ok=fn(ctypes.byref(in_blob),None,ctypes.byref(entropy_blob),None,None,flags,ctypes.byref(result))
        limit=MAX_CIPHER if protect else MAX_KEY
        if not ok or not result.pbData or not 1<=result.cbData<=limit:
            raise APIError("unavailable")
        return ctypes.string_at(result.pbData,result.cbData)
    except APIError:raise
    except (OSError,ValueError,TypeError,AttributeError):
        raise APIError("unavailable") from None
    finally:
        if source is not None:ctypes.memset(source,0,ctypes.sizeof(source))
        if entropy is not None:ctypes.memset(entropy,0,ctypes.sizeof(entropy))
        if result.pbData and local_free is not None:
            # DPAPI owns this allocation. Do not trust an unexpectedly huge cbData.
            if 0<result.cbData<=MAX_CIPHER:ctypes.memset(result.pbData,0,result.cbData)
            local_free(ctypes.cast(result.pbData,ctypes.c_void_p))


def _encrypt(key,provider):
    try:
        raw=_dpapi(key.encode("ascii"),provider,True)
        if type(raw) is not bytes or not 1<=len(raw)<=MAX_CIPHER:raise ValueError("cipher")
        return base64.b64encode(raw).decode("ascii")
    except APIError:raise
    except (ValueError,TypeError,UnicodeError):
        raise APIError("unavailable") from None


def _decrypt(data,provider):
    encoded=data["keys"].get(provider)
    if encoded is None:raise APIError("missing")
    try:
        value=_dpapi(_cipher(encoded),provider,False).decode("ascii")
        if not _key(value):raise ValueError("key")
        return value
    except APIError:raise
    except (ValueError,TypeError,UnicodeError,AttributeError):
        raise APIError("unavailable") from None


def _public(data):
    try:
        _decrypt(data,data["provider"])
        has=True
    except APIError:
        has=False
    # Preserve the user's selected mode even if DPAPI decryption fails.
    # An invalid API key must disable/error, never silently use local Qwen.
    # Only explicit configure/clear may switch a valid config to local.
    return {"mode":data["mode"],"provider":data["provider"],"model":data["model"],"has_key":has}


def get_settings():
    """No key/plaintext or ciphertext is returned; invalid config fails local."""
    with _LOCK:
        try:data,_=_load()
        except APIError:data=_default()
        return _public(data)


def session_snapshot():
    """Fresh coherent public metadata/revision for session admission only.

    Read validated bytes once, derive public values from those bytes, then
    reread and compare exact bytes after public metadata (including DPAPI).
    No cache, key/ciphertext return, network, mutation, or invalid fallback.
    """
    with _LOCK:
        data,raw=_load()
        public=_public(data)
        _,current=_load()
        if current!=raw:raise APIError("cancelled")
        return public,_revision(raw)


def configure(mode,provider,model,key=None,clear_key=False):
    """Blank key is invalid; None keeps existing. Clear selects local if necessary.

    A local-mode save may store a key with no model yet, for explicit model-list
    loading. No network request is made by configuration.
    """
    if (type(mode) is not str or mode not in ("local","api") or not _provider(provider)
            or not _model(model,allow_empty=True) or type(clear_key) is not bool
            or (key is not None and not _key(key)) or (key is not None and (clear_key or key in model))):
        raise APIError("invalid_input")
    with _LOCK:
        old,expected=_load()
        keys=dict(old["keys"])
        if clear_key:
            keys.pop(provider,None)
            mode="local"
        elif key is not None:
            keys[provider]=_encrypt(key,provider)
        data={"version":1,"revision":old["revision"],"mode":mode,"provider":provider,"model":model,"keys":keys}
        # A key pasted accidentally into the model field must not be persisted as text.
        if model and provider in keys:
            try:stored_key=_decrypt(data,provider)
            except APIError:
                if mode=="api":raise
                stored_key=None
            if stored_key is not None and stored_key in model:raise APIError("invalid_input")
        if mode=="api":
            if not model or provider not in keys:raise APIError("missing")
            # A valid-looking ciphertext from another provider/user never enables API.
            _decrypt(data,provider)
        if data!=old:
            # Every actual settings change gets a new non-secret nonce, so
            # switching away and back cannot revive a queued old revision.
            data["revision"]=secrets.token_hex(16)
            _save(data,expected)
        return _public(data)


def _cancelled(cancel):
    if cancel is None:return False
    try:
        fn=getattr(cancel,"is_set",None)
        if callable(fn):return bool(fn())
        if callable(cancel):return bool(cancel())
    except Exception:
        raise APIError("cancelled") from None
    raise APIError("invalid_input")


def _check_cancel(cancel):
    if _cancelled(cancel):raise APIError("cancelled")


def _ensure_current(raw,cancel):
    _check_cancel(cancel)
    with _LOCK:
        try:_,current=_load()
        except APIError:raise APIError("cancelled") from None
        if current!=raw:raise APIError("cancelled")
    _check_cancel(cancel)


def _expected(raw,expected_revision):
    if expected_revision is None:return
    if type(expected_revision) is not str or not _REVISION_RE.fullmatch(expected_revision):
        raise APIError("invalid_input")
    if _revision(raw)!=expected_revision:raise APIError("cancelled")


def _status(code):
    if code in (401,403):return "auth"
    if code==429:return "rate_limit"
    if code in (408,504):return "timeout"
    if code in (400,404,422):return "invalid_input"
    return "unavailable"


def _deadline(end):
    left=end-time.monotonic()
    if left<=0:raise APIError("timeout")
    return left


def _socket_deadline(conn,end):
    remaining=_deadline(end)
    sock=getattr(conn,"sock",None)
    if sock is not None:sock.settimeout(remaining)


def _http(provider,route,key,payload,raw,cancel):
    # http.client has no proxy discovery or redirects; only fixed TLS hosts.
    if not _provider(provider) or route not in ("models","complete") or not _key(key):
        raise APIError("invalid_input")
    host,prefix,_=PROVIDERS[provider]
    body=None
    if route=="complete":
        try:body=json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode("utf-8")
        except (ValueError,TypeError,UnicodeError):raise APIError("invalid_input") from None
    timeout=LIST_TIMEOUT if route=="models" else COMPLETE_TIMEOUT
    cap=MAX_MODEL_BYTES if route=="models" else MAX_RESPONSE_BYTES
    deadline=time.monotonic()+timeout
    conn=None
    response=None
    try:
        _ensure_current(raw,cancel)
        # Explicit verified TLS context: unlike create_default_context(), this
        # does not honor an SSLKEYLOGFILE environment variable. Never log
        # authorization headers via inherited HTTPConnection debuglevel.
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_default_certs(ssl.Purpose.SERVER_AUTH)
        context.minimum_version=ssl.TLSVersion.TLSv1_2
        conn=http.client.HTTPSConnection(host,443,timeout=_deadline(deadline),context=context)
        conn.set_debuglevel(0)
        conn.connect()
        _ensure_current(raw,cancel)
        _socket_deadline(conn,deadline)
        headers={"Authorization":"Bearer "+key,"Accept":"application/json","Accept-Encoding":"identity",
                 "User-Agent":"JARVIS"}
        if route=="complete":headers["Content-Type"]="application/json"
        path=prefix+("/models" if route=="models" else "/chat/completions")
        # Exactly one request, no automatic retry even on uncertain outcome.
        _ensure_current(raw,cancel)
        conn.request("GET" if route=="models" else "POST",path,body=body,headers=headers)
        _check_cancel(cancel)
        _socket_deadline(conn,deadline)
        response=conn.getresponse()
        _check_cancel(cancel)
        code=response.status
        if type(code) is not int or code!=200:raise APIError(_status(code))
        ctype=response.getheader("Content-Type")
        if type(ctype) is not str:raise APIError("invalid_response")
        media=ctype.split(";",1)[0].strip().lower()
        if media!="application/json" and not (media.startswith("application/") and media.endswith("+json")):
            raise APIError("invalid_response")
        encoding=response.getheader("Content-Encoding")
        if encoding not in (None,"","identity"):raise APIError("invalid_response")
        length=response.getheader("Content-Length")
        if length is not None:
            if type(length) is not str or not length.isascii() or not length.isdecimal() or len(length)>10:
                raise APIError("invalid_response")
            if int(length)>cap:raise APIError("invalid_response")
        chunks=[]
        total=0
        while True:
            _check_cancel(cancel)
            _socket_deadline(conn,deadline)
            part=response.read1(min(65_536,cap-total+1))
            if type(part) is not bytes:raise APIError("invalid_response")
            if not part:break
            total+=len(part)
            if total>cap:raise APIError("invalid_response")
            chunks.append(part)
        _deadline(deadline)
        if length is not None and total!=int(length):raise APIError("invalid_response")
        _ensure_current(raw,cancel)
        try:return _decode(b"".join(chunks))
        except (ValueError,TypeError,UnicodeError,RecursionError):
            raise APIError("invalid_response") from None
    except APIError:raise
    except (socket.timeout,TimeoutError):raise APIError("timeout") from None
    except (OSError,http.client.HTTPException,ssl.SSLError):raise APIError("unavailable") from None
    except (ValueError,TypeError,AttributeError):raise APIError("invalid_response") from None
    finally:
        if response is not None:
            try:response.close()
            except Exception:pass
        if conn is not None:
            try:conn.close()
            except Exception:pass


def _model_ids(data,key):
    if type(data) is not dict or type(data.get("data")) is not list:
        raise APIError("invalid_response")
    ids=[]
    seen=set()
    for row in data["data"]:
        if type(row) is not dict:continue
        value=row.get("id")
        if not _model(value) or key in value or value in seen:continue
        seen.add(value);ids.append(value)
        if len(ids)>=MAX_MODELS:break
    if not ids:raise APIError("invalid_response")
    return ids


def list_models(provider,*,cancel=None,expected_revision=None):
    """Explicit user-triggered list using exactly that provider's saved key."""
    if not _provider(provider):raise APIError("invalid_input")
    _check_cancel(cancel)
    if not _REQUEST.acquire(blocking=False):raise APIError("busy")
    try:
        with _LOCK:
            data,raw=_load()
            _expected(raw,expected_revision)
            key=_decrypt(data,provider)
        result=_http(provider,"models",key,None,raw,cancel)
        _ensure_current(raw,cancel)
        return _model_ids(result,key)
    finally:_REQUEST.release()


def _question(value):
    if type(value) is not str or not 1<=len(value)<=MAX_QUESTION or not value.strip():
        raise APIError("invalid_input")
    if any((ord(c)<32 and c not in "\n\t") or 127<=ord(c)<160 or 0xd800<=ord(c)<=0xdfff for c in value):
        raise APIError("invalid_input")
    if len(value.encode("utf-8"))>MAX_QUESTION_BYTES or _SECRET_RE.search(value):
        raise APIError("invalid_input")
    return value


def _text_reply(data,key):
    if type(data) is not dict or type(data.get("choices")) is not list or len(data["choices"])!=1:
        raise APIError("invalid_response")
    row=data["choices"][0]
    if type(row) is not dict or row.get("finish_reason") not in ("stop","length"):raise APIError("invalid_response")
    msg=row.get("message")
    if (type(msg) is not dict or msg.get("role")!="assistant" or msg.get("tool_calls")
            or msg.get("function_call") is not None):raise APIError("invalid_response")
    value=msg.get("content")
    if (type(value) is not str or not 1<=len(value)<=MAX_OUTPUT_CHARS or not value.strip()
            or key in value or _SECRET_RE.search(value) or any((ord(c)<32 and c not in "\n\t") or 127<=ord(c)<160 or 0xd800<=ord(c)<=0xdfff for c in value)):
        raise APIError("invalid_response")
    return value.strip()


def complete(question,*,cancel=None,expected_revision=None):
    """One explicit text question, no model tools/history/commands, no fallback."""
    question=_question(question)
    _check_cancel(cancel)
    if not _REQUEST.acquire(blocking=False):raise APIError("busy")
    try:
        with _LOCK:
            data,raw=_load()
            _expected(raw,expected_revision)
            if data["mode"]!="api":raise APIError("disabled")
            provider,model=data["provider"],data["model"]
            if not _provider(provider) or not _model(model):raise APIError("missing")
            key=_decrypt(data,provider)
            if key in question:raise APIError("invalid_input")
        payload={"model":model,"messages":[{"role":"system","content":SYSTEM_TEXT},
                                            {"role":"user","content":question}],
                 "stream":False,PROVIDERS[provider][2]:MAX_TOKENS}
        if provider=="openai":payload["store"]=False
        result=_http(provider,"complete",key,payload,raw,cancel)
        _ensure_current(raw,cancel)
        return _text_reply(result,key)
    finally:_REQUEST.release()
