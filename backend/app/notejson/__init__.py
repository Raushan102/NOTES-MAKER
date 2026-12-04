"""Notes as JSON in the 'note JSON v2' format.

A note is a page stored as data: a title, font links, one stylesheet, a topic
list and a tree of nodes. The tree is built by plain code from the notes,
animation and questions we already store, so the AI never writes HTML, CSS or
SVG. See docs/NOTE_JSON.md for the format.
"""

from app.notejson.builder import (
    build_question_bank,
    build_remedial_note,
    build_topic_note,
    priority_for,
)
from app.notejson.schema import NoteDocument
from app.notejson.verify import verify_note

__all__ = [
    "NoteDocument",
    "build_question_bank",
    "build_remedial_note",
    "build_topic_note",
    "priority_for",
    "verify_note",
]
