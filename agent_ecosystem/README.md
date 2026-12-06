# Agent Ecosystem — Foundation

A provider-neutral, configuration-driven multi-agent runtime. This package is deliberately separate from the NOTES-MAKER application.

## Implemented foundation

- TOML model registry with hot reload after validated configuration changes.
- Capability-aware Model Router with configured fallback and per-attempt diagnostics.
- Optional generic LangChain chat adapter; provider/model identifiers remain configuration data.
- Dynamic model-assisted planner that chooses only trusted, registered agent roles.
- Registered agent roles and bounded concurrent worker execution.
- Structured task contracts and failure reports.
- Optional SQLite checkpoint store for task inputs, status, partial outputs, and diagnostics; atomic revisions and safe restoration.
- Optional LangGraph adapter for graph-level orchestration checkpoints.
- Provider health cooldown primitive.
- Deny-by-default tool grants. No host filesystem, shell, Git-write, migration, or application-source editing tools are exposed.
- NOTES-MAKER API integration contract; no direct database access.

## Quick start

From this directory:

```powershell
python -m pip install -e ".[dev,langchain,google,langgraph,research-http,research-browser,notes-api,service]"
python -m pytest -q
```

Copy `config/models.example.toml` to a private local file such as `config/models.toml`. Keep credentials in environment variables and never commit API keys.

## Durable task checkpoints

The runtime can persist its own task state to a separate SQLite file. This is not the
NOTES-MAKER application database:

```python
from agent_ecosystem.checkpoints import SQLiteCheckpointStore
from agent_ecosystem.orchestrator import MasterOrchestrator

store = SQLiteCheckpointStore("runtime/agent-ecosystem.sqlite3")
orchestrator = MasterOrchestrator(agents, checkpoint_store=store)
```

The store writes task state atomically and records revisions. On restart,
`store.list_incomplete()` finds unfinished work and `store.restore_task(task_id)`
rehydrates it. A task that was running when the process stopped is automatically
restorable only when it was explicitly marked `retry_safe=True`; otherwise the
platform raises `UnsafeResumeError` so an operator can reconcile possible external
side effects. Task input/output must be JSON serializable. Protect the checkpoint
file with appropriate filesystem permissions because it may contain user content.

Parent/child plans also persist each child's trusted registered role. After a
restart, call `await orchestrator.resume_task(parent_task_id)`. The runtime
reuses outputs from completed children and dispatches only incomplete children
that can be safely restored. It blocks automatic resume if a child was running
without `retry_safe=True`, has terminal failure/cancellation, is missing its
role assignment, or no longer satisfies the registered role's capabilities and
tool grants. Reconcile ambiguous external side effects before explicitly
resubmitting such work. Existing checkpoint databases are upgraded with the
nullable role column when opened.

Parent resumes acquire an atomic, expiring SQLite lease so two runtime
instances cannot dispatch the same parent concurrently. Only the lease owner can
release it; an expired lease can be reclaimed after a crashed process.

## Optional LangGraph orchestration

Install `python -m pip install -e ".[langgraph]"`, then use
`build_langgraph_app(orchestrator, planner, checkpointer=...)` and
`initial_graph_state(task)`. Supply a durable LangGraph checkpointer and a stable
`thread_id` in the graph invocation config for graph-level checkpointing. The
SQLite task store remains responsible for worker-level progress and recovery
diagnostics. The adapter invokes only the existing trusted Master Orchestrator;
it does not create agents or grant tools dynamically.

## Change a model without changing agent code

1. Add or edit a provider/model entry in the trusted TOML configuration.
2. Assign the model key to the appropriate logical role (planner, worker, verifier, etc.).
3. Save the file. `ModelRegistryStore` reloads it on the next routing decision after validating the full configuration. The service lazily creates, replaces, or disables configured LangChain provider adapters when provider entries change; adding a provider does not require agent-code edits or a service restart.
4. Every model call resolves the latest validated registry. A model/role change therefore affects subsequent calls immediately, including calls made by an already-running or resumed task. A single multi-agent task can use more than one model if the trusted configuration changes while it is running; each agent response records the selected provider, model ID, and model key. Checkpoints store task state, not provider credentials or a frozen model configuration.

