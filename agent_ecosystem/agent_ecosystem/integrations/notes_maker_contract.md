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

`NotesMakerAPIClient` uses the user's bearer token on each request and calls only authenticated REST endpoints. The adapter can read the note, note structure, topic, and submit a topic content revision with `expected_version` and the application's existing `assistant` change-source value. It never accesses SQLAlchemy, Supabase tables, or the database directly. A version conflict is surfaced to the caller rather than overwritten. The application-side generation service remains unchanged until a separate integration change wires the ecosystem into its job lifecycle.


## Generation bridge status

The repository now includes `NotesMakerGenerationBridge`, which reads note/structure/topic context through the API, invokes an injected trusted task runner, and writes the generated content with the topic's previously observed `expected_version`. It never puts the user's bearer token in task input. This bridge is covered by fake-API tests. The FastAPI application's existing background generation worker has not yet been switched to this bridge; that requires a separately tested application-side feature-flagged integration.
