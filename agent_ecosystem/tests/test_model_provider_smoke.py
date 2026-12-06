import pytest

from agent_ecosystem.model_provider_smoke import main


def test_real_model_smoke_requires_explicit_cost_confirmation():
    with pytest.raises(SystemExit) as error:
        main(["--config", "does-not-need-to-exist.toml"])
    assert error.value.code == 2


def test_real_model_smoke_rejects_empty_or_oversized_prompt():
    with pytest.raises(SystemExit) as empty:
        main(["--confirm-provider-call", "--prompt", "   "])
    assert empty.value.code == 2

    with pytest.raises(SystemExit) as oversized:
        main(["--confirm-provider-call", "--prompt", "x" * 501])
    assert oversized.value.code == 2


def test_real_model_smoke_redacts_provider_credentials_from_errors(monkeypatch, caplog):
    async def fail(**_kwargs):
        raise RuntimeError("request failed api_key=AIzaSyExampleSecretKey1234567890")

    monkeypatch.setattr("agent_ecosystem.model_provider_smoke.run_model_smoke", fail)
    result = main(["--confirm-provider-call"])
    assert result == 1
    assert "AIzaSyExampleSecretKey1234567890" not in caplog.text
    assert "[REDACTED]" in caplog.text or "[REDACTED_KEY]" in caplog.text


@pytest.mark.asyncio
async def test_model_smoke_uses_configured_logical_role_and_reports_selected_model(monkeypatch):
    from types import SimpleNamespace
    from agent_ecosystem import model_provider_smoke as smoke

    seen = {}

    class FakeRegistry:
        providers = {"configured-provider": object()}

        @classmethod
        def from_toml(cls, path):
            seen["config_path"] = str(path)
            return cls()

    class FakeRouter:
        def __init__(self, registry, providers):
            seen["registry"] = registry
            seen["providers"] = providers

        async def generate(self, request):
            seen["request"] = request
            return SimpleNamespace(
                provider="configured-provider",
                model_id="configured-model-id",
                metadata={"model_key": "worker-primary", "fallback_used": False},
                usage={"input_tokens": 12, "output_tokens": 8},
                content="model connection works",
            )

    monkeypatch.setattr(smoke, "ModelRegistry", FakeRegistry)
    monkeypatch.setattr(smoke, "build_langchain_providers", lambda registry: {"configured-provider": object()})
    monkeypatch.setattr(smoke, "ModelRouter", FakeRouter)

    result = await smoke.run_model_smoke(
        config_path="private-models.toml",
        role="worker",
        prompt="Reply with exactly: model connection works",
    )

    assert result["status"] == "passed"
    assert result["provider"] == "configured-provider"
    assert result["model_id"] == "configured-model-id"
    assert result["model_key"] == "worker-primary"
    assert seen["request"].role == "worker"
    assert seen["request"].max_output_tokens == 96
