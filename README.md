# NOTES-MAKER

**A subject-independent AI study-notes platform powered by a structured-notes backend and a reusable multi-agent runtime.**

NOTES-MAKER is being developed as a subject-independent AI study-notes platform. Its private backend supports separate subject notes, syllabus parsing into units and nested topics, versioned topic notes and quizzes, remedial explanations for weak areas, learning progress, and note-scoped Dost conversations.

The application is designed so that the AI can help create and explain learning content without owning the learner's data or bypassing application rules.

## How the system fits together

```text
Learner / Frontend
        |
        v
NOTES-MAKER Backend (FastAPI)
  - Authentication and ownership
  - Syllabus and topic hierarchy
  - Content contracts and validation
  - Quiz answer-key separation
  - Versioning, progress and chat history
  - Database writes and row-level security
        |
        | private authenticated service API
        v
Agent Ecosystem
  - Model registry and provider routing
  - Planner, master orchestrator and trusted workers
  - Structured generation and verification
  - Bounded tools, retries and checkpoints
        |
        v
Structured result returned to backend
        |
        v
Backend validates and saves the result
```

**Ownership boundary:** the backend is the source of truth for users, notes, topics, content versions, quiz keys, progress, and chat history. Agent Ecosystem does not connect directly to the application database. It returns task results to the backend, which validates and persists them.

When `AGENT_ECOSYSTEM_ENABLED=true`, the private structured-notes workflow delegates:
- syllabus parsing;
- topic-note and quiz generation;
- remedial material generation, blind answer checking and review;
- private Dost chat replies.

The backend remains responsible for authentication, note/topic ownership, version checks, answer-key separation, validation and saving. Topic generation uses the dedicated version-checked bridge; the other private AI tasks use the bounded generic task endpoint. With the feature flag disabled, the backend's configured provider remains the compatibility path.

## Backend capabilities

- **Independent subject notes:** each note has its own syllabus, hierarchy, instructions, content and learning history.
- **Structured syllabus parsing:** preserves units, nested topics, ordering and repeated entries.
- **Versioned topic content:** edits and regenerations create revisions rather than silently overwriting history.
- **Notes and quizzes:** generated content is checked against application schemas and quality rules before it is saved.
- **Learning feedback:** quiz attempts inform topic performance and targeted remedial material.
- **Dost:** a read-only study companion that uses the selected note's approved context and conversation history.
- **Visual learning:** supports safe static SVG, animated SVG with reduced-motion fallback, and attributed reference images with source and license metadata.
- **Reusable agent runtime:** provider-neutral model routing, trusted role registration, bounded orchestration, verification, checkpoints and restricted tools.

## Repository layout

| Path | Purpose |
| --- | --- |
| `backend/` | FastAPI application, authentication, domain rules, database access, schemas, migrations and API tests |
| `agent_ecosystem/` | Provider-neutral multi-agent runtime, private service, research components, deployment files and ecosystem tests |
| `docs/` | System architecture, API/domain contracts and design documentation |
| `.github/workflows/` | Backend and Agent Ecosystem CI workflows |

See the component guides for implementation details:
- [Backend setup, API and migration guide](backend/README.md)
- [Agent Ecosystem architecture and setup](agent_ecosystem/README.md)
- [Agent Ecosystem testing and end-to-end runbook](agent_ecosystem/TESTING.md)
- [Private service deployment and network boundaries](agent_ecosystem/deploy/README.md)
- [Master architecture](docs/AGENT_ECOSYSTEM_MASTER_ARCHITECTURE.md)

## Local development

### 1. Start the backend

Use Python 3.11 or newer.

```bash
cd backend
python -m venv .venv
```

Activate the environment, then install dependencies and create your local environment file:

```bash
# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate

python -m pip install -r requirements.txt
cp .env.example .env
```

On Windows, copy the example file with `Copy-Item .env.example .env` if preferred. Review `.env`, then start the API:

```bash
uvicorn app.main:app --reload
```

The local backend listens at `http://127.0.0.1:8000`. Its interactive API documentation is at `http://127.0.0.1:8000/docs`. The local SQLite database is created on first start. It starts empty unless the explicit legacy seed option is enabled.

### 2. Run backend tests

From the `backend/` directory with its development dependencies installed:

```bash
python -m pytest -q
```

### 3. Configure Agent Ecosystem (optional)

Agent Ecosystem is a separate private service. Follow [its setup guide](agent_ecosystem/README.md) and [the end-to-end testing runbook](agent_ecosystem/TESTING.md) to install the provider integrations, configure the model registry and start the service.

Before enabling the integration, configure both services with:
- the backend's `AGENT_ECOSYSTEM_URL` pointing to the private Agent Ecosystem API;
- the same independently generated `AGENT_ECOSYSTEM_SERVICE_TOKEN` on both services (at least 32 characters);
- provider credentials in the Agent Ecosystem service's secret environment;
- a private checkpoint volume for the Agent Ecosystem service.

Then set `AGENT_ECOSYSTEM_ENABLED=true` in the backend environment and restart the backend. Keep the flag `false` until the private service is reachable and the authenticated end-to-end checks in the runbook pass. For local development, the service commonly listens on `127.0.0.1:8010`; do not expose it to the public internet.

Do not reuse a Supabase key or a user's access token as the service token. The user's bearer token is forwarded transiently for the private task boundary and is not stored in task input or checkpoints.

## Database and production safety

For Supabase PostgreSQL, apply the backend migrations in numerical order as documented in [backend/README.md](backend/README.md). Back up the database and prepare a migration window before applying migrations to a production project. Do not use development table-creation shortcuts as a substitute for production migrations.

The private application database and the Agent Ecosystem checkpoint database are separate stores with separate purposes. Do not point the ecosystem checkpoint store at the application database.

## Configuration and secrets

- Copy the relevant `.env.example` files into private local/deployment environments.
- Never commit API keys, JWTs, service tokens, Supabase credentials or populated environment files.
- Keep the Agent Ecosystem service, browser worker and research gateway on private networks with distinct credentials.
- Review the deployment guide and actual network/firewall policy before enabling optional browser or research infrastructure.

## Project status and verification

Automated CI covers backend tests, PostgreSQL migration/RLS checks, Agent Ecosystem tests and container builds. These checks use deterministic test providers where appropriate; they do not prove that a deployment's real provider credentials, private networking, Supabase configuration or live end-to-end generation are correct. Use the opt-in checks in [agent_ecosystem/TESTING.md](agent_ecosystem/TESTING.md) before enabling the integration in a live environment.

The current frontend still targets the legacy demo endpoints; it is not yet wired to the private subject-note APIs described above. Frontend integration and browser-level verification remain separate work. The deployment environment must also be verified separately; a passing backend CI run is not a production deployment approval.
