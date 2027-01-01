"""One process per physical profile. Only the application entry point calls this."""
import ctypes
import os
from pathlib import Path

BUSY = 73
UNAVAILABLE = 74
FILE_NAME = ".jarvis-runtime.lock"
INVALID = ctypes.c_void_p(-1).value


def _open_windows(path):
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    # GENERIC_READ | GENERIC_WRITE, no sharing, non-inheritable, OPEN_ALWAYS.
    # Never truncate, delete or take over the previous process's lock file.
    handle = create(str(path), 0xC0000000, 0, None, 4, 0x80, None)
    if handle == INVALID:
        error = ctypes.get_last_error()
        if error == 32:  # ERROR_SHARING_VIOLATION, not proof of another JARVIS
            raise BlockingIOError("profile file busy")
        raise ctypes.WinError(error)
    return handle


def _open_posix(path):
    import fcntl
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.set_inheritable(fd, False)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        os.close(fd)
        raise
    return fd


def require_profile(profile, *, opener=None):
    """Keep the raw handle in the OS process table until process exit.

    Do not wrap in a file object, close at UI teardown or register an atexit
    callback: the runtime still has workers and shutdown hooks at that point.
    """
    try:
        windows = os.name == "nt"
        if opener is None:
            opener = _open_windows if windows else _open_posix
        raw = opener(Path(profile) / FILE_NAME)
        if type(raw) is not int or raw < 0 or raw == INVALID or (windows and not raw):
            raise OSError("invalid ownership handle")
        return raw
    except BlockingIOError as exc:
        raise SystemExit(BUSY) from exc
    except Exception as exc:
        raise SystemExit(UNAVAILABLE) from exc
