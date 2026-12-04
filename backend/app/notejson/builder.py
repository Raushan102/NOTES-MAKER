"""Turn the notes, animation and questions we store into note JSON (version 2).

Everything here is plain code. The only text that comes from the AI is the
text of the notes and questions, and it is always stored as a text node, so it
can never become markup.
"""

from __future__ import annotations

import re
from typing import Any

from app.notejson.css import FONT_LINK, NOTE_CSS
from app.schemas.notes import LessonOut, RemedialOut
from app.schemas.quiz import Question

Node = dict[str, Any]

NOTE_VERSION = 2
LETTERS = "ABCD"

# How a student level maps to the colour of a topic in the topic list.
_PRIORITY_BY_LEVEL = {"weak": "red", "learning": "yellow", "new": "black", "mastered": "black"}

_PURPOSE_TITLES = {
    "misconception": "Why this idea is wrong",
    "counter_example": "A counter-example",
    "correct_idea": "The correct idea",
}


def priority_for(level: str) -> str:
    """red = weak, yellow = still learning, black = new or mastered."""
    return _PRIORITY_BY_LEVEL.get(level, "black")


# --- small node helpers -----------------------------------------------------


def el(tag: str, *, text: str | None = None, children: list[Any] | None = None, **attrs: str) -> Node:
    """One element. `class_` is written as `class`, and an empty attrs dict is left out."""
    node: Node = {"tag": tag}
    clean = {("class" if key == "class_" else key): value for key, value in attrs.items()}
    if clean:
        node["attrs"] = clean
    if text is not None:
        node["text"] = text
    elif children is not None:
        node["children"] = children
    return node


def inline(text: str) -> list[Any]:
    """Text with line breaks: each line is a text node, with <br> between lines."""
    kids: list[Any] = []
    for line in (line.strip() for line in text.splitlines()):
        if not line:
            continue
        if kids:
            kids.append({"tag": "br"})
        kids.append(line)
    return kids


def paragraphs(text: str, css_class: str | None = None) -> list[Node]:
    """Split text on blank lines. A single line break inside a paragraph becomes <br>."""
    out: list[Node] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        kids = inline(block)
        if not kids:
            continue
        attrs = {"class_": css_class} if css_class else {}
        out.append(el("p", children=kids, **attrs))
    return out


def _example(text: str | None) -> Node | None:
    """The blue example box, or nothing when the example is empty."""
    kids = inline(text or "")
    if not kids:
        return None
    return el("div", class_="example", children=[el("strong", text="Example: "), *kids])


def _section(section_id: str, heading: str, priority: str, children: list[Any]) -> Node:
    return el(
        "section",
        id=section_id,
        class_=f"topic-section priority-{priority}",
        children=[el("h2", text=heading), *children],
    )


def _question_node(number: int, question: Question) -> Node:
    options = [el("li", text=option.text) for option in question.options]
    correct = question.options[question.correct_index].text
    return el(
        "div",
        class_="question",
        children=[
            el(
                "p",
                children=[
                    el("strong", text=f"Q{number} ({question.difficulty}). "),
                    question.stem,
                ],
            ),
            el("ol", children=options),
            el(
                "details",
                children=[
                    el("summary", text="Show answer"),
                    el(
                        "p",
                        class_="answer",
                        children=[
                            el("strong", text=f"Correct answer: {LETTERS[question.correct_index]}. "),
                            correct,
                        ],
                    ),
                    *paragraphs(question.explanation),
                ],
            ),
        ],
    )


def _document(title: str, topics: list[dict[str, str]], body_children: list[Any], *, comment: str) -> dict[str, Any]:
    return {
        "version": NOTE_VERSION,
        "title": title,
        "links": [FONT_LINK],
        "css": NOTE_CSS,
        "topics": topics,
        "body": [
            {"comment": comment},
            el("main", id="top", class_="sheet", children=body_children),
        ],
    }


# --- the three documents ------------------------------------------------------


