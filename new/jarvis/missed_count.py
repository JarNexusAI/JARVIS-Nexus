"""Bounded unanswered-log reads, with a count-only revision cache."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

MAX_BYTES=512*1024

def read_lines(path,limit):
    """Match the existing bounded-tail/decode semantics exactly; raise read errors."""
    with Path(path).open("rb") as stream:
        stream.seek(0,os.SEEK_END)
        size=stream.tell()
        stream.seek(max(0,size-MAX_BYTES),os.SEEK_SET)
        raw=stream.read(MAX_BYTES)
    return raw.decode("utf-8",errors="replace").splitlines()[-limit:]

def revision(path):
    st=path.stat()
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns

class MissedCountCache:
    """Cache only the numeric count, not private command text."""
    def __init__(self,max_age=1.):
        self._lock=threading.Lock()
        self._entry=None
        self._max_age=float(max_age)
    def count(self,path,limit):
        path=Path(path)
        with self._lock:
            try:
                before=revision(path)
            except FileNotFoundError:
                self._entry=None
                return 0
            key=(path,limit,before)
            now=time.monotonic()
            if self._entry is not None:
                oldkey,value,checked=self._entry
                if key==oldkey and now-checked<self._max_age:
                    return value
            self._entry=None
            n=len(read_lines(path,limit))
            try:
                if revision(path)==before:
                    self._entry=(key,n,time.monotonic())
            except OSError:
                pass
            return n
