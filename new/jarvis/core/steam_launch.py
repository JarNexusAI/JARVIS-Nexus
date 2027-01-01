"""Exact, signed Steam capability. No fuzzy catalog or shell dispatch.

Only a verified local Valve installation is eligible. Native reads are invoked
at runtime after an explicitly approved action; tests inject every mutation.
"""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes as W
import ntpath
import os
from pathlib import Path
import re
import stat
import subprocess
import time
from .app_conditions import Condition, State, process_state

def canonical(path):
    if type(path) is not str or not path or len(path)>1024 or not path.isprintable():
        raise ValueError("invalid local path")
    raw=path.replace("/","\\")
    drive,tail=ntpath.splitdrive(raw)
    if (not re.fullmatch(r"[A-Za-z]:",drive) or not tail.startswith("\\")
            or ":" in tail or any(x in (".","..") for x in tail.split("\\"))):
        raise ValueError("not an absolute local path")
    return ntpath.normcase(ntpath.normpath(raw))

def registry_path(user_exe,user_root,machine_roots):
    """Pure agreement rule: HKCU executable/root and every present HKLM root."""
    exe=canonical(user_exe);root=canonical(user_root)
    if (ntpath.basename(exe)!="steam.exe" or ntpath.dirname(exe)!=root
            or type(machine_roots) not in (tuple,list) or not machine_roots
            or any(canonical(x)!=root for x in machine_roots)):
        raise ValueError("inconsistent Steam registration")
    return exe

def resolve_registered():
    import winreg
    def read(hive,key,name,view=0):
        with winreg.OpenKey(hive,key,0,winreg.KEY_READ|view) as k:
            value,kind=winreg.QueryValueEx(k,name)
        if kind!=winreg.REG_SZ or type(value) is not str:raise ValueError("invalid registry value")
        return value
    key=r"SOFTWARE\Valve\Steam"
    user_exe=read(winreg.HKEY_CURRENT_USER,key,"SteamExe")
    user_root=read(winreg.HKEY_CURRENT_USER,key,"SteamPath")
    roots=[]
    for view in (winreg.KEY_WOW64_32KEY,winreg.KEY_WOW64_64KEY):
        try:roots.append(read(winreg.HKEY_LOCAL_MACHINE,key,"InstallPath",view))
        except FileNotFoundError:pass
    path=Path(registry_path(user_exe,user_root,roots))
    # Reject redirected, remote or removable installs; no user-supplied path.
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.GetDriveTypeW.argtypes=[W.LPCWSTR];k.GetDriveTypeW.restype=W.UINT
    if k.GetDriveTypeW(path.anchor)!=3:raise ValueError("not a fixed drive")
    for p in (*reversed(path.parents),path):
        info=p.lstat()
        if p.is_symlink() or getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0x400):
            raise ValueError("redirected path")
    if not path.is_file() or canonical(str(path.resolve(strict=True)))!=canonical(str(path)):
        raise ValueError("missing exact Steam executable")
    return canonical(str(path))

@contextmanager
def locked_file(path):
    """Share-read only: deny replacement/writes between trust check and launch."""
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.CreateFileW.argtypes=[W.LPCWSTR,W.DWORD,W.DWORD,W.LPVOID,W.DWORD,W.DWORD,W.HANDLE]
    k.CreateFileW.restype=W.HANDLE
    k.CloseHandle.argtypes=[W.HANDLE];k.CloseHandle.restype=W.BOOL
    handle=k.CreateFileW(path,0x80000000,1,None,3,0x80,None)
    if not handle or handle==ctypes.c_void_p(-1).value:raise OSError("cannot lock executable")
    try:
        k.GetFinalPathNameByHandleW.argtypes=[W.HANDLE,W.LPWSTR,W.DWORD,W.DWORD]
        k.GetFinalPathNameByHandleW.restype=W.DWORD
        buf=ctypes.create_unicode_buffer(32768);n=k.GetFinalPathNameByHandleW(handle,buf,len(buf),0)
        if not 0<n<len(buf):raise OSError("unknown locked file identity")
        final=buf.value
        if final.startswith("\\\\?\\"):final=final[4:]
        if canonical(final)!=canonical(path):raise ValueError("locked path changed")
        yield handle
    finally:k.CloseHandle(handle)

class GUID(ctypes.Structure):
    _fields_=[("Data1",W.DWORD),("Data2",W.WORD),("Data3",W.WORD),("Data4",W.BYTE*8)]
class FILE_INFO(ctypes.Structure):
    _fields_=[("cbStruct",W.DWORD),("pcwszFilePath",W.LPCWSTR),("hFile",W.HANDLE),("pgKnownSubject",ctypes.POINTER(GUID))]
