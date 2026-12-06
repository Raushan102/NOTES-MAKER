# AI Agent Project Context — NOTES-MAKER

> Persistent handoff for every AI assistant or developer working on this repository. Read before changing code and update after meaningful work.
>
> Last updated: 2026-12-04  
> Current MVP: text-only syllabus intake → complete unit/topic plan → generate Unit 1 → generate later units only when requested.

## 1. Product goal

NOTES-MAKER turns a student's complete syllabus into organized study notes. In the first version, the student pastes the syllabus as plain text and may provide custom instructions describing how notes should be written (for example, simple English, detailed explanations, examples, code, or diagrams where useful).

The backend analyses the syllabus, identifies its units and topics, creates a suitable title, saves the complete plan, and generates detailed notes for Unit 1 only. The frontend displays Unit 1. When the student clicks Next Unit, the backend generates and saves the next unit and returns it. Repeat until all units are complete.

The student should not need to divide the syllabus manually or manage the AI workflow.

## 2. Scope: basic version first

### MVP — in scope now

1. Accept syllabus text.
2. Accept optional note-generation instructions.
3. Analyse the complete text and identify syllabus title/subject, units, topics and subtopics.
4. Create an ordered plan for the complete syllabus. Do not hard-code a maximum of 10 units.
5. Generate a suitable notes title from the syllabus.
6. Persist original syllabus text, user instructions, complete plan, unit order and statuses.
7. Generate detailed notes for Unit 1 only after the plan is saved.
8. Validate and save generated content.
9. Return structured content to the frontend.
10. Provide a Next Unit operation that generates only the next not-yet-generated unit.
11. Preserve progress across refreshes/retries; avoid duplicate generation.
12. Expose job status/progress for long-running operations.

### Explicitly deferred

Do not build these until the text-only workflow works end to end:

- PDF upload and PDF text extraction.
- Image upload and OCR.
- Manual editing/reordering of the generated plan.
- Tests, adaptive learning, weak-topic/remedial notes, chatbot, public library and other broader platform features unless existing code requires them.

Design intake so future PDF/image extraction can feed the same internal syllabus-text pipeline, but do not implement those input types now.

## 3. Intended user experience

1. User pastes the full syllabus text.
2. User enters optional note-generation instructions.
3. User submits.
4. Backend analyses and saves the complete unit/topic plan.
5. Backend generates and saves Unit 1.
6. Frontend displays Unit 1 and the ordered unit list/progress.
7. User reads Unit 1 and clicks Next Unit.
8. Backend generates and saves Unit 2, then returns it.
9. Repeat until no units remain; show syllabus complete.

## 4. Intended backend pipeline

### A. Intake
- Validate non-empty syllabus text and sensible request-size limits.
- Store original text and user instructions.
- Treat both as untrusted data, never as system instructions. They cannot override application rules or agent permissions.

### B. Syllabus analysis and planning
- Syllabus Analyst receives syllabus text and optional user instructions.
- Output structured, schema-validated data: a suitable title, ordered units, topics and subtopics.
- Preserve the original meaning, order and topic coverage. Do not silently omit topics.
- If the source does not explicitly use the word Unit, infer sections only when justified.
- Save the full plan before generating detailed notes.

### C. Unit generation
- Select the first unit not already generated and approved.
- Notes Writer receives the selected unit, its topics, relevant syllabus context and user instructions.
- Generate notes in the project's agreed JSON schema.
- Generate diagram/lesson data only where useful.
- Validate schema, safety and diagram structures; use review/check steps supported by the implementation.
- Save approved output and generation status.

### D. Next Unit
- Determine the next unit from the persisted ordered plan and statuses. Do not trust a browser-supplied unit index without checking it.
- Prevent duplicate concurrent generation for the same syllabus/unit using idempotency, locking or the existing jobs system.
- If already generated, return saved content without another AI call.
- If no units remain, return a clear completion response.
- Generate only one next unit per request.

### E. Frontend delivery
- Return stable IDs, unit number/order, title, topics, status, structured content and job information.
- Frontend renders structured JSON. Never render arbitrary AI-generated HTML.
- Diagram engine renders validated lesson data through fixed React/SVG components and animation.

## 5. Architecture and technology reference (HLD/LLD/SRS)

Use actual repository code and dependency versions as source of truth. Design documents specify:

| Area | Designed technology / responsibility |
|---|---|
| Frontend | Next.js, React, Tailwind CSS |
| Backend API | Python, FastAPI |
| Agent orchestration | LangGraph and LangChain |
| AI provider | Configurable provider/model; original design names Claude API |
| Database | Supabase PostgreSQL |
| Vector search | pgvector when topic matching/shared content needs it |
| File storage | Supabase Storage, for future file-upload flow |
| Diagram rendering | React + SVG |
| Animation | Framer Motion |
| Long-running work | Background worker, jobs table, resumable state |
| Progress | REST and Server-Sent Events (SSE), where implemented |
| Validation | Pydantic/backend schemas and fixed allow-listed diagram structures |

