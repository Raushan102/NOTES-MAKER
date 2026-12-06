import pytest
from pathlib import Path

from agent_ecosystem.models import ModelConfigurationError, ModelRegistryStore, ModelRegistry
from agent_ecosystem.provider_factory import build_langchain_providers
from agent_ecosystem.provider_factory import ConfigDrivenProviders


def _config(provider_block: str) -> str:
    return f"""
[router]
default_role = "worker"

{provider_block}

[models.worker_model]
provider = "primary"
model_id = "model-a"
capabilities = ["text"]
context_window = 8000

[roles.worker]
preferred = ["worker_model"]
"""


def test_provider_adapters_reload_when_provider_config_changes(tmp_path, monkeypatch):
    from agent_ecosystem import langchain_adapter

    created = []

    class FakeProvider:
        def __init__(self, model_provider, timeout_seconds):
            self.model_provider = model_provider
            self.timeout_seconds = timeout_seconds
            created.append(self)

    monkeypatch.setattr(langchain_adapter, "LangChainChatProvider", FakeProvider)
    path = tmp_path / "models.toml"
    path.write_text(
        _config(
            '[providers.primary]\nadapter = "langchain"\n'
            'model_provider = "google_genai"\nenabled = true'
        ),
        encoding="utf-8",
    )
    store = ModelRegistryStore(path)
    providers = ConfigDrivenProviders(store, timeout_seconds=12)

    first = providers.get("primary")
    assert first.model_provider == "google_genai"
    assert first.timeout_seconds == 12
    assert providers.get("primary") is first

    path.write_text(
        _config(
            '[providers.primary]\nadapter = "langchain"\n'
            'model_provider = "anthropic"\nenabled = true\n\n'
            '[providers.secondary]\nadapter = "langchain"\n'
            'model_provider = "google_genai"\nenabled = true'
        ),
        encoding="utf-8",
    )
    second = providers.get("primary")
    added = providers.get("secondary")
    assert second is not first
    assert second.model_provider == "anthropic"
    assert added.model_provider == "google_genai"
    assert len(created) == 3


def test_provider_adapter_is_removed_when_provider_is_disabled(tmp_path, monkeypatch):
    from agent_ecosystem import langchain_adapter

    class FakeProvider:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(langchain_adapter, "LangChainChatProvider", FakeProvider)
    path = tmp_path / "models.toml"
    path.write_text(
        _config(
            '[providers.primary]\nadapter = "langchain"\n'
            'model_provider = "google_genai"\nenabled = true'
        ),
        encoding="utf-8",
    )
    store = ModelRegistryStore(path)
    providers = ConfigDrivenProviders(store)
    assert providers.get("primary") is not None

    path.write_text(
        _config(
            '[providers.primary]\nadapter = "langchain"\n'
            'model_provider = "google_genai"\nenabled = false'
        ),
        encoding="utf-8",
    )
    assert providers.get("primary") is None


def test_enabled_unsupported_adapter_fails_fast_in_dynamic_provider_factory(tmp_path):
    path = tmp_path / "models.toml"
    path.write_text(
        """
[router]
default_role = "worker"

[providers.primary]
adapter = "fake"
enabled = true

[models.worker_model]
provider = "primary"
model_id = "model-a"
capabilities = ["text"]
context_window = 8000

[roles.worker]
preferred = ["worker_model"]
""",
        encoding="utf-8",
    )
    providers = ConfigDrivenProviders(ModelRegistryStore(path))
    with pytest.raises(ModelConfigurationError, match="unsupported adapter 'fake'"):
        providers.get("primary")


def test_enabled_unsupported_adapter_fails_fast_in_static_provider_factory():
    registry = ModelRegistry.from_toml(
        Path(__file__).parents[1] / "config" / "models.example.toml"
    )
    with pytest.raises(ModelConfigurationError, match="unsupported adapter 'fake'"):
        build_langchain_providers(registry)
