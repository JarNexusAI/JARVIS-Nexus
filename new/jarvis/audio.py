"""Windows Core Audio master-volume helpers (ctypes, no extra runtime package)."""
from __future__ import annotations

import ctypes
import os
import uuid


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def parse(cls, value: str):
        u = uuid.UUID(value)
        return cls(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]))


def _method(obj, index: int, restype, *argtypes):
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return prototype(vtable[index])


def _with_endpoint(action, *, identify=False):
    if os.name != "nt":
        raise OSError("Core Audio доступен только в Windows")
    ole = ctypes.OleDLL("ole32")
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    ole.CoInitializeEx.restype = ctypes.c_long
    ole.CoUninitialize.argtypes = []
    ole.CoUninitialize.restype = None
    ole.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_uint32,
                                     ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    ole.CoCreateInstance.restype = ctypes.c_long
    hr_init = ole.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
    initialized = hr_init in (0, 1)
    if hr_init < 0 and hr_init != -2147417850:  # RPC_E_CHANGED_MODE
        raise OSError(f"CoInitializeEx failed: 0x{hr_init & 0xFFFFFFFF:08X}")

    enumerator = ctypes.c_void_p()
    device = ctypes.c_void_p()
    endpoint = ctypes.c_void_p()
    try:
        clsid = GUID.parse("BCDE0395-E52F-467C-8E3D-C4579291692E")
        iid_enum = GUID.parse("A95664D2-9614-4F35-A746-DE8DB63617E6")
        iid_endpoint = GUID.parse("5CDF2C82-841E-4546-9722-0CF74078229A")
        hr = ole.CoCreateInstance(ctypes.byref(clsid), None, 0x17, ctypes.byref(iid_enum), ctypes.byref(enumerator))
        if hr < 0:
            raise OSError(f"CoCreateInstance(MMDeviceEnumerator) failed: 0x{hr & 0xFFFFFFFF:08X}")
        hr = _method(enumerator, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
            enumerator, 0, 1, ctypes.byref(device))
        if hr < 0:
            raise OSError(f"GetDefaultAudioEndpoint failed: 0x{hr & 0xFFFFFFFF:08X}")
        hr = _method(device, 3, ctypes.c_long, ctypes.POINTER(GUID), ctypes.c_uint32,
                      ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
            device, ctypes.byref(iid_endpoint), 0x17, None, ctypes.byref(endpoint))
        if hr < 0:
            raise OSError(f"IMMDevice.Activate failed: 0x{hr & 0xFFFFFFFF:08X}")
        if not identify:
            return action(endpoint)
        # IMMDevice::GetId returns the opaque endpoint ID allocated by COM.
        # It is used only for RAM-local comparison and never shown/logged.
        pointer=ctypes.c_void_p()
        ole.CoTaskMemFree.argtypes=[ctypes.c_void_p]
        ole.CoTaskMemFree.restype=None
        try:
            hr=_method(device,5,ctypes.c_long,ctypes.POINTER(ctypes.c_void_p))(device,ctypes.byref(pointer))
            if hr<0 or not pointer.value:raise OSError("GetId failed")
            device_id=ctypes.wstring_at(pointer)
            if not 0<len(device_id)<=2048:raise OSError("GetId invalid")
        finally:
            if pointer.value:ole.CoTaskMemFree(pointer)
        return action(endpoint,device_id)
    finally:
        for obj in (endpoint, device, enumerator):
            if obj and obj.value:
                try:
                    _method(obj, 2, ctypes.c_ulong)(obj)
                except Exception:
                    pass
        if initialized:
            ole.CoUninitialize()


def get_master_state() -> dict:
    """Returns both scalar volume and mute state so alarms can restore audio exactly."""
    def read(endpoint):
        value = ctypes.c_float()
        muted = ctypes.c_int()
        hr = _method(endpoint, 9, ctypes.c_long, ctypes.POINTER(ctypes.c_float))(endpoint, ctypes.byref(value))
        if hr < 0:
            raise OSError(f"GetMasterVolumeLevelScalar failed: 0x{hr & 0xFFFFFFFF:08X}")
        hr = _method(endpoint, 15, ctypes.c_long, ctypes.POINTER(ctypes.c_int))(endpoint, ctypes.byref(muted))
        if hr < 0:
            raise OSError(f"GetMute failed: 0x{hr & 0xFFFFFFFF:08X}")
        return {"volume": max(0, min(100, round(float(value.value) * 100))), "muted": bool(muted.value)}
    return _with_endpoint(read)


