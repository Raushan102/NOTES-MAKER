"""Call wrapper for every AI request.

One place for the four things every call needs:
  * a concurrency limit (semaphore), because the free tier is rate limited;
  * a timeout;
  * retry with exponential backoff on rate-limit and transient provider errors (tenacity);
  * validation of the model's answer with Pydantic, sending the validator's
    error text back to the model once per retry.

On a final failure it raises an AIError; the caller decides whether to use the
seed fallback.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Callable
from typing import Any, TypeVar
from weakref import WeakKeyDictionary

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import get_settings
from app.errors import (
    AIBadKeyError,
    AIError,
    AIModelNotFoundError,
    AIProviderError,
    AIQuotaError,
    AIRateLimitError,
    AITimeoutError,
    AITransientError,
    AIValidationError,
)
from app.llm import factory, usage

logger = logging.getLogger("app.ai")

T = TypeVar("T", bound=BaseModel)

# One semaphore per event loop (tests create a new loop per test client).
_SEMAPHORES: WeakKeyDictionary[Any, asyncio.Semaphore] = WeakKeyDictionary()

# Provider errors are recognised by class name, because the names differ
# between LangChain versions and provider SDKs.
_RATE_LIMIT_NAMES = {"ModelRateLimitError", "RateLimitError", "ResourceExhausted", "TooManyRequests"}
_TIMEOUT_NAMES = {"ModelTimeoutError"}
_TRANSIENT_NAMES = {"ModelAPIError", "ModelConnectionError"}
_AUTH_NAMES = {"ModelAuthenticationError", "ModelPermissionDeniedError"}
_NOT_FOUND_NAMES = {"ModelNotFoundError"}
_RATE_LIMIT_TEXT = re.compile(r"\b429\b|rate.?limit|quota|resource.?exhausted", re.IGNORECASE)
_BILLING_TEXT = re.compile(
    r"credit balance|insufficient_quota|billing|payment|spending limit", re.IGNORECASE
)

RETRYABLE = (AIRateLimitError, AITransientError)


def get_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    semaphore = _SEMAPHORES.get(loop)
    if semaphore is None:
        semaphore = asyncio.Semaphore(get_settings().llm_concurrency)
        _SEMAPHORES[loop] = semaphore
    return semaphore


def classify_exception(exc: BaseException) -> AIError:
    """Turn any provider or parsing error into one of our safe AI errors."""
    if isinstance(exc, AIError):
        return exc
    if isinstance(exc, asyncio.TimeoutError):
        return AITimeoutError("The AI provider did not answer in time.")
    text = str(exc)
    if _BILLING_TEXT.search(text):
        return AIQuotaError(
            "The AI provider account has no credit or spending room left. Check the provider billing page."
        )
    names = {cls.__name__ for cls in type(exc).__mro__}
    if names & _RATE_LIMIT_NAMES or _RATE_LIMIT_TEXT.search(text):
        return AIRateLimitError()
    if names & _TIMEOUT_NAMES:
        return AITimeoutError("The AI provider did not answer in time.")
    if names & _NOT_FOUND_NAMES:
        return AIModelNotFoundError()
    if names & _AUTH_NAMES:
        return AIBadKeyError()
    if names & _TRANSIENT_NAMES:
        return AITransientError()
    return AIProviderError("The AI provider request failed.")


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts)
    return ""


def _split_result(result: Any) -> tuple[Any, Any, Exception | None]:
    """Return (raw message, parsed value, parsing error) for a structured call."""
    if isinstance(result, dict) and "raw" in result and "parsed" in result:
        return result.get("raw"), result.get("parsed"), result.get("parsing_error")
    if isinstance(result, BaseMessage):
        return result, result, None
    return None, result, None


def _validate_output(schema: type[T], parsed: Any) -> T:
    """Validate the model's answer ourselves, even if LangChain already did."""
    if isinstance(parsed, schema):
        return schema.model_validate(parsed.model_dump())
    if isinstance(parsed, dict):
        return schema.model_validate(parsed)
    if isinstance(parsed, BaseMessage):
        return schema.model_validate_json(_text_of(parsed.content))
    raise ValueError("the model did not return structured data")


