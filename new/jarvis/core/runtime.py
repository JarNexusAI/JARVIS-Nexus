"""Application integration for the shared JARVIS Core runtime."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from typing import Any

from .bootstrap import build_core
from .events import Event
from ..storage.database import Database


class CoreRuntime:
    """Owns Core services, persistent audit storage, and app-module adapters."""
    def __init__(self, *, modules: dict[str, Any] | None = None, database: Database | None = None):
        self.services = build_core()
        self.database = database or Database.in_user_data()
        self.modules = dict(modules or {})
        self.services.get("events").subscribe("*", self._persist_event)
        # Module references are adapters, not copied implementations. Existing
        # command/workflow/voice behavior remains the source of truth for now.
        self.services.get("modules").update(self.modules)
        self.publish("core.initialized", {"services": list(self.services.names()),
                                          "modules": sorted(self.modules)})

    def _persist_event(self, event: Event) -> None:
        payload = json.dumps(event.payload, ensure_ascii=False, default=str)[:100_000]
        with self.database.connect() as conn:
            conn.execute(
                "INSERT INTO audit_events(id,event_name,occurred_at,correlation_id,payload_json) VALUES(?,?,?,?,?)",
                (event.event_id, event.name, event.occurred_at, event.correlation_id, payload),
            )

    def publish(self, name: str, payload: dict[str, Any] | None = None, *, correlation_id: str | None = None) -> Event:
        event = Event(name, payload or {}, correlation_id=correlation_id)
        errors = self.services.get("events").publish(event)
        if errors:
            # Event persistence failures are visible in the application log,
            # but must not crash the voice/UI command path.
            for error in errors:
                print("JARVIS Core event subscriber:", type(error).__name__, error)
        return event

    def health(self) -> dict[str, Any]:
        with self.database.connect() as conn:
            db_ok = conn.execute("SELECT 1").fetchone()[0] == 1
            schema = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        return {"status": "ok" if db_ok else "degraded", "database": db_ok,
                "schema_version": schema, "services": list(self.services.names()),
                "modules": sorted(self.modules)}

    def close(self) -> None:
        self.publish("core.stopping", {})
        self.services.get("tasks").shutdown(wait=False, cancel_pending=True)
        self.database.close()


def create_runtime(*, modules: dict[str, Any] | None = None) -> CoreRuntime:
    """Create the Core runtime and expose existing application modules."""
    runtime = CoreRuntime(modules=modules)
    # Late registration is intentionally explicit: build_core seals its
    # dependency container, so modules live in a dedicated registry service.
    return runtime
