import sqlite3

import pytest

from agent_ecosystem.research import (
    PermissionStatus,
    ResearchPolicy,
    ResearchSource,
)
from agent_ecosystem.sqlite_evidence import SQLiteResearchSourceRegistry


def policy(**kwargs):
    return ResearchPolicy(
        allowed_domains=frozenset({"example.org"}),
        max_document_bytes=10_000,
        **kwargs,
    )


def source(url="https://example.org/paper", content="abstract"):
    return ResearchSource(
        url=url,
        title="A research paper",
        publisher="Example Press",
        author="A. Researcher",
        published_at="2025-01-02",
        content=content,
        content_type="text/plain",
        robots_status=PermissionStatus.ALLOWED,
        terms_status=PermissionStatus.ALLOWED,
        metadata={"provider": "academic", "source_type": "search_result"},
    )


def test_sqlite_registry_survives_close_and_reopen(tmp_path):
    path = tmp_path / "evidence.sqlite3"
    first_registry = SQLiteResearchSourceRegistry(path)
    first = first_registry.add(source(), policy())

    reopened = SQLiteResearchSourceRegistry(path)
    restored = reopened.get(first.citation_id)

    assert restored == first
    assert restored.metadata["provider"] == "academic"
    assert reopened.list_sources() == (first,)
    assert reopened.find_duplicate_content("abstract") == first


def test_sqlite_registry_deduplicates_canonical_url_and_preserves_first_record(tmp_path):
    registry = SQLiteResearchSourceRegistry(tmp_path / "evidence.sqlite3")
    first = registry.add(source(), policy())
    duplicate = registry.add(
        source("https://EXAMPLE.org/paper#section", "different later content"),
        policy(),
    )

    assert duplicate == first
    assert len(registry.list_sources()) == 1


def test_sqlite_registry_enforces_source_and_content_limits(tmp_path):
    path = tmp_path / "evidence.sqlite3"
    registry = SQLiteResearchSourceRegistry(
        path, max_sources=1, max_content_bytes=4
    )
    registry.add(source(content="1234"), policy())
    with pytest.raises(ValueError, match="source limit"):
        registry.add(source("https://example.org/second", "1234"), policy())
    with pytest.raises(ValueError, match="storage limit"):
        SQLiteResearchSourceRegistry(
            tmp_path / "other.sqlite3", max_content_bytes=3
        ).add(source(), policy())


def test_sqlite_registry_rejects_relative_path_and_invalid_limits(tmp_path):
    with pytest.raises(ValueError, match="absolute"):
        SQLiteResearchSourceRegistry("relative/evidence.sqlite3")
    with pytest.raises(ValueError, match="positive"):
        SQLiteResearchSourceRegistry(tmp_path / "evidence.sqlite3", max_sources=0)


def test_sqlite_registry_schema_version_is_checked(tmp_path):
    path = tmp_path / "evidence.sqlite3"
    SQLiteResearchSourceRegistry(path)
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE evidence_meta SET value='999' WHERE key='schema_version'"
        )
    with pytest.raises(RuntimeError, match="schema version"):
        SQLiteResearchSourceRegistry(path)


def test_sqlite_registry_rejects_unapproved_source_before_persisting(tmp_path):
    registry = SQLiteResearchSourceRegistry(tmp_path / "evidence.sqlite3")
    denied = ResearchPolicy(
        allowed_domains=frozenset({"other.example"}),
        require_robots_check=True,
        require_terms_review=True,
    )
    with pytest.raises(PermissionError):
        registry.add(source(), denied)
    assert registry.list_sources() == ()



def test_sqlite_registry_scopes_evidence_to_the_originating_task(tmp_path):
    registry = SQLiteResearchSourceRegistry(tmp_path / "evidence.sqlite3")
    item = registry.add(source(), policy())
    registry.associate_task("task-a", item.citation_id)
    registry.associate_task("task-a", item.citation_id)

    assert registry.get_for_task("task-a", item.citation_id) == item
    assert registry.list_for_task("task-a") == (item,)
    assert registry.list_for_task("task-b") == ()
    with pytest.raises(KeyError):
        registry.get_for_task("task-b", item.citation_id)

    reopened = SQLiteResearchSourceRegistry(tmp_path / "evidence.sqlite3")
    assert reopened.get_for_task("task-a", item.citation_id) == item
    with pytest.raises(KeyError):
        reopened.get_for_task("task-b", item.citation_id)


def test_sqlite_registry_migrates_schema_v1_to_v2(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    registry = SQLiteResearchSourceRegistry(path)
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE evidence_task_links")
        db.execute(
            "UPDATE evidence_meta SET value='1' WHERE key='schema_version'"
        )

    migrated = SQLiteResearchSourceRegistry(path)
    with sqlite3.connect(path) as db:
        version = db.execute(
            "SELECT value FROM evidence_meta WHERE key='schema_version'"
        ).fetchone()[0]
        tables = {
            row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert version == "2"
    assert "evidence_task_links" in tables


def test_sqlite_registry_closes_connections_after_read_operations(tmp_path, monkeypatch):
    registry = SQLiteResearchSourceRegistry(tmp_path / "evidence.sqlite3")
    item = registry.add(source(), policy())
    registry.associate_task("task-a", item.citation_id)

    original_connect = registry._connect
    opened = []

    class TrackedConnection:
        def __init__(self, connection):
            self.connection = connection
            self.closed = False
            opened.append(self)

        def close(self):
            self.closed = True
            self.connection.close()

        def __getattr__(self, name):
            return getattr(self.connection, name)

    monkeypatch.setattr(
        registry, "_connect",
        lambda: TrackedConnection(original_connect()),
    )

    assert registry.get(item.citation_id) == item
    assert registry.get_for_task("task-a", item.citation_id) == item
    assert registry.list_for_task("task-a") == (item,)
    assert registry.list_sources() == (item,)
    assert registry.find_duplicate_content("abstract") == item
    assert opened and all(connection.closed for connection in opened)