def _feedback(error: Exception) -> str:
    text = str(error)
    if len(text) > 1500:
        text = text[:1500] + " ..."
    return (
        "Your previous answer was rejected by the validator. Fix every problem listed below "
        "and return the complete JSON again.\n"
        f"Validator message:\n{text}"
    )


def _with_backoff(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap an async function with tenacity's exponential backoff.

    Rate limits are retried, and so are transient provider failures (5xx and
    connection errors). Timeouts are not: one already took the whole budget.
    Returns an async function with the same signature as `fn`.
    """
    settings = get_settings()
    retrying = AsyncRetrying(
        retry=retry_if_exception_type(RETRYABLE),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        stop=stop_after_attempt(settings.max_retries + 1),
        reraise=True,
    )

    async def call(*args: Any, **kwargs: Any) -> Any:
        # AsyncRetrying.__call__ takes the function and its arguments together.
        return await retrying(fn, *args, **kwargs)

    return call


async def _invoke_model(runnable: Any, messages: list[BaseMessage], role: str, model: str) -> Any:
    """One provider call under the semaphore and the timeout. Logs usage either way."""
    settings = get_settings()
    started = time.perf_counter()
    try:
        async with get_semaphore():
            result = await asyncio.wait_for(runnable.ainvoke(messages), settings.llm_timeout_seconds)
    except Exception as exc:
        usage.record(
            role=role,
            model=model,
            input_tokens=0,
            output_tokens=0,
            ok=False,
            seconds=time.perf_counter() - started,
        )
        raise classify_exception(exc) from exc
    raw, _, _ = _split_result(result)
    tokens = usage.extract(raw)
    usage.record(
        role=role,
        model=model,
        input_tokens=tokens["input_tokens"],
        output_tokens=tokens["output_tokens"],
        ok=True,
        seconds=time.perf_counter() - started,
    )
    return result


def _model_label(llm: Any, role: str) -> str:
    """'provider/model' of the model that actually answered."""
    return f"{get_settings().model_provider}/{factory.model_name(llm, role)}"


async def _ask(
    llm: Any,
    role: str,
    system_prompt: str,
    user_content: str,
    schema: type[T],
    validate: Callable[[T], None] | None,
    attempts: int,
) -> T:
    """Ask one model for `schema`. `attempts` is how many times it may be tried."""
    model = factory.model_name(llm, role)
    try:
        runnable = llm.with_structured_output(schema, include_raw=True)
    except TypeError:  # a provider that does not support include_raw
        runnable = llm.with_structured_output(schema)

    messages: list[BaseMessage] = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_content),
    ]
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            call = _with_backoff(_invoke_model) if attempts > 1 else _invoke_model
            result = await call(runnable, messages, role, model)
            _, parsed, parsing_error = _split_result(result)
            if parsing_error is not None:
                raise parsing_error
            value = _validate_output(schema, parsed)
            if validate is not None:
                validate(value)
            return value
        except (ValidationError, ValueError) as exc:
            last_error = exc
            if attempt + 1 < attempts:
                messages.append(HumanMessage(content=_feedback(exc)))
        except AIError:
            raise
        except Exception as exc:
            raise classify_exception(exc) from exc
    raise AIValidationError(
        f"The AI returned data that failed validation {attempts} times for {schema.__name__}. "
        f"Last problem: {last_error}"
    )


def _final_error(exc: AIError) -> AIError:
    """The error raised after the last retry.

    A rate limit that never cleared is reported as a used-up quota, which is
    what it usually means on a free tier.
    """
    if isinstance(exc, AIRateLimitError):
        return AIQuotaError(
            "The AI provider's rate limit or daily quota is used up. Try again later.",
            reason="rate_limited",
        )
    return exc


async def call_structured(
    role: str,
    system_prompt: str,
    user_content: str,
    schema: type[T],
    *,
    validate: Callable[[T], None] | None = None,
    used: dict[str, str] | None = None,
) -> T:
    """Ask the model for `schema` and return a validated instance.

    `validate` is an optional extra check (for example "one narration per
    step"). A ValueError from it is treated like a schema validation error and
    sent back to the model on the next retry.

    When the model stays rate limited or busy after the normal retries and
    MODEL_FALLBACK names another model, that model is tried once more.
    `used`, when given, receives the "provider/model" that answered.
    """
    settings = get_settings()
    llm = factory.get_llm(role)
    try:
        value = await _ask(llm, role, system_prompt, user_content, schema, validate, settings.max_retries + 1)
    except RETRYABLE as exc:
        if not settings.model_fallback:
            raise _final_error(exc) from exc
        logger.warning(
            "role %s: %s from %s after the normal retries, trying the fallback model %s",
            role,
            type(exc).__name__,
            factory.model_name(llm, role),
            settings.model_fallback,
        )
        llm = factory.get_llm(role, model=settings.model_fallback)
        try:
            value = await _ask(llm, role, system_prompt, user_content, schema, validate, 1)
        except RETRYABLE as retry_exc:
            raise _final_error(retry_exc) from retry_exc
    if used is not None:
        used["model"] = _model_label(llm, role)
    return value


async def _stream(
    llm: Any,
    role: str,
    system_prompt: str,
    user_content: str,
    *,
    retries: bool,
    state: dict[str, bool],
) -> AsyncIterator[str]:
    """Stream one model's reply. `state["yielded"]` tells whether text was sent."""
    settings = get_settings()
    model = factory.model_name(llm, role)
    messages: list[BaseMessage] = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_content),
    ]

    async def _start() -> tuple[Any, Any]:
        # Rate limits show up before the first token, so the start is what gets retried.
        stream = llm.astream(messages)
        try:
            return stream, await stream.__anext__()
        except StopAsyncIteration:
            return None, None

    started = time.perf_counter()
    tokens = {"input_tokens": 0, "output_tokens": 0}
    try:
        async with get_semaphore():
            async with asyncio.timeout(settings.llm_timeout_seconds):
                start = _with_backoff(_start) if retries else _start
                stream, chunk = await start()
                while chunk is not None:
                    found = usage.extract(chunk)
                    tokens["input_tokens"] += found["input_tokens"]
                    tokens["output_tokens"] += found["output_tokens"]
                    text = _text_of(getattr(chunk, "content", None))
                    if text:
                        state["yielded"] = True
                        yield text
                    try:
                        chunk = await stream.__anext__()
                    except StopAsyncIteration:
                        break
    except Exception as exc:
        usage.record(
            role=role,
            model=model,
            input_tokens=tokens["input_tokens"],
            output_tokens=tokens["output_tokens"],
            ok=False,
            seconds=time.perf_counter() - started,
        )
        if isinstance(exc, AIError):
            raise
        raise classify_exception(exc) from exc
    usage.record(
        role=role,
        model=model,
        input_tokens=tokens["input_tokens"],
        output_tokens=tokens["output_tokens"],
        ok=True,
        seconds=time.perf_counter() - started,
    )


async def stream_chat(role: str, system_prompt: str, user_content: str) -> AsyncIterator[str]:
    """Stream the reply token by token. Yields plain text pieces.

    If the model is rate limited or busy before the first token and
    MODEL_FALLBACK names another model, that model is tried once more.
    """
    llm = factory.get_llm(role)
    state = {"yielded": False}
    try:
        async for piece in _stream(llm, role, system_prompt, user_content, retries=True, state=state):
            yield piece
        return
    except RETRYABLE as exc:
        fallback = get_settings().model_fallback
        if not fallback or state["yielded"]:
            raise _final_error(exc) from exc
        logger.warning(
            "role %s: %s from %s after the normal retries, trying the fallback model %s",
            role,
            type(exc).__name__,
            factory.model_name(llm, role),
            fallback,
        )
    llm = factory.get_llm(role, model=fallback)
    try:
        async for piece in _stream(llm, role, system_prompt, user_content, retries=False, state=state):
            yield piece
    except RETRYABLE as exc:
        raise _final_error(exc) from exc
