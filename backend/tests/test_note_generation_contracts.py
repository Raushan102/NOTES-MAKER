"""Validation tests for the private note generation content contract."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.note_generation import NoteGeneratedContent, NoteGenerationNotes, NoteGenerationRequest
from app.schemas.notes import NotesSection
from app.schemas.note_hierarchy import NoteContentUpdate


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


def test_note_sections_accept_attributed_reference_images():
    section = NotesSection(
        heading="Reference image",
        body="This section explains the reference image and its relevance.",
        visuals=[{
            "type": "reference_image",
            "citation_id": "0123456789abcdef",
            "url": "https://upload.wikimedia.org/wikipedia/commons/a/a1/dda.png",
            "source_url": "https://commons.wikimedia.org/wiki/File:DDA.png",
            "source_title": "DDA line drawing example",
            "alt_text": "A line drawn across a pixel grid",
            "license": "CC BY-SA 4.0",
            "creator": "Example author",
            "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        }],
    )
    assert section.visuals[0].type == "reference_image"
    assert str(section.visuals[0].url).startswith("https://")


def test_note_sections_accept_animated_svg_with_static_reduced_motion_fallback():
    animated = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<circle cx="10" cy="50" r="5"><animate attributeName="cx" '
        'from="10" to="90" dur="2s" repeatCount="indefinite"/></circle></svg>'
    )
    fallback = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<circle cx="50" cy="50" r="5"/></svg>'
    )
    section = NotesSection(
        heading="Animated process",
        body="This section explains how a point moves across the coordinate plane.",
        visuals=[{
            "type": "animated_svg",
            "svg_source": animated,
            "reduced_motion_svg_source": fallback,
            "alt_text": "A point moving horizontally across a coordinate plane",
            "description": "The point moves from the left side to the right side.",
        }],
    )
    assert section.visuals[0].type == "animated_svg"


@pytest.mark.parametrize("unsafe_svg", [
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><script>alert(1)</script></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><use href="https://evil.example/x.svg#x"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect onload="alert(1)" width="5" height="5"/></svg>',
])
def test_note_sections_reject_unsafe_svg(unsafe_svg):
    with pytest.raises(ValidationError):
        NotesSection(
            heading="Unsafe diagram",
            body="This section contains a diagram that must be rejected safely.",
            visuals=[{
                "type": "static_svg",
                "svg_source": unsafe_svg,
                "alt_text": "An unsafe diagram",
                "description": "This diagram contains prohibited SVG behavior.",
            }],
        )


def test_reference_image_urls_must_use_https():
    with pytest.raises(ValidationError):
        NotesSection(
            heading="HTTP image",
            body="This section contains an image with an insecure source URL.",
            visuals=[{
                "type": "reference_image",
                "citation_id": "0123456789abcdef",
                "url": "http://upload.wikimedia.org/wikipedia/commons/a/a1/dda.png",
                "source_url": "https://commons.wikimedia.org/wiki/File:DDA.png",
                "source_title": "DDA image",
                "alt_text": "A line drawn across a pixel grid",
                "license": "CC BY 4.0",
            }],
        )


def test_reference_images_reject_private_network_hosts():
    with pytest.raises(ValidationError):
        NotesSection(
            heading="Private image",
            body="This section must not reference private network image hosts.",
            visuals=[{
                "type": "reference_image",
                "citation_id": "0123456789abcdef",
                "url": "https://127.0.0.1/private.png",
                "source_url": "https://commons.wikimedia.org/wiki/File:DDA.png",
                "source_title": "Private image",
                "alt_text": "An image hosted on a private address",
                "license": "CC BY 4.0",
            }],
        )


def test_complete_generated_content_requires_both_quality_checks_to_pass():
    notes = {
        "title": "DDA Line Algorithm",
        "sections": [
            {"heading": "Definition", "body": "DDA is an incremental line drawing algorithm."},
            {"heading": "Working", "body": "The algorithm increments coordinates by fixed steps."},
            {"heading": "Example", "body": "A line from (0, 0) to (4, 2) is drawn one step at a time."},
        ],
        "key_points": ["Incremental steps", "Coordinate increments", "Pixel rounding"],
    }
    questions = {
        "questions": [
            {
                "stem": f"Question {index}: What does DDA calculate?",
                "options": [
                    {"text": "Coordinate increments"},
                    {"text": "Database records"},
                    {"text": "Sound frequency"},
                    {"text": "File permissions"},
                ],
                "correct_index": 0,
                "explanation": "DDA calculates coordinate increments to draw a line.",
                "difficulty": "easy",
            }
            for index in range(1, 6)
        ]
    }
    with pytest.raises(ValidationError, match="quality review"):
        NoteGeneratedContent(
            notes=notes,
            questions=questions,
            quality_check={
                "notes_ok": True,
                "questions_ok": False,
                "issues": ["Quiz answer key failed verification"],
            },
        )


def test_any_note_content_writer_must_pass_svg_safety_validation():
    unsafe_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        '<script>alert(1)</script></svg>'
    )
    with pytest.raises(ValidationError):
        NoteContentUpdate(
            expected_version=0,
            content={
                "notes": {
                    "sections": [{
                        "visuals": [{
                            "type": "static_svg",
                            "svg_source": unsafe_svg,
                            "alt_text": "Unsafe embedded script",
                            "description": "This SVG contains executable script content.",
                        }]
                    }]
                }
            },
        )
