# Agent Ecosystem — Build and Testing Runbook

This runbook is the hand-off point between implementation and controlled testing. It separates offline automated checks from tests that contact external providers or write real NOTES-MAKER content.

## 1. What CI does and does not validate

The repository has separate GitHub Actions workflows for backend and Agent Ecosystem changes. Check the current pull-request Checks tab for the status of the exact head commit; do not infer that a newer commit is green from an earlier run.

The backend workflow runs the backend suite, compiles the application, exercises PostgreSQL migrations and quiz-key backfill, and verifies that the authenticated RLS context is restored after commits. The Agent Ecosystem workflow runs deterministic ecosystem tests and builds the private service, isolated Chromium worker, and research gateway containers.

These checks validate deterministic behavior and container builds. They do **not** prove that live provider credentials, deployment networking, browser egress isolation, Supabase project configuration, or a real authenticated NOTES-MAKER generation request are configured correctly.

## 2. Offline test suite

Use Python 3.11 or newer. From the repository root:

```powershell
cd agent_ecosystem
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,langchain,google,langgraph,research-http,research-browser,notes-api,service]"
python -m pytest -q
```

The ecosystem suite must run without model API keys or live network access. It uses fake providers and test transports.

Run the backend suite independently from the backend project directory, using its normal development setup:

```powershell
cd ..\backend
python -m pytest -q
```

The backend suite must pass with the ecosystem feature flag disabled. This verifies that the existing notes generator and backend behavior do not depend on the agent service.

## 3. Configure a real model without changing agent code

Copy `config/models.example.toml` to a private `config/models.toml`. Configure a provider adapter and model ID in TOML; do not hardcode a vendor model ID in Python.

For example, the sample file documents the Google GenAI LangChain adapter. Install the generic adapter and the selected provider integration separately:

```powershell
python -m pip install -e ".[langchain]"
python -m pip install langchain-google-genai
$env:GOOGLE_API_KEY = "<your-provider-key>"
```

The generic `langchain` extra provides the `init_chat_model` entry point used by the adapter; the provider package supplies the selected vendor integration. Install the corresponding integration package instead when using a different provider.

Configure the provider and logical `planner`, `worker`, `master`, and `verifier` roles in TOML. Keep the key in the process environment or secret manager, never in TOML, source code, task input, or checkpoints.

The fake provider is suitable for deterministic tests only. A real-provider test should use a low-cost model, a small task, bounded worker count, and a strict spending limit.

Before connecting the model to NOTES-MAKER, validate one configured logical role with the explicit one-request smoke harness:

```powershell
python -m agent_ecosystem.model_provider_smoke --config config/models.toml --role worker --confirm-provider-call
```

This sends one short prompt, uses the model selected by the configured role and router, caps output tokens, and prints the selected provider/model plus a short response preview. It requires explicit confirmation because the call may incur charges. It does not modify model configuration or application code.

## 4. Read-only NOTES-MAKER API preflight

Before starting the agent service, verify that the authenticated API can read a disposable test note and one of its topics. This command performs only GET requests; it never writes or changes note content.

```powershell
$env:NOTES_MAKER_API_BASE_URL = "http://127.0.0.1:8000"
$env:NOTES_MAKER_USER_TOKEN = "<short-lived-user-access-token>"
python -m agent_ecosystem.notes_maker_api_smoke --note-id 1 --topic-id 2
```

Replace the IDs with a note and topic owned by the test account. A passing result reports the topic's current content version. The token is read from the process environment and is not printed or persisted. Unset it after the preflight.

## 5. Local NOTES-MAKER backend and private agent service

Start the NOTES-MAKER backend with its normal local development configuration and confirm its health and authenticated API endpoints work first. Do not enable the agent feature flag yet.

Configure the private agent service from `deploy/agent-ecosystem.env.example`. At minimum, set:

- `AGENT_ECOSYSTEM_MODEL_CONFIG`: absolute path to the private model TOML.
- `NOTES_MAKER_API_BASE_URL`: backend API origin. For local development, use the loopback origin accepted by the API client's development policy.
- `AGENT_ECOSYSTEM_SERVICE_TOKEN`: random secret of at least 32 characters, matching the backend's service-token setting.
- `AGENT_ECOSYSTEM_CHECKPOINT_DB`: absolute path on a persistent private volume.
- Model-provider credentials in environment variables only.

Run the service from the repository root:

```powershell
python -m pip install -e ".[service,notes-api,langchain]"
uvicorn agent_ecosystem.service_app:create_app --factory --host 127.0.0.1 --port 8010
```

The service is private infrastructure. Do not expose port 8010 publicly. The request requires both the authenticated user's NOTES-MAKER bearer token and the separate service token. The bearer token is forwarded transiently to the backend API; it must never be persisted.

