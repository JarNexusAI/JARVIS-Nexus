"""Native Authenticode verification, strictly local/cache-only Windows trust."""
from __future__ import annotations
import ctypes as C
from ctypes import wintypes as W
import os

class GUID(C.Structure):
    _fields_=[("Data1",W.DWORD),("Data2",W.WORD),("Data3",W.WORD),("Data4",C.c_ubyte*8)]

GENERIC_VERIFY_V2=GUID(0x00AAC56B,0xCD44,0x11D0,(C.c_ubyte*8)(0x8C,0xC2,0,0xC0,0x4F,0xC2,0x95,0xEE))
class WINTRUST_FILE_INFO(C.Structure):
    _fields_=[("cbStruct",W.DWORD),("pcwszFilePath",W.LPCWSTR),("hFile",W.HANDLE),("pgKnownSubject",C.POINTER(GUID))]
class WINTRUST_DATA(C.Structure):
    _fields_=[("cbStruct",W.DWORD),("pPolicyCallbackData",C.c_void_p),("pSIPClientData",C.c_void_p),
              ("dwUIChoice",W.DWORD),("fdwRevocationChecks",W.DWORD),("dwUnionChoice",W.DWORD),
              ("pFile",C.POINTER(WINTRUST_FILE_INFO)),("dwStateAction",W.DWORD),("hWVTStateData",W.HANDLE),
              ("pwszURLReference",W.LPCWSTR),("dwProvFlags",W.DWORD),("dwUIContext",W.DWORD),("pSignatureSettings",C.c_void_p)]
class PROVIDER_CERT_PREFIX(C.Structure):
    _fields_=[("cbStruct",W.DWORD),("pCert",C.c_void_p)]
class PROVIDER_SIGNER_PREFIX(C.Structure):
    _fields_=[("cbStruct",W.DWORD),("sftVerifyAsOf",W.FILETIME),("csCertChain",W.DWORD),("pasCertChain",C.POINTER(PROVIDER_CERT_PREFIX))]


def _apis():
    trust=C.WinDLL("wintrust",use_last_error=True)
    crypt=C.WinDLL("crypt32",use_last_error=True)
    verify=trust.WinVerifyTrust
    verify.argtypes=[W.HWND,C.POINTER(GUID),C.POINTER(WINTRUST_DATA)];verify.restype=W.LONG
    provider=trust.WTHelperProvDataFromStateData
    provider.argtypes=[W.HANDLE];provider.restype=C.c_void_p
    signer=trust.WTHelperGetProvSignerFromChain
    signer.argtypes=[C.c_void_p,W.DWORD,W.BOOL,W.DWORD];signer.restype=C.POINTER(PROVIDER_SIGNER_PREFIX)
    cert_name=crypt.CertGetNameStringW
    cert_name.argtypes=[C.c_void_p,W.DWORD,W.DWORD,C.c_void_p,W.LPWSTR,W.DWORD];cert_name.restype=W.DWORD
    return verify,provider,signer,cert_name


def verify_publisher(exe,publisher,*,apis=None):
    """Accept Windows-trusted primary Authenticode signer only, exact publisher required.

    WTD_CACHE_ONLY_URL_RETRIEVAL enforces no network. A revocation status
    that cannot be verified from cache fails closed. No UI or policy changes.
    """
    if not publisher or (apis is None and os.name!="nt"):return False
    try:
        verify,provider,signer,cert_name=apis or _apis()
        file=WINTRUST_FILE_INFO(C.sizeof(WINTRUST_FILE_INFO),str(exe),None,None)
        data=WINTRUST_DATA()
        data.cbStruct=C.sizeof(data);data.dwUIChoice=2;data.fdwRevocationChecks=1
        data.dwUnionChoice=1;data.pFile=C.pointer(file);data.dwStateAction=1
        data.dwProvFlags=0x1000|0x80 # cache-only + revocation chain excluding root
        try:
            if verify(None,C.byref(GENERIC_VERIFY_V2),C.byref(data))!=0:return False
            if not data.hWVTStateData:return False
            prov=provider(data.hWVTStateData)
            if not prov:return False
            signed=signer(prov,0,False,0)
            if not signed:return False
            first=signed.contents
            if not first.csCertChain or not first.pasCertChain:return False
            cert=first.pasCertChain.contents.pCert
            if not cert:return False
            size=cert_name(cert,4,0,None,None,0) # CERT_NAME_SIMPLE_DISPLAY_TYPE
            if size<2 or size>1024:return False
            name=C.create_unicode_buffer(size)
            if cert_name(cert,4,0,None,name,size)!=size:return False
            return name.value==publisher
        finally:
            if data.hWVTStateData:
                data.dwStateAction=2 # WTD_STATEACTION_CLOSE
                verify(None,C.byref(GENERIC_VERIFY_V2),C.byref(data))
    except (AttributeError,OSError,ValueError,TypeError):
        return False
