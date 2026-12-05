import pytest

import agent_ecosystem.notes_maker_api_smoke as smoke


class FakeAPI:
    def __init__(self, _config):
        pass

    async def get_note(self, note_id, *, access_token):
        assert access_token == "short-lived-token"
        return {"id": note_id, "title": "Computer Graphics"}

    async def get_structure(self, note_id, *, access_token):
        return {
            "note_id": note_id,
            "title": "Computer Graphics",
            "metadata": {"subject": "Computer Graphics"},
            "instructions": {},
            "units": [{"title": "Unit 1"}],
        }

    async def get_topic(self, note_id, topic_id, *, access_token):
        return {
            "note_id": note_id,
            "topic_id": topic_id,
            "title": "DDA Algorithm",
            "generation": {"content_version": 4},
        }


@pytest.mark.asyncio
async def test_read_only_api_preflight_checks_ownership_and_version(monkeypatch):
    monkeypatch.setattr(smoke, "NotesMakerAPIClient", FakeAPI)
    result = await smoke.run_api_smoke(
        base_url="http://localhost:8000",
        access_token="short-lived-token",
        note_id=2,
        topic_id=7,
    )
    assert result["status"] == "passed"
    assert result["note_title"] == "Computer Graphics"
    assert result["topic_title"] == "DDA Algorithm"
    assert result["content_version"] == 4
    assert result["write_performed"] is False


class MismatchedTopicAPI(FakeAPI):
    async def get_topic(self, note_id, topic_id, *, access_token):
        result = await super().get_topic(note_id, topic_id, access_token=access_token)
        result["note_id"] = note_id + 1
        return result


@pytest.mark.asyncio
async def test_read_only_api_preflight_rejects_topic_outside_note(monkeypatch):
    monkeypatch.setattr(smoke, "NotesMakerAPIClient", MismatchedTopicAPI)
    with pytest.raises(ValueError, match="does not belong"):
        await smoke.run_api_smoke(
            base_url="http://localhost:8000",
            access_token="short-lived-token",
            note_id=2,
            topic_id=7,
        )
