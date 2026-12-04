"""SQLite engine, session factory and table creation."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings


class Base(DeclarativeBase):
    """Base class for every ORM model."""


def _engine_options(url: str) -> dict[str, Any]:
    if not url.startswith("sqlite"):
        return {}
    options: dict[str, Any] = {"connect_args": {"check_same_thread": False, "timeout": 30}}
    # An in-memory database only lives as long as its connection, so every
    # session has to share the same one.
    if ":memory:" in url or url.endswith("sqlite://"):
        options["poolclass"] = StaticPool
    return options


settings = get_settings()
engine: Engine = create_engine(settings.database_url, **_engine_options(settings.database_url))

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


@event.listens_for(engine, "connect")
def _configure_sqlite(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        # WAL lets the background generation job write while requests read.
        cursor.execute("PRAGMA journal_mode=WAL")
    except Exception:  # pragma: no cover - only for non-SQLite engines
        pass
    finally:
        cursor.close()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency: one session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create every table that does not exist yet and add columns an old file lacks."""
    import app.models  # noqa: F401  (import registers the models on Base)

    Base.metadata.create_all(bind=engine)
    add_missing_columns(engine)


# Columns added after the first release: (table, column, ALTER TABLE definition).
# An existing SQLite file is updated in place, so nobody has to delete it.
ADDED_COLUMNS: list[tuple[str, str, str]] = [
    ("topics", "active", "active BOOLEAN NOT NULL DEFAULT 1"),
    ("jobs", "reason", "reason VARCHAR(40)"),
    ("jobs", "detail", "detail TEXT"),
]


def add_missing_columns(target: Engine) -> None:
    """Add a column to an existing SQLite table when it is not there yet."""
    if target.dialect.name != "sqlite":
        return
    with target.begin() as connection:
        for table, column, definition in ADDED_COLUMNS:
            rows = connection.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
            if not rows:  # the table does not exist yet
                continue
            if column not in {row[1] for row in rows}:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {definition}")
