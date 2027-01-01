"""Verified linked-browser tab blocks using the existing authenticated adapter."""
from .instant_commands import TAB_LABELS

MAX_TABS=500
def _key(row):
    # Do not use or return browser titles. Only exact typed target metadata.
    if type(row) is not dict or row.get("extension") is not True or type(row.get("active")) is not bool:
        raise ValueError("Unverified browser tab")
    wid,tid,url=row.get("windowId"),row.get("tabId"),row.get("url")
    if type(wid) is not int or type(tid) is not int or wid<0 or tid<0 or (url is not None and (type(url) is not str or not url)):
        raise ValueError("Unverified browser tab identity")
    return wid,tid,url,row["active"]

def _snapshot(ext,stopped):
    if stopped():raise RuntimeError("Cancelled")
    anchor=ext.current();key=_key(anchor)
    if not key[3] or stopped():raise ValueError("Unverified active tab")
    rows=ext.tabs(anchor)
    if type(rows) not in (list,tuple) or not 1<=len(rows)<=MAX_TABS or stopped():raise ValueError("Unverified tab list")
    keys=tuple(_key(row) for row in rows)
    if (any(k[0]!=key[0] for k in keys) or len({k[1] for k in keys})!=len(keys)
            or tuple(k for k in keys if k[3])!=(key,)):
        raise ValueError("Unverified active tab list")
    return anchor,key,keys

def perform_tab(argument,stopped,*,extension=None,bridge=None):
    """Confirmed Core operation only; no launch, focus/keys, fallback or retry."""
    if type(argument) is not str or argument not in TAB_LABELS or stopped():return False
    if extension is None:
        from .. import browser_extension_adapter as extension
    if bridge is None:
        from .. import browser_bridge as bridge
    try:
        if extension.enabled() is not True or stopped():return False
        # The Python bridge refuses every subsequent RPC if pairing changes.
        with bridge.bound_peer():
            first=_snapshot(extension,stopped)
            second=_snapshot(extension,stopped)
            if first[1:]!=second[1:] or stopped():return False
            anchor,key,rows=second
            if argument=="count":
                return f"В связанном окне открыто вкладок: {len(rows)}."
            # Never create from a redacted/unknown current anchor. The worker
            # verifies an exact ACTIVE disclosed source before tabs.create.
            if argument!="new" or key[2] is None or stopped():return False
            opened=extension.open_url("about:blank",new_tab=True,anchor=anchor)
            # A sent mutation can fail/STOP. Never retry, never claim success.
            if stopped():return False
            k=_key(opened)
            if k[0]!=key[0] or k[1] in {r[1] for r in rows} or k[2]!="about:blank" or not k[3]:return False
            active=extension.current()
            return not stopped() and _key(active)==k
    except (RuntimeError,OSError,ValueError,TypeError,KeyError):
        return False
