"""Tests for translating common language codes into generation instructions."""

from app.services.note_generation_jobs import _language_name


def test_common_language_codes_are_expanded_for_the_ai_prompt():
    assert _language_name("en") == "English"
    assert _language_name("en-IN") == "English"
    assert _language_name("hi") == "Hindi"
    assert _language_name("hi_IN") == "Hindi"
    assert _language_name("Bengali") == "Bengali"
