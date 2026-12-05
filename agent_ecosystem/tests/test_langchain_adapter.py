import sys
from types import ModuleType, SimpleNamespace

import pytest

from agent_ecosystem.langchain_adapter import LangChainChatProvider
from agent_ecosystem.models import ModelRequest


@pytest.mark.asyncio
async def test_langchain_adapter_uses_provider_structured_output_and_preserves_usage(monkeypatch):
    schema = {
        "type": "object",
        "properties": {"approved": {"type": "boolean"}},
        "required": ["approved"],
    }
    calls = {}

    class StructuredRunnable:
        async def ainvoke(self, messages):
            calls["messages"] = messages
            return {
                "raw": SimpleNamespace(usage_metadata={
                    "input_tokens": 11, "output_tokens": 7, "total_tokens": 18,
                }),
                "parsed": {"approved": True},
                "parsing_error": None,
            }

    class FakeModel:
        def with_structured_output(self, supplied_schema, *, method, include_raw):
            calls["schema"] = supplied_schema
            calls["method"] = method
            calls["include_raw"] = include_raw
            return StructuredRunnable()

        async def ainvoke(self, _messages):
            raise AssertionError("Ordinary ainvoke must not be used for schema requests")

    langchain_module = ModuleType("langchain")
    chat_models_module = ModuleType("langchain.chat_models")
    chat_models_module.init_chat_model = lambda **_kwargs: FakeModel()
    langchain_module.chat_models = chat_models_module
    monkeypatch.setitem(sys.modules, "langchain", langchain_module)
    monkeypatch.setitem(sys.modules, "langchain.chat_models", chat_models_module)

    provider = LangChainChatProvider("google_genai")
    response = await provider.generate(
        "test-model",
        ModelRequest(
            role="verifier",
            messages=[{"role": "user", "content": "Review this result"}],
            output_schema=schema,
        ),
    )

    assert calls["schema"] == schema
    assert calls["method"] == "json_schema"
    assert calls["include_raw"] is True
    assert response.content == '{"approved": true}'
    assert response.usage["total_tokens"] == 18
    assert response.metadata["structured_output"] is True


@pytest.mark.asyncio
async def test_langchain_adapter_fails_clearly_when_structured_parse_fails(monkeypatch):
    class StructuredRunnable:
        async def ainvoke(self, _messages):
            return {
                "raw": SimpleNamespace(usage_metadata={}),
                "parsed": None,
                "parsing_error": ValueError("invalid response"),
            }

    class FakeModel:
        def with_structured_output(self, *_args, **_kwargs):
            return StructuredRunnable()

    langchain_module = ModuleType("langchain")
    chat_models_module = ModuleType("langchain.chat_models")
    chat_models_module.init_chat_model = lambda **_kwargs: FakeModel()
    langchain_module.chat_models = chat_models_module
    monkeypatch.setitem(sys.modules, "langchain", langchain_module)
    monkeypatch.setitem(sys.modules, "langchain.chat_models", chat_models_module)

    provider = LangChainChatProvider("google_genai")
    with pytest.raises(ValueError, match="could not parse"):
        await provider.generate(
            "test-model",
            ModelRequest(
                role="verifier",
                messages=[{"role": "user", "content": "Review"}],
                output_schema={"type": "object"},
            ),
        )


def test_default_runtime_assigns_schemas_to_master_and_verifier():
    from agent_ecosystem.runtime import (
        MASTER_OUTPUT_SCHEMA,
        VERIFIER_OUTPUT_SCHEMA,
        build_default_agent_runtime,
    )

    runtime = build_default_agent_runtime(model_router=object())
    master = runtime.agents.get("master").handler.__self__
    verifier = runtime.agents.get("verifier").handler.__self__

    assert master.output_schema == MASTER_OUTPUT_SCHEMA
    assert verifier.output_schema == VERIFIER_OUTPUT_SCHEMA



def test_google_genai_structured_schemas_construct_without_network_calls(monkeypatch):
    pytest.importorskip("langchain_google_genai")
    from langchain.chat_models import init_chat_model

    from agent_ecosystem.planning import PLANNER_OUTPUT_SCHEMA
    from agent_ecosystem.runtime import MASTER_OUTPUT_SCHEMA, VERIFIER_OUTPUT_SCHEMA

    monkeypatch.setenv("GOOGLE_API_KEY", "unit-test-key-not-a-real-credential")
    model = init_chat_model(
        model="gemini-3.8-flash",
        model_provider="google_genai",
        api_key="unit-test-key-not-a-real-credential",
        timeout=1,
    )
    for schema in (
        PLANNER_OUTPUT_SCHEMA,
        MASTER_OUTPUT_SCHEMA,
        VERIFIER_OUTPUT_SCHEMA,
    ):
        runnable = model.with_structured_output(
            schema,
            method="json_schema",
            include_raw=True,
        )
        assert runnable is not None
