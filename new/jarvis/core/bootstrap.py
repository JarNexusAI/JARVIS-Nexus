"""Composition root for the first JARVIS Core increment."""
from __future__ import annotations
from .container import ServiceContainer
from .events import EventBus
from .permissions import PermissionManager
from .registry import ActionRegistry
from .tasks import TaskManager
from .executor import ActionExecutor


def build_core(*, max_workers: int = 4) -> ServiceContainer:
    """Create core services without starting hardware, network, or UI activity."""
    services = ServiceContainer()
    services.register("events", EventBus())
    services.register("permissions", PermissionManager())
    services.register("actions", ActionRegistry())
    services.register("modules", {})
    tasks = TaskManager(max_workers=max_workers)
    services.register("tasks", tasks)
    services.register("executor", ActionExecutor(services.get("actions"), services.get("permissions"),
                                                   tasks, services.get("events")))
    services.seal()
    return services