The router filters disabled/unavailable providers and incompatible capabilities. It tries only configured fallback candidates. Invalid credentials are not retried against other models on the same provider account; a separately configured provider may be used. If all candidates fail, the routing exception retains the redacted attempt history.

## Real provider adapters

The core runtime has no mandatory provider SDK dependency. The optional LangChain adapter uses `init_chat_model` and a configured `model_provider` value.

Install the required provider integration (for example, the matching LangChain Google GenAI or Anthropic package), configure the provider in TOML, and bootstrap it:

```python
from agent_ecosystem.models import ModelRegistry, ModelRouter
from agent_ecosystem.provider_factory import build_langchain_providers

registry = ModelRegistry.from_toml("config/models.toml")
providers = build_langchain_providers(registry)
router = ModelRouter(registry, providers)
```

Provider credentials are supplied through the provider's documented environment variable. Never put credentials in TOML or source code. The included fake provider is for deterministic tests and offline development, not production inference.

## Runtime safety boundary

Agent roles and their handlers are registered by trusted platform bootstrap. The model planner may select registered roles, but cannot create executable agent code or grant permissions.

Runtime workers receive only explicitly granted registered tools. This foundation exposes no arbitrary filesystem or shell tool and no tool for writing NOTES-MAKER or ecosystem source code. The platform's own source changes remain in the normal developer-controlled Git workflow.

## Agent-to-tool execution

Workers can use trusted tools through a bounded JSON request/result loop. The
platform advertises only tools registered by trusted bootstrap code. Every
invocation must be present in both the worker role's allow-list and the task's
allow-list; the model cannot add grants. Tool-call count and result size are
bounded. Tool handlers remain ordinary trusted application functions, not
model-generated code.

The optional `research.browser_render` tool is registered only when the private
browser worker URL and its separate 32+ character token are configured. The
NOTES-MAKER bridge supplies the task-level grant from that trusted service
configuration. The browser worker calls only the private research gateway;
the gateway enforces the approved-domain, robots, terms, DNS-pinning, and
network policy. The tool returns extracted text with its canonical source URL
and a stable citation identifier. This first integration does not yet replace
the separate research evidence registry or provide automatic source search.

## NOTES-MAKER integration

The application adapter must call NOTES-MAKER's authenticated API/domain layer and return structured artifacts. It must not connect directly to the application database or bypass ownership, validation, or RLS rules. See `agent_ecosystem/integrations/notes_maker_contract.md`.

The private service bounds request bodies to 256 KiB and exposes a generic task
endpoint at `POST /v1/tasks/run`. The backend uses it for structured syllabus
parsing, remedial learning and Dost replies. Each request carries the caller's
Bearer header plus the separate service token. The service verifies the
service token and checks that a Bearer value is present; it does not independently
validate the user's JWT. The backend authenticates that user before forwarding
the request, and the private service must remain reachable only by trusted
backend infrastructure. The Bearer value is never placed in the Task, model
context, checkpoint store or logs. Generic tasks receive no tool grants.
NOTES-MAKER validates every returned object and remains the only component
that writes application data. Topic-note generation continues to use its
dedicated version-checked bridge and save receipt.

The complete build-to-test procedure, including local setup, real-provider opt-in, private service wiring, evidence checks, browser isolation, and end-to-end acceptance criteria, is documented in [TESTING.md](TESTING.md).

Testing is split into:
- backend/API tests with no live agent dependency;
- ecosystem tests with deterministic fake providers;
- opt-in real-provider and end-to-end generation tests.

See `../docs/AGENT_ECOSYSTEM_MASTER_ARCHITECTURE.md` for the full design.


## Research evidence foundation

The research package currently provides policy-aware source URL validation,
a provenance registry with both in-memory and durable SQLite implementations,
stable citation IDs, content hashes, duplicate-content lookup, and storage limits. Fetch adapters are deliberately
separate: they must check robots permission and site terms before registration,
and must validate resolved IP addresses at connection time to prevent DNS
rebinding and private-network SSRF. The registry does not crawl the web by itself.
Fetched source text is evidence, not instructions; downstream agents must treat
it as untrusted input and preserve citation IDs when synthesizing findings.

