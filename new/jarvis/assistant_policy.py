"""Policy for the AI plan gateway only, never legacy/manual/scheduled actions."""
CONFIRM="confirm"
OBSERVE="observe"
READS="reads"
MODES=(CONFIRM,OBSERVE,READS)
LABELS={CONFIRM:"Подтверждать планы (по умолчанию)",OBSERVE:"Наблюдение — только просмотр",READS:"Разрешённые чтения"}
DESCRIPTION="Только планы ИИ. Наблюдение не выполняет планы; разрешённые чтения — только время, дата и состояние приложения без условий и изменений. Другие планы требуют подтверждения. Ручные команды и отдельно заданные расписания не меняются. Смена режима отменяет незапущенные шаги."

# Fixed allowlist: adding an operation requires explicit code review/mapping.
from types import MappingProxyType
SCOPE_LABELS=MappingProxyType({"read":"Чтение: время, дата, состояние", "windows":"Приложения и окна", "browser":"Браузер и плеер", "volume":"Громкость системы"})
ALL_SCOPES=frozenset(SCOPE_LABELS)
OP_SCOPE=MappingProxyType({"time":"read","date":"read","app_state":"read", "open":"windows","minimize":"windows","close":"windows", "youtube":"browser","search":"browser","media_pause":"browser","media_play":"browser","media_fullscreen":"browser","spn_next":"browser","browser_tab":"browser", "volume":"volume"})
SCOPE_DESCRIPTION="Разрешения только для планов ИИ (не права Windows). Если хотя бы одна категория запрещена, весь план блокируется до действий. Ручные команды и отдельно заданные расписания не меняются."

def valid_scopes(value):
    return type(value) is frozenset and value.issubset(ALL_SCOPES)

def scopes(config):
    if type(config) is not dict:return frozenset()
    if "plan_scopes" not in config:return ALL_SCOPES
    value=config["plan_scopes"]
    if type(value) is not dict or set(value)!=ALL_SCOPES or any(type(v) is not bool for v in value.values()):return frozenset()
    return frozenset(k for k,v in value.items() if v)

def scope_values(value):
    if not valid_scopes(value):raise ValueError("Invalid AI plan scopes")
    return {key:key in value for key in SCOPE_LABELS}

def required_scopes(steps):
    from .core.assistant_plan import validated_graph
    if not validated_graph(steps):return None
    needed=set()
    for step in steps:
        category=OP_SCOPE.get(step.op)
        if category is None:return None
        needed.add(category)
        if step.condition is not None:needed.add("read")
    return frozenset(needed)

def allows(steps,allowed):
    required=required_scopes(steps)
    return valid_scopes(allowed) and required is not None and required.issubset(allowed)

def blocked_message(steps,allowed):
    needed=required_scopes(steps)
    missing=needed-allowed if needed is not None and valid_scopes(allowed) else None
    if missing:return "Весь план заблокирован настройками ИИ: "+", ".join(SCOPE_LABELS[k] for k in SCOPE_LABELS if k in missing)+". Ничего не выполнялось."
    return "План не прошёл проверку разрешений ИИ. Ничего не выполнялось."

def mode(config):
    value=config.get("plan_policy",CONFIRM) if type(config) is dict else CONFIRM
    return value if type(value) is str and value in MODES else CONFIRM

def automatic(steps):
    from .core.assistant_plan import validated_graph
    return (validated_graph(steps) and all(s.op in ("time","date","app_state")
            and not s.requires and s.condition is None and not s.semantic_alias
            and s.semantic_window is None for s in steps))

def admit(current,steps,auto=False,allowed=ALL_SCOPES):
    # Object/condition/argument validation is independently repeated by Core.
    if current not in MODES or current==OBSERVE or type(auto) is not bool:return False
    if not allows(steps,allowed):return False
    if auto:return current==READS and automatic(steps)
    return True
