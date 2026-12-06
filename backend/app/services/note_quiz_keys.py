"""Split private quiz answer keys from JSON stored in the public note schema."""
from __future__ import annotations

from copy import deepcopy
from typing import Any


def split_quiz_content(content: dict[str, Any], *, question_field: str = "questions") -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Return a public-safe content copy and the private answer-key payload."""
    public = deepcopy(content)
    question_set = public.get(question_field)
    if question_field == "questions":
        if not isinstance(question_set, dict):
            return public, None
        raw_questions = question_set.get("questions")
        if not isinstance(raw_questions, list) or not raw_questions:
            return public, None
        sanitized, keys = _split_questions(raw_questions)
        question_set["questions"] = sanitized
        return public, {"questions": keys}

    raw_questions = public.get(question_field)
    if not isinstance(raw_questions, list) or not raw_questions:
        return public, None
    sanitized, keys = _split_questions(raw_questions)
    public[question_field] = sanitized
    return public, {"questions": keys}


def _split_questions(raw_questions: list[Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    sanitized: list[dict[str, Any]] = []
    keys: list[dict[str, Any]] = []
    for index, question in enumerate(raw_questions):
        if not isinstance(question, dict):
            raise ValueError(f"Quiz question {index} must be an object.")
        options = question.get("options")
        if not isinstance(options, list) or len(options) != 4:
            raise ValueError(f"Quiz question {index} must have exactly four options.")
        if "correct_index" not in question:
            # Already-sanitized public content has no answer key to split.
            if all(isinstance(option, str) for option in options):
                sanitized.append({
                    "stem": question.get("stem", ""),
                    "options": list(options),
                    "difficulty": question.get("difficulty"),
                })
                continue
            raise ValueError(f"Quiz question {index} has no valid answer key.")
        correct_index = question.get("correct_index")
        if isinstance(correct_index, bool) or not isinstance(correct_index, int) or correct_index not in range(4):
            raise ValueError(f"Quiz question {index} has an invalid correct option.")
        option_texts: list[str] = []
        misunderstandings: list[str | None] = []
        for option in options:
            if isinstance(option, dict):
                text = option.get("text")
                misunderstanding = option.get("misunderstanding")
            elif isinstance(option, str):
                text = option
                misunderstanding = None
            else:
                raise ValueError(f"Quiz question {index} has an invalid option.")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"Quiz question {index} has a blank option.")
            option_texts.append(text)
            misunderstandings.append(misunderstanding if isinstance(misunderstanding, str) else None)
        sanitized.append({
            "stem": question.get("stem", ""),
            "options": option_texts,
            "difficulty": question.get("difficulty"),
        })
        keys.append({
            "correct_index": correct_index,
            "explanation": question.get("explanation"),
            "misunderstandings": misunderstandings,
        })
    if keys and len(keys) != len(sanitized):
        raise ValueError("A quiz cannot mix keyed and already-sanitized questions.")
    return sanitized, keys


def restore_quiz_questions(public_questions: list[dict[str, Any]], answer_key: dict[str, Any]) -> list[dict[str, Any]]:
    """Recombine public question text and private answer keys only inside grading code."""
    keys = answer_key.get("questions") if isinstance(answer_key, dict) else None
    if not isinstance(keys, list) or len(keys) != len(public_questions):
        raise ValueError("The private quiz answer key does not match its public questions.")
    restored: list[dict[str, Any]] = []
    for question, key in zip(public_questions, keys):
        options = question.get("options")
        misunderstandings = key.get("misunderstandings") if isinstance(key, dict) else None
        if not isinstance(options, list) or len(options) != 4 or not isinstance(misunderstandings, list) or len(misunderstandings) != 4:
            raise ValueError("The private quiz answer key is malformed.")
        restored.append({
            **question,
            "options": [
                {"text": text, "misunderstanding": misunderstanding}
                for text, misunderstanding in zip(options, misunderstandings)
            ],
            "correct_index": key.get("correct_index"),
            "explanation": key.get("explanation"),
        })
    return restored
