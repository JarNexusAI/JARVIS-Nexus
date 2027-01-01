"""Explicit local name-only lookup. No walk, contents, paths from speech or actions."""
import ctypes as C
import os
import re
import stat
import struct
import time
import uuid
from pathlib import Path

from . import task_cancel
from .privacy_metadata import private_response

FOLDERS = {
    "в загрузках": ("Downloads", "374DE290-123F-4565-9164-39C4925E467B"),
    "в документах": ("Documents", "FDD39AD0-238F-46AF-ADB4-6C85480369C7"),
    "на рабочем столе": ("Desktop", "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"),
}
SCOPE = re.compile(r"(?<!\S)(?:в загрузках|в документах|на рабочем столе)(?!\S)")
# Model-addressed phrases are privacy-sensitive but never literal authorization.
MODEL_PREFIX = re.compile('^(?:/ai|/ии|ии|qwen|спроси нейросеть)(?=$|[ ,:])[, :]*',re.I)
MAX_ENTRIES, MAX_RESULTS = 4096, 12
STOPPED = "Поиск остановлен."
INVALID = "Укажите одно имя и одну папку. Например, «найди файл отчёт в загрузках»."


def request(text):
    t = " ".join(text.lower().replace("ё", "е").split()).strip(" .!?,")
    if not t.startswith("найди файл "):
        return None
    body = t[11:]
    hits = list(SCOPE.finditer(body))
    if not hits:
        # A known scope written with adjacent punctuation is malformed rather
        # than authority for the old broad helper or a fuzzy action.
        return () if any(re.search(r"(?<!\w)"+re.escape(scope)+r"(?!\w)",body) for scope in FOLDERS) else None
    if len(hits) != 1 or not text.isprintable() or len(text)>240:
        return ()
    hit = hits[0]
    if hit.start() and hit.end()!=len(body):
        return ()
    query = (body[:hit.start()] + body[hit.end():]).strip()
    if (not re.fullmatch(r"[а-яa-z0-9_][а-яa-z0-9_ .()\-]{0,159}", query)
            or ".." in query or re.search(r"\b(?:или|и|затем|потом|в|на|открой|запусти|удали)\b", query)):
        return ()
    return hit.group(), query


def private_request(text):
    """Exact scoped shape, including malformed and explicit model-addressed text."""
    if not isinstance(text,str):return False
    if request(text) is not None:return True
    prefix=MODEL_PREFIX.match(text.strip())
    return bool(prefix and request(text.strip()[prefix.end():].strip()) is not None)


def route_request(text):
    # Only a scoped request at the head or an explicit model/filler prefix.
    # An ordinary reminder may QUOTE these words: privacy-only detection below
    # must never replace its raw text or consume its legitimate native route.
    if not isinstance(text,str):return False
    if private_request(text):return True
    body=text.strip()
    proposal=re.fullmatch(r"(?:план\s+qwen|составь\s+план\s+(?:через\s+)?qwen)\s*:\s*(.*)",body,re.I)
    if proposal:return request(proposal.group(1)) is not None
    filler=re.match(r"^(?:(?:пожалуйста|ну-ка|давай|будь добр|будь добра)[, ]+)+",body,re.I)
    return bool(filler and request(body[filler.end():]) is not None)


def private_history(text):
    # In-memory current identity; no access to profile/config files. Keep
    # privacy detection exact so unrelated quoted reminder text is preserved.
    if not isinstance(text,str):return False
    if route_request(text):return True
    from . import assistant_name
    raw=assistant_name.current.strip(text)
    return raw!=text and route_request(raw)

def _known(guid):
    # KF_FLAG_DONT_VERIFY. Never ask the shell to create or validate a folder.
    ptr = C.c_void_p()
    key = C.create_string_buffer(uuid.UUID(guid).bytes_le)
    try:
        if C.windll.shell32.SHGetKnownFolderPath(key, 0x4000, None, C.byref(ptr)) or not ptr.value:
            raise OSError
        return Path(C.wstring_at(ptr))
    finally:
        if ptr.value:
            C.windll.ole32.CoTaskMemFree(ptr)


