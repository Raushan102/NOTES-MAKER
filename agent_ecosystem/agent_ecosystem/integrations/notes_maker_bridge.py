"""NOTES-MAKER topic-generation bridge.

The bridge delegates reasoning to a trusted task runner (normally the dynamic
planner + MasterOrchestrator), then persists through NOTES-MAKER's authenticated
version-checked API. It never writes to application tables directly.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
import inspect
from typing import Any

from ..recovery import FailureReport
from ..tasks import Task
from .notes_maker_api import NotesMakerAPIClient
from .content_contract import validate_generated_content


TaskRunner = Callable[[Task], Awaitable[Any]]


class NotesMakerGenerationError(RuntimeError):
    pass


class NotesMakerGenerationBridge:
    def __init__(
        self,
        *,
        api: NotesMakerAPIClient,
        task_runner: TaskRunner,
        allowed_tools: frozenset[str] = frozenset(),
    ) -> None:
        self.api = api
        self.task_runner = task_runner
        self.allowed_tools = allowed_tools

    async def generate_topic(
        self,
        *,
        note_id: int,
        topic_id: int,
        access_token: str,
        additional_instructions: str = "",
        expected_content_version: int | None = None,
        on_progress: Callable[[str, int], Any] | None = None,
    ) -> dict[str, Any]:
        """Generate one topic, then save it using the version read before planning.

        The caller's bearer token is used only for API requests and is never
        included in Task.input, model prompts, logs, or checkpoint data.
        """
        if not isinstance(additional_instructions, str):
            raise TypeError("additional_instructions must be a string")
        async def report(stage: str, percent: int) -> None:
            if on_progress is None:
                return
            result = on_progress(stage, percent)
            if inspect.isawaitable(result):
                await result

        await report("Loading note and syllabus context", 8)
        note, structure, topic = await self._load_context(
            note_id=note_id,
            topic_id=topic_id,
            access_token=access_token,
        )
        if topic.get("note_id") != note_id or topic.get("topic_id") != topic_id:
            raise NotesMakerGenerationError("NOTES-MAKER returned a topic outside the requested note")
        generation = topic.get("generation")
        if not isinstance(generation, dict):
            raise NotesMakerGenerationError("NOTES-MAKER topic response is missing generation metadata")
        expected_version = generation.get("content_version")
        if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
            raise NotesMakerGenerationError("NOTES-MAKER topic has an invalid content version")
        if expected_content_version is not None:
            if (
                isinstance(expected_content_version, bool)
                or not isinstance(expected_content_version, int)
                or expected_content_version < 0
            ):
                raise ValueError("expected_content_version must be a non-negative integer")
            if expected_version != expected_content_version:
                raise NotesMakerGenerationError(
                    "The topic changed after this generation job was queued"
                )

        note_data = note.get("note_data")
        note_data = note_data if isinstance(note_data, dict) else {}
        metadata = note_data.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        instructions = topic.get("instructions")
        instructions = instructions if isinstance(instructions, dict) else {}
        task = Task(
            goal=(
                "Generate complete, accurate, learner-friendly study notes for "
                "the selected topic. Follow the user's saved note instructions, "
                "preserve the syllabus scope, and return a validated content object."
            ),
            input={
                "application": "NOTES-MAKER",
                "operation": "notes.generate_topic",
                "note": {
                    "id": note_id,
                    "title": note.get("title"),
                    "subject": metadata.get("subject") or note.get("title"),
                    "description": metadata.get("description"),
                    "language": metadata.get("language", "en"),
                    "instructions": instructions,
                },
                "topic": {
                    "id": topic_id,
                    "title": topic.get("title"),
                    "current_content": topic.get("content"),
                    "current_content_version": expected_version,
                },
                "syllabus_structure": structure,
                "additional_instructions": additional_instructions[:8000],
                "output_contract": {
                    "content": "JSON object matching the NOTES-MAKER topic content schema",
                    "visual_schema": {
                        "section_visuals": [
                            {
                                "type": "reference_image",
                                "citation_id": "16-character citation_id from the research.search result",
                                "url": "direct HTTPS image URL",
                                "source_url": "HTTPS page where the image was found",
                                "source_title": "source page or image title",
                                "alt_text": "accessible description",
                                "license": "documented license or usage terms",
                                "creator": "creator when known",
                                "license_url": "HTTPS license details when available",
                            },
                            {
                                "type": "static_svg",
                                "svg_source": "sanitized SVG XML with xmlns='http://www.w3.org/2000/svg' and a four-number viewBox",
                                "alt_text": "accessible description",
                                "description": "what the diagram explains",
                            },
                            {
                                "type": "animated_svg",
                                "svg_source": "sanitized SVG XML with xmlns='http://www.w3.org/2000/svg', a four-number viewBox, and SMIL animation",
                                "reduced_motion_svg_source": "sanitized static SVG fallback with the SVG namespace and viewBox",
                                "alt_text": "accessible description",
                                "description": "what the animation explains",
                            },
                        ],
                        "maximum_visuals_per_section": 2,
                        "never_embed_scripts_or_external_references_in_svg": True,
                    },
                    "must_not_include": [
                        "answer keys in public lesson content",
                        "invented syllabus sections",
                        "unverified factual claims",
                    ],
                    "visual_content_policy": [
                        "When a visual reference is useful, search Wikimedia Commons with research.search and providers=[commons_images] before considering any diagram; copy citation_id and all attribution fields from the same returned result, and use only results with a direct HTTPS image URL and identified license metadata.",
                        "Prefer a suitable existing reference image from the internet when it accurately matches the required subject; preserve its source and attribution metadata where the content schema supports them.",
                        "Do not replace a matching reference image with an invented custom illustration or diagram.",
                        "If no suitable reference image is available, omit the image or clearly flag the missing visual; do not invent a replacement image without explicit user approval.",
                        "Use a high-quality animated SVG diagram when motion materially improves understanding of a process, sequence, transformation, or system interaction.",
                        "Keep SVG diagrams semantically accurate, legible, accessible, responsive, and compatible with reduced-motion preferences; include meaningful labels, arrows, and equations where relevant.",
                        "Use a static diagram when animation adds no explanatory value or is unsupported, and retain editable SVG source when the schema supports it.",
                        "Follow the note's existing typography and visual style so new content remains consistent with earlier units; do not invent a different font family.",
                    ],
                },
            },
            required_capabilities=frozenset({"text"}),
            allowed_tools=self.allowed_tools,
            retry_safe=False,
        )
        try:
            await report("Preparing the adaptive agent plan", 18)
            try:
                supports_progress = "on_progress" in inspect.signature(self.task_runner).parameters
            except (TypeError, ValueError):
                supports_progress = False
            if on_progress is not None and supports_progress:
                generated = await self.task_runner(task, on_progress=on_progress)
            else:
                generated = await self.task_runner(task)
        except Exception as exc:
            raise NotesMakerGenerationError("Agent ecosystem failed to generate topic content") from exc

        if isinstance(generated, FailureReport):
            raise NotesMakerGenerationError(generated.summary)
        if not isinstance(generated, dict):
            raise NotesMakerGenerationError("Agent ecosystem returned a non-object result")
        await report("Validating generated topic content", 94)
        content = generated.get("content")
        if not isinstance(content, dict):
            raise NotesMakerGenerationError("Agent ecosystem result must contain a content object")
        try:
            content = validate_generated_content(content)
        except ValueError as exc:
            raise NotesMakerGenerationError(
                f"Generated content failed NOTES-MAKER validation: {exc}"
            ) from exc

        # The API performs ownership checks and an
        # optimistic version compare-and-swap. A 409 is surfaced, never retried
        # with a refreshed version because that could overwrite a user's edits.
        await report("Saving the verified topic revision", 97)
        saved = await self.api.save_topic_content(
            note_id,
            topic_id,
            expected_version=expected_version,
            content=content,
            access_token=access_token,
            change_summary="Generated by the agent ecosystem",
        )
        return {
            "task_id": task.task_id,
            "note_id": note_id,
            "topic_id": topic_id,
            "expected_version": expected_version,
            "saved": saved,
        }

    async def _load_context(
        self, *, note_id: int, topic_id: int, access_token: str
    ) -> tuple[dict, dict, dict]:
        import asyncio

        structure, topic = await asyncio.gather(
            self.api.get_structure(note_id, access_token=access_token),
            self.api.get_topic(note_id, topic_id, access_token=access_token),
        )
        if not all(isinstance(value, dict) for value in (structure, topic)):
            raise NotesMakerGenerationError("NOTES-MAKER returned an invalid context response")
        if structure.get("note_id") != note_id:
            raise NotesMakerGenerationError("NOTES-MAKER returned a structure outside the requested note")
        # The existing API exposes note metadata through the owned structure
        # endpoint, not a standalone GET /notes/{id} route.
        note = {
            "id": note_id,
            "title": structure.get("title"),
            "note_data": {
                "metadata": structure.get("metadata", {}),
                "instructions": structure.get("instructions", {}),
            },
        }
        return note, structure, topic
