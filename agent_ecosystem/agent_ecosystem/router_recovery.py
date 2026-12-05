"""Trusted bridge from orchestration recovery to configured model routing.

The request factory is supplied by application bootstrap code. Models cannot
register callbacks, change provider configuration, or expand task permissions.
"""
from __future__ import annotations

from typing import Callable

from .models import ModelRequest, ModelRouter
from .recovery import RecoveryAction
from .recovery_handlers import RecoveryContext, RecoveryHandlerRegistry


RequestFactory = Callable[[RecoveryContext], ModelRequest]


def register_model_router_fallback(
    registry: RecoveryHandlerRegistry,
    router: ModelRouter,
    request_factory: RequestFactory,
) -> None:
    """Register a route fallback that skips providers recorded in the failure.

    The request factory must reconstruct the exact logical-role request from
    trusted task data. The router still enforces model capabilities, enabled
    configuration, provider health, credentials, and configured fallback order.
    """
    async def recover(context: RecoveryContext):
        request = request_factory(context)
        if not isinstance(request, ModelRequest):
            raise TypeError("Model fallback request factory must return ModelRequest")
        attempts = getattr(context.error, "attempts", ())
        excluded = frozenset(
            str(item["provider"])
            for item in attempts
            if isinstance(item, dict) and item.get("provider")
        )
        if not excluded:
            raise ValueError("Model fallback requires provider attempt history")
        return await router.generate(request, exclude_providers=excluded)

    registry.register(RecoveryAction.ROUTE_FALLBACK, recover)