def _root(scope, check):
    name, guid = FOLDERS[scope]
    path = Path.home()/name
    if (os.name!="nt" or not path.is_absolute() or not re.fullmatch("[A-Za-z]:",path.drive)
            or ".." in path.parts or C.windll.kernel32.GetDriveTypeW(path.anchor)!=3
            or str(_known(guid))!=str(path)):
        raise OSError
    for part in (*reversed(path.parents),path):
        check()
        data = part.lstat()
        if not stat.S_ISDIR(data.st_mode) or data.st_file_attributes & 0x400:
            raise OSError
    return path


def _entries(path, check):
    # One locked directory handle. List from that same handle, never reopen
    # descendants by name. FILE_FLAG_BACKUP_SEMANTICS | OPEN_REPARSE_POINT.
    k = C.WinDLL("kernel32",use_last_error=True)
    create = k.CreateFileW
    from ctypes import wintypes as W
    create.argtypes=(W.LPCWSTR,W.DWORD,W.DWORD,C.c_void_p,W.DWORD,W.DWORD,W.HANDLE)
    create.restype=C.c_void_p
    k.GetFileInformationByHandleEx.argtypes=(W.HANDLE,C.c_int,C.c_void_p,W.DWORD)
    k.GetFileInformationByHandleEx.restype=W.BOOL
    k.GetFinalPathNameByHandleW.argtypes=(W.HANDLE,W.LPWSTR,W.DWORD,W.DWORD)
    k.GetFinalPathNameByHandleW.restype=W.DWORD
    k.CloseHandle.argtypes=(W.HANDLE,)
    k.CloseHandle.restype=W.BOOL
    check()
    h = C.c_void_p(create(str(path),1,1,None,3,0x02200000,None))
    if h.value in (None,C.c_void_p(-1).value):
        raise OSError
    try:
        final = C.create_unicode_buffer(1024)
        attrs = (C.c_uint32*2)()
        if (not k.GetFileInformationByHandleEx(h,9,attrs,8) or attrs[0]&0x400
                or not attrs[0]&16 or not 0<k.GetFinalPathNameByHandleW(h,final,1024,0)<1024
                or final.value!="\\\\?\\"+str(path)):
            raise OSError
        buf = C.create_string_buffer(16384)
        while True:
            check()
            # FileFullDirectoryInfo, FILE_FULL_DIR_INFO records
            if not k.GetFileInformationByHandleEx(h,14,buf,len(buf)):
                if C.get_last_error()==18:
                    check()
                    return
                raise OSError
            off = 0
            while True:
                check()
                delta = struct.unpack_from("<I",buf,off)[0]
                flags,size = struct.unpack_from("<II",buf,off+56)
                end = off+68+size
                if not 0<size<=510 or size%2 or end>len(buf):
                    raise OSError
                yield buf[off+68:end].decode("utf-16le"), flags
                if not delta:
                    break
                if delta%8 or off+delta<end or off+delta+68>len(buf):
                    raise OSError
                off += delta
    finally:
        k.CloseHandle(h)


def answer(parsed, *, cancelled=lambda:False):
    if not parsed:
        return private_response(STOPPED if cancelled() or not task_cancel.admitted() else INVALID)
    scope, query = parsed
    epoch = task_cancel.generation()
    deadline = time.monotonic()+1.5
    def stopped():
        return bool(cancelled()) or not task_cancel.current(epoch) or not task_cancel.admitted()
    def check():
        if stopped() or time.monotonic()>=deadline:
            raise TimeoutError
    try:
        check()
        path = _root(scope,check)
        rows = _entries(path,check)
        matches = []
        terms = query.split()
        partial = False
        try:
            for n,(name,flags) in enumerate(rows,1):
                check()
                if n>MAX_ENTRIES:
                    partial=True
                    break
                if flags & (2|4|16|0x400|0x1000) or name.startswith(".") or not name.isprintable():
                    continue
                folded = name.lower().replace("ё","е")
                if all(term in folded for term in terms):
                    matches.append("• "+name)
                    if len(matches)>=MAX_RESULTS:
                        partial=True
                        break
        finally:
            rows.close()
        check()
        if _root(scope,check)!=path:
            raise OSError
        msg = f"По имени {scope}, без подпапок.\n"+"\n".join(matches or ["Совпадений среди проверенных файлов нет."])
        if partial:
            msg += "\nДостигнут лимит. Выборка может быть неполной."
        check()
    except TimeoutError:
        msg = "Поиск прерван по времени."
    except (OSError,ValueError,struct.error):
        msg = "Не удалось подтвердить или прочитать локальную папку. Поиск не расширен."
    return private_response(STOPPED if stopped() else msg)
