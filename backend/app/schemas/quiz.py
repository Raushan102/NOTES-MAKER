"""Schemas for quiz questions and tests."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class QuestionOption(BaseModel):
    """One answer choice. `misunderstanding` says what a student who picks a
    wrong option is probably thinking."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=300)
    misunderstanding: str | None = Field(default=None, max_length=400)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stem: str = Field(min_length=5, max_length=500)
    options: list[QuestionOption] = Field(min_length=4, max_length=4)
    correct_index: int = Field(ge=0, le=3)
    explanation: str = Field(min_length=5, max_length=700)
    difficulty: Literal["easy", "medium", "hard"]

    @model_validator(mode="after")
    def _options_are_different(self) -> "Question":
        texts = [option.text.strip().lower() for option in self.options]
        if len(set(texts)) != 4:
            raise ValueError("the four options must be different from each other")
        return self


class QuestionSet(BaseModel):
    """What the AI returns for the quiz step: exactly five questions."""

    model_config = ConfigDict(extra="forbid")

    questions: list[Question] = Field(min_length=5, max_length=5)


class AnswerCheckItem(BaseModel):
    index: int = Field(ge=0, le=4, description="Position of the question in the set")
    chosen_index: int = Field(ge=0, le=3, description="Option the reviewer believes is correct")


class AnswerCheckOutput(BaseModel):
    """The second AI call answers the quiz without seeing the key."""

    model_config = ConfigDict(extra="forbid")

    answers: list[AnswerCheckItem] = Field(min_length=1, max_length=5)


class ReviewOutput(BaseModel):
    """The reviewer step: are the notes correct, does the narration match the facts?"""

    model_config = ConfigDict(extra="forbid")

    notes_ok: bool
    narration_ok: bool
    issues: list[str] = Field(default_factory=list, max_length=10)


# --- API models -----------------------------------------------------------


class TestCreateRequest(BaseModel):
    topic_slugs: list[str] = Field(min_length=1, max_length=20)


class TestQuestionOut(BaseModel):
    """A question as shown in a test: no correct answer, no explanation."""

    id: int
    topic_slug: str
    topic_title: str
    stem: str
    options: list[str]
    difficulty: str


class TestOut(BaseModel):
    id: int
    topic_slugs: list[str]
    questions: list[TestQuestionOut]
    started_at: datetime


class AnswerItem(BaseModel):
    question_id: int
    chosen_index: int = Field(ge=0, le=3)


class SubmitAnswersRequest(BaseModel):
    answers: list[AnswerItem] = Field(min_length=1, max_length=100)


class AnswerResult(BaseModel):
    question_id: int
    topic_slug: str
    chosen_index: int
    correct_index: int
    correct: bool
    explanation: str


class TopicScore(BaseModel):
    slug: str
    title: str
    answers: int
    score: float
    is_weak: bool
    is_mastered: bool


class SubmitAnswersResponse(BaseModel):
    attempt_id: int
    score: float
    correct: int
    total: int
    results: list[AnswerResult]
    weak_topics: list[str]
    mastered_topics: list[str]
    performance: list[TopicScore]
    remedial: dict[str, str] = Field(
        default_factory=dict,
        description="Per weak topic: queued, skipped_limit, or failed",
    )
    remedial_job_ids: dict[str, int] = Field(
        default_factory=dict, description="Job id of the remedial generation per weak topic"
    )
