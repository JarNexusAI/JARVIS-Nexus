"""Independent startup of optional services; no effects on module import."""
from importlib import import_module

def start_optional_services(event_handler, *, deferred_handler=None, importer=import_module, log=print):
    """A failure in one module must not disable otherwise healthy schedulers.

    Returns call outcomes, not a health claim: initialization may intentionally
    do nothing (for example activity statistics are disabled by default).
    """
    outcomes={}
    def restore_reminders(module):
        if not module.FILE.is_file():return "not configured"
        module.manager()
    tasks=(("notifications",lambda m:m.manager()),
           ("reminders",restore_reminders),
           ("activity_stats",lambda m:m.initialize()),
           ("event_automation",lambda m:m.start(event_handler)))
    if deferred_handler is not None:
        tasks+=(("one_shot_reminders",lambda m:m.restore()),
                ("deferred_actions",lambda m:m.configure(deferred_handler)),
                ("conditional_reminders",lambda m:m.restore()),
                ("viewing_reminders",lambda m:m.restore()))
    for name,call in tasks:
        try:
            result=call(importer("jarvis."+name))
            outcomes[name]="not configured" if name in ("reminders","one_shot_reminders","deferred_actions","conditional_reminders","viewing_reminders") and result=="not configured" else "called"
        except Exception as exc:
            outcomes[name]="error:"+type(exc).__name__
            try:log("JARVIS optional background service "+name+": "+type(exc).__name__)
            except Exception:pass
    return outcomes