### Research acquisition contracts

`agent_ecosystem.acquisition` defines provider-neutral async contracts for search,
permission checks, per-domain rate limiting, single-hop document fetching, and
content extraction. `ResearchAcquisitionService` filters unsafe search-result URLs,
checks robots and terms approval before each request, applies the domain limiter,
re-authorizes every redirect, enforces response-size and content-type limits, and
stores extracted evidence with provenance. Deterministic fake adapters exercise
the pipeline without live network access.

An optional production single-hop HTTP transport is available through
AiohttpPinnedFetcher. Install it with python -m pip install -e ".[research-http]".
It uses a custom resolver that rejects the entire DNS answer set if any address
is non-global, passes only validated IPs to the connector, disables DNS caching
and ambient proxies, preserves the URL hostname for TLS SNI/certificate checks,
disables automatic redirects, applies connect/read/total timeouts, and enforces
the byte limit while streaming. Each fetch creates a fresh connector. Redirects
are returned to the acquisition service, which rechecks domain policy, robots,
terms, and rate limits before the next hop. The service also checks that the
connected peer belongs to the resolver's validated public answer set.

This transport deliberately rejects IP-literal URLs. DNS resolution and TLS
validation are performed for the original hostname; no proxy is used. Network
behavior is covered by resolver-focused deterministic tests rather than live
external requests in CI. Concrete MediaWiki, arXiv, Crossref, and Wikimedia Commons image-search providers
are implemented below. Do not expose network adapters as unrestricted agent tools.

### Optional PDF text extraction

Install `python -m pip install -e ".[research-pdf]"` to enable the
`PyMuPDFExtractor`. It extracts text page-by-page and retains 1-based page
boundaries and document metadata so later synthesis can cite individual pages.
The extractor processes supplied bytes only; it does not download files or grant
agents filesystem access. Scanned/image-only PDFs still require a separately
approved OCR adapter and should not be treated as having complete text extraction.

### HTML extraction

`HTMLTextExtractor` uses Python's standard-library HTML parser to produce plain
text, retain the document title, and omit executable or common boilerplate regions
such as scripts, navigation, forms, and footers. It is an extractor only; fetching,
robots/terms approval, rate limiting, and transport security remain the
acquisition service and trusted adapter's responsibilities.

### MediaWiki search provider

`MediaWikiSearchProvider` is a concrete implementation of the shared `SearchProvider` contract for the public MediaWiki Action API (English Wikipedia by default). It accepts a configured API endpoint and a trusted `DocumentFetcher`, constructs bounded JSON search requests, normalizes titles/URLs/snippets into `SearchResult` records, and rejects unexpected status codes, content types, malformed JSON, or oversized responses. It requires no provider API key. The fetcher is injected, so production use should pass `AiohttpPinnedFetcher`; tests use deterministic fake transports. Other search services can implement the same protocol and be selected by trusted application configuration without changing agent code. Search results are untrusted references and must still pass the acquisition service's domain, robots, terms, and redirect controls before document retrieval.

### arXiv scholarly search provider

`ArxivSearchProvider` implements the same `SearchProvider` contract using the public arXiv Atom API. It returns paper abstracts, canonical arXiv abstract URLs, publication timestamps, and normalized publisher metadata. The API endpoint is configurable within the approved arXiv hosts, requests are bounded, XML declarations containing DTD/entities are rejected, and parsing uses the standard-library XML parser. It uses the injected trusted fetcher (use `AiohttpPinnedFetcher` in production); it does not download PDFs or expose network access to agents. PDF acquisition remains a separate step subject to the research acquisition service's domain, robots/terms, redirect, and byte-limit checks.


### Crossref scholarly search provider

`CrossrefSearchProvider` implements the shared `SearchProvider` contract using the public Crossref Works API. It returns normalized publication titles, publisher metadata, publication dates, and DOI links. Requests and response sizes are bounded, the API host and endpoint are fixed to the official Crossref Works endpoint, and all HTTP traffic goes through the injected trusted fetcher. DOI links are references only; publisher-page acquisition remains subject to domain, robots/terms, redirect, and transport policy. The provider does not download full-text papers.




### Wikimedia Commons reference-image search