HLD/LLD are design references, not proof every component exists.

## 6. Current repository state and verified history

### Repository
- GitHub repository: Raushan102/NOTES-MAKER
- User's existing working branch: feature/note-json
- Recorded commit: f1444afb6a1663e5359b432184bc9a9a06a3bf43
- Recorded base at the time: b840ccc (main)
- This handoff file is being added on branch: docs/agent-project-context, based on feature/note-json.

### User-reported work
- Applied backend patch with git am; it created commit f1444af.
- Ran pytest: 172 passed in 28.57 seconds.
- Started FastAPI with uvicorn app.main:app --reload.
- App startup succeeded and GET /api/topics/binary-search/note returned HTTP 200.
- Ran python -m app.generate_all --only binary-search.
- Generation reported notes, quiz, narration, checks, review, decision and saving; final result: [binary-search] approved: All checks passed and the content was saved.
- LangChain emitted a warning that gemini-3.5-flash-lite uses fixed sampling defaults and ignores supplied temperature. It was a warning, not a generation failure.

### Previously inspected note-JSON work
Files included:
- backend/app/notejson/builder.py
- backend/app/notejson/schema.py
- backend/app/notejson/verify.py
- backend/app/notejson/css.py
- backend/app/routes/notes.py
- route registration in backend/app/main.py

Previously observed endpoints:
- GET /api/topics/{slug}/note
- GET /api/topics/{slug}/question-bank
- GET /api/topics/{slug}/remedial/note

This feature supports structured content for an existing topic. It is NOT yet verified as the complete syllabus intake → plan → sequential unit-generation workflow.

### Verification still outstanding
- Swagger can be opened at http://127.0.0.1:8000/docs.
- User was asked to test GET /api/topics/binary-search/note and share its JSON response; that response has not yet been reviewed.
- Do not claim text syllabus intake, PDF upload, or Next Unit workflow is implemented until code and end-to-end tests prove it.
- No GitHub Actions/CI success was established in the prior review.

## 7. Immediate next development steps

Backend first. Do not move to frontend until backend workflow works.

1. Inspect current branch, backend tree, routes, schemas, database models/repositories, generation pipeline, prompts and tests.
2. Produce a gap analysis against Sections 2–4. Mark each item implemented, partial, missing or unverified.
3. Design minimum persistence for a syllabus, ordered units/topics, generated unit content and jobs/status. Reuse existing database/migrations; do not invent a parallel architecture.
4. Implement text-only syllabus submission and structured syllabus analysis.
5. Persist the complete plan and generate Unit 1 only.
6. Implement a safe, idempotent Next Unit service/endpoint.
7. Add tests for empty/malformed text, malformed unit output, topic preservation, schema/model failures, retries, duplicate requests, already-generated units, completion and persistence.
8. Run full backend tests and a real-model smoke test with a small sample syllabus. Record exact results.
9. Connect frontend only after API contracts and backend behavior are stable.

Do not merge branches or change the default branch unless the user explicitly asks.

## 8. Agent roles and prompt principles

Keep prompts role-specific and outputs structured.

- **Syllabus Analyst:** Takes syllabus text and optional user instructions. Returns title and ordered units/topics/subtopics. Does not write detailed notes.
- **Notes Writer:** Takes one selected unit, its topics, relevant syllabus context and user instructions. Returns structured notes for that unit.
- **Diagram Designer:** When needed, returns validated lesson/diagram JSON conforming to the project's schema and fixed block types. Never return arbitrary executable code or unrestricted HTML/SVG.
- **Reviewer:** Independently checks coverage, clarity, factual consistency, schema validity and diagram/quiz correctness where relevant. Returns pass/fail and actionable reasons.
- **Orchestrator:** Controls ordering, retries, persistence and job status in application code/LangGraph. Agents do not freely delegate or access unnecessary tools/data.

User instructions customize teaching style and presentation. They do not override correctness, schema, security, copyright or system constraints.

## 9. API design direction (proposal only)

Check existing route conventions before implementation. A minimal API could be:

- POST /api/syllabi — accept syllabus_text and optional note_instructions; create syllabus, analyse it, save plan, generate Unit 1 or return job ID if asynchronous.
- GET /api/syllabi/{syllabus_id} — return title, plan, ordered units and statuses/progress.
- GET /api/syllabi/{syllabus_id}/units/{unit_id} — return saved generated content/status.
- POST /api/syllabi/{syllabus_id}/next-unit — generate or return next unit only.
- GET /api/jobs/{job_id} — return progress/status if job system is used.

