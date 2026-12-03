"""Simple in-memory rate limits for one demo student.

DAILY_GENERATE_LIMIT  generation calls per calendar day (syllabus parse, topic
                      generation, remedial notes)
CHAT_HOURLY_LIMIT     chat messages per rolling hour

Reaching a limit raises LimitReachedError, which the API answers with 429.
A server restart clears the counters; that is fine for a laptop demo.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import date

from app.config import get_settings
from app.errors import LimitReachedError

ONE_HOUR = 3600.0


class RateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._generation: dict[str, int] = {}
        self._chat: deque[float] = deque()

    def check_generation(self) -> None:
        """Count one generation call, or raise if the daily limit is reached."""
        limit = get_settings().daily_generate_limit
        today = date.today().isoformat()
        with self._lock:
            used = self._generation.get(today, 0)
            if used >= limit:
                raise LimitReachedError(
                    f"The daily limit of {limit} generation calls is reached. Try again tomorrow."
                )
            self._generation[today] = used + 1

    def check_chat(self) -> None:
        """Count one chat message, or raise if the hourly limit is reached."""
        limit = get_settings().chat_hourly_limit
        now = time.monotonic()
        with self._lock:
            while self._chat and now - self._chat[0] > ONE_HOUR:
                self._chat.popleft()
            if len(self._chat) >= limit:
                raise LimitReachedError(
                    f"The limit of {limit} chat messages per hour is reached. Try again later."
                )
            self._chat.append(now)

    def remaining_generation(self) -> int:
        used = self._generation.get(date.today().isoformat(), 0)
        return max(0, get_settings().daily_generate_limit - used)

    def remaining_chat(self) -> int:
        now = time.monotonic()
        used = sum(1 for stamp in self._chat if now - stamp <= ONE_HOUR)
        return max(0, get_settings().chat_hourly_limit - used)

    def reset(self) -> None:
        with self._lock:
            self._generation.clear()
            self._chat.clear()


limiter = RateLimiter()
