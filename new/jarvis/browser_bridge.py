"""Opt-in, typed JARVIS browser extension bridge. No automatic start/pairing."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
import hmac
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import re
import secrets
import threading
import time
from urllib.parse import urlsplit, parse_qsl

HOST = "127.0.0.1"
PORT = 47822
MAX_BODY = 64 * 1024
MAX_QUEUE = 8
POLL_SECONDS = 8
PAIR_SECONDS = 180
SESSION_SECONDS = 8 * 3600
IDLE_SECONDS = 45
MAX_TIMEOUT = 30
# A known claimed request can finish after the caller's deadline. Keep only
# its opaque ID/current peer for a brief one-use discard acknowledgement.
LATE_RESULT_SECONDS = 30
MAX_LATE_RESULTS = 32
ORIGIN_RE = re.compile(r"chrome-extension://[a-p]{32}\Z")
ID_RE = re.compile(r"[A-Za-z0-9_-]{16,96}\Z")
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{32,96}\Z")
DOC_RE = re.compile(r"[A-Za-z0-9_-]{16,96}\Z")


_MEDIA_FAILURE_CODES=frozenset({
    "STALE_TARGET","STALE_DOCUMENT","STALE_PROVIDER_DOCUMENT","TAB_UNAVAILABLE","WINDOW_UNAVAILABLE",
    "PLAYER_UNAVAILABLE","PROVIDER_PERMISSION_REQUIRED","PROVIDER_AMBIGUOUS_OR_UNAVAILABLE",
    "PROVIDER_UNAVAILABLE","UNKNOWN_MEDIA_RESULT","INVALID_MEDIA_REPLY","UNSUPPORTED_MEDIA_SITE",
})

class BridgeError(RuntimeError):
    """A fixed diagnostic code may guide the caller; never expose raw errors."""
    def __init__(self,message,*,code=None):
        super().__init__(message)
        self.code=code if type(code) is str and code in _MEDIA_FAILURE_CODES else None

class MediaAdmissionCancelled(BridgeError):
    """Host-only cancellation provenance. Worker error strings cannot forge it."""
    def __init__(self,*,claimed=False):
        super().__init__("Media interrupted after claim; outcome uncertain" if claimed else "Media cancelled before claim")
        self.code="MEDIA_CANCELLED_AFTER_CLAIM" if claimed else "MEDIA_CANCELLED_BEFORE_CLAIM"


class Rejected(BridgeError):
    """Untrusted malformed/unauthorized request."""


def _matches(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _queued_cancelled(cancelled):
    # Media only accepts a fixed tuple of captured producer Events. Read
    # their native flags on the worker, never a UI/task callback. Keep the
    # previously verified ordinal Event semantics unchanged.
    if type(cancelled) is tuple:
        return any(threading.Event.is_set(event) for event in cancelled)
    return cancelled.is_set()


def _media_cancel_events(value):
    return (type(value) is tuple and 1<=len(value)<=3
            and len({id(event) for event in value})==len(value)
            and all(isinstance(event,threading.Event) for event in value))


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


def _integer(value):
    return type(value) is int and 0 <= value <= 2**31 - 1


def _url(value, *, destination=False):
    if not isinstance(value, str) or not 0 < len(value) <= 8192 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return False
    if value == "about:blank":
        return True
    try:
        p = urlsplit(value)
        if p.scheme in ("http", "https"):
            return bool(p.hostname) and p.username is None and p.password is None and (p.port is None or 1 <= p.port <= 65535)
        return not destination and value.lower().rstrip("/") in {
            "about:newtab", "edge://newtab", "edge://new-tab-page", "chrome://newtab", "chrome://new-tab-page"}
    except ValueError:
        return False


def _bounded_json(value, depth=0):
    if depth > 16:
        return False
    if value is None or type(value) is bool:
        return True
    if type(value) is int:
        return -(2**53-1) <= value <= 2**53-1
    if type(value) is float:
        return math.isfinite(value)
    if type(value) is str:
        return len(value) <= 8192
    if type(value) is list:
        return len(value) <= 512 and all(_bounded_json(v, depth+1) for v in value)
    if type(value) is dict:
        return len(value) <= 128 and all(type(k) is str and len(k) <= 128 and _bounded_json(v, depth+1) for k,v in value.items())
    return False

def _youtube_search_match(url, query):
    if not isinstance(query,str) or query != query.strip() or not query or not _url(url):
        return False
    try:
        if len(query.encode("utf-16-le")) > 360 or re.search(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]",query):
            return False
        u=urlsplit(url)
        return (u.scheme=="https" and u.hostname in {"youtube.com","www.youtube.com"}
                and u.port in (None,443) and u.username is None and u.password is None
                and u.path=="/results" and not u.fragment
                and not re.search(r"%(?![0-9a-fA-F]{2})",u.query)
                and parse_qsl(u.query,keep_blank_values=True,strict_parsing=True,max_num_fields=1,errors="strict")==[("search_query",query)])
    except (ValueError,UnicodeError):
        return False

def youtube_new_destination(url):
    if url=="https://www.youtube.com/":return True
    if not isinstance(url,str) or not url.startswith("https://www.youtube.com/results?search_query="):return False
    try:
        pairs=parse_qsl(urlsplit(url).query,keep_blank_values=True,strict_parsing=True,max_num_fields=1,errors="strict")
        return len(pairs)==1 and _youtube_search_match(url,pairs[0][1]) and "#" not in url
    except (ValueError,UnicodeError):
        return False


# Fixed Supernatural site only. Never use a redacted URL as a destination.
_SPN_PAGE=re.compile(r"https://(?:www\.)?supernatural-spn\.com(?::443)?/episodes(?:/(\d{1,2})-sezon-(\d{1,2})-seri(?:a|ya)(?:-\d+)?)?/?\Z")
_SPN_COUNTS=(22,22,16,22,22,22,23,23,23,23,23,23,23,20,20)

def spn_page_identity(url):
    if type(url) is not str or len(url)>2048:return None
    m=_SPN_PAGE.fullmatch(url)
    if m is None:return None
    if m[1] is None:return (0,0)
    season,episode=map(int,m.groups())
    return (season,episode) if 1<=season<=len(_SPN_COUNTS) and 1<=episode<=_SPN_COUNTS[season-1] else None

def spn_new_destination(url):
    return spn_page_identity(url) is not None


def viewing_url(value):
    if not isinstance(value,str):return False
    try:
        u=urlsplit(value);pairs=parse_qsl(u.query,max_num_fields=20,keep_blank_values=True)
        vids=[v for k,v in pairs if k=="v"]
        if len({k for k,_ in pairs})!=len(pairs):return False
        patterns={"v":r"[A-Za-z0-9_-]{11}","list":r"[A-Za-z0-9_-]{5,96}","index":r"[0-9]{1,8}","start":r"[0-9]{1,8}","t":r"[0-9hms]{1,16}"}
        if any(k not in patterns or not re.fullmatch(patterns[k],v) for k,v in pairs):return False
        return (u.scheme=="https" and u.hostname in ("youtube.com","www.youtube.com") and u.port in (None,443)
                and u.username is None and u.password is None and u.path=="/watch" and not u.fragment
                and len(vids)==1 and bool(re.fullmatch(r"[A-Za-z0-9_-]{11}",vids[0])))
    except (ValueError,UnicodeError):return False

def validate_command(op, args):
    if not isinstance(args, dict):
        raise ValueError("Invalid browser arguments")
    window = {"windowId"}
    tab = window | {"tabId", "expectedUrl"}
    keys = set(args)
    allowed = {
        "current": set(), "tabs": window, "new": tab | {"url"},
        "navigate": tab | {"url"}, "activate": tab, "close": tab,
        "windowFullscreen": tab | {"enabled"},
        "spnFocus": tab,
        "spnEpisodeList": tab,
        "youtubeAttest": tab,
        "youtubeRevalidate": tab | {"proofKey"},
        "youtubeSelect": tab | {"query"},
        "youtubeRemember": tab | {"query"},
        "youtubeSelectOrdinal": tab | {"query","contextKey","selectorKind","selector"},
        "youtubeSelectCurrentOrdinal": window | {"tabId","anchorKey","index"},
        "youtubeSelectContext": tab | {"query","contextKey","selectorKind","selector"},
        "youtubeListContext": tab | {"query","contextKey"},
        "youtubeSelectListed": tab | {"query","contextKey","listKey","index"},
        "youtubeNew": window | {"tabId","anchorKey","url"},
        "spnNew": window | {"tabId","anchorKey","url"},
        "spnFind": window | {"tabId","anchorKey","requireEpisode"},
    }
    if op in allowed:
        if keys != allowed[op]:
            raise ValueError("Invalid browser command fields")
    elif op in ("viewingStart","viewingProbe","viewingStop"):
        if keys != (tab if op=="viewingStart" else tab|{"documentId","viewingKey"}) or not viewing_url(args.get("expectedUrl")):
            raise ValueError("Invalid viewing target")
        if op!="viewingStart" and not _matches(ID_RE,args.get("viewingKey")):
            raise ValueError("Invalid viewing key")
    elif op == "media":
        action = args.get("action")
        common = tab | {"action"}
        numeric = {"seek": (-600, 600), "volume": (0, 1), "speed": (0.25, 4)}
        boolean = {"subtitles"}
        simple = {"play", "pause", "toggle", "restart", "mute", "unmute", "fullscreen", "exitFullscreen"}
        if action in ("probe","resumeProbe"):
            if action=="resumeProbe" and not (spn_page_identity(args.get("expectedUrl")) or (0,0))[0]:
                raise ValueError("Invalid series resume probe")
            if keys not in (common, common | {"documentId"}):
                raise ValueError("Invalid media probe")
        else:
            common |= {"documentId"}
            if action in numeric:
                if keys != common | {"value"} or not _number(args["value"], *numeric[action]):
                    raise ValueError("Invalid media value")
            elif action in ("audioMenu","playCenter","resumeSaved"):
                pos=spn_page_identity(args.get("expectedUrl"))
                if keys!=common or not pos or not pos[0]:
                    raise ValueError("Invalid series audio menu")
            elif action=="audioTrack":
                pos=spn_page_identity(args.get("expectedUrl"))
                value=args.get("value")
                if (keys!=common|{"value"} or not pos or not pos[0] or type(value) is not str
                        or (value!="next" and not re.fullmatch(r"name:[a-zа-я0-9][a-zа-я0-9 -]{0,63}",value))):
                    raise ValueError("Invalid series audio selection")
            elif action in boolean:
                if keys != common | {"value"} or type(args["value"]) is not bool:
                    raise ValueError("Invalid media state")
            elif action in simple:
                if keys != common:
                    raise ValueError("Invalid media action fields")
            else:
                raise ValueError("Unsupported media action")
    else:
        raise ValueError("Unsupported browser operation")
    for key in ("windowId", "tabId"):
        if key in args and not _integer(args[key]):
            raise ValueError("Invalid target identity")
    if "documentId" in args and not _matches(DOC_RE, args["documentId"]):
        raise ValueError("Invalid document identity")
    if "expectedUrl" in args and not _url(args["expectedUrl"]):
        raise ValueError("Invalid expected address")
    if "url" in args and not _url(args["url"], destination=True):
        raise ValueError("Invalid destination")
    if op in ("youtubeAttest","youtubeRevalidate"):
        if not re.fullmatch(r"https://www\.youtube\.com/watch\?v=[A-Za-z0-9_-]{11}", args["expectedUrl"]):
            raise ValueError("Invalid canonical YouTube watch target")
        if op=="youtubeRevalidate" and not _matches(DOC_RE,args["proofKey"]):
            raise ValueError("Invalid watch attestation key")
    if op=="youtubeNew":
        if not _matches(ID_RE,args["anchorKey"]):
            raise ValueError("Invalid current tab proof")
        if not youtube_new_destination(args["url"]):
            raise ValueError("Invalid YouTube destination")
    if op=="spnEpisodeList" and not (spn_page_identity(args.get("expectedUrl")) or (0,0))[0]:
        raise ValueError("Invalid current episode list target")
    if op=="spnFocus" and not spn_new_destination(args["expectedUrl"]):
        raise ValueError("Invalid Supernatural focus target")
    if op in ("spnNew","spnFind"):
        if not _matches(DOC_RE,args["anchorKey"]):
            raise ValueError("Invalid current tab proof")
        if op=="spnNew" and not spn_new_destination(args["url"]):
            raise ValueError("Invalid Supernatural destination")
        if op=="spnFind" and type(args["requireEpisode"]) is not bool:
            raise ValueError("Invalid Supernatural selection scope")
    if op in ("youtubeSelect","youtubeRemember","youtubeSelectOrdinal","youtubeSelectContext","youtubeListContext","youtubeSelectListed") and not _youtube_search_match(args["expectedUrl"],args["query"]):
        raise ValueError("Invalid exact YouTube search")
    if op in ("youtubeSelectOrdinal","youtubeSelectContext","youtubeListContext","youtubeSelectListed") and not _matches(ID_RE,args["contextKey"]):
        raise ValueError("Invalid YouTube context proof")
    if op=="youtubeSelectListed" and (not _matches(ID_RE,args["listKey"]) or type(args["index"]) is not int or not 1<=args["index"]<=10):
        raise ValueError("Invalid YouTube list confirmation")
    if op=="youtubeSelectCurrentOrdinal" and (not _matches(ID_RE,args["anchorKey"]) or type(args["index"]) is not int or not 1<=args["index"]<=10):
        raise ValueError("Invalid current result selection")
    if op=="youtubeSelectOrdinal" and args["selectorKind"]!="ordinal":raise ValueError("Ordinal required")
    if op in ("youtubeSelectContext","youtubeSelectOrdinal"):
        kind,selector=args["selectorKind"],args["selector"]
        if kind=="ordinal":
            if type(selector) is not int or not 1<=selector<=10: raise ValueError("Invalid result number")
        elif kind=="title":
            if not isinstance(selector,str) or not selector or selector!=selector.strip(): raise ValueError("Invalid result title")
            try:
                if len(selector.encode("utf-16-le"))>1024 or re.search(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]",selector): raise ValueError("Invalid result title")
            except UnicodeError as exc: raise ValueError("Invalid result title") from exc
        else: raise ValueError("Invalid result selector")
    if "enabled" in args and type(args["enabled"]) is not bool:
        raise ValueError("Invalid fullscreen state")
    return dict(args)


PAIR_PROTOCOL="jarvis-browser-v2"
_NATIVE_EXTENSION_VERSION="1.0.23"
_NATIVE_ORIGIN="chrome-extension://jhmoloknafpfdnkfiolbaoclhglogmnk"
_NATIVE_TICKET_SECONDS=20
_NATIVE_EPOCH_RE=re.compile(r"[0-9a-f]{64}\Z")
_NATIVE_PROFILE_RE=re.compile(r"[A-Za-z0-9_-]{32}\Z")
_ATTEST_OPS=frozenset({"youtubeAttest","youtubeRevalidate"})
_LEGACY_VERSION="1.0.11"
_ATTEST_VERSION="1.0.12"
_VERSION_RE=re.compile(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){1,3}\Z")

def _expected_extension_version():
    from .browser_extension_install import package_version
    return package_version()

def _version(value):
    return value if type(value) is str and _VERSION_RE.fullmatch(value) else None
class Bridge:
    def __init__(self, clock=time.monotonic, *, expected_version=_expected_extension_version, allow_legacy=False, native_authority=None):
        self._clock = clock
        self._expected_provider=expected_version
        self._allow_legacy=allow_legacy is True
        self._expected_cache=None
        self._pair_issue=None
        self._cv = threading.Condition()
        self._pair = None
        self._native_pair = None
        # Only an in-process authenticated native broker may provide this adapter.
        # HTTP /pair never invokes it; unset in the current production singleton.
        self._native_authority = native_authority
        self._peer = None
        self._bound_peer=ContextVar("jarvis_bound_browser_peer",default=None)
        self._pending = {}
        self._late_results = {}
        self._queue = deque()
        self._server = None

    def _clear_locked(self):
        self._pair_issue=None
        self._native_pair=None
        self._peer = None
        self._pending.clear()
        self._late_results.clear()
        self._queue.clear()
        self._cv.notify_all()

    def _expire_locked(self):
        now = self._clock()
        if self._pair and self._pair[1] <= now:
            self._pair = None
            self._pair_issue=None
        if self._native_pair and (self._native_pair["expires"] <= now or not self._native_current_locked(self._native_pair["binding"])):
            self._native_pair=None
        if self._peer and (self._peer["expires"] <= now or now - self._peer["seen"] > IDLE_SECONDS
                           or (self._peer.get("pair_mode")=="native" and not self._native_current_locked(self._peer.get("native_binding")))):
            self._clear_locked()
        for rid, late in tuple(self._late_results.items()):
            if late["expires"] <= now or late["peer"] is not self._peer:
                self._late_results.pop(rid, None)
        for rid, entry in tuple(self._pending.items()):
            # An ordinal cancelled before claim never acquires browser authority.
            cancelled=entry.get("cancelled")
            if cancelled is not None and _queued_cancelled(cancelled) and not entry["claimed"]:
                self._pending.pop(rid,None)
                continue
            if entry["deadline"] <= now and entry["reply"] is None:
                self._pending.pop(rid, None)
                # Only a known claimed command of the exact present peer.
                # Never retain args/results, requeue it, or extend its TTL.
                if entry["claimed"] and self._peer is not None and entry["peer"] is self._peer:
                    expires=min(entry["deadline"]+LATE_RESULT_SECONDS,self._peer["expires"])
                    if expires>now:
                        while len(self._late_results)>=MAX_LATE_RESULTS:
                            self._late_results.pop(next(iter(self._late_results)))
                        self._late_results[rid]={"peer":self._peer,"expires":expires}
        self._queue = deque(rid for rid in self._queue if rid in self._pending)

    def begin_pairing(self):
        """Explicit app action; invalidates existing session and old pair code."""
        self.start()
        with self._cv:
            self._clear_locked()
            code = secrets.token_urlsafe(24)
            self._pair = (code, self._clock() + PAIR_SECONDS, "manual")
            return code

    def begin_pairing_if_idle(self):
        """Install-button opt-in: never revoke an existing peer or pair code."""
        self.start()
        with self._cv:
            self._expire_locked()
            if self._peer is not None or self._pair is not None or self._native_pair is not None:
                return None
            code=secrets.token_urlsafe(24)
            self._pair_issue=None
            self._pair=(code,self._clock()+PAIR_SECONDS, "install")
            return code

    def set_native_authority(self,authority):
        """Local service generation only. Not reachable from HTTP."""
        if authority is None or not callable(getattr(authority,"consume",None)) or not callable(getattr(authority,"current",None)):
            raise BridgeError("Invalid native association service")
        with self._cv:
            self._expire_locked()
            if self._native_authority is not None and self._native_authority is not authority and (self._native_pair or self._peer and self._peer.get("pair_mode")=="native"):
                raise BridgeError("Native association service busy")
            self._native_authority=authority

    def _native_current_locked(self,binding):
        # Contract is a fast local, nonblocking epoch check that never reenters Bridge.
        try:
            return self._native_authority is not None and self._native_authority.current(binding) is True
        except Exception:return False

    def issue_native_ticket(self, grant):
        """Internal native broker only; fail closed if unavailable.
        
        consume() must accept a one-use authenticated grant from the native
        handshake, not HTTP body data, and return the canonical binding.
        The broker owns durable explicit opt-in, identity, window attestation,
        STOP/revoke epoch and cryptographic verification. Only a short-lived
        ticket is returned over its authenticated channel. Never overwrite
        an active/manual peer or pending credentials.
        """
        with self._cv:
            self._expire_locked()
            if self._native_authority is None or self._expected()!=_NATIVE_EXTENSION_VERSION:
                raise BridgeError("Native association unavailable")
            if self._peer is not None or self._pair is not None or self._native_pair is not None:
                raise BridgeError("Browser bridge busy")
            try:binding=self._native_authority.consume(grant)
            except Exception:raise BridgeError("Native association not authorized") from None
            expected={"origin","profile","clientId","windowId","tabId","epoch","version"}
            if (type(binding) is not dict or set(binding)!=expected or binding["origin"]!=_NATIVE_ORIGIN
                or binding["version"]!=_NATIVE_EXTENSION_VERSION or not _matches(_NATIVE_PROFILE_RE,binding["profile"])
                or not _matches(TOKEN_RE,binding["clientId"]) or not _matches(_NATIVE_EPOCH_RE,binding["epoch"])
                or not _integer(binding["windowId"]) or binding["windowId"]<=0 or not _integer(binding["tabId"]) or binding["tabId"]<=0
                or not self._native_current_locked(binding)):
                raise BridgeError("Native association not authorized")
            # start() is normally called only on explicit lifecycle admission.
            # This call is reachable solely after native authorization, never HTTP.
            self.start()
            code=secrets.token_urlsafe(24)
            self._native_pair={"code":code,"expires":self._clock()+_NATIVE_TICKET_SECONDS,"binding":dict(binding)}
            return code

    @staticmethod
    def _pair_digest(code):
        return hashlib.sha256(code.encode("ascii")).digest()

    def pairing_status(self,code):
        """Local UI status only, matched to the exact issued code."""
        if not _matches(TOKEN_RE,code):return "expired"
        with self._cv:
            self._expire_locked()
            if self._peer is not None:
                return ("paired" if self._compatible_locked() else "incompatible") if hmac.compare_digest(self._pair_digest(code),self._peer.get("pair_digest",b"")) else "superseded"
            if self._pair is not None:
                return "pending" if hmac.compare_digest(code,self._pair[0]) else "superseded"
            return "expired"

    def commit_install_pairing(self,code,commit):
        """Commit local preference only while this exact authenticated peer
        is current. The short callback may only read/write local preferences,
        never call the bridge or another operation requiring the bridge lock.
        """
        if not _matches(TOKEN_RE,code) or not callable(commit):return "superseded"
        with self._cv:
            self._expire_locked()
            if not self._compatible_locked() or not hmac.compare_digest(self._pair_digest(code),self._peer.get("pair_digest",b"")):
                return "superseded"
            peer=self._peer
            if peer.get("pair_mode")!="install" or peer.get("version")!=self._expected():return "superseded"
            try:accepted=commit() is True
            except Exception:accepted=False
            # The callback is local preference-only. Also defend against
            # re-entrant turnover or expiration during a delayed callback.
            self._expire_locked()
            if self._peer is not peer:return "unknown"
            if not accepted:
                self._clear_locked()
                return "failed"
            return "committed"

    def cancel_install_pairing(self,code,*,revoke_peer=False):
        """Cancel only this install code. Never disturb another pairing/peer."""
        if not _matches(TOKEN_RE,code):return False
        with self._cv:
            self._expire_locked()
            if self._peer is not None:
                if revoke_peer is True and hmac.compare_digest(self._pair_digest(code),self._peer.get("pair_digest",b"")):
                    self._clear_locked()
                    return True
                return False
            if self._pair is not None:
                if not hmac.compare_digest(code,self._pair[0]):return False
                self._pair=None;self._pair_issue=None;self._cv.notify_all()
            return True

    def _expected(self):
        if self._expected_cache is not None:return self._expected_cache
        try:
            result=_version(self._expected_provider())
            if result is not None:self._expected_cache=result
            return result
        except Exception:return None

    def _compatible_version(self,reported,expected,mode):
        return (reported==expected and expected is not None
                or self._allow_legacy and expected==_ATTEST_VERSION and reported==_LEGACY_VERSION and mode=="manual")

    def _compatible_locked(self):
        peer=self._peer
        expected=self._expected()
        return bool(peer and peer.get("protocol")==PAIR_PROTOCOL
                    and self._compatible_version(peer.get("version"),expected,peer.get("pair_mode")))

    def _supports_locked(self,op):
        if op in ("spnEpisodeList","youtubeSelectCurrentOrdinal"):
            return self._compatible_locked() and self._expected()==_NATIVE_EXTENSION_VERSION and self._peer.get("version")==self._expected()
        if op=="youtubeSelectOrdinal":
            return self._compatible_locked() and self._expected() in ("1.0.13",_NATIVE_EXTENSION_VERSION) and self._peer.get("version")==self._expected()
        return self._compatible_locked() and (op not in _ATTEST_OPS or
                    self._expected() in (_ATTEST_VERSION,"1.0.13",_NATIVE_EXTENSION_VERSION) and self._peer.get("version")==self._expected())

    def supports(self,op):
        """Capability is derived from exact paired version, never page/model input."""
        if op not in _ATTEST_OPS and op not in ("youtubeSelectOrdinal","youtubeSelectCurrentOrdinal"):return False
        with self._cv:
            self._expire_locked()
            bound=self._bound_peer.get()
            return (bound is None or bound is self._peer) and self._supports_locked(op)

    @contextmanager
    def bound_peer(self):
        """Pin this context to one existing authenticated peer across RPCs."""
        with self._cv:
            self._expire_locked()
            peer=self._peer
            if not peer or not self._compatible_locked():
                raise BridgeError("Browser extension disconnected or incompatible")
            existing=self._bound_peer.get()
            if existing is not None and existing is not peer:
                raise BridgeError("Bound browser peer changed")
            mark=self._bound_peer.set(peer)
        try:
            yield
        finally:
            self._bound_peer.reset(mark)

    def connected(self):
        with self._cv:
            self._expire_locked()
            return self._compatible_locked()

    def observation_epoch(self):
        """Opaque readback identity; never transmit or persist this value."""
        with self._cv:
            self._expire_locked()
            if not self._compatible_locked():return None
            token=self._peer.get("session")
            if not _matches(TOKEN_RE,token):return None
            return hashlib.sha256(token.encode("ascii")).digest()

    def connection_status(self):
        """Pairing version report, not a proof of active extension file path."""
        with self._cv:
            self._expire_locked()
            expected=self._expected()
            peer=self._peer
            issue=self._pair_issue if self._pair is not None else None
            state="connected" if self._compatible_locked() else (issue["state"] if issue else "not_connected")
            return {"state":state,"expected_version":expected,
                    "connected_version":peer.get("version") if state=="connected" else None,
                    "reported_version":issue.get("version") if issue else None,
                    "compatibility":("full" if peer.get("version")==expected else "legacy_base") if state=="connected" else None,
                    "watch_attestation":bool(state=="connected" and self._supports_locked("youtubeAttest")),
                    "protocol":PAIR_PROTOCOL,"active_path_confirmed":False}
    def origin_permitted(self, origin):
        with self._cv:
            self._expire_locked()
            return bool(_matches(ORIGIN_RE, origin) and
                        (self._pair is not None or
                         self._native_pair is not None and origin==self._native_pair["binding"]["origin"] or
                         self._peer is not None and self._peer["origin"] == origin))

    def disconnect(self):
        with self._cv:
            self._pair = None
            self._clear_locked()

    def _pair_native_locked(self,origin,body):
        item=self._native_pair
        if not item:return None
        code=body.get("code")
        if not _matches(TOKEN_RE,code) or not hmac.compare_digest(code,item["code"]):return None
        # Consume a correctly guessed ticket before validating other fields.
        self._native_pair=None
        b=item["binding"]
        if (set(body)!={"code","clientId","version","protocol","windowId","tabId"}
            or origin!=b["origin"] or type(body.get("clientId")) is not str or body["clientId"]!=b["clientId"]
            or type(body.get("version")) is not str or body["version"]!=b["version"]
            or body.get("protocol")!=PAIR_PROTOCOL or not _integer(body.get("windowId")) or not _integer(body.get("tabId"))
            or body["windowId"]!=b["windowId"] or body["tabId"]!=b["tabId"]
            or self._expected()!=b["version"] or not self._native_current_locked(b)
            or self._peer is not None or self._pair is not None):
            raise Rejected("Native association not authorized")
        session=secrets.token_urlsafe(32);now=self._clock()
        self._peer=dict(origin=origin,clientId=b["clientId"],session=session,seen=now,expires=now+SESSION_SECONDS,
            pair_digest=self._pair_digest(code),version=b["version"],protocol=PAIR_PROTOCOL,pair_mode="native",native_binding=dict(b))
        self._cv.notify_all()
        return {"session":session,"expiresIn":SESSION_SECONDS,"version":b["version"],"protocol":PAIR_PROTOCOL}

    def _pair_locked(self, origin, body):
        native=self._pair_native_locked(origin,body)
        if native is not None:return native
        keys=set(body)
        if keys not in ({"code","clientId"},{"code","clientId","version","protocol"}):
            raise Rejected("Invalid pair")
        code,client=body["code"],body["clientId"]
        if (not self._pair or not _matches(TOKEN_RE,code) or not _matches(ID_RE,client)
                or not hmac.compare_digest(code,self._pair[0])):
            raise Rejected("Pairing not authorized")
        expected=self._expected()
        reported=_version(body.get("version"))
        protocol=body.get("protocol")
        issue=("expected_unavailable" if expected is None else "legacy" if keys=={"code","clientId"}
               else "version_mismatch" if not self._compatible_version(reported,expected,self._pair[2]) else "protocol_mismatch" if protocol!=PAIR_PROTOCOL else None)
        if issue:
            # An exact current code was supplied, but the active extension did
            # not prove version/protocol compatibility. Retain pending code;
            # never create session nor enable any old/new operations.
            self._pair_issue={"state":issue,"version":reported}
            self._cv.notify_all()
            return {"error":"VERSION_MISMATCH","expectedVersion":expected,"protocol":PAIR_PROTOCOL}
        mode=self._pair[2]
        self._pair=None;self._pair_issue=None
        session=secrets.token_urlsafe(32);now=self._clock()
        self._peer=dict(origin=origin,clientId=client,session=session,seen=now,expires=now+SESSION_SECONDS,
                        pair_digest=self._pair_digest(code),version=reported,protocol=PAIR_PROTOCOL,pair_mode=mode)
        self._cv.notify_all()
        return {"session":session,"expiresIn":SESSION_SECONDS,"version":reported,"protocol":PAIR_PROTOCOL}
    def _auth_locked(self, origin, body):
        self._expire_locked()
        peer = self._peer
        if peer is not None and not self._compatible_locked():
            self._clear_locked();raise Rejected("Incompatible extension session")
        session, client = body.get("session"), body.get("clientId")
        if (not peer or peer["origin"] != origin or not _matches(ID_RE, client) or client != peer["clientId"]
                or not _matches(TOKEN_RE, session) or not hmac.compare_digest(session, peer["session"])):
            raise Rejected("Session not authorized")
        peer["seen"] = self._clock()
        return peer

    def handle(self, origin, path, body):
        """Pure authenticated protocol dispatcher; no socket needed for tests."""
        if not _matches(ORIGIN_RE, origin) or type(body) is not dict or not _bounded_json(body):
            raise Rejected("Invalid origin or payload")
        with self._cv:
            self._expire_locked()
            if path == "/pair":
                return self._pair_locked(origin, body)
            peer = self._auth_locked(origin, body)
            if path == "/poll":
                if set(body) != {"clientId", "session"}:
                    raise Rejected("Invalid poll")
                end = self._clock() + POLL_SECONDS
                while self._peer is peer:
                    self._expire_locked()
                    if self._peer is not peer:
                        break
                    while self._queue and not any(e["claimed"] and e["reply"] is None for e in self._pending.values()):
                        rid = self._queue.popleft()
                        entry = self._pending.get(rid)
                        if not entry or entry["claimed"] or entry["peer"] is not peer:
                            continue
                        ttl = int((entry["deadline"] - self._clock()) * 1000)
                        if ttl <= 0:
                            self._pending.pop(rid, None)
                            continue
                        cancelled=entry.get("cancelled")
                        if cancelled is not None and _queued_cancelled(cancelled):
                            self._pending.pop(rid,None);continue
                        entry["claimed"] = True
                        # Still under the queue lock: cancellation observed
                        # before the claim leaves this process is not sent.
                        if cancelled is not None and _queued_cancelled(cancelled):
                            entry["claimed"]=False;self._pending.pop(rid,None);continue
                        return {"command": {"id": rid, "op": entry["op"], "args": entry["args"], "ttlMs": ttl}}
                    left = end - self._clock()
                    if left <= 0:
                        return {"command": None}
                    self._cv.wait(min(left, 0.5))
                raise Rejected("Disconnected")
            if path == "/result":
                if set(body) != {"clientId", "session", "id", "ok", "result", "error"}:
                    raise Rejected("Invalid result")
                rid = body["id"]
                if (not _matches(TOKEN_RE,rid) or type(body["ok"]) is not bool
                        or not isinstance(body["error"],str) or len(body["error"])>160):
                    raise Rejected("Invalid result fields")
                entry = self._pending.get(rid)
                if entry is None:
                    late=self._late_results.get(rid)
                    if late and late["peer"] is peer and late["expires"]>self._clock():
                        # ACK delivery only. The original command already
                        # timed out; never return its data, recreate pending
                        # authority or replay a possibly completed mutation.
                        self._late_results.pop(rid,None)
                        return {"ok": True}
                    raise Rejected("Unknown or expired request")
                if not entry["claimed"] or entry["peer"] is not peer or entry["reply"] is not None:
                    raise Rejected("Unknown or expired request")
                entry["reply"] = (body["ok"], body["result"], body["error"])
                self._cv.notify_all()
                return {"ok": True}
            if path == "/disconnect":
                if set(body) != {"clientId", "session"}:
                    raise Rejected("Invalid disconnect")
                self._clear_locked()
                return {"ok": True}
            raise Rejected("Unknown endpoint")

    def request(self, op, *, timeout=15, before_send=None, cancelled=None, **args):
        args = validate_command(op, args)
        if op in ("youtubeSelectOrdinal","spnEpisodeList","youtubeSelectCurrentOrdinal"):
            if not callable(before_send) or not isinstance(cancelled,threading.Event):
                raise BridgeError("Ordinal admission missing")
            # Full source-owner guard runs only on the original caller; it
            # may consult user command state, so never under the queue lock.
            before_send()
        elif op=="media" and args["action"]!="probe" and (before_send is not None or cancelled is not None):
            if not callable(before_send) or not _media_cancel_events(cancelled):
                raise BridgeError("Media admission missing")
            before_send()
        elif before_send is not None or cancelled is not None:
            raise BridgeError("Unexpected browser admission")
        if not _number(timeout, 0.05, MAX_TIMEOUT):
            raise ValueError("Invalid browser timeout")
        with self._cv:
            self._expire_locked()
            peer = self._peer
            if self._bound_peer.get() is not None and self._bound_peer.get() is not peer:
                raise BridgeError("Bound browser peer changed")
            if not peer or not self._compatible_locked():
                raise BridgeError("Browser extension disconnected or incompatible")
            if not self._supports_locked(op):
                raise BridgeError("Browser capability unavailable for this paired extension version")
            if peer.get("pair_mode")=="native" and "windowId" in args and args["windowId"]!=peer["native_binding"]["windowId"]:
                raise BridgeError("Native browser window changed")
            if len(self._pending) >= MAX_QUEUE:
                raise BridgeError("Browser extension busy")
            rid = secrets.token_urlsafe(24)
            if rid in self._pending or rid in self._late_results:
                raise BridgeError("Browser request identity collision")
            if cancelled is not None and _queued_cancelled(cancelled):
                if op=="media":raise MediaAdmissionCancelled()
                raise BridgeError("Ordinal cancelled before enqueue")
            entry = dict(op=op, args=args, peer=peer, deadline=self._clock()+timeout, claimed=False, reply=None)
            if cancelled is not None:entry["cancelled"]=cancelled
            self._pending[rid] = entry
            self._queue.append(rid)
            self._cv.notify_all()
            try:
                while True:
                    self._expire_locked()
                    if self._peer is not peer:
                        raise BridgeError("Browser extension disconnected")
                    if cancelled is not None and _queued_cancelled(cancelled) and not entry["claimed"]:
                        if op=="media":raise MediaAdmissionCancelled()
                        raise BridgeError("Ordinal cancelled before claim")
                    if entry["reply"] is not None:
                        if cancelled is not None and _queued_cancelled(cancelled):
                            if op=="media":raise MediaAdmissionCancelled(claimed=True)
                            raise BridgeError("Ordinal interrupted after claim; outcome uncertain")
                        ok, result, error = entry["reply"]
                        if not ok:
                            # Untrusted browser error text is never logged/displayed.
                            raise BridgeError("Browser did not confirm the requested operation",code=error if op=="media" else None)
                        return result
                    remaining = entry["deadline"] - self._clock()
                    if remaining <= 0:
                        if op=="media" and cancelled is not None and _queued_cancelled(cancelled) and entry["claimed"]:
                            raise MediaAdmissionCancelled(claimed=True)
                        raise BridgeError("Browser response timed out; operation may have run; verify before repeating")
                    self._cv.wait(min(remaining, 0.5))
            finally:
                self._pending.pop(rid, None)
                try:
                    self._queue.remove(rid)
                except ValueError:
                    pass

    def start(self):
        """Explicit local lifecycle action, never triggered by request()."""
        with self._cv:
            if self._server:
                return
            bridge = self
            class Server(ThreadingHTTPServer):
                daemon_threads = True
                block_on_close = False
                allow_reuse_address = False
                request_queue_size = 8
                _slots = threading.BoundedSemaphore(12)
                def process_request(self, request, client_address):
                    if not self._slots.acquire(False):
                        self.shutdown_request(request)
                        return
                    try:
                        super().process_request(request, client_address)
                    except BaseException:
                        self._slots.release()
                        raise
                def process_request_thread(self, request, client_address):
                    try:
                        super().process_request_thread(request, client_address)
                    finally:
                        self._slots.release()
                def handle_error(self, request, client_address):
                    pass
            class Handler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.0"
                def setup(self):
                    self.request.settimeout(POLL_SECONDS+3)
                    super().setup()
                def log_message(self, *args):
                    pass
                def _origin(self):
                    origins = self.headers.get_all("Origin", [])
                    hosts = self.headers.get_all("Host", [])
                    if hosts != [f"{HOST}:{self.server.server_address[1]}"] or len(origins) != 1:
                        raise Rejected("Invalid origin")
                    origin = origins[0]
                    if not bridge.origin_permitted(origin):
                        raise Rejected("Invalid origin")
                    if self.path not in {"/pair", "/poll", "/result", "/disconnect"}:
                        raise Rejected("Unknown endpoint")
                    return origin
                def _send(self, status, body, origin=None):
                    raw = json.dumps(body, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    if origin:
                        self.send_header("Access-Control-Allow-Origin", origin)
                        self.send_header("Vary", "Origin")
                    self.end_headers()
                    if raw:
                        self.wfile.write(raw)
                def do_OPTIONS(self):
                    try:
                        origin = self._origin()
                        if self.headers.get("Access-Control-Request-Method") != "POST":
                            raise Rejected("Invalid preflight")
                        self.send_response(204)
                        self.send_header("Access-Control-Allow-Origin", origin)
                        self.send_header("Access-Control-Allow-Methods", "POST")
                        self.send_header("Access-Control-Allow-Headers", "Content-Type")
                        self.send_header("Access-Control-Allow-Private-Network", "true")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Vary", "Origin")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                    except Rejected:
                        self._send(403, {"error": "forbidden"})
                def do_POST(self):
                    origin = None
                    try:
                        origin = self._origin()
                        if self.headers.get("Transfer-Encoding") is not None or self.headers.get_content_type() != "application/json":
                            raise Rejected("Invalid request encoding")
                        lengths = self.headers.get_all("Content-Length", [])
                        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 8:
                            raise Rejected("Invalid body length")
                        length = int(lengths[0])
                        if not 1 <= length <= MAX_BODY:
                            raise Rejected("Invalid body length")
                        raw = self.rfile.read(length)
                        if len(raw) != length:
                            raise Rejected("Incomplete body")
                        def bad_constant(_):
                            raise ValueError("Nonfinite JSON")
                        def unique_keys(pairs):
                            obj = {}
                            for key, value in pairs:
                                if key in obj:
                                    raise ValueError("Duplicate JSON key")
                                obj[key] = value
                            return obj
                        body = json.loads(raw.decode("utf-8"), parse_constant=bad_constant, object_pairs_hook=unique_keys)
                        reply = bridge.handle(origin, self.path, body)
                        self._send(200, reply, origin)
                    except (Rejected, ValueError, RecursionError, UnicodeError):
                        self._send(403, {"error": "forbidden"}, origin)
                    except OSError:
                        pass
            try:
                server = Server((HOST, PORT), Handler)
            except OSError as exc:
                raise BridgeError("Cannot start local browser bridge") from exc
            self._server = server
            threading.Thread(target=server.serve_forever, name="Jarvis-browser-bridge", daemon=True).start()

    def stop(self):
        self.disconnect()
        with self._cv:
            server, self._server = self._server, None
        if server:
            server.shutdown()
            server.server_close()


_bridge = Bridge(allow_legacy=True)
begin_pairing = _bridge.begin_pairing
begin_pairing_if_idle = _bridge.begin_pairing_if_idle
pairing_status = _bridge.pairing_status
commit_install_pairing = _bridge.commit_install_pairing
cancel_install_pairing = _bridge.cancel_install_pairing
connected = _bridge.connected
bound_peer = _bridge.bound_peer
connection_status = _bridge.connection_status
observation_epoch = _bridge.observation_epoch
supports = _bridge.supports
request = _bridge.request
disconnect = _bridge.disconnect
stop = _bridge.stop