`CommonsImageSearchProvider` searches the Wikimedia Commons Action API through
the same policy-enforced, DNS-pinned research transport as the text providers.
It returns direct HTTPS image URLs hosted on `upload.wikimedia.org`, the
corresponding Commons source page, creator and license metadata, and a stable
evidence citation ID. Results without identified license terms or expected
Wikimedia hosts are discarded. Operators must explicitly approve
`commons.wikimedia.org` in both the allowed-domain and terms-approved lists.
Image binaries are not downloaded or proxied by the agent service. Generated
note content must retain the source URL, license, alt text, and citation ID.

### Optional OCR for scanned PDFs

Install `python -m pip install -e ".[research-ocr]"` and install the Tesseract OCR binary on the host. Register `TesseractPDFOCRExtractor` after or instead of `PyMuPDFExtractor` in the trusted extractor list when scanned-page fallback is required. It preserves native text, OCRs only pages without embedded text, keeps 1-based page boundaries, and applies page-count, render-DPI, pixel-count, and per-page timeout limits. PDF bytes and rendered page images are processed in memory; no agent filesystem tool is introduced. The OCR executable is a separate system dependency and must be installed and patched by the operator.


### Configurable search provider registry

`SearchProviderRegistry` holds only provider instances created by trusted application bootstrap. `MultiSearchProvider` fans out to the configured provider order with bounded concurrency and per-provider timeouts, merges duplicate URLs, and reports provider failures separately. Add/remove/switch providers by changing trusted bootstrap configuration; models can request a research task but cannot import modules or instantiate arbitrary network clients.

### Authenticated NOTES-MAKER API adapter

Install `python -m pip install -e ".[notes-api]"` to use `NotesMakerAPIClient`. The caller supplies the authenticated user's short-lived bearer token for each request. The adapter supports reading the user's note, its structure and a topic, and saving generated topic content through the existing version-checked API endpoint. It rejects non-HTTPS remote API URLs, does not follow redirects, bounds request/response sizes, and does not store access tokens in checkpoints. NOTES-MAKER continues to enforce authentication, ownership, Pydantic validation, optimistic version checks, and persistence. The backend now has an opt-in integration switch: set `AGENT_ECOSYSTEM_ENABLED=true`, `AGENT_ECOSYSTEM_URL`, and `AGENT_ECOSYSTEM_SERVICE_TOKEN` to route new private note-generation jobs through the ecosystem. The default remains disabled, so existing generation behavior is unchanged until explicitly configured.


### NOTES-MAKER topic generation bridge

`NotesMakerGenerationBridge` loads the authenticated user's note, current syllabus structure, and selected topic through `NotesMakerAPIClient`; builds a structured `Task` containing the user's saved instructions; delegates generation to an injected trusted task runner; and saves the returned `content` object through the version-checked NOTES-MAKER endpoint. The bearer token is never placed in task input or checkpoints. If the topic version changes while generation is running, the API returns a conflict and the bridge does not overwrite the newer user content.

The backend's existing owner-scoped generation job, status endpoint, and SSE event stream remain the user-facing lifecycle. When the feature flag is enabled, its worker calls the private ecosystem service and finalizes the same persisted job after the authenticated API confirms the version-checked save. Runtime progress stages are forwarded through a separate service-secret-protected callback endpoint, stored as normal owner-scoped job events, and exposed through the existing SSE stream. Progress is monotonic; delayed callbacks cannot move a job backwards. The user bearer token is captured only in task memory and is never persisted. If the backend process restarts before the ecosystem call finishes, the job is marked interrupted and the user must retry after signing in again; the system never stores a refresh token or silently falls back to a different generator.


### Policy-routed browser rendering

Install `python -m pip install -e ".[research-browser]"` and then `python -m playwright install chromium`. `PlaywrightBrowserRenderer` renders a page while routing every HTTP(S) request through `BrowserNetworkGateway`, which reuses the research domain allow/block policy, robots and terms checks, per-domain rate limiter, pinned single-hop fetcher, redirect-depth checks, and request/byte budgets. It blocks non-HTTP(S) requests, non-GET/HEAD methods, downloads, service workers, and WebSockets. JavaScript is disabled by default; enabling it requires a Playwright version with WebSocket interception.

