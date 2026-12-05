"""High-level adaptive runtime: plan, dispatch, verify, and master-synthesize."""
from __future__ import annotations

import json
from typing import Any

from .agents import AgentRegistry
from .orchestrator import MasterOrchestrator, WorkerAssignment
from .recovery import FailureReport
from .tasks import Task


class RuntimeSynthesisError(RuntimeError):
    pass


class AgentRuntime:
    """Compose the planner, bounded orchestrator, and trusted master role.

    Provider/model choices remain inside ModelRouter configuration. The master
    role is a trusted registered handler, not a model-selected executable module.
    """

    def __init__(
        self,
        *,
        planner: Any,
        orchestrator: MasterOrchestrator,
        agents: AgentRegistry,
        master_role: str = "master",
    ) -> None:
        self.planner = planner
        self.orchestrator = orchestrator
        self.agents = agents
        self.master_role = master_role
        # Fail at bootstrap instead of discovering a missing master at runtime.
        self.agents.get(master_role)

    async def run(self, task: Task) -> Any | FailureReport:
        async def synthesize(parent: Task, plan: Any, worker_results: list[Any]) -> dict[str, Any]:
            role = self.agents.get(self.master_role)
            synthesis_task = Task(
                goal=(
                    "Synthesize the worker outputs into one coherent final answer. "
                    "Resolve overlap, preserve useful details and evidence, identify "
                    "uncertainty, and obey the output contract."
                ),
                input={
                    "original_goal": parent.goal,
                    "original_input": parent.input,
                    "plan_summary": plan.summary,
                    "worker_results": worker_results,
                    "output_contract": parent.input.get("output_contract", {}),
                },
                parent_task_id=parent.task_id,
                assigned_role=role.name,
                required_capabilities=frozenset({"text"}),
                # Synthesis is a pure merge step; it receives no external tools.
                allowed_tools=frozenset(),
                retry_safe=False,
            )
            outcomes = await self.orchestrator.execute([
                WorkerAssignment(role.name, synthesis_task)
            ])
            if isinstance(outcomes, FailureReport):
                raise RuntimeSynthesisError(outcomes.summary)
            raw = outcomes[0]
            if isinstance(raw, dict):
                candidate = raw.get("content")
                if isinstance(candidate, dict):
                    content = candidate
                elif isinstance(candidate, str):
                    content = self._parse_json_object(candidate)
                else:
                    raise RuntimeSynthesisError(
                        "Master role must return a JSON object in its content field"
                    )
                metadata = {
                    key: value for key, value in raw.items()
                    if key not in {"content"}
                }
            elif isinstance(raw, str):
                content = self._parse_json_object(raw)
                metadata = {}
            else:
                raise RuntimeSynthesisError("Master role returned an unsupported result type")
            return {"content": content, "synthesis_metadata": metadata}

        return await self.orchestrator.execute_task(
            task, self.planner, result_merger=synthesize
        )

    @staticmethod
    def _parse_json_object(value: str) -> dict[str, Any]:
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise RuntimeSynthesisError("Master role returned invalid JSON") from exc
        if not isinstance(parsed, dict):
            raise RuntimeSynthesisError("Master role JSON output must be an object")
        return parsed
