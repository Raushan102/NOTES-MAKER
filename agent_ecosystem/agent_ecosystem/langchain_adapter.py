"""Optional LangChain adapter; provider/model selection remains configuration-driven.

Install the provider integration package required by the configured model
(e.g. langchain-google-genai or langchain-anthropic) in the host environment.
"""
from __future__ import annotations

import json
from typing import Any

from .models import ModelRequest, ModelResponse


class LangChainChatProvider:
    def __init__(self, model_provider: str, timeout_seconds: float = 60.0) -> None:
        self.model_provider = model_provider
        self.timeout_seconds = timeout_seconds

    async def generate(self, model_id: str, request: ModelRequest) -> ModelResponse:
        try:
            from langchain.chat_models import init_chat_model
        except ImportError as exc:
            raise RuntimeError(
                "LangChain is not installed. Install agent-ecosystem[langchain] "
                "and the configured provider integration."
            ) from exc

        kwargs: dict[str, Any] = {
            "model": model_id,
            "model_provider": self.model_provider,
            "timeout": self.timeout_seconds,
        }
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            kwargs["max_tokens"] = request.max_output_tokens

        model = init_chat_model(**kwargs)
        messages = [(item["role"], item["content"]) for item in request.messages]
        if request.output_schema is not None:
            structured_model = model.with_structured_output(
                request.output_schema,
                method="json_schema",
                include_raw=True,
            )
            structured_result = await structured_model.ainvoke(messages)
            if not isinstance(structured_result, dict):
                raise TypeError("Structured model response must be a dictionary")
            parsing_error = structured_result.get("parsing_error")
            if parsing_error is not None:
                raise ValueError("Provider could not parse its structured response") from parsing_error
            parsed = structured_result.get("parsed")
            if not isinstance(parsed, dict):
                raise ValueError("Structured model response must contain a JSON object")
            response = structured_result.get("raw")
            content = json.dumps(parsed, ensure_ascii=False)
        else:
            response = await model.ainvoke(messages)
            content = response.content

        if isinstance(content, list):
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        usage = getattr(response, "usage_metadata", None) or {}
        normalized_usage = {
            str(key): int(value)
            for key, value in usage.items()
            if isinstance(value, (int, float))
        }
        return ModelResponse(
            content=str(content),
            provider=self.model_provider,
            model_id=model_id,
            usage=normalized_usage,
            metadata={
                "adapter": "langchain",
                "structured_output": request.output_schema is not None,
            },
        )
