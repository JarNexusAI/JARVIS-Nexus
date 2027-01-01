"""SQLite foundation with explicit migrations and safe connection settings."""
from __future__ import annotations
import sqlite3
import threading
from pathlib import Path
from typing import Callable

SCHEMA_VERSION = 1

_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {}

def _migration_1(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE IF NOT EXISTS memory_sources (
        id TEXT PRIMARY KEY, source_type TEXT NOT NULL, title TEXT NOT NULL,
        uri TEXT, content_hash TEXT, created_at TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE IF NOT EXISTS memories (
        id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
        source_id TEXT REFERENCES memory_sources(id) ON DELETE SET NULL,
        kind TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL,
        expires_at TEXT, metadata_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX IF NOT EXISTS idx_memories_project_created ON memories(project_id, created_at);
    CREATE TABLE IF NOT EXISTS memory_chunks (
        id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES memory_sources(id) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL, content TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}',
        UNIQUE(source_id, ordinal)
    );
    CREATE TABLE IF NOT EXISTS decisions (
        id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
        title TEXT NOT NULL, decision TEXT NOT NULL, rationale TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE IF NOT EXISTS action_runs (
        id TEXT PRIMARY KEY, action_id TEXT NOT NULL, status TEXT NOT NULL,
        started_at TEXT NOT NULL, finished_at TEXT, result_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE IF NOT EXISTS workflow_runs (
        id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, status TEXT NOT NULL,
        started_at TEXT NOT NULL, finished_at TEXT, result_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE IF NOT EXISTS diagnostic_reports (
        id TEXT PRIMARY KEY, created_at TEXT NOT NULL, severity TEXT NOT NULL,
        report_json TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS repair_plans (
        id TEXT PRIMARY KEY, diagnostic_id TEXT REFERENCES diagnostic_reports(id) ON DELETE SET NULL,
        status TEXT NOT NULL, risk TEXT NOT NULL, plan_json TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS permission_policies (
        permission TEXT PRIMARY KEY, decision TEXT NOT NULL CHECK(decision IN ('allow','deny','ask')),
        updated_at TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE IF NOT EXISTS audit_events (
        id TEXT PRIMARY KEY, event_name TEXT NOT NULL, occurred_at TEXT NOT NULL,
        correlation_id TEXT, payload_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX IF NOT EXISTS idx_audit_events_time ON audit_events(occurred_at);
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL
    );
    """)
    # FTS5 is optional at runtime; plain SQLite storage remains fully usable.
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(memory_id UNINDEXED, content)")
    except sqlite3.OperationalError:
        pass

_MIGRATIONS[1] = _migration_1


class Database:
    def __init__(self, path: str | Path, *, timeout: float = 5.0):
        self.path = Path(path)
        self.timeout = max(0.1, float(timeout))
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.migrate()

    @classmethod
    def in_user_data(cls, **kwargs):
        from ..paths import data_path
        return cls(data_path("jarvis.db"), **kwargs)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=self.timeout)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(f"PRAGMA busy_timeout={int(self.timeout * 1000)}")
        return conn

    def migrate(self) -> None:
        with self._lock:
            conn = self.connect()
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
                applied = {int(row[0]) for row in conn.execute("SELECT version FROM schema_migrations")}
                for version in sorted(_MIGRATIONS):
                    if version in applied:
                        continue
                    _MIGRATIONS[version](conn)
                    from datetime import datetime, timezone
                    conn.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                                 (version, datetime.now(timezone.utc).isoformat()))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def close(self) -> None:
        # Connections are short-lived and context-managed; kept for API symmetry.
        return None
