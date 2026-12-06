"""Validation tests for the private note generation content contract."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.note_generation import NoteGenerationNotes, NoteGenerationRequest


def test_generated_notes_require_multiple_sections_and_key_points():
    section = {
        "heading": "Core idea",
        "body": "This section explains the core idea in enough detail for a beginner.",
        "example": "A short example.",
    }
    with pytest.raises(ValidationError):
        NoteGenerationNotes(
            title="A topic",
            sections=[section, section],
            key_points=["First point", "Second point", "Third point"],
        )
    with pytest.raises(ValidationError):
        NoteGenerationNotes(
            title="A topic",
            sections=[section, section, section],
            key_points=["Only one point"],
        )


def test_generation_request_rejects_unknown_options():
    with pytest.raises(ValidationError):
        NoteGenerationRequest(force=True, use_demo_seed=True)

    assert NoteGenerationRequest().force is False
