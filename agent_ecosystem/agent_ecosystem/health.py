"""Provider health state with cooldowns and explicit recovery."""
from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class ProviderHealth:
    cooldown_seconds: float = 30.0
    failures_before_cooldown: int = 2
    failures: dict[str, int] = field(default_factory=dict)
    unavailable_until: dict[str, float] = field(default_factory=dict)

    def is_available(self, provider: str) -> bool:
        return time.monotonic() >= self.unavailable_until.get(provider, 0.0)

    def record_success(self, provider: str) -> None:
        self.failures.pop(provider, None)
        self.unavailable_until.pop(provider, None)

    def record_transient_failure(self, provider: str) -> None:
        count = self.failures.get(provider, 0) + 1
        self.failures[provider] = count
        if count >= self.failures_before_cooldown:
            self.unavailable_until[provider] = time.monotonic() + self.cooldown_seconds

    def record_permanent_failure(self, provider: str) -> None:
        # Invalid credentials are not retried; an administrator must fix them.
        self.unavailable_until[provider] = float("inf")
