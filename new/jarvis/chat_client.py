"""Selection and command targeting for the two supported desktop chat clients.

RustCord 0.4.63 is a native egui application, not Electron: the publisher
documents its keyboard shortcuts but does not expose labelled accessible controls.
Only use documented shortcuts; never infer a recipient or microphone state.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import re

PREFERENCE = "communication_client"
CLIENTS = {"discord": ("Discord", "discord.exe"), "rustcord": ("RustCord", "rustcord.exe")}
_OVERRIDE = ContextVar("jarvis_chat_client", default=None)

def normalize(value):
    raw = str(value or "").strip().casefold()
    if raw in ("rustcord", "rustcord.exe", "rustkord", "rastkord", "rustkorde", "rastkorde",  "\u0440\u0430\u0441\u0442\u043a\u043e\u0440\u0434", "\u0440\u0443\u0441\u0442\u043a\u043e\u0440\u0434"):
        return "rustcord"
    return "discord"

def preferred():
    from . import voice
    return normalize(voice.opt(PREFERENCE, "discord"))

def selected():
    return _OVERRIDE.get() or preferred()

def display():
    return CLIENTS[selected()][0]

def executable():
    return CLIENTS[selected()][1]

def is_rustcord():
    return selected() == "rustcord"

def named_client(value):
    """Only exact names, never fuzzy aliases or incidental message text."""
    raw = str(value or "").strip().casefold()
    if raw in ("discord", "discord.exe", "diskord", "diskorda", "diskorde",  "\u0434\u0438\u0441\u043a\u043e\u0440\u0434", "\u0434\u0438\u0441\u043a\u043e\u0440\u0434\u0430", "\u0434\u0438\u0441\u043a\u043e\u0440\u0434\u0435"):
        return "discord"
    if raw in ("rustcord", "rustcord.exe", "rustkord", "rastkord", "rustkorde", "rastkorde",  "\u0440\u0430\u0441\u0442\u043a\u043e\u0440\u0434", "\u0440\u0430\u0441\u0442\u043a\u043e\u0440\u0434\u0435", "\u0440\u0443\u0441\u0442\u043a\u043e\u0440\u0434", "\u0440\u0443\u0441\u0442\u043a\u043e\u0440\u0434\u0435"):
        return "rustcord"
    return None

def app_target(names):
    """RustCord explicitly named overrides; Discord names denote selected client."""
    values = tuple(names) if isinstance(names,(list,tuple,set,frozenset)) else ()
    names = [named_client(v) for v in values]
    if names and all(names):
        if "rustcord" in names:
            return "rustcord"
        return selected()
    return None

@contextmanager
def use_client(client):
    token = _OVERRIDE.set(normalize(client))
    try:
        yield
    finally:
        _OVERRIDE.reset(token)

# Normalise the explicitly named RustCord client only at supported command
# boundaries. A message body or a search query containing "RustCord" stays intact.
_RUST = r"(?:rustcord|\u0440[\u0430\u0443]\u0441\u0442\u043a\u043e\u0440\u0434(?:\u0430|\u0435|\u0443)?)"
_PREFIX = r"(?:\u043e\u0442\u043a\u0440\u043e\u0439|\u0437\u0430\u043f\u0443\u0441\u0442\u0438|\u0432\u043a\u043b\u044e\u0447\u0438|\u0437\u0430\u043a\u0440\u043e\u0439|\u043f\u043e\u043a\u0430\u0436\u0438|\u0440\u0430\u0437\u0432\u0435\u0440\u043d\u0438|\u043f\u0435\u0440\u0435\u043a\u043b\u044e\u0447\u0438\u0441\u044c|\u043f\u0435\u0440\u0435\u0439\u0434\u0438|\u0432\u0435\u0440\u043d\u0438\u0441\u044c)"
_DIRECT = re.compile(r"^" + _PREFIX + r" (?:\u043c\u043d\u0435 )?(?:(?:\u043d\u0430|\u0432|\u043a) )?(?:(?:\u043f\u0440\u0438\u043b\u043e\u0436\u0435\u043d\u0438\u0435|\u043f\u0440\u043e\u0433\u0440\u0430\u043c\u043c\u0443|\u043e\u043a\u043d\u043e) )?(?P<app>"+_RUST+r")[ .!?]*$", re.I)
_MESSAGE = re.compile(r"^(?:\u043d\u0430\u043f\u0438\u0448\u0438|\u043e\u0442\u043f\u0440\u0430\u0432\u044c) (?:\u0441\u043e\u043e\u0431\u0449\u0435\u043d\u0438\u0435 )?\u0432 (?P<app>"+_RUST+r")(?=$|[ :,.!?])", re.I)
_FIND = re.compile(r"^(?:\u043d\u0430\u0439\u0434\u0438 \u0441\u043e\u043e\u0431\u0449\u0435\u043d\u0438\u0435 (?:\u043e\u0442|\u0441\u043e \u0441\u043b\u043e\u0432\u043e\u043c)|(?:\u043e\u0442\u043a\u0440\u043e\u0439|\u043f\u043e\u043a\u0430\u0436\u0438) (?:\u043f\u043e\u0438\u0441\u043a|(?:\u043d\u0435\u043f\u0440\u043e\u0447\u0438\u0442\u0430\u043d\u043d\u044b\u0435 )?(?:\u0441\u043e\u043e\u0431\u0449\u0435\u043d\u0438\u044f|\u0443\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u044f)))", re.I)
_SUFFIX = re.compile(r"(?:\u0432|\u043d\u0430) (?P<app>"+_RUST+r")[ .!?]*$", re.I)
_CONTROL = re.compile(r"^(?:\u043f\u0435\u0440\u0435\u043a\u043b\u044e\u0447\u0438|\u0432\u044b\u043a\u043b\u044e\u0447\u0438|\u043e\u0442\u043a\u043b\u044e\u0447\u0438|\u0432\u043a\u043b\u044e\u0447\u0438|\u0437\u0430\u043f\u0443\u0441\u0442\u0438|\u043d\u0430\u0447\u043d\u0438|\u043e\u0441\u0442\u0430\u043d\u043e\u0432\u0438|\u043f\u0440\u0435\u043a\u0440\u0430\u0442\u0438|\u0437\u0430\u0432\u0435\u0440\u0448\u0438|\u043d\u0430\u0441\u0442\u0440\u043e\u0439|\u043e\u0442\u043f\u0440\u0430\u0432\u044c|\u0441\u043a\u0438\u043d\u044c) (?:\u043c\u043d\u0435 )?(?:\u043c\u0438\u043a\u0440\u043e\u0444\u043e\u043d|\u043c\u0438\u043a|\u0437\u0432\u0443\u043a|\u043d\u0430\u0443\u0448\u043d\u0438\u043a\u0438|\u0441\u0442\u0440\u0438\u043c|\u0434\u0435\u043c\u043e\u043d\u0441\u0442\u0440\u0430\u0446\u0438\u044e|\u0442\u0440\u0430\u043d\u0441\u043b\u044f\u0446\u0438\u044e|(?:\u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043d\u0443\u044e )?\u0441\u0441\u044b\u043b\u043a\u0443)", re.I)
def canonical_command(text):
    raw = str(text)
    hit = _DIRECT.search(raw) or _MESSAGE.search(raw)
    if hit is None and (_FIND.match(raw) or _CONTROL.match(raw)):
        hit = _SUFFIX.search(raw)
    if hit is None:
        return raw, None
    a,b = hit.span("app")
    # Extended search/inbox grammar uses the Russian inflected client name.
    replacement = "\u0434\u0438\u0441\u043a\u043e\u0440\u0434\u0435" if _FIND.match(raw) else "discord"
    if re.match(r"^\u043f\u0435\u0440\u0435\u043a\u043b\u044e\u0447\u0438\u0441\u044c", raw,re.I):
        replacement="\u0434\u0438\u0441\u043a\u043e\u0440\u0434"
    return raw[:a]+replacement+raw[b:], "rustcord"

@contextmanager
def command_scope(text):
    normalized, client = canonical_command(text)
    if client is None:
        yield normalized
    else:
        with use_client(client):
            yield normalized
