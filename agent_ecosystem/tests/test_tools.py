import pytest

from agent_ecosystem.policy import PolicyDenied, ToolDefinition
from agent_ecosystem.tools import ToolExecutor, ToolGrant


@pytest.mark.asyncio
async def test_tool_executor_requires_role_and_task_grants():
    tools = ToolExecutor()
    tools.register(ToolDefinition("research.lookup", "Look up a public source"), lambda args: args["query"])
    grant = ToolGrant(
        role_tools=frozenset({"research.lookup"}),
        task_tools=frozenset({"research.lookup"}),
    )
    assert await tools.invoke("research.lookup", {"query": "photosynthesis"}, grant) == "photosynthesis"

    denied = ToolGrant(role_tools=frozenset({"research.lookup"}), task_tools=frozenset())
    with pytest.raises(PolicyDenied):
        await tools.invoke("research.lookup", {"query": "x"}, denied)


@pytest.mark.asyncio
async def test_tool_executor_never_registers_host_source_mutation():
    tools = ToolExecutor()
    with pytest.raises(PolicyDenied):
        tools.register(ToolDefinition("application_source.patch", "patch the app"), lambda args: None)
