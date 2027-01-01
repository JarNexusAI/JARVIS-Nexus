"""JARVIS Core: shared contracts and runtime primitives for automation modules."""
from .results import ActionResult, ActionStatus
from .registry import ActionDefinition, ActionRegistry, ParameterSpec
from .events import Event, EventBus
from .permissions import PermissionManager, RiskLevel
from .tasks import TaskManager, TaskHandle, TaskState
from .container import ServiceContainer
from .bootstrap import build_core
from .executor import ActionExecutor
from .runtime import CoreRuntime, create_runtime

__all__ = [
    "ActionResult", "ActionStatus", "ActionDefinition", "ActionRegistry",
    "ParameterSpec", "Event", "EventBus", "PermissionManager",
    "RiskLevel", "TaskManager", "TaskHandle", "TaskState", "ServiceContainer", "build_core", "ActionExecutor", "CoreRuntime", "create_runtime",
]