def build_topic_note(lesson: LessonOut, level: str = "new") -> dict[str, Any]:
    """The notes of one topic, with the animation embedded and practice questions.

    Raises ValueError when the topic has no notes yet.
    """
    notes = lesson.notes
    if notes is None:
        raise ValueError("this topic has no notes yet")
    priority = priority_for(level)
    topics: list[dict[str, str]] = []
    children: list[Any] = [el("h1", text=notes.title)]
    meta = " · ".join(part for part in (lesson.topic.unit_title, lesson.topic.title) if part)
    if meta:
        children.append(el("p", class_="meta", text=meta))

    for number, section in enumerate(notes.sections, start=1):
        section_id = f"topic{number}-start"
        topics.append({"id": section_id, "title": section.heading, "priority": priority})
        body: list[Any] = paragraphs(section.body)
        example = _example(section.example)
        if example is not None:
            body.append(example)
        children.append(_section(section_id, f"{number}. {section.heading}", priority, body))

    topics.append({"id": "key-points", "title": "Key points", "priority": "black"})
    children.append(
        _section(
            "key-points",
            "Key points",
            "black",
            [el("ul", class_="key-points", children=[el("li", text=point) for point in notes.key_points])],
        )
    )

    if lesson.lesson is not None:
        steps = len(lesson.lesson.steps)
        topics.append({"id": "animation", "title": "Step-by-step animation", "priority": "black"})
        children.append(
            _section(
                "animation",
                "Step-by-step animation",
                "black",
                [
                    {
                        "animation": {
                            "slug": lesson.topic.slug,
                            "title": lesson.lesson.title,
                            "steps": steps,
                        },
                        "fallback": el(
                            "p",
                            class_="note img-fallback",
                            text="Open this topic in the app to see the step-by-step animation.",
                        ),
                    },
                    el("p", class_="caption", text=f"{steps} steps. Each step highlights the line of code that runs."),
                    el("pre", class_="code", children=[el("code", text="\n".join(lesson.lesson.code))]),
                ],
            )
        )

    if lesson.questions:
        topics.append({"id": "practice", "title": "Practice questions", "priority": "black"})
        children.append(
            _section(
                "practice",
                "Practice questions",
                "black",
                [_question_node(number, question) for number, question in enumerate(lesson.questions, start=1)],
            )
        )
    return _document(notes.title, topics, children, comment=f"NOTE {lesson.topic.slug}")


def build_remedial_note(remedial: RemedialOut, topic_title: str) -> dict[str, Any]:
    """Focused notes for a weak topic, as a note with the weak (red) colour."""
    notes = remedial.notes
    topics: list[dict[str, str]] = []
    children: list[Any] = [
        el("h1", text=notes.title),
        el("p", class_="meta", text=f"Focused notes · {topic_title}"),
    ]
    for number, section in enumerate(notes.sections, start=1):
        section_id = f"topic{number}-start"
        title = _PURPOSE_TITLES.get(section.purpose, section.heading)
        topics.append({"id": section_id, "title": title, "priority": "red"})
        body: list[Any] = [el("h3", text=section.heading), *paragraphs(section.body)]
        example = _example(section.example)
        if example is not None:
            body.append(example)
        children.append(_section(section_id, f"{number}. {title}", "red", body))
    topics.append({"id": "practice", "title": "Check yourself", "priority": "red"})
    children.append(
        _section(
            "practice",
            "Check yourself",
            "red",
            [_question_node(number, question) for number, question in enumerate(notes.check_questions, start=1)],
        )
    )
    return _document(notes.title, topics, children, comment=f"REMEDIAL {remedial.topic_slug}")


def build_question_bank(lesson: LessonOut) -> dict[str, Any]:
    """Every question of the topic, grouped by difficulty, with answers hidden under 'Show answer'."""
    if not lesson.questions:
        raise ValueError("this topic has no questions yet")
    title = f"Question bank: {lesson.topic.title}"
    topics: list[dict[str, str]] = []
    children: list[Any] = [
        el("h1", text=title),
        el("p", class_="meta", text=f"{len(lesson.questions)} questions · answers are hidden until you open them"),
    ]
    number = 0
    for difficulty in ("easy", "medium", "hard"):
        group = [q for q in lesson.questions if q.difficulty == difficulty]
        if not group:
            continue
        section_id = f"q-{difficulty}"
        topics.append({"id": section_id, "title": f"{difficulty.title()} questions", "priority": "black"})
        nodes = []
        for question in group:
            number += 1
            nodes.append(_question_node(number, question))
        children.append(_section(section_id, f"{difficulty.title()} questions", "black", nodes))
    return _document(title, topics, children, comment=f"QUESTION BANK {lesson.topic.slug}")