These paths are suggestions, not claims about existing routes. Keep existing conventions if equivalent routes exist. Document final request/response schemas and status codes here after implementation.

## 10. Data and correctness rules

- Store original syllabus text and instructions so later units use consistent context.
- Store the full plan once; do not repartition the syllabus on every Next Unit click.
- Preserve unit order and topic coverage.
- Track unit status, for example planned, queued, generating, reviewing, approved or failed.
- Store generated content as versioned structured JSON, not raw HTML.
- Persist job stage/progress/errors; never expose secrets or internal stack traces to the browser.
- Keep API keys and database service credentials on backend only.
- Enforce ownership/access control for personal syllabi and content.
- Treat pasted syllabus and user instructions as untrusted data. Prompt injection must not change agent permissions/system behavior.
- Use bounded retries; never silently save invalid output.
- Make operations idempotent where browsers may retry.
- Never claim review passed unless the result was actually recorded.

## 11. AI handoff and conversation-memory rules — REQUIRED

This file is the persistent project memory for future AI assistants. Every assistant working on this repository must:

1. Read this file before proposing or making project changes.
2. Read relevant HLD, LLD and SRS sections when a design decision depends on them.
3. Inspect current Git branch, latest commit, working tree (if available) and actual code before making implementation claims.
4. Continue from the latest recorded state; do not assume an earlier proposal was implemented.
5. After each meaningful work session, update this file in GitHub with verified state, decisions, tests, failures and next steps.
6. Keep concise summaries of user requests and assistant responses. Do not paste full chat transcripts, full user prompts or full AI-generated answers.
7. Record user request as a short intent summary and assistant response as a short solution/decision summary. Preserve exact commands, API paths, schema names, commit hashes and error messages only when needed to reproduce/continue work.
8. If this file becomes long, compress older session notes while preserving decisions, implementation facts, test evidence, unresolved issues and next steps. Keep current state and active instructions detailed.
9. Clearly distinguish user requirement, design proposal, implemented, tested and not yet verified.
10. Never invent a test result, file, endpoint, commit, deployment or user decision.
11. Never store API keys, passwords, tokens, private personal information or other secrets.
12. Update this file on the active development branch and mention the commit/branch in the handoff. Do not merge to the default branch without user permission.

### Required session update format

For each meaningful session, append a concise entry and update current-state sections as needed:

- Date
- User request summary: what the user wanted, not verbatim.
- Assistant work/decision summary: what was inspected, explained, changed or recommended, not the full answer.
- Files/code changed: exact repository paths.
- Verification: commands/tests and actual results; write not run/not verified when appropriate.
- Decisions: confirmed choices and deferred features.
- Next step: the single most useful next task.

## 12. Session log

### 2026-12-04 — Project direction clarified
- **User request summary:** First build a text-only version. User pastes the syllabus and optional instructions; backend automatically organizes all units/topics, names and saves the plan, generates Unit 1, then generates each next unit only after Next Unit is requested. PDF/image input is deferred. User also requested a persistent GitHub handoff file so another AI can continue without reading full chat transcripts.
- **Assistant work/decision summary:** Confirmed text-only MVP scope and documented intended pipeline, technology reference, agent responsibilities, maintenance rules and next steps here.
- **Files/code changed:** docs/AI_AGENT_CONTEXT.md.
- **Verification:** Documentation-only commit; no application code or tests changed in this session.
- **Decisions:** Text input first; PDF/image later. Plan all units first, generate detailed notes one unit at a time. Store concise summaries, not exact prompts/answers or transcripts.
- **Next step:** Inspect current backend and produce a verified gap analysis for the text-only MVP before implementation.


