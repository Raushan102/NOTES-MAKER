"""SQLite-backed durable research evidence registry.

The on-disk database contains public-source evidence and provenance only. It
must never be used for credentials, bearer tokens, or provider secrets.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .research import (
    PermissionStatus,
    ResearchPolicy,
    ResearchSource,
    ResearchSourceRegistry,
)


class SQLiteResearchSourceRegistry(ResearchSourceRegistry):
    """Durable drop-in registry with stable citation IDs and bounded storage."""

    SCHEMA_VERSION = 2
    MAX_TASK_EVIDENCE_LINKS = 500

    def __init__(
        self,
        db_path: str | Path,
        *,
        max_sources: int = 100_000,
        max_content_bytes: int = 5_000_000,
        busy_timeout_ms: int = 5_000,
    ) -> None:
        self.db_path = str(db_path)
        self.max_sources = max_sources
        self.max_content_bytes = max_content_bytes
        self.busy_timeout_ms = busy_timeout_ms
        if max_sources < 1 or max_content_bytes < 1 or busy_timeout_ms < 1:
            raise ValueError("Evidence storage limits must be positive")
        if self.db_path == ":memory:":
            raise ValueError("Evidence database must use a persistent absolute path")
        path = Path(self.db_path).expanduser()
        if not path.is_absolute():
            raise ValueError("Evidence database path must be absolute")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            # Protect SQLite WAL/SHM sidecars as well as the main database file.
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        self.db_path = str(path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.db_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS evidence_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS evidence_sources (
                    citation_id TEXT PRIMARY KEY,
                    url TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    publisher TEXT NOT NULL,
                    author TEXT NOT NULL,
                    published_at TEXT,
                    retrieved_at TEXT NOT NULL,
                    content TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    license_note TEXT,
                    robots_status TEXT NOT NULL,
                    terms_status TEXT NOT NULL,
                    metadata_json TEXT NOT NULL
                )
            """)
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_evidence_content_hash "
                "ON evidence_sources(content_sha256)"
            )
            db.execute("""
                CREATE TABLE IF NOT EXISTS evidence_task_links (
                    task_id TEXT NOT NULL,
                    citation_id TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY(task_id, citation_id),
                    FOREIGN KEY(citation_id) REFERENCES evidence_sources(citation_id)
                        ON DELETE CASCADE
                )
            """)
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_evidence_task_links_task "
                "ON evidence_task_links(task_id, created_at)"
            )
            row = db.execute(
                "SELECT value FROM evidence_meta WHERE key='schema_version'"
            ).fetchone()
            if row is None:
                db.execute(
                    "INSERT INTO evidence_meta(key,value) VALUES('schema_version',?)",
                    (str(self.SCHEMA_VERSION),),
                )
            else:
                current_version = int(row["value"])
                if current_version not in {1, self.SCHEMA_VERSION}:
                    raise RuntimeError(
                        f"Unsupported evidence database schema version: {row['value']}"
                    )
                if current_version < self.SCHEMA_VERSION:
                    db.execute(
                        "UPDATE evidence_meta SET value=? WHERE key='schema_version'",
                        (str(self.SCHEMA_VERSION),),
                    )
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            # Container volume permissions remain an operator responsibility.
            pass

    @staticmethod
    def _decode(row: sqlite3.Row) -> ResearchSource:
        return ResearchSource(
            url=row["url"],
            title=row["title"],
            publisher=row["publisher"],
            author=row["author"],
            published_at=row["published_at"],
            retrieved_at=row["retrieved_at"],
            content=row["content"],
            content_type=row["content_type"],
            license_note=row["license_note"],
            robots_status=PermissionStatus(row["robots_status"]),
            terms_status=PermissionStatus(row["terms_status"]),
            metadata=json.loads(row["metadata_json"]),
        )

    def add(self, source: ResearchSource, policy: ResearchPolicy) -> ResearchSource:
        canonical = policy.authorize_url(
            source.url, robots=source.robots_status, terms=source.terms_status
        )
        encoded = source.content.encode("utf-8")
        policy.validate_document_size(len(encoded))
        if len(encoded) > self.max_content_bytes:
            raise ValueError("Evidence content exceeds the registry storage limit")
        normalized = ResearchSource(
            url=canonical,
            title=source.title[:500],
            publisher=source.publisher[:300],
            author=source.author[:300],
            published_at=source.published_at[:100] if source.published_at else None,
            retrieved_at=source.retrieved_at,
            content=source.content,
            content_type=source.content_type[:120],
            license_note=source.license_note[:500] if source.license_note else None,
            robots_status=source.robots_status,
            terms_status=source.terms_status,
            metadata={str(k)[:100]: str(v)[:1000] for k, v in source.metadata.items() if len(str(k)) <= 100},
        )
        values = (
            normalized.citation_id, normalized.url, normalized.title,
            normalized.publisher, normalized.author, normalized.published_at,
            normalized.retrieved_at, normalized.content, normalized.content_type,
            normalized.content_sha256, normalized.license_note,
            normalized.robots_status.value, normalized.terms_status.value,
            json.dumps(normalized.metadata, sort_keys=True, separators=(",", ":")),
        )
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                existing = db.execute(
                    "SELECT * FROM evidence_sources WHERE citation_id=?",
                    (normalized.citation_id,),
                ).fetchone()
                if existing is not None:
                    db.execute("COMMIT")
                    return self._decode(existing)
                count = db.execute(
                    "SELECT COUNT(*) AS n FROM evidence_sources"
                ).fetchone()["n"]
                if count >= self.max_sources:
                    raise ValueError("Evidence registry source limit has been reached")
                db.execute("""
                    INSERT INTO evidence_sources(
                        citation_id,url,title,publisher,author,published_at,
                        retrieved_at,content,content_type,content_sha256,
                        license_note,robots_status,terms_status,metadata_json
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, values)
                row = db.execute(
                    "SELECT * FROM evidence_sources WHERE citation_id=?",
                    (normalized.citation_id,),
                ).fetchone()
                db.execute("COMMIT")
                return self._decode(row)
            except Exception:
                db.execute("ROLLBACK")
                raise

    def get(self, citation_id: str) -> ResearchSource:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM evidence_sources WHERE citation_id=?",
                (citation_id,),
            ).fetchone()
        if row is None:
            raise KeyError(citation_id)
        return self._decode(row)

    def associate_task(self, task_id: str, citation_id: str) -> None:
        if not isinstance(task_id, str) or not task_id or len(task_id) > 64:
            raise ValueError("Task ID is invalid")
        if not isinstance(citation_id, str) or len(citation_id) != 16:
            raise ValueError("Citation ID is invalid")
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                exists = db.execute(
                    "SELECT 1 FROM evidence_sources WHERE citation_id=?",
                    (citation_id,),
                ).fetchone()
                if exists is None:
                    raise KeyError(citation_id)
                linked = db.execute(
                    "SELECT 1 FROM evidence_task_links WHERE task_id=? AND citation_id=?",
                    (task_id, citation_id),
                ).fetchone()
                if linked is None:
                    count = db.execute(
                        "SELECT COUNT(*) AS n FROM evidence_task_links WHERE task_id=?",
                        (task_id,),
                    ).fetchone()["n"]
                    if count >= self.MAX_TASK_EVIDENCE_LINKS:
                        raise ValueError("Task evidence link limit has been reached")
                    db.execute(
                        "INSERT INTO evidence_task_links(task_id,citation_id) VALUES(?,?)",
                        (task_id, citation_id),
                    )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def get_for_task(self, task_id: str, citation_id: str) -> ResearchSource:
        with closing(self._connect()) as db:
            row = db.execute("""
                SELECT s.* FROM evidence_sources AS s
                INNER JOIN evidence_task_links AS t
                    ON t.citation_id=s.citation_id
                WHERE t.task_id=? AND t.citation_id=?
            """, (task_id, citation_id)).fetchone()
        if row is None:
            raise KeyError(citation_id)
        return self._decode(row)

    def list_for_task(self, task_id: str) -> tuple[ResearchSource, ...]:
        with closing(self._connect()) as db:
            rows = db.execute("""
                SELECT s.* FROM evidence_sources AS s
                INNER JOIN evidence_task_links AS t
                    ON t.citation_id=s.citation_id
                WHERE t.task_id=?
                ORDER BY t.created_at, s.citation_id
            """, (task_id,)).fetchall()
        return tuple(self._decode(row) for row in rows)

    def find_duplicate_content(self, content: str) -> ResearchSource | None:
        import hashlib
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM evidence_sources WHERE content_sha256=? LIMIT 1",
                (digest,),
            ).fetchone()
        return self._decode(row) if row is not None else None

    def list_sources(self) -> tuple[ResearchSource, ...]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM evidence_sources ORDER BY retrieved_at,citation_id"
            ).fetchall()
        return tuple(self._decode(row) for row in rows)
