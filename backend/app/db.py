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
    """Create every table that does not exist yet."""
    import app.models  # noqa: F401  (import registers the models on Base)

    Base.metadata.create_all(bind=engine)
