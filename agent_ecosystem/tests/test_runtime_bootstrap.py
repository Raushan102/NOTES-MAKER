from agent_ecosystem.agents import AgentRole
from agent_ecosystem.runtime import build_default_agent_runtime


def test_default_runtime_bootstrap_uses_logical_roles_and_trusted_extensions():
    async def specialist(_task):
        return {"specialist": True}

    extra = AgentRole(
        name="research_specialist",
        description="Trusted research specialist",
        capabilities=frozenset({"text", "research"}),
        allowed_tools=frozenset(),
        handler=specialist,
    )
    runtime = build_default_agent_runtime(
        model_router=object(),
        max_workers=3,
        max_subtasks=5,
        additional_roles=(extra,),
        planner_model_role="planning",
        worker_model_role="general_worker",
        master_model_role="synthesis",
    )

    assert runtime.planner.model_role == "planning"
    assert runtime.planner.max_subtasks == 5
    assert runtime.orchestrator.max_workers == 3
    assert runtime.agents.get("worker").handler.__self__.model_role == "general_worker"
    assert runtime.agents.get("master").handler.__self__.model_role == "synthesis"
    assert runtime.agents.get("verifier").handler.__self__.model_role == "verifier"
    assert runtime.agents.get("master").dispatchable is False
    assert runtime.agents.get("verifier").dispatchable is False
    assert runtime.agents.get("worker").dispatchable is True
    assert runtime.agents.get("research_specialist") is extra
