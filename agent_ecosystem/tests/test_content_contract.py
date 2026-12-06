import pytest

from agent_ecosystem.integrations.content_contract import validate_generated_content


def valid_content():
    return {
        "notes": {
            "title": "DDA Line Drawing Algorithm",
            "sections": [
                {"heading": "Definition", "body": "DDA is an incremental line drawing algorithm."},
                {"heading": "Working", "body": "The algorithm increments coordinates by fixed steps."},
                {"heading": "Example", "body": "A line from (0, 0) to (4, 2) is drawn one step at a time."},
            ],
            "key_points": ["Uses incremental steps", "Calculates x and y increments", "Rounds coordinates to pixels"],
        },
        "questions": {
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
        },
        "quality_check": {"notes_ok": True, "questions_ok": True, "issues": []},
    }


def test_generated_content_matches_private_notes_contract():
    result = validate_generated_content(valid_content())
    assert len(result["notes"]["sections"]) == 3
    assert len(result["questions"]["questions"]) == 5


@pytest.mark.parametrize("mutation", ["too_few_sections", "too_few_questions", "duplicate_options", "extra_field"])
def test_generated_content_rejects_invalid_shapes(mutation):
    content = valid_content()
    if mutation == "too_few_sections":
        content["notes"]["sections"] = content["notes"]["sections"][:2]
    elif mutation == "too_few_questions":
        content["questions"]["questions"] = content["questions"]["questions"][:4]
    elif mutation == "duplicate_options":
        content["questions"]["questions"][0]["options"][1]["text"] = "Coordinate increments"
    else:
        content["unexpected"] = True
    with pytest.raises(ValueError):
        validate_generated_content(content)


def test_generated_content_rejects_failed_quality_review():
    content = valid_content()
    content["quality_check"] = {
        "notes_ok": True, "questions_ok": False, "issues": ["Wrong answer key"]
    }
    with pytest.raises(ValueError, match="quality review"):
        validate_generated_content(content)


def test_generated_content_preserves_reference_and_animated_svg_visual_metadata():
    content = valid_content()
    content["notes"]["sections"][0]["visuals"] = [{
        "type": "reference_image",
        "citation_id": "0123456789abcdef",
        "url": "https://upload.wikimedia.org/wikipedia/commons/a/a1/dda.png",
        "source_url": "https://commons.wikimedia.org/wiki/File:DDA.png",
        "source_title": "DDA example",
        "alt_text": "A line drawn across a pixel grid",
        "license": "CC BY-SA 4.0",
    }]
    normalized = validate_generated_content(content)
    assert normalized["notes"]["sections"][0]["visuals"][0]["source_title"] == "DDA example"
