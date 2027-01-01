"""Permission-aware action facade; bounded receipts distinguish return from proof.
The generic executor never certifies a native postcondition. Typed plan adapters
have their own readback ledger; legacy values retain their existing UI contract.
"""
from __future__ import annotations
from collections import OrderedDict
from concurrent.futures import CancelledError
from dataclasses import dataclass, replace
import threading
import time
import uuid
from typing import Any, Mapping

from .events import Event, EventBus
from .permissions import PermissionManager
from .registry import ActionRegistry
from .results import ActionResult, ActionStatus
from .tasks import TaskHandle, TaskManager, TaskQueueFull, TaskState

from ..privacy_metadata import action_audit_payload,private_response_command,is_private_response,PRIVATE_RESULT_METADATA

# Only existing, typed, source-owned read operations can be admitted while
# a previous mutating/unknown worker may still be applying side effects.
_READ_ONLY_ACTIONS=frozenset(("assistant.time","assistant.date","assistant.app_state"))


@dataclass(frozen=True)
class ExecutionReceipt:
    run_id: str
    action_id: str
    task_id: str | None
    status: str
    assurance: str
    duration_ms: int
    started: bool
    may_have_effect: bool
    verified: bool = False
    automatic_retry: bool = False

    def to_dict(self) -> dict[str, Any]:
        # Fixed metadata only: never retain arguments, return values, raw
        # exceptions, approval tokens, user text, or native UI contents.
        return {"run_id":self.run_id,"action_id":self.action_id,"task_id":self.task_id,
                "status":self.status,"assurance":self.assurance,"duration_ms":self.duration_ms,
                "started":self.started,"may_have_effect":self.may_have_effect,
                "verified":self.verified,"automatic_retry":self.automatic_retry}


