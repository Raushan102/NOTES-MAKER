import pytest

from agent_ecosystem.integrations.notes_maker_bridge import (
    NotesMakerGenerationBridge,
    NotesMakerGenerationError,
)


class FakeAPI:
    def __init__(self):
        self.saved = []
        self.tokens = []
        self.topic = {
            "note_id": 3,
            "topic_id": 9,
            "title": "DDA Line Algorithm",
            "generation": {"content_version": 2},
            "content": None,
            "instructions": {"language": "English", "diagram_style": "animated SVG"},
        }

    async def get_note(self, note_id, *, access_token):
        self.tokens.append(access_token)
        return {
            "id": note_id,
            "title": "Computer Graphics",
            "note_data": {"metadata": {"subject": "Computer Graphics", "language": "en"}},
        }

    async def get_structure(self, note_id, *, access_token):
        self.tokens.append(access_token)
        return {
            "note_id": note_id,
            "title": "Computer Graphics",
            "metadata": {"subject": "Computer Graphics", "language": "en"},
            "instructions": {"language": "English", "diagram_style": "animated SVG"},
            "units": [{"title": "Unit 1", "topics": [{"id": 9, "title": "DDA"}]}],
        }

    async def get_topic(self, note_id, topic_id, *, access_token):
        self.tokens.append(access_token)
        return self.topic

    async def save_topic_content(self, note_id, topic_id, **kwargs):
        self.saved.append((note_id, topic_id, kwargs))
        return {"topic_id": topic_id, "version": kwargs["expected_version"] + 1}


@pytest.mark.asyncio
async def test_bridge_runs_task_and_saves_via_version_checked_api():
    api = FakeAPI()
    seen = {}

    async def task_runner(task):
        seen["task"] = task
        return {"content": {"sections": [{"title": "Overview", "body": "..." }]}}

    bridge = NotesMakerGenerationBridge(api=api, task_runner=task_runner)
    result = await bridge.generate_topic(
        note_id=3, topic_id=9, expected_content_version=2,
        access_token="private-user-token"
    )

    task = seen["task"]
    assert task.input["topic"]["title"] == "DDA Line Algorithm"
    assert task.input["note"]["instructions"]["diagram_style"] == "animated SVG"
    assert "private-user-token" not in repr(task.input)
    assert api.saved[0][2]["expected_version"] == 2
    assert api.saved[0][2]["access_token"] == "private-user-token"
    assert result["saved"]["version"] == 3


@pytest.mark.asyncio
async def test_bridge_does_not_save_invalid_agent_output():
    api = FakeAPI()

    async def task_runner(_task):
        return {"notes": "wrong shape"}

    bridge = NotesMakerGenerationBridge(api=api, task_runner=task_runner)
    with pytest.raises(NotesMakerGenerationError, match="content object"):
        await bridge.generate_topic(
            note_id=3, topic_id=9, access_token="token"
        )
    assert api.saved == []


@pytest.mark.asyncio
async def test_bridge_refuses_invalid_topic_version_before_running_agents():
    api = FakeAPI()
    api.topic["generation"]["content_version"] = -1
    called = False

    async def task_runner(_task):
        nonlocal called
        called = True
        return {"content": {}}

    bridge = NotesMakerGenerationBridge(api=api, task_runner=task_runner)
    with pytest.raises(NotesMakerGenerationError, match="content version"):
        await bridge.generate_topic(
            note_id=3, topic_id=9, access_token="token"
        )
    assert not called



@pytest.mark.asyncio
async def test_bridge_rejects_topic_version_drift_before_running_agents():
    api = FakeAPI()
    called = False

    async def task_runner(_task):
        nonlocal called
        called = True
        return {"content": {"sections": []}}

    bridge = NotesMakerGenerationBridge(api=api, task_runner=task_runner)
    with pytest.raises(NotesMakerGenerationError, match="changed after this generation job"):
        await bridge.generate_topic(
            note_id=3,
            topic_id=9,
            expected_content_version=1,
            access_token="token",
        )
    assert not called
    assert api.saved == []


@pytest.mark.asyncio
async def test_bridge_applies_only_trusted_task_level_tool_grants():
    api = FakeAPI()
    seen = {}

    async def task_runner(task):
        seen["allowed_tools"] = task.allowed_tools
        return {"content": {"sections": []}}

    bridge = NotesMakerGenerationBridge(
        api=api,
        task_runner=task_runner,
        allowed_tools=frozenset({"research.browser_render"}),
    )
    await bridge.generate_topic(
        note_id=3, topic_id=9, access_token="token",
    )
    assert seen["allowed_tools"] == frozenset({"research.browser_render"})


@pytest.mark.asyncio
async def test_bridge_carries_visual_reference_and_animated_svg_requirements():
    api = FakeAPI()
    seen = {}

    async def task_runner(task):
        seen["contract"] = task.input["output_contract"]
        return {"content": {"sections": []}}

    bridge = NotesMakerGenerationBridge(api=api, task_runner=task_runner)
    await bridge.generate_topic(
        note_id=3, topic_id=9, access_token="token",
    )

    policy = seen["contract"]["visual_content_policy"]
    assert any("reference image from the internet" in item for item in policy)
    assert any("animated SVG" in item for item in policy)
    assert any("typography and visual style" in item for item in policy)
