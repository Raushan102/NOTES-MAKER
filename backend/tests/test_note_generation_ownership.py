"""Owner and note identity constraints for durable generation jobs."""

from app.note_models import NoteGenerationEvent, NoteGenerationJob


def test_generation_job_has_composite_owner_note_topic_and_syllabus_foreign_keys():
    job_constraints = {
        tuple(element.parent.name for element in constraint.elements)
        for constraint in NoteGenerationJob.__table__.foreign_key_constraints
    }
    assert ("note_id", "owner_id") in job_constraints
    assert ("note_id", "topic_id") in job_constraints
    assert ("note_id", "syllabus_version_id") in job_constraints

    event_constraints = {
        tuple(element.parent.name for element in constraint.elements)
        for constraint in NoteGenerationEvent.__table__.foreign_key_constraints
    }
    assert ("job_id", "owner_id", "note_id", "topic_id") in event_constraints