class ActionExecutor:
    def __init__(self, registry: ActionRegistry, permissions: PermissionManager,
                 tasks: TaskManager, events: EventBus | None = None, *, receipt_limit: int = 128):
        self.registry = registry
        self.permissions = permissions
        self.tasks = tasks
        self.events = events or EventBus()
        self._receipt_lock = threading.RLock()
        self._receipt_limit = max(1,min(int(receipt_limit),512))
        self._receipts: OrderedDict[str, ExecutionReceipt] = OrderedDict()
        self._active_receipts: dict[str, tuple[ExecutionReceipt, TaskHandle, bool]] = {}
        # IDs only; completed Futures/results are not retained. A worker that
        # ignores STOP remains quarantined until it actually exits.
        self._uncertain_tasks: set[str] = set()

    @staticmethod
    def _read_only(definition, clean):
        if (definition.id not in _READ_ONLY_ACTIONS or definition.source!="builtin"
                or definition.risk!="medium" or tuple(definition.permissions)!=(definition.id,)
                or not definition.supports_cancel or set(clean)!={"ticket","argument"}):return False
        from .assistant_capabilities import valid_argument
        return valid_argument(definition.id.removeprefix("assistant."),clean["argument"])

    def _prune_uncertain_locked(self):
        self._uncertain_tasks={task_id for task_id in self._uncertain_tasks
                               if (handle:=self.tasks.get(task_id)) is not None and not handle.future.done()}

    def _blocked_locked(self, read_only):
        self._prune_uncertain_locked()
        # A different thread may request STOP before the waiting executor has
        # woken to record quarantine. Check already-admitted handles too.
        for _,handle,observational in self._active_receipts.values():
            if (not observational and handle.stop_event.is_set() and not handle.future.done()
                    and handle.receipt().started):self._uncertain_tasks.add(handle.id)
        return bool(self._uncertain_tasks and not read_only)

    def _mark_uncertain(self, handle, read_only):
        if read_only or handle is None:return
        # STOP before entry cannot execute. Once entered, only actual worker
        # completion (not Future.cancel returning False) releases quarantine.
        if not handle.receipt().started or handle.future.done():return
        with self._receipt_lock:
            self._prune_uncertain_locked()
            if not handle.future.done():self._uncertain_tasks.add(handle.id)

    def receipt(self, run_id: str) -> ExecutionReceipt | None:
        with self._receipt_lock:
            pending=self._active_receipts.get(run_id)
            if pending is None:return self._receipts.get(run_id)
        receipt,handle,read_only=pending
        current=handle.receipt()
        assurance=("stop_requested" if current.stop_requested else
                   "in_flight" if current.state in (TaskState.RUNNING,TaskState.QUEUED) and current.started else
                   "queued" if current.state in (TaskState.RUNNING,TaskState.QUEUED) else "handler_result_pending")
        snapshot=replace(receipt,status=current.state.value,assurance=assurance,duration_ms=current.duration_ms,
                         started=current.started,may_have_effect=current.started and not read_only)
        with self._receipt_lock:
            return snapshot if self._active_receipts.get(run_id) is pending else self._receipts.get(run_id)

    def recent_receipts(self, limit: int = 20) -> tuple[ExecutionReceipt, ...]:
        with self._receipt_lock:
            return tuple(reversed(self._receipts.values()))[:max(0,min(int(limit),self._receipt_limit))]

    def _complete_receipt(self,result,known_id,handle=None,read_only=False):
        task=handle.receipt() if handle is not None else None
        started=bool(task and task.started)
        status=result.status.value
        if not started:
            assurance="not_started"
        elif result.error_code in ("timeout","cancelled_unconfirmed","handler_error") or result.status is ActionStatus.CANCELLED:
            assurance="uncertain"
        elif not result.success:
            assurance="reported_failure"
        else:
            assurance="handler_returned_unverified"
            if known_id in ("legacy.command.run","custom.command.run"):
                # Match the old main._core_execute value ABI and main.execute's
                # known distinction. Do not coerce/replace a Problem or the
                # ConfirmationCancelled subclass: the UI still needs that value.
                value=result.data.get("value") if "value" in result.data else result.data
                try:
                    if getattr(value,"confirmation_cancelled",False) is True:
                        status="cancelled";assurance="reported_cancelled"
                    elif not bool(value):
                        status="failed";assurance="reported_failure"
                except Exception:pass  # an arbitrary object is not proof
        receipt=ExecutionReceipt(result.run_id,known_id,task.task_id if task else None,status,assurance,
                                 max(0,result.duration_ms),started,started and not read_only)
        with self._receipt_lock:
            self._active_receipts.pop(result.run_id,None)
            self._receipts[result.run_id]=receipt
            while len(self._receipts)>self._receipt_limit:self._receipts.popitem(last=False)
            self._prune_uncertain_locked()
        return receipt

    def execute(self, action_id: str, arguments: Mapping[str, Any] | None = None, *,
                approval_token: str | None = None, correlation_id: str | None = None) -> ActionResult:
        run_id = uuid.uuid4().hex
        started = time.monotonic()
        def elapsed():return max(0,int((time.monotonic()-started)*1000))
        def early(result,known_id,read_only=False):
            self._complete_receipt(result,known_id,read_only=read_only)
            return result
        def blocked():
            return ActionResult(ActionStatus.FAILED,action_id,error_code="inflight_unconfirmed",
                                message="Предыдущее действие остановлено без подтверждения и ещё может выполняться. Новое действие не запущено; дождитесь завершения и проверьте состояние.",duration_ms=elapsed(),run_id=run_id)
        try:
            definition = self.registry.get(action_id)
        except KeyError:
            return early(ActionResult(ActionStatus.FAILED, action_id, error_code="unknown_action",
                                message="Действие не зарегистрировано.", run_id=run_id),"unknown_action")
        try:
            clean = definition.validate_arguments(arguments or {})
        except (TypeError, ValueError) as exc:
            return early(ActionResult(ActionStatus.FAILED, action_id, error_code="invalid_arguments",
                                message=str(exc), run_id=run_id),definition.id)
        read_only=self._read_only(definition,clean)
        with self._receipt_lock:
            if self._blocked_locked(read_only):return early(blocked(),definition.id,read_only)
        if not self.permissions.authorize(action_id, clean, risk=definition.risk,
                                           permissions=definition.permissions,
                                           approval_token=approval_token):
            self.events.publish(Event("permission.required", {
                "action_id": action_id, "risk": definition.risk,
                "permissions": list(definition.permissions), "run_id": run_id,
            }, correlation_id=correlation_id))
            return early(ActionResult(ActionStatus.NEEDS_APPROVAL, action_id,
                                error_code="approval_required",
                                message="Для этого действия требуется подтверждение.", run_id=run_id),definition.id,read_only)

        volume_token=None;handle=None;private_failure=False
        def invoke(*, stop_event):
            def call():
                if definition.supports_cancel:return definition.handler(**clean, stop_event=stop_event)
                return definition.handler(**clean)
            if volume_token is not None:
                with volume_restore.session.worker_scope(volume_token):return call()
            return call()
        def cancelled():
            task=handle.receipt() if handle is not None else None
            uncertain=bool(task and task.started)
            self._mark_uncertain(handle,read_only)
            return ActionResult(ActionStatus.CANCELLED,action_id,
                                error_code="cancelled_unconfirmed" if uncertain else "cancelled",
                                message=("Остановка запрошена; результат действия не подтверждён. Проверьте состояние перед повтором." if uncertain else "Действие отменено до запуска."),
                                duration_ms=elapsed(),run_id=run_id)
        try:
            if action_id=="legacy.command.run":
                from .. import volume_restore
                volume_token=volume_restore.session.worker_token(clean.get("text",""))
            # Recheck quarantine at the dispatch boundary. This lock is also
            # used when another executor thread records a new uncertain task.
            with self._receipt_lock:
                if self._blocked_locked(read_only):return early(blocked(),definition.id,read_only)
                handle=self.tasks.submit(invoke)
                admitted=ExecutionReceipt(run_id,definition.id,handle.id,"admitted","queued",elapsed(),False,False)
                self._active_receipts[run_id]=(admitted,handle,read_only)
            self.events.publish(Event("action.started", {"action_id": action_id,"run_id":run_id,
                                                          "task_id":handle.id,"phase":"admitted"},correlation_id=correlation_id))
            # The Future's callback or cooperative cancel wakes this wait.
            # Never wait another full action timeout after explicit STOP.
            ready=handle.wait_ready(float(definition.timeout_seconds))
            if handle.stop_event.is_set() or handle.future.cancelled():
                result=cancelled()
            elif not ready and not handle.future.done():
                handle.cancel()
                self._mark_uncertain(handle,read_only)
                result=ActionResult(ActionStatus.FAILED,action_id,error_code="timeout",
                    message="Действие превысило допустимое время выполнения. Результат не подтверждён; повтор не запущен.",
                    duration_ms=elapsed(),run_id=run_id)
            else:
                # A handler-raised TimeoutError is not a wait deadline. The
                # Future is completed here, so its exception is a handler error.
                value=handle.future.result()
                if handle.stop_event.is_set():result=cancelled()
                elif value is False or (isinstance(value,dict) and value.get("ok") is False):
                    result=ActionResult(ActionStatus.FAILED,action_id,
                        data=value if isinstance(value,dict) else {"value":value},error_code="action_failed",
                        message=(str(value.get("message") or "Действие вернуло отрицательный результат.")
                                 if isinstance(value,dict) else "Действие вернуло отрицательный результат."),
                        duration_ms=elapsed(),run_id=run_id)
                else:
                    result=ActionResult(ActionStatus.SUCCEEDED,action_id,
                        data=value if isinstance(value,dict) else {"value":value},duration_ms=elapsed(),run_id=run_id)
        except TaskQueueFull:
            result=ActionResult(ActionStatus.FAILED,action_id,error_code="task_queue_full",
                message="Очередь JARVIS заполнена. Новое действие не запущено.",duration_ms=elapsed(),run_id=run_id)
        except CancelledError:
            result=cancelled()
        except Exception as exc:
            if handle is not None and handle.stop_event.is_set():result=cancelled()
            else:
                private_failure=is_private_response(exc)
                result=ActionResult(ActionStatus.FAILED,action_id,error_code="handler_error",
                    message=f"{type(exc).__name__}: {exc}"[:500],duration_ms=elapsed(),run_id=run_id)
        # A STOP arriving before delivery invalidates even a late positive
        # handler result. Do not expose stale result text or claim rollback.
        if handle is not None and handle.stop_event.is_set() and result.success:result=cancelled()
        receipt=self._complete_receipt(result,definition.id,handle,read_only)
        private_audit=private_failure
        if action_id=="legacy.command.run" and isinstance(clean,dict):
            text=clean.get("text","")
            private_audit=private_audit or private_response_command(text)
            try:
                from ..action_center import history_command_text
                private_audit=private_audit or history_command_text(text)[1]
            except Exception:private_audit=True
        try:audit=action_audit_payload(result.to_dict(),force=private_audit)
        except Exception:
            audit=result.to_dict()
            audit["data"]={key:PRIVATE_RESULT_METADATA for key in result.data} if isinstance(result.data,dict) else {}
            if audit.get("message"):audit["message"]=PRIVATE_RESULT_METADATA
        # Legacy transport success still returns the original value to the
        # existing UI. The audit is explicit about reported failure/cancel and
        # never equates a handler's truthy return with verified native effect.
        audit["transport_status"]=result.status.value
        audit["status"]=receipt.status
        audit["execution_receipt"]=receipt.to_dict()
        self.events.publish(Event("action.completed",audit,correlation_id=correlation_id))
        return result
