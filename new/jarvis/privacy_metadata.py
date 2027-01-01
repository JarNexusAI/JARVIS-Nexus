"""Explicit private response marker and metadata-only projection.

No browser, file, clipboard, profile, or application dependency. User-facing
values retain normal str compatibility. Only an audit copy is sanitized.
"""
from __future__ import annotations
import re

PRIVATE_RESULT_METADATA="[\u0421\u043e\u0434\u0435\u0440\u0436\u0438\u043c\u043e\u0435 \u043e\u0442\u0432\u0435\u0442\u0430 \u0441\u043a\u0440\u044b\u0442\u043e \u0438\u0437 \u0441\u043e\u043e\u0431\u0440\u0430\u0436\u0435\u043d\u0438\u0439 \u043f\u0440\u0438\u0432\u0430\u0442\u043d\u043e\u0441\u0442\u0438]"
# Exact .19 handler patterns: local search reports (paths/snippets), tab list,
# webpage find snippet, page digest, notes retrieval. No broad generic reads.
_PRIVATE_PATTERNS=tuple(re.compile(p) for p in ('(?:\u043d\u0430\u0439\u0434\u0438 \u043d\u0430 \u043a\u043e\u043c\u043f\u044c\u044e\u0442\u0435\u0440\u0435|\u043d\u0430\u0439\u0434\u0438 \u0432\u0435\u0437\u0434\u0435|\u043d\u0430\u0439\u0434\u0438 \u0432\u0441\u0435 \u043d\u0430 \u043a\u043e\u043c\u043f\u044c\u044e\u0442\u0435\u0440\u0435) (.+)', '\u043d\u0430\u0439\u0434\u0438 \u0442\u0435\u043a\u0441\u0442 (.+?) \u0432 (?:\u0444\u0430\u0439\u043b\u0430\u0445|\u0434\u043e\u043a\u0443\u043c\u0435\u043d\u0442\u0430\u0445|\u0441\u043e\u0434\u0435\u0440\u0436\u0438\u043c\u043e\u043c \u0444\u0430\u0439\u043b\u043e\u0432)', '(?:\u043f\u043e\u043a\u0430\u0436\u0438|\u043f\u0435\u0440\u0435\u0447\u0438\u0441\u043b\u0438) (?:\u0432\u0441\u0435 )?(?:\u043c\u043e\u0438 )?\u0432\u043a\u043b\u0430\u0434\u043a\u0438|\u043a\u0430\u043a\u0438\u0435 \u0432\u043a\u043b\u0430\u0434\u043a\u0438 \u043e\u0442\u043a\u0440\u044b\u0442\u044b', '\u043d\u0430\u0439\u0434\u0438 \u0442\u0435\u043a\u0441\u0442 \u043d\u0430 \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u0435 (.+)', '(?:\u043f\u0435\u0440\u0435\u0441\u043a\u0430\u0436\u0438|\u0441\u0443\u043c\u043c\u0438\u0440\u0443\u0439|\u043a\u0440\u0430\u0442\u043a\u043e \u043f\u0435\u0440\u0435\u0441\u043a\u0430\u0436\u0438) (?:\u043c\u043d\u0435 )?(?:\u0442\u0435\u043a\u0443\u0449\u0443\u044e )?(?:\u0441\u0442\u0440\u0430\u043d\u0438\u0446\u0443|\u0441\u0430\u0439\u0442|\u0441\u043e\u0434\u0435\u0440\u0436\u0438\u043c\u043e\u0435 \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u044b)|(?:\u043e \u0447\u0435\u043c|\u043f\u0440\u043e \u0447\u0442\u043e) \u044d\u0442\u0430 \u0441\u0442\u0440\u0430\u043d\u0438\u0446\u0430', '\u0447\u0442\u043e \u044f (\u043f\u0440\u043e\u0441\u0438\u043b )?(\u0437\u0430\u043f\u043e\u043c\u043d\u0438\u0442\u044c|\u043f\u0440\u043e\u0441\u0438\u043b)'))

class PrivateResponse(str):
    """Normal string for chat/speech; explicit metadata-only marker."""


def private_response(value):
    if isinstance(value,PrivateResponse):return value
    if type(value) is str:return PrivateResponse(value)
    if isinstance(value,str):
        # Existing apps.Problem is a str subclass with false bool. Preserve
        # its instance/type rather than replacing with a truthy PrivateResponse.
        try:value._jarvis_private_response=True
        except (AttributeError,TypeError):pass
    return value


def mark_private_exception(exc):
    """Keep exception identity/type while tagging metadata; re-raise unchanged."""
    try:exc._jarvis_private_response=True
    except (AttributeError,TypeError):pass
    return exc


def is_private_response(value):
    return isinstance(value,PrivateResponse) or (isinstance(value,(str,Exception)) and getattr(value,"_jarvis_private_response",False) is True)


def private_response_command(command):
    """Fallback for legacy observations after ordinary str conversion/errors."""
    if not isinstance(command,str) or len(command)>32768:return False
    normalized=" ".join(command.lower().replace("\u0451","\u0435").split()).strip(" .!?,")
    from . import semantic_memory,scoped_filename
    if scoped_filename.private_history(command):return True
    if semantic_memory.request(command):return True
    return any(pattern.fullmatch(normalized) for pattern in _PRIVATE_PATTERNS)


def private_summary(command,result,summary,*,force=False):
    if force or is_private_response(result) or private_response_command(command):
        return PRIVATE_RESULT_METADATA
    return summary


def _audit_value(value,force=False):
    if is_private_response(value):return PRIVATE_RESULT_METADATA
    if isinstance(value,dict):return {key:_audit_value(item,force) for key,item in value.items()}
    if isinstance(value,list):return [_audit_value(item,force) for item in value]
    if isinstance(value,tuple):return tuple(_audit_value(item,force) for item in value)
    if force and isinstance(value,str):return PRIVATE_RESULT_METADATA
    return value


def action_audit_payload(payload,*,force=False):
    """Keep original ActionResult data/message for callers; project audit copy."""
    # Only data/message are content fields; preserve audit envelope shape/status/id.
    data=payload.get("data")
    marked=isinstance(data,dict) and any(is_private_response(value) for value in data.values())
    if not force and not marked and not is_private_response(payload.get("message")):
        return payload
    clean=dict(payload)
    if "data" in clean:clean["data"]=_audit_value(clean["data"],force)
    if clean.get("message") and (force or is_private_response(clean["message"])):
        clean["message"]=PRIVATE_RESULT_METADATA
    return clean
