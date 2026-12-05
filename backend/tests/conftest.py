"""Test setup.

No test ever calls a real AI. The developer's .env file is switched off and
the fake LLM from tests/fakes.py is installed wherever a model is needed.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
TEST_DB = Path(tempfile.gettempdir()) / f"notes_maker_test_{os.getpid()}.db"

# These must be set before app.config is imported for the first time.
os.environ["NOTES_MAKER_ENV_FILE"] = ""
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"
os.environ["MODEL_PROVIDER"] = "gemini"
os.environ["GOOGLE_API_KEY"] = "test-key-not-a-real-key"
os.environ["ANTHROPIC_API_KEY"] = "test-key-not-a-real-key"
for _role in ("MODEL_NOTES", "MODEL_QUIZ", "MODEL_REVIEW", "MODEL_CHAT"):
    os.environ[_role] = "fake-model"
os.environ["MODEL_FALLBACK"] = ""  # tests that want a second model switch it on themselves
os.environ["MAX_RETRIES"] = "2"
os.environ["LLM_CONCURRENCY"] = "2"
os.environ["LLM_TIMEOUT_SECONDS"] = "5"
os.environ["USE_SEED_FALLBACK"] = "true"
os.environ["DAILY_GENERATE_LIMIT"] = "30"
os.environ["CHAT_HOURLY_LIMIT"] = "60"
os.environ["WEAK_THRESHOLD"] = "0.6"
os.environ["MASTERED_THRESHOLD"] = "0.85"
# Tests decide for themselves what is in the database.
os.environ["AUTO_LOAD_SEED"] = "false"
os.environ["ENABLE_LEGACY_DEMO_API"] = "true"


@pytest.fixture(scope="session", autouse=True)
def _database_file() -> Iterator[None]:
    for suffix in ("", "-wal", "-shm"):
        Path(f"{TEST_DB}{suffix}").unlink(missing_ok=True)
    yield
    # Close the pooled connections first: Windows refuses to delete an open file.
    from app.db import engine

    engine.dispose()
    for suffix in ("", "-wal", "-shm"):
        try:
            Path(f"{TEST_DB}{suffix}").unlink(missing_ok=True)
        except PermissionError:
            pass  # a leftover temp file is harmless


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    """Every test starts with an empty database, empty limits and no jobs."""
    from app.db import Base, session_engine
    from app.services.jobs import manager
    from app.services.limits import limiter

    Base.metadata.drop_all(bind=session_engine)
    Base.metadata.create_all(bind=session_engine)
    manager.reset()
    limiter.reset()
    yield


@pytest.fixture
def db(clean_state: None):
    from app.db import SessionLocal

    with SessionLocal() as session:
        yield session


@pytest.fixture
def seeded(clean_state: None) -> None:
    """The four demo topics with their seed content (status 'fallback')."""
    from app.seed.load_seed import load_seed

    load_seed()


@pytest.fixture
def client(clean_state: None):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def fake_llm(monkeypatch: pytest.MonkeyPatch):
    """Install the fake chat model for every role."""
    from app.llm import factory
    from tests.fakes import FakeLLM

    fake = FakeLLM()
    monkeypatch.setattr(factory, "get_llm", lambda role, model=None: fake)
    return fake


@pytest.fixture
def no_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every AI call fail the way it does when no key is configured."""
    from app.errors import AIConfigurationError
    from app.llm import factory

    def _raise(role: str, model: str | None = None):
        raise AIConfigurationError(f"No model name is configured for the '{role}' role.")

    monkeypatch.setattr(factory, "get_llm", _raise)


@pytest.fixture
def fast_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the retry backoff instant so retry tests do not sleep."""
    from tenacity import wait_fixed

    from app.llm import retry

    monkeypatch.setattr(retry, "wait_exponential", lambda **_kwargs: wait_fixed(0))


@pytest.fixture
def settings_override(monkeypatch: pytest.MonkeyPatch):
    """Change settings for one test: settings_override(max_retries=1)."""
    from app.config import get_settings

    settings = get_settings()

    def apply(**updates: object) -> None:
        for name, value in updates.items():
            monkeypatch.setattr(settings, name, value)

    return apply