class TRUST_DATA(ctypes.Structure):
    _fields_=[("cbStruct",W.DWORD),("pPolicyCallbackData",W.LPVOID),("pSIPClientData",W.LPVOID),
              ("dwUIChoice",W.DWORD),("fdwRevocationChecks",W.DWORD),("dwUnionChoice",W.DWORD),
              ("pFile",ctypes.POINTER(FILE_INFO)),("dwStateAction",W.DWORD),("hWVTStateData",W.HANDLE),
              ("pwszURLReference",W.LPWSTR),("dwProvFlags",W.DWORD),("dwUIContext",W.DWORD),
              ("pSignatureSettings",W.LPVOID)]
class PROVIDER_CERT(ctypes.Structure):
    # Only leading members are read from the Windows-owned structure.
    _fields_=[("cbStruct",W.DWORD),("pCert",W.LPVOID)]
class PROVIDER_SIGNER(ctypes.Structure):
    _fields_=[("cbStruct",W.DWORD),("sftVerifyAsOf",W.FILETIME),("csCertChain",W.DWORD),
              ("pasCertChain",ctypes.POINTER(PROVIDER_CERT))]

def signed_by_valve(path,handle):
    """Cache-only WinVerifyTrust plus exact leaf signer CN and O. No network."""
    win=ctypes.WinDLL("wintrust",use_last_error=True);crypt=ctypes.WinDLL("crypt32",use_last_error=True)
    guid=GUID(0x00AAC56B,0xCD44,0x11d0,(W.BYTE*8)(0x8C,0xC2,0,0xC0,0x4F,0xC2,0x95,0xEE))
    info=FILE_INFO(ctypes.sizeof(FILE_INFO),path,handle,None)
    data=TRUST_DATA();data.cbStruct=ctypes.sizeof(TRUST_DATA);data.dwUIChoice=2
    data.fdwRevocationChecks=0;data.dwUnionChoice=1;data.pFile=ctypes.pointer(info)
    data.dwStateAction=1;data.dwProvFlags=0x1000|0x10|0x2000 # cache-only, no revocation network, disable MD2/MD4
    win.WinVerifyTrust.argtypes=[W.HWND,ctypes.POINTER(GUID),ctypes.POINTER(TRUST_DATA)];win.WinVerifyTrust.restype=W.LONG
    win.WTHelperProvDataFromStateData.argtypes=[W.HANDLE];win.WTHelperProvDataFromStateData.restype=W.LPVOID
    win.WTHelperGetProvSignerFromChain.argtypes=[W.LPVOID,W.DWORD,W.BOOL,W.DWORD]
    win.WTHelperGetProvSignerFromChain.restype=ctypes.POINTER(PROVIDER_SIGNER)
    crypt.CertGetNameStringW.argtypes=[W.LPVOID,W.DWORD,W.DWORD,W.LPVOID,W.LPWSTR,W.DWORD]
    crypt.CertGetNameStringW.restype=W.DWORD
    def attr(cert,oid):
        param=ctypes.cast(ctypes.c_char_p(oid),W.LPVOID)
        buf=ctypes.create_unicode_buffer(256)
        n=crypt.CertGetNameStringW(cert,3,0,param,buf,len(buf))
        return buf.value if 1<n<=len(buf) else ""
    try:
        if win.WinVerifyTrust(None,ctypes.byref(guid),ctypes.byref(data))!=0:return False
        prov=win.WTHelperProvDataFromStateData(data.hWVTStateData)
        signer=win.WTHelperGetProvSignerFromChain(prov,0,False,0) if prov else None
        if not signer:return False
        item=signer.contents
        if item.cbStruct<ctypes.sizeof(PROVIDER_SIGNER) or not item.csCertChain or not item.pasCertChain:return False
        cert=item.pasCertChain.contents.pCert
        return bool(cert and attr(cert,b"2.5.4.3")=="Valve Corp." and attr(cert,b"2.5.4.10")=="Valve Corp.")
    finally:
        if data.hWVTStateData:
            data.dwStateAction=2;win.WinVerifyTrust(None,ctypes.byref(guid),ctypes.byref(data))

