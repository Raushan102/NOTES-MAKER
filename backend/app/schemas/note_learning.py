"""Schemas for subject-agnostic remedial learning content."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.quiz import AnswerCheckOutput, Question


class NoteRemedialSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: Literal["misconception", "counter_example", "correct_idea"]
    heading: str = Field(min_length=3, max_length=160)
    body: str = Field(min_length=20, max_length=2000)
    example: str = Field(min_length=5, max_length=1000)


class NoteRemedialContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=200)
    sections: list[NoteRemedialSection] = Field(min_length=3, max_length=3)
    check_questions: list[Question] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def validate_section_purposes(self) -> "NoteRemedialContent":
        purposes = [section.purpose for section in self.sections]
        expected = ["misconception", "counter_example", "correct_idea"]
        if purposes != expected:
            raise ValueError("Remedial sections must follow misconception, counter-example, correct-idea order.")
        return self


class NoteRemedialReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    issues: list[str] = Field(default_factory=list, max_length=10)


class NoteRemedialAgentOutput(BaseModel):
    """Complete ecosystem result, including independent answer and quality checks."""

    model_config = ConfigDict(extra="forbid")

    remedial: NoteRemedialContent
    answer_check: AnswerCheckOutput
    review: NoteRemedialReview
