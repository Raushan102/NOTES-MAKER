from agent_ecosystem.recovery import safe_error_message


def test_provider_diagnostics_redact_common_api_keys_and_bearer_tokens():
    message = "api_key=secret-value Bearer eyJhbGciOiJIUzI1NiJ9 sk-abcdefghijklmnop1234"
    safe = safe_error_message(RuntimeError(message))
    assert "secret-value" not in safe
    assert "eyJhbGciOiJIUzI1NiJ9" not in safe
    assert "sk-abcdefghijklmnop1234" not in safe
