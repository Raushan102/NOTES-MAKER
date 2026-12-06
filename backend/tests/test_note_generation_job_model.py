"""Database model contract for one active generation job per note topic."""

from app.note_models import NoteGenerationJob


def test_active_generation_job_index_is_partial_and_unique():
    indexes = {index.name: index for index in NoteGenerationJob.__table__.indexes}
    active = indexes["uq_note_generation_active_topic"]

    assert active.unique is True
    assert active.dialect_options["sqlite"]["where"] is not None
    assert active.dialect_options["postgresql"]["where"] is not None