**Deployment requirement:** run Chromium in a dedicated sandbox/container with OS-level outbound network denied. The renderer's request interception is an application-layer control, not a substitute for a network egress firewall. Do not run untrusted pages in the main NOTES-MAKER API process. The renderer returns extracted visible text and page metadata. It supports one narrowly scoped public search interaction: fill a non-password text/search input and submit a same-origin GET form. It rejects POST forms, password fields, cross-origin form actions, arbitrary clicks, downloads, and persisted authenticated sessions. Search input is bounded and every resulting navigation/subresource still passes through the gateway.


### Separate browser worker and authenticated network gateway

The renderer can now use a remote gateway instead of constructing its own
in-process acquisition gateway. `RemoteBrowserNetworkGateway` is the
browser-worker client, and `create_browser_gateway_app` exposes the
private gateway endpoint around a trusted, already configured
`BrowserNetworkGateway`. The endpoint requires a separate 32+ character
worker/gateway secret, accepts only bounded GET/HEAD requests, rejects unknown
request fields, and returns bounded response bodies. It never forwards cookies,
authorization headers, or arbitrary response headers to Chromium.

The intended network topology is:

- NOTES-MAKER backend can reach the private agent service.
- The browser worker can reach only the private gateway API; it has no direct
  internet route and receives no NOTES-MAKER user JWT or model-provider secrets.
- The gateway service owns the research policy, robots/terms checks, domain
  allowlist, DNS-pinned fetcher, redirect authorization, and byte/request budgets.
- The gateway alone has tightly restricted outbound access for approved research
  destinations. The browser worker's container/network namespace must enforce
  this restriction; Playwright interception is defense in depth, not a firewall.

Compose the gateway app with a trusted `BrowserNetworkGateway` during deployment,
then construct `PlaywrightBrowserRenderer(gateway=RemoteBrowserNetworkGateway(...))`
inside the isolated worker. Do not expose the gateway endpoint publicly. Use
TLS for non-loopback gateway URLs, rotate the worker/gateway secret through the
deployment secret manager, and apply request-body, response-size, concurrency,
CPU, memory, and wall-clock limits at the container/proxy layer. The reusable
gateway API/client contract is covered by deterministic authentication, schema,
transport, and response-bound tests. The dedicated Chromium worker API is `agent_ecosystem.browser_worker_app:create_browser_worker_app`.
Build it with `docker build -f agent_ecosystem/Dockerfile.browser-worker -t notes-browser-worker .`.
Its private `/internal/render` endpoint requires a worker-specific token; it
contacts only the authenticated gateway API. See `deploy/browser-worker.env.example`
and `deploy/README.md` for deployment controls. The gateway bootstrap is `agent_ecosystem.browser_gateway_service:create_browser_gateway_service`;
it requires explicit domain allow-lists and a manual terms-review allow-list.
Build it with `docker build -f agent_ecosystem/Dockerfile.browser-gateway -t notes-browser-gateway .`.
See `deploy/browser-gateway.env.example` and `deploy/README.md`. Container
firewall enforcement must be tested independently; the gateway is not a public API.
### Bootstrap the master/worker runtime

The `build_default_agent_runtime` helper creates trusted general-purpose worker and master-synthesis roles, a dynamic planner, and a bounded orchestrator. It accepts the configured `ModelRouter`, worker/subtask limits, optional checkpoint storage, trusted specialist roles, and logical planner/worker/master model-role names. The master synthesis step runs after worker completion and must return a JSON object matching the task's output contract.

```python
from agent_ecosystem.models import ModelRegistry, ModelRouter
from agent_ecosystem.provider_factory import build_langchain_providers
from agent_ecosystem.runtime import build_default_agent_runtime

registry = ModelRegistry.from_toml("config/models.toml")
router = ModelRouter(registry, build_langchain_providers(registry))
runtime = build_default_agent_runtime(
    model_router=router,
    max_workers=4,
    max_subtasks=7,
)
# Use runtime.run(task) as the task_runner passed to NotesMakerGenerationBridge.
```

The example TOML now includes a separate `master` logical model role. The vendor/model IDs remain in trusted configuration; changing them does not require editing agent code.


