"""Structured failure classification and diagnostic reports."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from enum import StrEnum
from typing import Any


class FailureKind(StrEnum):
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    INVALID_CREDENTIALS = "invalid_credentials"
    INVALID_OUTPUT = "invalid_output"
    CONTEXT_LIMIT = "context_limit"
    TOOL_FAILURE = "tool_failure"
    INTERNAL_ERROR = "internal_error"
    PERMISSION_DENIED = "permission_denied"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FailureAttempt:
    component: str
    kind: FailureKind
    message: str
    recovery_action: str | None = None
    recoverable: bool = True


@dataclass
class FailureReport:
    task_id: str
    summary: str
    attempts: list[FailureAttempt] = field(default_factory=list)
    preserved_artifacts: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)

    @property
    def recoverable(self) -> bool:
        return any(attempt.recoverable for attempt in self.attempts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "summary": self.summary,
            "recoverable": self.recoverable,
            "attempts": [
                {**asdict(item), "kind": item.kind.value} for item in self.attempts
            ],
            "preserved_artifacts": self.preserved_artifacts,
            "next_steps": self.next_steps,
        }


def safe_error_message(error: BaseException) -> str:
    """Redact common credential formats before diagnostics leave the provider adapter."""
    message = str(error)
    patterns = [
        (r"(?i)(api[_ -]?key\s*[:=]\s*)[^\s,;]+", r"\1[REDACTED]"),
        (r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1[REDACTED]"),
        (r"\bsk-[A-Za-z0-9_-]{12,}\b", "[REDACTED_KEY]"),
        (r"\bAIza[A-Za-z0-9_-]{20,}\b", "[REDACTED_KEY]"),
    ]
    for pattern, replacement in patterns:
        message = re.sub(pattern, replacement, message)
    return message[:2000]


def classify_failure(error: BaseException) -> FailureKind:
    # ModelRoutingError carries provider-level attempt classifications. Preserve
    # the most actionable transient category so orchestration can select the
    # configured route-fallback recovery path.
    attempts = getattr(error, \"attempts\", None)
    if isinstance(attempts, list) and attempts:
        kinds = {str(item.get(\"failure_kind\", \"\")) for item in attempts if isinstance(item, dict)}
        if \"rate_limit\" in kinds:
            return FailureKind.RATE_LIMIT
        if \"provider_unavailable\" in kinds:
            return FailureKind.PROVIDER_UNAVAILABLE
        if \"timeout\" in kinds:
            return FailureKind.TIMEOUT
    text = str(error).lower()
    if any(token in text for token in ("401", "invalid api key", "api key not valid", "unauthorized", "invalid credentials")):
        return FailureKind.INVALID_CREDENTIALS
    if isinstance(error, PermissionError) or any(token in text for token in ("permission denied", "403 forbidden", "access denied")):
        return FailureKind.PERMISSION_DENIED
    if any(token in text for token in ("429", "rate limit", "quota exceeded", "too many requests", "resource exhausted")):
        return FailureKind.RATE_LIMIT
    if isinstance(error, TimeoutError) or "timeout" in text or "timed out" in text:
        return FailureKind.TIMEOUT
    if any(token in text for token in ("context length", "context window", "maximum tokens")):
        return FailureKind.CONTEXT_LIMIT
    if any(token in text for token in ("tool failure", "tool error", "tool unavailable")):
        return FailureKind.TOOL_FAILURE
    if any(token in text for token in ("invalid output", "invalid json", "schema validation", "structured output")):
        return FailureKind.INVALID_OUTPUT
    if any(token in text for token in ("unavailable", "connection refused", "503", "502", "service error")):
        return FailureKind.PROVIDER_UNAVAILABLE
    return FailureKind.UNKNOWN



class RecoveryAction(StrEnum):
    ROUTE_FALLBACK = "route_fallback"
    REASSIGN_WORKER = "reassign_worker"
    CHUNK_CONTEXT = "chunk_context"
    REPAIR_OUTPUT = "repair_output"
    ALTERNATE_TOOL = "alternate_tool"
    BACKOFF_RETRY = "backoff_retry"
    MANUAL_REVIEW = "manual_review"


@dataclass(frozen=True)
class RecoveryPlan:
    """A bounded recovery proposal; it never grants new permissions."""

    failure_kind: FailureKind
    actions: tuple[RecoveryAction, ...]
    rationale: str
    selected_tool: str | None = None
    requires_replanning: bool = False
    may_reexecute_original_task: bool = False


class FailureIntelligenceEngine:
    """Turn classified failures into policy-safe, capability-aware recovery plans.

    The engine proposes strategies only. The orchestrator remains responsible
    for executing approved actions, checking grants, budgets, and retry safety.
    """

    def plan(
        self,
        task: Any,
        error: BaseException,
        *,
        available_tools: frozenset[str] = frozenset(),
        compatible_alternate_worker: bool = False,
        model_fallback_available: bool = False,
        output_repair_available: bool = False,
        supports_context_chunking: bool = False,
    ) -> RecoveryPlan:
        kind = classify_failure(error)
        retry_safe = bool(getattr(task, "retry_safe", False))

        if kind == FailureKind.CONTEXT_LIMIT:
            if supports_context_chunking:
                return RecoveryPlan(
                    kind, (RecoveryAction.CHUNK_CONTEXT,),
                    "Ask the planner to split the input into context-safe units; preserve the original source and merge validated outputs.",
                    requires_replanning=True,
                )
            return RecoveryPlan(
                kind, (RecoveryAction.MANUAL_REVIEW,),
                "Context limit reached, but no approved chunking/replanning capability is available.",
            )

        if kind == FailureKind.INVALID_OUTPUT:
            if output_repair_available:
                return RecoveryPlan(
                    kind, (RecoveryAction.REPAIR_OUTPUT,),
                    "Repair the invalid response against the existing output contract; do not weaken application validation.",
                )
            return RecoveryPlan(
                kind, (RecoveryAction.MANUAL_REVIEW,),
                "Output is invalid and no trusted repair handler is registered.",
            )

        if kind == FailureKind.TOOL_FAILURE:
            permitted_alternatives = sorted(
                available_tools.intersection(getattr(task, "allowed_tools", frozenset()))
            )
            if permitted_alternatives:
                return RecoveryPlan(
                    kind, (RecoveryAction.ALTERNATE_TOOL,),
                    "Switch to an already granted alternate tool; no additional tool permissions are introduced.",
                    selected_tool=permitted_alternatives[0],
                )
            return RecoveryPlan(
                kind, (RecoveryAction.MANUAL_REVIEW,),
                "No available alternate tool is covered by the task's existing tool grants.",
            )

        if kind in {FailureKind.RATE_LIMIT, FailureKind.PROVIDER_UNAVAILABLE} and model_fallback_available:
            return RecoveryPlan(
                kind, (RecoveryAction.ROUTE_FALLBACK,),
                "Route the model request to a configured compatible provider/model fallback.",
            )

        if kind in {FailureKind.TIMEOUT, FailureKind.RATE_LIMIT, FailureKind.PROVIDER_UNAVAILABLE}:
            if retry_safe and compatible_alternate_worker:
                return RecoveryPlan(
                    kind, (RecoveryAction.REASSIGN_WORKER,),
                    "Reassign to a distinct compatible registered worker; preserve attempt history.",
                    may_reexecute_original_task=True,
                )
            if retry_safe:
                return RecoveryPlan(
                    kind, (RecoveryAction.BACKOFF_RETRY,),
                    "Retry only under the task's explicit retry-safe declaration and configured retry budget.",
                    may_reexecute_original_task=True,
                )
            return RecoveryPlan(
                kind, (RecoveryAction.MANUAL_REVIEW,),
                "The task is not declared retry-safe; automatic replay could duplicate external side effects.",
            )

        return RecoveryPlan(
            kind, (RecoveryAction.MANUAL_REVIEW,),
            "Failure is permanent or not sufficiently understood for automatic recovery.",
        )
