"""Durable, JSON-based task checkpoints for restart-safe orchestration.

The SQLite database belongs to the ecosystem runtime. It is deliberately
separate from NOTES-MAKER's application database and never opens that database.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import sqlite3
import time
from uuid import uuid4
from pathlib import Path
from typing import Any, Protocol

from .tasks import Task, TaskStatus


@dataclass(frozen=True)
class TaskCheckpoint:
    task_id: str
    parent_task_id: str | None
    assigned_role: str | None
    goal: str
    input: dict[str, Any]
    required_capabilities: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    retry_safe: bool
    status: TaskStatus
    output: Any
    errors: tuple[dict[str, Any], ...]
    revision: int


class CheckpointStore(Protocol):
    """Storage contract; implementations must commit each save atomically."""

    def save(self, task: Task) -> TaskCheckpoint: ...
    def load(self, task_id: str) -> TaskCheckpoint | None: ...

    def restore_task(self, task_id: str) -> Task: ...

    def list_incomplete(self, limit: int = 100) -> list[TaskCheckpoint]: ...
    def list_children(self, parent_task_id: str, limit: int = 1000) -> list[TaskCheckpoint]: ...
    def acquire_resume_lease(self, parent_task_id: str, lease_seconds: int = 300) -> str | None: ...
    def renew_resume_lease(self, parent_task_id: str, token: str, lease_seconds: int = 300) -> bool: ...
    def release_resume_lease(self, parent_task_id: str, token: str) -> bool: ...


class CheckpointSerializationError(ValueError):
    pass


class UnsafeResumeError(RuntimeError):
    """Raised when resuming could repeat a task with unknown side effects."""


class SQLiteCheckpointStore:
    """Small local durable store with atomic upserts and optimistic revisions."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS ecosystem_task_checkpoints (
                    task_id TEXT PRIMARY KEY,
                    parent_task_id TEXT,
                    assigned_role TEXT,
                    goal TEXT NOT NULL,
                    input_json TEXT NOT NULL,
                    required_capabilities_json TEXT NOT NULL,
                    allowed_tools_json TEXT NOT NULL,
                    retry_safe INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    output_json TEXT,
                    errors_json TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(ecosystem_task_checkpoints)")}
            if "assigned_role" not in columns:
                connection.execute("ALTER TABLE ecosystem_task_checkpoints ADD COLUMN assigned_role TEXT")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_ecosystem_checkpoints_parent "
                "ON ecosystem_task_checkpoints(parent_task_id, updated_at)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS ecosystem_resume_leases (
                    parent_task_id TEXT PRIMARY KEY,
                    lease_token TEXT NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_ecosystem_checkpoints_status "
                "ON ecosystem_task_checkpoints(status, updated_at)"
            )

    @staticmethod
    def _json(value: Any, field_name: str) -> str:
        try:
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise CheckpointSerializationError(
                f"Task {field_name} is not JSON serializable; checkpoint was not written"
            ) from exc

    def save(self, task: Task) -> TaskCheckpoint:
        # Serialize everything before opening the transaction: invalid task data
        # cannot leave a partially updated checkpoint.
        payload = {
            "input_json": self._json(task.input, "input"),
            "required_capabilities_json": self._json(sorted(task.required_capabilities), "capabilities"),
            "allowed_tools_json": self._json(sorted(task.allowed_tools), "allowed_tools"),
            "output_json": None if task.output is None else self._json(task.output, "output"),
            "errors_json": self._json(task.errors, "errors"),
        }
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT revision FROM ecosystem_task_checkpoints WHERE task_id = ?",
                (task.task_id,),
            ).fetchone()
            revision = (existing["revision"] if existing else 0) + 1
            connection.execute(
                """
                INSERT INTO ecosystem_task_checkpoints (
                    task_id, parent_task_id, assigned_role, goal, input_json,
                    required_capabilities_json, allowed_tools_json, retry_safe,
                    status, output_json, errors_json, revision, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(task_id) DO UPDATE SET
                    parent_task_id=excluded.parent_task_id,
                    assigned_role=excluded.assigned_role,
                    goal=excluded.goal,
                    input_json=excluded.input_json,
                    required_capabilities_json=excluded.required_capabilities_json,
                    allowed_tools_json=excluded.allowed_tools_json,
                    retry_safe=excluded.retry_safe,
                    status=excluded.status,
                    output_json=excluded.output_json,
                    errors_json=excluded.errors_json,
                    revision=excluded.revision,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (
                    task.task_id, task.parent_task_id, task.assigned_role, task.goal,
                    payload["input_json"], payload["required_capabilities_json"],
                    payload["allowed_tools_json"], int(task.retry_safe),
                    task.status.value, payload["output_json"],
                    payload["errors_json"], revision,
                ),
            )
        checkpoint = self.load(task.task_id)
        assert checkpoint is not None
        return checkpoint

    @staticmethod
    def _from_row(row: sqlite3.Row) -> TaskCheckpoint:
        return TaskCheckpoint(
            task_id=row["task_id"],
            parent_task_id=row["parent_task_id"],
            assigned_role=row["assigned_role"],
            goal=row["goal"],
            input=json.loads(row["input_json"]),
            required_capabilities=tuple(json.loads(row["required_capabilities_json"])),
            allowed_tools=tuple(json.loads(row["allowed_tools_json"])),
            retry_safe=bool(row["retry_safe"]),
            status=TaskStatus(row["status"]),
            output=None if row["output_json"] is None else json.loads(row["output_json"]),
            errors=tuple(json.loads(row["errors_json"])),
            revision=int(row["revision"]),
        )

    def load(self, task_id: str) -> TaskCheckpoint | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM ecosystem_task_checkpoints WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        return None if row is None else self._from_row(row)

    def restore_task(self, task_id: str) -> Task:
        """Rehydrate an unfinished task without silently replaying unsafe work.

        A task found RUNNING after a process restart may have completed external
        side effects before the crash. Only explicitly retry-safe tasks can be
        returned to the queue automatically.
        """
        checkpoint = self.load(task_id)
        if checkpoint is None:
            raise KeyError(f"No checkpoint found for task: {task_id}")
        if checkpoint.status in {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}:
            raise ValueError(f"Task '{task_id}' is terminal and cannot be resumed")
        if checkpoint.status == TaskStatus.RUNNING and not checkpoint.retry_safe:
            raise UnsafeResumeError(
                "Task was running at interruption and is not marked retry_safe; "
                "reconcile possible side effects before resubmitting it"
            )
        return Task(
            goal=checkpoint.goal,
            input=checkpoint.input,
            task_id=checkpoint.task_id,
            parent_task_id=checkpoint.parent_task_id,
            assigned_role=checkpoint.assigned_role,
            required_capabilities=frozenset(checkpoint.required_capabilities),
            allowed_tools=frozenset(checkpoint.allowed_tools),
            retry_safe=checkpoint.retry_safe,
            status=TaskStatus.QUEUED,
            output=checkpoint.output,
            errors=list(checkpoint.errors),
        )

    def list_children(self, parent_task_id: str, limit: int = 1000) -> list[TaskCheckpoint]:
        """Return a parent's children in durable creation order."""
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM ecosystem_task_checkpoints WHERE parent_task_id = ? "
                "ORDER BY rowid ASC LIMIT ?",
                (parent_task_id, limit),
            ).fetchall()
        return [self._from_row(row) for row in rows]

    def acquire_resume_lease(self, parent_task_id: str, lease_seconds: int = 300) -> str | None:
        """Atomically claim a parent resume lease; expired leases can be reclaimed."""
        if not 1 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 1 and 3600")
        now = time.time()
        token = str(uuid4())
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                "SELECT expires_at FROM ecosystem_resume_leases WHERE parent_task_id = ?",
                (parent_task_id,),
            ).fetchone()
            if current is not None and float(current["expires_at"]) > now:
                return None
            connection.execute(
                """
                INSERT INTO ecosystem_resume_leases(parent_task_id, lease_token, expires_at)
                VALUES (?, ?, ?)
                ON CONFLICT(parent_task_id) DO UPDATE SET
                    lease_token=excluded.lease_token,
                    expires_at=excluded.expires_at
                """,
                (parent_task_id, token, now + lease_seconds),
            )
        return token

    def renew_resume_lease(self, parent_task_id: str, token: str, lease_seconds: int = 300) -> bool:
        """Extend an unexpired lease only when the caller still owns its token."""
        if not 1 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 1 and 3600")
        now = time.time()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE ecosystem_resume_leases
                SET expires_at = ?
                WHERE parent_task_id = ? AND lease_token = ? AND expires_at > ?
                """,
                (now + lease_seconds, parent_task_id, token, now),
            )
            return cursor.rowcount == 1

    def release_resume_lease(self, parent_task_id: str, token: str) -> bool:
        """Release only the lease owned by this caller."""
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM ecosystem_resume_leases WHERE parent_task_id = ? AND lease_token = ?",
                (parent_task_id, token),
            )
            return cursor.rowcount == 1

    def list_incomplete(self, limit: int = 100) -> list[TaskCheckpoint]:
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM ecosystem_task_checkpoints
                WHERE status NOT IN (?, ?, ?)
                ORDER BY updated_at ASC
                LIMIT ?
                """,
                (TaskStatus.COMPLETED.value, TaskStatus.FAILED.value,
                 TaskStatus.CANCELLED.value, limit),
            ).fetchall()
        return [self._from_row(row) for row in rows]