Before enabling the feature flag, verify all of the following:

1. The backend can call the private service over its configured private origin.
2. Both sides use the same service secret, and the secret is at least 32 characters.
3. The agent service can call the backend API with the caller's user token.
4. The user owns the target note and topic.
5. The topic's content version is read before generation and checked again at save.
6. A stale version returns a conflict rather than overwriting newer user edits.
7. A failed generation leaves the existing topic content intact.
8. Progress callbacks use the separate service secret and cannot regress progress.

Only after these checks should `AGENT_ECOSYSTEM_ENABLED=true` be enabled for a local test user.

## 6. Research gateway and evidence tests

The research gateway is a separate private service. Configure `deploy/browser-gateway.env.example`, including an absolute persistent evidence database path and a private persistent volume.

The agent service's `RESEARCH_GATEWAY_URL` and `RESEARCH_GATEWAY_TOKEN` must match the gateway's `BROWSER_GATEWAY_TOKEN`. Use a distinct random secret of at least 32 characters. Do not reuse the NOTES-MAKER service token or browser-worker token.

The automated suite covers search routing, evidence persistence, citation retrieval, parent/master access, sibling isolation, and restart behavior. Before enabling live search, manually review current terms for every approved domain and update the operator-maintained terms allow-list. The sample allow-list is not a legal determination.

An explicit live-provider smoke test is available:

```powershell
python -m pip install -e ".[research-http]"
python -m agent_ecosystem.live_provider_smoke --enable-live-network --confirm-api-terms --query "multi-agent systems"
```

This command performs real outbound requests. Run it only after reviewing the current API terms and robots policy for each selected provider. It is not part of ordinary CI.

## 7. Browser worker isolation test

Do not enable `research.browser_render` until the browser worker and research gateway are deployed separately.

Required network behavior:

- Browser worker can reach the private gateway API.
- Browser worker cannot resolve or connect directly to public internet destinations.
- Gateway can reach only the explicitly approved research destinations and DNS resolver.
- Browser worker has no NOTES-MAKER JWT, model-provider credential, checkpoint database, or evidence database mounted.
- TLS is enforced between separately deployed worker and gateway services.

Verify the negative direct-network test from inside the actual deployed worker container. A successful image build or Playwright request-interception test is not proof of OS-level egress isolation.

The repository includes a preflight for this exact check. Run it inside the worker container after deployment, with `BROWSER_GATEWAY_URL` set to the private gateway origin:

```sh
python -m agent_ecosystem.browser_worker_isolation_smoke
```

It must report the private gateway as reachable while public DNS resolution and direct TCP egress to a public address both fail. A failed check means the worker network policy is not ready; do not enable browser rendering. This is a deployment test, not a CI substitute, because the CI runner does not share the worker's production network boundary.

## 8. End-to-end generation acceptance test

Use a disposable test note/topic owned by a test account. Start with a short topic and a low-cost real model. Record the starting content version.

The end-to-end test is accepted only when all of these are observed:

1. The backend authenticates the user and confirms note/topic ownership.
2. The existing background job enters the agent generation path only when the feature flag is enabled.
3. The planner produces a valid structured plan within configured subtask and worker limits.
4. Workers receive only their assigned tasks and trusted tool grants.
5. Research search results have stable citation IDs and are associated with the worker task and parent task.
6. Workers can retrieve their own evidence; the master can retrieve evidence associated with its root task; sibling workers cannot retrieve one another's evidence.
7. The master synthesizes worker outputs and the independent verifier checks the result.
8. Invalid or rejected output is not saved.
9. Valid output is saved through the authenticated NOTES-MAKER API using the expected content version.
10. The saved revision is visible through the normal NOTES-MAKER read API and UI.
11. A simulated worker/provider failure follows the configured recovery path without changing application source code.
12. A stale content version does not overwrite user edits.
13. Service restart behavior is safe: credentials are not replayed or restored from checkpoints, and interrupted jobs require a fresh user-triggered retry.

Run this test first in local development, then in a staging deployment with production-like network and secret handling. Do not use a real user's study notes as the first write test.

## 9. Release gate

The ecosystem is ready for broader testing when:

- Offline ecosystem and backend suites are green.
- All three container images build.
- A real provider can complete a small bounded task.
- The authenticated NOTES-MAKER generation path can save a disposable topic revision.
- Evidence scope and restart tests pass.
- Browser egress isolation is proven before browser rendering is enabled.
- Recovery, stale-version handling, and failure behavior are observed and recorded.

Keep PR #11 open and unmerged until the owner has reviewed the final diff and explicitly authorizes merging.
