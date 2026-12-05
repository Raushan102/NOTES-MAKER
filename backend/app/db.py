"""SQLAlchemy engine, session factory and table creation (SQLite or Supabase PostgreSQL)."""
from __future__ import annotations

import json
from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import Depends

from app.auth import get_current_user

from app.config import get_settings


class Base(DeclarativeBase):
    """Base class for every ORM model."""


def _normalize_database_url(url: str) -> str:
    """Use psycopg 3 for Supabase PostgreSQL URLs; preserve SQLite URLs."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    if url.startswith("postgresql+psycopg://") and "sslmode=" not in url:
        url += ("&" if "?" in url else "?") + "sslmode=require"
    return url


def _engine_options(url: str) -> dict[str, Any]:
    if not url.startswith("sqlite"):
        return {"pool_pre_ping": True, "pool_recycle": 300}
    options: dict[str, Any] = {"connect_args": {"check_same_thread": False, "timeout": 30}}
    if ":memory:" in url or url.endswith("sqlite://"):
        options["poolclass"] = StaticPool
    return options


settings = get_settings()
database_url = _normalize_database_url(settings.database_url)
engine: Engine = create_engine(database_url, **_engine_options(database_url))
session_engine = (
    engine.execution_options(schema_translate_map={"private": None})
    if engine.dialect.name == "sqlite" else engine
)
SessionLocal = sessionmaker(bind=session_engine, autoflush=False, autocommit=False, expire_on_commit=False)


@event.listens_for(engine, "connect")
def _configure_sqlite(dbapi_connection: Any, _record: Any) -> None:
    if engine.dialect.name != "sqlite":
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
    finally:
        cursor.close()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    import app.models  # noqa: F401
    import app.note_models  # noqa: F401

    if engine.dialect.name == "sqlite":
        # Local development and isolated tests use SQLAlchemy to create the
        # complete schema in a disposable/local database.
        Base.metadata.create_all(bind=session_engine)
    else:
        # Supabase/PostgreSQL schema changes are migration-owned. Keep the
        # legacy application tables available, but never let startup silently
        # create private-note tables without their foreign keys and RLS.
        migration_owned_tables = {
            "user_notes",
            "note_syllabus_versions",
            "note_units",
            "note_topics",
            "note_topic_placements",
            "note_topic_content_versions",
            "note_reading_progress",
            "note_reading_events",
            "note_schema_migrations",
            "note_generation_jobs",
            "note_generation_events",
            "note_quiz_attempts",
            "note_topic_performance",
            "note_topic_remedial_versions",
            "note_chat_messages",
            "note_practice_tests",
            "note_remedial_quiz_attempts",
        }
        legacy_tables = [
            table for table in Base.metadata.sorted_tables
            if table.name not in migration_owned_tables and table.schema != "private"
        ]
        Base.metadata.create_all(bind=engine, tables=legacy_tables)

        from sqlalchemy import inspect

        required_tables = migration_owned_tables
        existing_tables = set(inspect(engine).get_table_names(schema="public"))
        missing_tables = sorted(required_tables - existing_tables)
        existing_private_tables = set(inspect(engine).get_table_names(schema="private"))
        if not {"note_topic_quiz_answer_keys", "note_dost_edit_proposals"}.issubset(existing_private_tables):
            raise RuntimeError(
                "The Supabase private schema is missing a required private note table. "
                "Apply migrations 009_private_note_quiz_answer_keys.sql, 012_force_private_note_rls.sql and 013_dost_mcp_edit_proposals.sql."
            )
        if missing_tables:
            names = ", ".join(missing_tables)
            raise RuntimeError(
                "The Supabase database is missing migration-managed tables: "
                f"{names}. Apply migrations 001 through 013 before starting "
                "this backend version."
            )
        with engine.connect() as connection:
            migration_version = connection.execute(
                text("SELECT COALESCE(MAX(version), 0) FROM public.note_schema_migrations")
            ).scalar_one()
        if migration_version < 13:
            raise RuntimeError(
                "The Supabase structured-notes schema is outdated. "
                "Apply migrations 001 through 013 before starting this backend version."
            )

    add_missing_columns(engine)


ADDED_COLUMNS: list[tuple[str, str, str]] = [
    ("topics", "active", "active BOOLEAN NOT NULL DEFAULT 1"),
    ("jobs", "reason", "reason VARCHAR(40)"),
    ("jobs", "detail", "detail TEXT"),
    (
        "note_topic_content_versions",
        "syllabus_version_id",
        "syllabus_version_id INTEGER REFERENCES note_syllabus_versions(id) ON DELETE SET NULL",
    ),
]


def add_missing_columns(target: Engine) -> None:
    """Add legacy SQLite columns without deleting the existing local database."""
    if target.dialect.name != "sqlite":
        return
    with target.begin() as connection:
        for table, column, definition in ADDED_COLUMNS:
            rows = connection.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
            if not rows:
                continue
            if column not in {row[1] for row in rows}:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {definition}")



def _apply_user_rls_context(session: Session, _transaction: Any, connection: Any) -> None:
    """Apply the authenticated role and JWT claims at the start of EVERY transaction.

    SET LOCAL and transaction-local JWT claims are cleared by COMMIT/ROLLBACK.
    Request handlers commit during normal operation, so applying this only
    when the session is first created silently loses RLS protection afterward.
    SQLAlchemy's after_begin event runs for each new transaction and restores
    the context before the transaction's first application query.
    """
    user_id = session.info.get("auth_user_id")
    if not user_id or connection.dialect.name != "postgresql":
        return
    connection.exec_driver_sql("SET LOCAL ROLE authenticated")
    connection.execute(
        text("SELECT set_config('request.jwt.claim.sub', :user_id, true)"),
        {"user_id": user_id},
    )
    connection.execute(
        text("SELECT set_config('request.jwt.claims', :claims, true)"),
        {"claims": json.dumps({"sub": user_id, "role": "authenticated"})},
    )


event.listen(Session, "after_begin", _apply_user_rls_context)


def get_user_db(user: dict[str, Any] = Depends(get_current_user)) -> Generator[Session, None, None]:
    """Yield a session whose every PostgreSQL transaction is RLS-scoped.

    SQLite remains available for isolated local tests; application queries
    still filter every user-owned row by owner_id.
    """
    db = SessionLocal()
    db.info["auth_user_id"] = user["id"]
    try:
        yield db
    finally:
        db.close()
