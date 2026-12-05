"""Response schema tests for private note generation job status."""

from app.schemas.note_generation import NoteGenerationJobOut


def test_job_status_response_contains_only_public_progress_fields():
    result = NoteGenerationJobOut(
        id=12,
        note_id=3,
        topic_id=9,
        status="generating",
        stage="Writing study notes",
        progress=15,
        error=None,
    )
    assert result.model_dump() == {
        "id": 12,
        "note_id": 3,
        "topic_id": 9,
        "status": "generating",
        "stage": "Writing study notes",
        "progress": 15,
        "error": None,
    }
