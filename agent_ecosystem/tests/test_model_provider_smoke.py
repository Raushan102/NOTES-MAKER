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
