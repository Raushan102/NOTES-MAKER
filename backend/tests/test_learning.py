"""Weak and mastered rules, rate limits, AI error classification."""

from __future__ import annotations

import pytest

from app.config import get_settings
from app.errors import (
    AIConfigurationError,
    AIProviderError,
    AIQuotaError,
    AIRateLimitError,
    AITimeoutError,
    AITransientError,
    LimitReachedError,
)
from app.llm.retry import classify_exception
from app.services import learning
from app.services.limits import limiter


def test_weighted_score_decays_by_point_eight() -> None:
    assert learning.compute_score([]) == 0.0
    assert learning.compute_score([True]) == pytest.approx(1.0)
    # newest = 1.0, then 0.8, 0.64 (results are newest first)
    assert learning.compute_score([True, True, False]) == pytest.approx(1.8 / 2.44)
    assert learning.compute_score([True, False]) == pytest.approx(1.0 / 1.8)
    assert learning.compute_score([False, False]) == 0.0
    assert learning.weights(3) == [1.0, 0.8, pytest.approx(0.64)]


def test_score_uses_only_the_last_ten_answers() -> None:
    # Results are newest first: ten right answers, then ten wrong ones before them.
    old = [True] * 10 + [False] * 10
    assert learning.compute_score(old) == pytest.approx(1.0)
    assert learning.compute_score([False] * 10 + [True] * 10) == pytest.approx(0.0)
    # The eleventh-oldest answer is outside the window, so it does not count.
    window = [False] + [True] * 9
    expected = sum(0.8**age for age, ok in enumerate(window) if ok) / sum(0.8**age for age in range(10))
    assert learning.compute_score([False] + [True] * 10) == pytest.approx(expected)


def test_weak_and_mastered_thresholds() -> None:
    assert learning.is_weak(2, 0.0) is False  # needs at least 3 answers
    assert learning.is_weak(3, 0.59) is True
    assert learning.is_weak(3, 0.6) is False
    assert learning.is_mastered(4, 1.0) is False  # needs at least 5 answers
    assert learning.is_mastered(5, 0.85) is True
    assert learning.is_mastered(5, 0.84) is False
    assert learning.level(0, 0.0) == "new"
    assert learning.level(2, 1.0) == "learning"
    assert learning.level(3, 0.2) == "weak"
    assert learning.level(5, 1.0) == "mastered"


def test_settings_thresholds_match_the_rules() -> None:
    settings = get_settings()
    assert settings.weak_threshold == pytest.approx(0.6)
    assert settings.mastered_threshold == pytest.approx(0.85)
    assert settings.max_retries == 2
    assert settings.llm_concurrency == 2


def test_generation_limit_is_per_day() -> None:
    for _ in range(3):
        limiter.check_generation()
    assert limiter.remaining_generation() == 27
    for _ in range(27):
        limiter.check_generation()
    with pytest.raises(LimitReachedError):
        limiter.check_generation()
    assert limiter.remaining_generation() == 0
    limiter.reset()
    limiter.check_generation()


def test_chat_limit_is_per_hour() -> None:
    for _ in range(60):
        limiter.check_chat()
    with pytest.raises(LimitReachedError):
        limiter.check_chat()
    assert limiter.remaining_chat() == 0
    limiter.reset()
    assert limiter.remaining_chat() == 60


def test_provider_errors_are_classified_by_name() -> None:
    class ModelRateLimitError(Exception):
        pass

    class ModelAPIError(Exception):
        pass

    class ModelNotFoundError(Exception):
        pass

    class SomethingElse(Exception):
        pass

    assert isinstance(classify_exception(ModelRateLimitError("slow down")), AIRateLimitError)
    assert isinstance(classify_exception(ModelAPIError("503")), AITransientError)
    assert isinstance(classify_exception(ModelNotFoundError("no model")), AIConfigurationError)
    assert isinstance(classify_exception(SomethingElse("429 too many requests")), AIRateLimitError)
    assert isinstance(classify_exception(SomethingElse("credit balance is too low")), AIQuotaError)
    assert isinstance(classify_exception(SomethingElse("boom")), AIProviderError)
    assert isinstance(classify_exception(TimeoutError()), AITimeoutError)


def test_errors_carry_safe_status_codes() -> None:
    assert AIProviderError().status_code == 502
    assert AIQuotaError().status_code == 503
    assert AIConfigurationError("x").status_code == 503
    assert LimitReachedError("x").status_code == 429
    assert "Traceback" not in AIProviderError().message
    assert "test-key" not in repr(AIProviderError())