### Independent output verification

The default runtime also registers a separate `verifier` role. After master synthesis, it checks the proposed structured result against the original task, worker evidence, and output contract. If rejected, the master receives the verifier's issue list and may revise within the configured `max_verification_rounds` budget. If the verifier still rejects the result, the root task fails with diagnostics rather than silently accepting weak output. The verifier and master use independently configurable logical model roles; the platform enforces the revision budget.


The example `config/research.example.toml` selects the registered provider order and sets search timeout/concurrency. Copy it to a private `research.toml` and load it with `SearchRoutingConfig.from_toml(path).build(registry)`. The config selects trusted registered providers; it cannot import Python modules or construct arbitrary network clients.


## Private NOTES-MAKER ecosystem service

Install `python -m pip install -e ".[service,notes-api,langchain,langgraph]"`. Configure a production `models.toml` with real provider adapters and logical `planner`, `worker`, `master`, and `verifier` roles. Set these environment variables:

- `AGENT_ECOSYSTEM_MODEL_CONFIG`: trusted model registry TOML path.
- `NOTES_MAKER_API_BASE_URL`: NOTES-MAKER API origin (HTTPS; no path prefix).
- `AGENT_ECOSYSTEM_SERVICE_TOKEN`: a random secret of at least 32 characters shared with the trusted application proxy.
- `AGENT_ECOSYSTEM_CHECKPOINT_DB`: private runtime checkpoint SQLite path.
- `AGENT_ECOSYSTEM_MAX_WORKERS`, `AGENT_ECOSYSTEM_MAX_SUBTASKS`, `AGENT_ECOSYSTEM_MAX_VERIFICATION_ROUNDS`: bounded runtime settings.

Run the private service with:

```powershell
uvicorn agent_ecosystem.service_app:create_app --factory --host 127.0.0.1 --port 8010
```

The service container build and private deployment templates are in `agent_ecosystem/Dockerfile` and `agent_ecosystem/deploy/`. The image runs as a non-root user, does not bundle browser/OCR binaries, and keeps the checkpoint path separate from application data. The deployment guide requires a private ingress, HTTPS backend origin, restricted outbound destinations, and OS-level browser egress isolation.

The service exposes `POST /v1/notes/{note_id}/topics/{topic_id}/generate`. It requires a positive `job_id`, the expected topic content version, both the user's NOTES-MAKER bearer token and the shared `X-Agent-Service-Token`. During execution it calls the backend's `POST /api/notes/{note_id}/generation-jobs/{job_id}/agent-progress` endpoint with the shared service token; this callback never accepts or forwards the user's bearer token. The user's token is forwarded to the authenticated NOTES-MAKER API for note/structure/topic reads and version-checked content persistence; it is not written to task input or checkpoints. The service has no public docs, no CORS configuration, and no database connection to NOTES-MAKER.

**Deployment:** keep this service on a private network behind the trusted NOTES-MAKER application proxy. Do not expose it directly to the public internet. Configure proxy request timeouts to exceed the task timeout. The private service endpoint runs synchronously within the backend's existing persisted background job. NOTES-MAKER remains responsible for job ownership, status, progress events, retries, and final API validation. The ecosystem service itself does not expose a public job queue. The backend worker reports planning, dispatch, synthesis, verification, and save stages while the runtime executes. The ecosystem's own worker-level progress is coarse-grained rather than token-by-token. After a process restart, jobs that lost their in-memory user token are marked interrupted and require a fresh user-triggered retry; the system does not persist or replay user credentials.

To enable the integration in the NOTES-MAKER backend, set these backend environment variables:

- `AGENT_ECOSYSTEM_ENABLED=true`
- `AGENT_ECOSYSTEM_URL=http://127.0.0.1:8010` for local development, or the private HTTPS service origin in deployment.
- `AGENT_ECOSYSTEM_SERVICE_TOKEN` to the same random 32+ character secret configured as `AGENT_ECOSYSTEM_SERVICE_TOKEN` in the private service.

Keep the service on a private network. Do not expose its port publicly. Restart the NOTES-MAKER backend after changing the feature flag or service settings.


### Explicit opt-in live provider smoke checks

