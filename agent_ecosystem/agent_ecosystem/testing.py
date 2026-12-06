"""Deterministic fake model provider for tests and offline development."""
from __future__ import annotations

from .models import ModelRequest, ModelResponse


class FakeProvider:
    def __init__(self, response: str = "fake response", error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[tuple[str, ModelRequest]] = []

    async def generate(self, model_id: str, request: ModelRequest) -> ModelResponse:
        self.calls.append((model_id, request))
        if self.error is not None:
            raise self.error
        return ModelResponse(
            content=self.response,
            provider="fake",
            model_id=model_id,
            metadata={"deterministic": True},
        )
