"""Bounded local vocabulary. No model output is admitted here."""
from .assistant_name import plain

INTENTS = {
    "что можно сделать в этом окне": "inspect",
    "что в этом окне": "inspect",
    "покажи первую кнопку": "first", "покажи вторую кнопку": "second",
    "нет первую": "first", "нет вторую": "second",
    "первую": "first", "вторую": "second",
    "нажми ее": "press", "нажми на нее": "press",
}


def intent(text):
    return INTENTS.get(plain(text))


def followup(text, guide):
    return bool(guide and guide.listening and intent(text) in ("first", "second", "press"))


def route(ui, cmd, ticket, source):
    operation = intent(cmd)
    guide = getattr(ui, "window_guide", None)
    if guide is None:
        if operation:
            ui.say("jarvis", "Обзор доступен только на главной странице Qt.")
        return bool(operation)
    if not operation:
        guide.stop_if_current(ticket)
        return False
    guide.submit(operation, ticket, spoken=source == "voice")
    return True
