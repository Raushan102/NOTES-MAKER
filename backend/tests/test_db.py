"""The startup step that adds new columns to an existing SQLite file."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, text

from app.db import add_missing_columns


def old_database(path: Path) -> None:
    """A database file from before the topics.active and jobs.reason columns."""
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE topics (id INTEGER PRIMARY KEY, slug VARCHAR(80) NOT NULL, "
            "title VARCHAR(200) NOT NULL)"
        )
        connection.exec_driver_sql(
            "INSERT INTO topics (slug, title) VALUES ('linear-search', 'Linear Search')"
        )
        connection.exec_driver_sql(
            "CREATE TABLE jobs (id INTEGER PRIMARY KEY, type VARCHAR(20) NOT NULL)"
        )
        connection.exec_driver_sql("INSERT INTO jobs (type) VALUES ('content')")
    engine.dispose()


def columns_of(engine, table: str) -> set[str]:
    with engine.connect() as connection:
        return {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}


def test_missing_columns_are_added_and_the_rows_stay(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    old_database(path)

    engine = create_engine(f"sqlite:///{path}")
    add_missing_columns(engine)
    assert "active" in columns_of(engine, "topics")
    assert {"reason", "detail"} <= columns_of(engine, "jobs")
    with engine.connect() as connection:
        topics = connection.execute(text("SELECT slug, title, active FROM topics")).all()
        jobs = connection.execute(text("SELECT type, reason, detail FROM jobs")).all()
    engine.dispose()
    assert topics == [("linear-search", "Linear Search", 1)]
    assert jobs == [("content", None, None)]


def test_adding_the_columns_twice_changes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    old_database(path)
    engine = create_engine(f"sqlite:///{path}")
    add_missing_columns(engine)
    before = columns_of(engine, "topics")
    add_missing_columns(engine)
    assert columns_of(engine, "topics") == before
    engine.dispose()


def test_a_missing_table_is_skipped(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    add_missing_columns(engine)  # no topics or jobs table yet: nothing to do
    assert columns_of(engine, "topics") == set()
    engine.dispose()


def test_supabase_postgres_url_uses_psycopg_and_ssl() -> None:
    from app.db import _normalize_database_url

    url = _normalize_database_url("postgresql://postgres:password@db.example.supabase.co:5432/postgres")
    assert url.startswith("postgresql+psycopg://")
    assert url.endswith("?sslmode=require")


def test_supabase_postgres_url_preserves_existing_query_parameters() -> None:
    from app.db import _normalize_database_url

    url = _normalize_database_url("postgresql://postgres:password@pooler.example:5432/postgres?application_name=notes")
    assert "postgresql+psycopg://" in url
    assert "application_name=notes&sslmode=require" in url



def test_rls_context_is_applied_each_time_a_postgres_transaction_begins() -> None:
    from types import SimpleNamespace

    from app.db import _apply_user_rls_context

    class FakeConnection:
        dialect = SimpleNamespace(name="postgresql")

        def __init__(self) -> None:
            self.statements: list[tuple[str, object]] = []

        def exec_driver_sql(self, statement: str) -> None:
            self.statements.append((statement, None))

        def execute(self, statement: object, parameters: dict[str, object]) -> None:
            self.statements.append((str(statement), parameters))

    session = SimpleNamespace(info={"auth_user_id": "11111111-1111-4111-8111-111111111111"})
    connection = FakeConnection()

    # A commit ends the old transaction; SQLAlchemy fires after_begin again
    # for the next one. The listener must restore all three settings each time.
    _apply_user_rls_context(session, object(), connection)
    _apply_user_rls_context(session, object(), connection)

    assert len(connection.statements) == 6
    assert [item[0] for item in connection.statements].count(
        "SET LOCAL ROLE authenticated"
    ) == 2
    assert sum("request.jwt.claim.sub" in statement for statement, _ in connection.statements) == 2
    assert sum("request.jwt.claims" in statement for statement, _ in connection.statements) == 2
    assert connection.statements[1][1] == {"user_id": session.info["auth_user_id"]}
    assert connection.statements[2][1] == {
        "claims": '{"sub": "11111111-1111-4111-8111-111111111111", "role": "authenticated"}'
    }
