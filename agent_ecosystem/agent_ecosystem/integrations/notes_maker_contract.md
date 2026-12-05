# NOTES-MAKER Adapter Contract

The ecosystem integration is intentionally API-only.

## Request

The application adapter receives:
- authenticated application identity;
- authenticated user identity;
- operation name (for example, `syllabus.plan` or `notes.generate`);
- validated request payload;
- correlation ID for tracing.

## Execution

1. NOTES-MAKER authenticates the user and checks ownership of the note.
2. NOTES-MAKER submits a scoped task request to the ecosystem.
3. The ecosystem plans and executes registered agents with configured models.
4. The ecosystem returns structured artifacts, status, and diagnostics.
5. NOTES-MAKER validates the result using its own Pydantic/domain schemas.
6. NOTES-MAKER persists through its existing service/repository layer and RLS policies.

## Prohibited integration paths

- No direct ecosystem connection to the NOTES-MAKER production database.
- No bypass of user authentication, note ownership, RLS, or domain validation.
- No runtime worker filesystem access to the NOTES-MAKER source tree.
- No automatic source-code changes in response to task/model/worker failures.

## Test modes

- Contract tests use a fake application adapter and fake model providers.
- Backend tests can run with the ecosystem disabled or replaced by a deterministic fake.
- Real provider and end-to-end generation tests are opt-in and use a dedicated test note/user.


## Implemented API adapter

`NotesMakerAPIClient` uses the user's bearer token on each request and calls only authenticated REST endpoints. The backend does not expose a standalone `GET /notes/{id}` route: note metadata and hierarchy are read from the owned `GET /notes/{id}/structure` response, while topic details use `GET /notes/{id}/topics/{topic_id}`. The adapter submits a topic content revision with `expected_version` and the application's existing `assistant` change-source value. It never accesses SQLAlchemy, Supabase tables, or the database directly. A version conflict is surfaced to the caller rather than overwritten.


## Generation bridge status

The repository now includes `NotesMakerGenerationBridge`, which reads note metadata, syllabus structure, and topic context through the existing owned API routes, invokes an injected trusted task runner, and writes the generated content with the topic's previously observed `expected_version`. It never puts the user's bearer token in task input. The existing background generation job invokes this bridge when `AGENT_ECOSYSTEM_ENABLED=true`; the flag defaults to false, and the existing generator remains the default when disabled. The backend passes the current user token transiently and authenticates the private agent service with a separate service token. This path is covered by fake-API and authenticated end-to-end service tests; real provider and real deployment networking still require the staged runbook.