def product_metadata(path):
    version=ctypes.WinDLL("version",use_last_error=True)
    version.GetFileVersionInfoSizeW.argtypes=[W.LPCWSTR,ctypes.POINTER(W.DWORD)];version.GetFileVersionInfoSizeW.restype=W.DWORD
    version.GetFileVersionInfoW.argtypes=[W.LPCWSTR,W.DWORD,W.DWORD,W.LPVOID];version.GetFileVersionInfoW.restype=W.BOOL
    version.VerQueryValueW.argtypes=[W.LPVOID,W.LPCWSTR,ctypes.POINTER(W.LPVOID),ctypes.POINTER(W.UINT)]
    version.VerQueryValueW.restype=W.BOOL
    dummy=W.DWORD();size=version.GetFileVersionInfoSizeW(path,ctypes.byref(dummy))
    if not 0<size<=1024*1024:return False
    buf=ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(path,0,size,buf):return False
    def query(key):
        p=W.LPVOID();n=W.UINT()
        return (p,n.value) if version.VerQueryValueW(buf,key,ctypes.byref(p),ctypes.byref(n)) and p else (None,0)
    p,n=query(r"\VarFileInfo\Translation")
    if not p or not 4<=n<=64 or n%4:return False
    words=ctypes.cast(p,ctypes.POINTER(W.WORD))
    for i in range(0,n//2,2):
        prefix="\\StringFileInfo\\%04x%04x\\"%(words[i],words[i+1])
        def text(key):
            p,n=query(prefix+key)
            return ctypes.wstring_at(p,n).rstrip("\x00") if p and 0<n<=256 else ""
        if (text("ProductName")=="Steam" and text("CompanyName")=="Valve Corporation"
                and text("OriginalFilename").casefold()=="steam.exe"):return True
    return False

def verify_identity(path,handle):
    return product_metadata(path) and signed_by_valve(path,handle)

def image_path(pid):
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    k.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];k.OpenProcess.restype=W.HANDLE
    k.QueryFullProcessImageNameW.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,ctypes.POINTER(W.DWORD)]
    k.QueryFullProcessImageNameW.restype=W.BOOL
    k.CloseHandle.argtypes=[W.HANDLE];k.CloseHandle.restype=W.BOOL
    h=k.OpenProcess(0x1000,False,pid)
    if not h:return None
    try:
        buf=ctypes.create_unicode_buffer(32768);n=W.DWORD(len(buf))
        return buf.value if k.QueryFullProcessImageNameW(h,0,buf,ctypes.byref(n)) else None
    finally:k.CloseHandle(h)

def exact_state(rows,path,image_of):
    state=process_state(rows,Condition("steam",True))
    if state is not State.RUNNING:return state
    try:
        expected=canonical(path)
        for pid,name in rows:
            if pid>0 and name.casefold()=="steam.exe":
                if canonical(image_of(pid))!=expected:return State.UNKNOWN
        return State.RUNNING
    except (OSError,TypeError,ValueError):return State.UNKNOWN

def launch_exact(path):
    # Exact executable, no arguments, no shell, no fuzzy catalog.
    return subprocess.Popen([path],executable=path,cwd=ntpath.dirname(path),shell=False,close_fds=True).pid

def launch_if_absent(stopped,*,discover=resolve_registered,lock=locked_file,verify=verify_identity,
                     snapshot=None,image_of=image_path,launch=launch_exact,sleep=time.sleep,polls=25):
    """After approval only. Recheck identity and process state at send boundary.
    All native mutation is injectable; no retry if launch yields uncertain result.
    """
    if stopped():return False
    if snapshot is None:
        from .. import apps
        snapshot=apps._chat_process_snapshot
    def observe(path):
        try:return exact_state(snapshot(),path,image_of)
        except Exception:return State.UNKNOWN
    try:
        path=discover()
        if stopped():return False
        with lock(path) as handle:
            if stopped() or verify(path,handle) is not True:return False
            if stopped():return False
            first=observe(path)
            if stopped():return False
            if first is State.RUNNING:return {"ok":False,"condition":"skipped"}
            if first is not State.NOT_RUNNING:return {"ok":False,"condition":"unknown"}
            # Repeat exact registration and complete image-qualified state at
            # the send boundary; basename match alone is insufficient here.
            if canonical(discover())!=canonical(path) or stopped():return False
            second=observe(path)
            if stopped():return False
            if second is State.RUNNING:return {"ok":False,"condition":"skipped"}
            if second is not State.NOT_RUNNING:return {"ok":False,"condition":"unknown"}
            if stopped():return False
            pid=launch(path)
            if type(pid) is not int or pid<=0:return False
    except (OSError,ValueError,TypeError,RuntimeError):return False
    # Postcondition is exact image path in completed process inventory, not
    # merely successful Popen. STOP after send does not retry or claim success.
    for _ in range(max(0,min(polls,50))):
        if stopped():return False
        state=observe(path)
        if stopped():return False
        if state is State.RUNNING:return True
        if state is State.UNKNOWN:return False
        sleep(.1)
    return False