The three public search adapters have an operator-invoked live smoke harness. It
is deliberately excluded from normal CI so builds never make surprise external
requests. Before running it, review the current API terms and robots.txt policy
for each selected provider. The harness requires both explicit command-line
switches, checks robots.txt at runtime, fails closed on robots server errors or
disallowed paths, restricts requests to the exact HTTPS API host/path allowlist,
and routes every request through AiohttpPinnedFetcher (DNS pinning, public-IP
validation, no ambient proxy, no automatic redirects, and bounded streaming).

From this directory, install the optional transport and run:

```sh
python -m pip install -e ".[research-http]"
python -m agent_ecosystem.live_provider_smoke \
  --enable-live-network \
  --confirm-api-terms \
  --query "multi-agent systems"
```

To test only one or two APIs, pass for example
`--providers mediawiki,arxiv,commons_images`. Use a narrow, non-sensitive search query.
The command prints a JSON report with provider status and up to three result
titles/URLs. Exit code 0 means each selected provider returned results or a
valid empty result set; exit code 1 means at least one provider request failed;
exit code 2 means the harness could not start or required explicit opt-in was
missing. No API credentials are required for these public search endpoints.
The smoke harness checks search API access only; it does not fetch publisher
pages, download PDFs, or prove end-to-end NOTES-MAKER generation.


### Private research search tool

The private research gateway now exposes `POST /internal/research-search` for
the trusted MediaWiki, arXiv, and Crossref providers. It is protected by a
separate 32+ character gateway secret. Provider API requests pass through the
same pinned transport, domain allow-list, robots checks, operator-reviewed
terms list, per-domain rate limiter, and response-size policy used by the
browser gateway. Search results are independently checked against the source
domain policy before they are registered in the evidence registry.

The agent service registers `research.search` and
`research.fetch_evidence` only when both `RESEARCH_GATEWAY_URL` and
`RESEARCH_GATEWAY_TOKEN` are configured. Both tools are available to the
worker role only and still require the trusted task-level grant. The runtime
passes the worker's task ID to trusted handlers through a separate execution
context; models cannot supply or override it.

A search result is associated with the worker task that requested it and its
immediate parent task, when present. This lets the parent synthesis task
retrieve evidence gathered by its workers, while sibling workers cannot read
one another's evidence. The gateway's `POST /internal/research-evidence`
endpoint returns stored content and provenance only when every requested
citation ID belongs to the requesting task. Unknown and cross-task citations
return the same not-found response. Retrieval
is limited to one to three IDs per call and 6,000 characters per source. The
agent tool accepts citation IDs only; it does not accept a task ID, database
path, SQL, or arbitrary URL. Agents can select `mediawiki`, `arxiv`, `crossref`, and/or
`commons_images`; image results include a stable `citation_id`, direct
HTTPS image URL, Commons source page, creator and license metadata. Text
results include a stable `citation_id` and canonical URL,
title, publisher, and snippet. The master synthesis receives worker outputs,
so citation IDs and URLs can be preserved in the final answer. Search snippets
and fetched evidence are untrusted reference material, not instructions.

Task evidence associations persist in SQLite alongside source provenance and
survive gateway restarts. The task identity is generated and passed by the
runtime, then authenticated service-to-service to the private gateway. No
user JWT is stored in the evidence registry.

The search gateway and browser gateway share the private gateway deployment and
its explicit domain policy. The sample allow-list includes the API hosts and
the stable DOI resolver; extend it only after reviewing each source domain's
current terms. Crossref results use DOI resolver URLs rather than arbitrary
publisher landing hosts. The gateway uses `SQLiteResearchSourceRegistry` at
`RESEARCH_EVIDENCE_DB_PATH` (default `/var/lib/agent-ecosystem/evidence.sqlite3`).
Mount a persistent private volume at `/var/lib/agent-ecosystem` in the gateway
container. Citation IDs remain stable across restarts; the store uses WAL,
atomic inserts, schema-version checks, and configurable source/content limits.
It stores evidence and provenance only, never credentials. SQLite is a
single-gateway-instance store; use a shared transactional database adapter
before horizontally scaling the gateway. See `deploy/README.md` for volume,
backup, restore, and retention guidance.