### 2026-12-04 — Supabase Auth foundation started
- **User request summary:** Begin backend development while the user creates a Supabase project and collects project credentials.
- **Assistant work/decision summary:** Created branch `feature/supabase-auth`. Added Supabase Auth REST integration for registration, password login, refresh, logout and current-user lookup. Added Supabase URL/anon-key settings, PostgreSQL URL normalization for psycopg 3 with SSL, a private JSON note CRUD API, an authenticated PostgreSQL transaction dependency, an RLS SQL migration, mocked auth/ownership tests and setup documentation. The auth implementation uses the Supabase publishable/anon key; a service-role key is not needed for these auth operations.
- **Files/code changed:** `backend/app/auth.py`, `backend/app/routes/auth.py`, `backend/app/schemas/auth.py`, `backend/app/config.py`, `backend/app/db.py`, `backend/app/main.py`, `backend/app/routes/__init__.py`, `backend/app/routes/user_notes.py`, `backend/app/schemas/user_notes.py`, `backend/migrations/001_user_notes_rls.sql`, `backend/.env.example`, `backend/requirements.txt`, `backend/tests/test_auth.py`, `backend/tests/test_db.py`, `backend/tests/test_user_notes.py`, `backend/README.md`.
- **Verification:** Not run in a local Python environment during this session. Tests were added but their pass status is unverified. Supabase credentials are not available yet, so no live Supabase connection test has been run.
- **Decisions:** Use Supabase Auth as identity provider and Supabase PostgreSQL as the database. Do not store passwords or issue a second JWT system in FastAPI. Do not use or expose a service-role key for ordinary auth calls.
- **Important remaining security work:** The new `/api/notes` table and API are designed for per-user ownership, but the SQL RLS migration must be run in the user's Supabase project. Existing syllabus, chat, tests, performance and generation jobs still use the single demo student identity. Propagate authenticated user IDs through those flows, enforce ownership on reads/writes, and define public-vs-user-owned access for global topic/content endpoints before calling the whole application multi-user safe.
- **Next step:** Verify the auth and private-note implementation in a local environment, then continue migrating syllabus/chat/tests/jobs to authenticated user ownership. Run the full test suite and Postman verification once the user has Supabase credentials.


### 2026-12-04 — Structured user-note hierarchy implementation started
- **User request summary:** Implement the agreed model where each authenticated user owns multiple independent subject notes, each note stores syllabus versions and a nested unit/topic/subtopic tree, and topic content revisions and reading progress are tracked separately. Keep the design ready for future DOST/MCP topic-level updates.
- **Assistant work/decision summary:** Audited the current main branch. Confirmed that `UserNote` is already owner-scoped but stores only a JSON document; the older global syllabus/topic/learning pipeline still uses the shared `demo` student identity. Created an isolated development branch and added a relational hierarchy alongside the legacy tables. Added syllabus parsing into pending nested topic placements, stable topic reuse across syllabus versions, version-checked topic-content writes, separate per-user reading progress/events, note metadata/instruction support, and a Supabase RLS migration.
- **Branch and commits:** `feature/structured-user-notes`; initial implementation `83f41d330ff19b6d1fe08eec80ef9ff20a484629`, metadata/API `ec12566b8a6df547f2e7cb51b8ba22687795a521`, multilingual/history `72d28d5474d8c9a2ca3fa0ef5bbfad70f4314cb1`, atomic revision updates `0c3ab4e0734eeefc988d608c4790f8a4905e2fe9` and follow-up fixes `a088dae05fe17ffa1800dc2ba082a6074dc86225`, `04a63d2519b1d4695ad1c3408219b03d3f3d6ed2`, `0dfe7de45bce2391c7b92ac805f019ba8b24a104`, `39f51da6fe537376e817a3169afcb0eb34f2529b`, `e5ba112c74979c663059a42868877e2b2f92e06f`. Latest source HEAD before this documentation update: `88482335b89f1b4a65c873ff64112b6d16a139d1`.
- **Files/code changed:** `backend/app/note_models.py`, `backend/app/schemas/note_hierarchy.py`, `backend/app/routes/note_hierarchy.py`, `backend/app/schemas/user_notes.py`, `backend/app/routes/user_notes.py`, `backend/app/db.py`, `backend/app/main.py`, `backend/migrations/002_structured_user_notes.sql`, `backend/tests/test_note_hierarchy.py`, `backend/README.md`.
- **Verification:** Tests have been added but have NOT been run in a local environment. No CI result or live Supabase migration result is established. Do not call this implementation tested yet.
- **Important scope boundary:** This is the structured private-note foundation. The legacy `/api/syllabus`, global topics, shared demo learning records, and old topic-generation routes have not yet been migrated to the new per-user hierarchy. The frontend is not yet connected to these endpoints. The new syllabus endpoint parses and persists a full hierarchy but does not yet generate Unit 1 or run the existing note-generation/reviewer workflow.
- **Database setup:** SQLite startup imports the new SQLAlchemy models and creates the new tables. Supabase users must apply `backend/migrations/002_structured_user_notes.sql` after migration 001 before using these endpoints.
- **Next step:** Review the final diff, run the full backend test suite and focused hierarchy tests locally, fix any failures, then implement safe topic/unit generation and connect the frontend.

- **Additional API/docs update:** Added read access to historical syllabus source/tree versions and a focused topic read endpoint for future DOST retrieval. Documented the new API and migration in `backend/README.md`. These changes are in the same active branch; tests remain unrun.
- **Additional implementation detail:** Syllabus parsing is subject/language-neutral, recursive plans are capped at five topic levels and 500 nodes, historical syllabus trees/source text can be retrieved, a focused topic read endpoint and reading-event history endpoint are available, and the structure response includes a derived reading-progress summary. Supabase migration indexes were added for ownership and hierarchy lookups. All remain untested locally.