def set_master_state(state: dict) -> dict:
    """Restores system master volume and mute state as a single logical operation."""
    from .volume_restore import session
    session.invalidate_other_volume_write()
    level = max(0, min(100, int(state.get("volume", 100))))
    muted = bool(state.get("muted", False))
    def write(endpoint):
        hr = _method(endpoint, 7, ctypes.c_long, ctypes.c_float, ctypes.c_void_p)(endpoint, level / 100.0, None)
        if hr < 0:
            raise OSError(f"SetMasterVolumeLevelScalar failed: 0x{hr & 0xFFFFFFFF:08X}")
        hr = _method(endpoint, 14, ctypes.c_long, ctypes.c_int, ctypes.c_void_p)(endpoint, int(muted), None)
        if hr < 0:
            raise OSError(f"SetMute failed: 0x{hr & 0xFFFFFFFF:08X}")
        return {"volume": level, "muted": muted}
    return _with_endpoint(write)


def get_master_volume() -> int:
    return int(get_master_state()["volume"])


def set_master_volume(value: int) -> int:
    from .volume_restore import session
    session.invalidate_other_volume_write()
    level = max(0, min(100, int(value)))
    def write(endpoint):
        hr = _method(endpoint, 7, ctypes.c_long, ctypes.c_float, ctypes.c_void_p)(endpoint, level / 100.0, None)
        if hr < 0:
            raise OSError(f"SetMasterVolumeLevelScalar failed: 0x{hr & 0xFFFFFFFF:08X}")
        if level > 0:
            hr = _method(endpoint, 14, ctypes.c_long, ctypes.c_int, ctypes.c_void_p)(endpoint, 0, None)
            if hr < 0:
                raise OSError(f"SetMute failed: 0x{hr & 0xFFFFFFFF:08X}")
        return level
    return _with_endpoint(write)


def _exact_volume(endpoint, device_id):
    from .volume_restore import State
    level=ctypes.c_float();mute=ctypes.c_int()
    if _method(endpoint,9,ctypes.c_long,ctypes.POINTER(ctypes.c_float))(endpoint,ctypes.byref(level))<0:
        raise OSError("GetMasterVolumeLevelScalar failed")
    if _method(endpoint,15,ctypes.c_long,ctypes.POINTER(ctypes.c_int))(endpoint,ctypes.byref(mute))<0:
        raise OSError("GetMute failed")
    state=State(device_id,float(level.value),bool(mute.value))
    if not state.valid():raise OSError("Invalid volume state")
    return state


def read_exact_volume():
    return _with_endpoint(_exact_volume,identify=True)


def change_verified_volume(value=None,delta=0):
    # Existing master_volume semantics, retaining exact same endpoint before and after.
    def change(endpoint,device_id):
        before=_exact_volume(endpoint,device_id)
        current=round(before.scalar*100)
        level=max(0,min(100,round(current+delta) if value is None else int(value)))
        if _method(endpoint,7,ctypes.c_long,ctypes.c_float,ctypes.c_void_p)(endpoint,level/100.0,None)<0:
            raise OSError("SetMasterVolumeLevelScalar failed")
        if level>0 and _method(endpoint,14,ctypes.c_long,ctypes.c_int,ctypes.c_void_p)(endpoint,0,None)<0:
            raise OSError("SetMute failed")
        try:
            after=_exact_volume(endpoint,device_id)
        except Exception:
            return level,None,None # already issued; do not repeat through fallback
        if round(after.scalar*100)!=level:
            return level,None,None
        return level,before,after
    return _with_endpoint(change,identify=True)


def restore_exact_volume(expected,desired,authorize):
    # Same current default endpoint, full exact scalar/mute comparison immediately
    # before native write. Core Audio offers no atomic compare-and-swap.
    from .volume_restore import State
    if not (type(expected) is State and type(desired) is State and expected.valid()
            and desired.valid() and expected.device==desired.device and expected.muted==desired.muted
            and expected.scalar!=desired.scalar):
        return None
    def restore(endpoint,device_id):
        if device_id!=expected.device or _exact_volume(endpoint,device_id)!=expected or not authorize():
            return None
        if _method(endpoint,7,ctypes.c_long,ctypes.c_float,ctypes.c_void_p)(endpoint,desired.scalar,None)<0:
            return None
        after=_exact_volume(endpoint,device_id)
        return after if after==desired else None
    return _with_endpoint(restore,identify=True)
