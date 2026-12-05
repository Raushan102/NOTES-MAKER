# General-Purpose Multi-Agent Ecosystem — Master Architecture

**Status:** Architecture baseline  
**Host application:** NOTES-MAKER (first integration)  
**Implementation principle:** Model-independent, provider-independent, capability-driven, policy-enforced  
**Branch baseline:** NOTES-MAKER PR #10 head at the time this document was created

## 1. Vision

Build a reusable multi-agent execution platform that can understand and complete complex tasks across domains. NOTES-MAKER is the first application integrated with the platform; it is not the platform's architectural limit.

The platform must support education, research, document processing, data analysis, visual reasoning, verification, and other future departments without requiring a new orchestration architecture for each domain.

The system is adaptive at runtime: models recommend plans, agent assignments, worker counts, tools, and recovery strategies. Deterministic platform services enforce permissions, budgets, concurrency, schemas, persistence, and isolation.

## 2. Non-negotiable boundaries

### 2.1 Runtime models do not modify host application source code

This is a hard security boundary, not a prompt instruction.

Runtime models and ordinary agents may:
- select registered agents and worker instances;
- create task plans and subtask assignments;
- select configured models and approved tools;
- revise prompts and task execution strategies;
- retry, replace workers, reassign work, replan, and resume;
- produce user-requested code as an output artifact when the task calls for code.

Runtime models and ordinary agents may not:
- write, patch, delete, or execute changes against the ecosystem or NOTES-MAKER source tree;
- modify backend/frontend source, application configuration, migrations, deployment files, or tests;
- grant themselves filesystem, shell, Git, database-admin, or deployment permissions;
- change the platform's own policies or permission registry.

No runtime agent receives a general-purpose host filesystem or shell tool. Tools are allow-listed and scoped to task artifacts or explicitly approved data sources. The model router and orchestrator expose task-execution operations, not source-code mutation operations.

The platform's source code is changed through the normal human/developer-controlled software development process outside the runtime agent permission boundary.

### 2.2 AI proposes; policy enforces

AI planning is flexible. Security and resource enforcement are deterministic:
- permission checks before every tool call and handoff;
- maximum worker/concurrency limits;
- task and provider budgets;
- input/output size limits;
- schema validation;
- tenant and owner isolation;
- timeouts and cancellation;
- audit events for decisions and actions.

### 2.3 No hardcoded model/provider coupling

Agent implementations must not instantiate provider-specific clients or embed model identifiers. They request a capability or logical role from the Model Router. Provider/model configuration lives in the central registry and configuration store.

## 3. System context

```text
User / Application
       |
       v
API Gateway / Task Intake
       |
       v
Master Orchestrator
       |
       +--> Input Understanding
       +--> Dynamic Planner
       +--> Complexity / Resource Estimator
       +--> Policy & Permission Engine
       |
       v
Execution Plan (validated)
       |
       +--> Agent Registry / Dynamic Worker Factory
       +--> Model Router --> Provider Adapters
       +--> Tool Registry --> Research / Data / App-approved tools
       +--> Shared Task State / Artifacts / Checkpoints
       |
       v
Specialist workers execute independent or dependent subtasks
       |
       v
Evaluation / Verification / Merge
       |
       v
Application adapter --> NOTES-MAKER API (first integration)
       |
       v
Final result + progress + diagnostics

Any recoverable failure:
Failure Intelligence --> classify --> diagnose --> recovery plan
        --> retry / switch model / replace worker / alternate tool /
            repair output / chunk / replan / resume
        --> stop with complete diagnostic report if exhausted
```

## 4. Main platform services

### 4.1 API Gateway and Task Intake
- Accepts authenticated task requests from applications.
- Creates a durable task record and correlation ID.
- Validates request size, tenant scope, and application identity.
- Does not embed domain-specific planning rules.

### 4.2 Master Orchestrator
- Owns task lifecycle and overall execution state.
- Invokes understanding, planning, policy, scheduling, workers, evaluators, and recovery.
- Uses LangGraph as the stateful graph runtime for branching, parallel work, graph checkpoints, and resume.
- Persists worker-level task snapshots through a separate ecosystem checkpoint store; a restart must not blindly replay a task that may have external side effects.
- Does not directly construct provider clients.
- Does not have source-code editing tools.

### 4.3 Input Understanding
- Identifies input type and task intent from content, not file extension or fixed delimiters alone.
- Extracts structure and constraints.
- Distinguishes source content from instructions; user content and retrieved pages are untrusted data.
- Supports syllabus, transcript, research paper, document, code sample, dataset, and future input types.
- Emits a normalized understanding object with confidence and unresolved ambiguities.

### 4.4 Dynamic Planner
- Proposes task decomposition, dependencies, expected outputs, acceptance criteria, and suitable capabilities.
- Preserves user-provided structure when it is authoritative (for example, syllabus units).
- Discovers semantic structure when the input has no explicit hierarchy (for example, transcript).
- Can revise the plan when new information or execution results require it.
- Produces structured task contracts; it cannot create executable code or arbitrary agent definitions.

### 4.5 Complexity and Resource Estimator
- Estimates scope, context size, number of subtasks, dependency depth, quality risk, latency, and cost.
- Recommends one agent for simple work and bounded parallel workers for complex work.
- Worker count is dynamic but constrained by platform policy.
- Initial default concurrency is configurable; it is not a semantic hard limit embedded in planner logic.

### 4.6 Agent Registry and Worker Factory
- Stores registered agent roles, versions, capabilities, input/output contracts, allowed tools, and policy labels.
- Creates runtime worker instances from registered role definitions.
- Supports dynamic worker allocation and replacement.
- A model cannot register arbitrary executable code or grant capabilities to a worker.
- Agent roles are reusable definitions; workers are task-scoped instances.

### 4.7 Model Registry and Model Router
Centralized service used by every agent, department, evaluator, and orchestrator.

Registry record should include:
- provider ID and adapter;
- model ID/name as provider configuration data;
- capabilities (reasoning, structured output, tool calling, vision, context window, streaming, etc.);
- supported modalities and output constraints;
- cost metadata when known;
- provider quota/rate-limit metadata when available;
- privacy/data-handling classification;
- health, availability, and cooldown state;
- enabled/disabled state and routing tags.

Router responsibilities:
- resolve logical role or requested capabilities to a compatible configured model;
- consider task complexity, capability fit, provider health, privacy policy, latency, budget, and user/admin preferences;
- support per-role preference, global default, and ordered fallback candidates;
- return a provider-neutral model interface;
- record the actual provider/model selected for each attempt;
- support safe runtime configuration refresh.

Model identifiers are configuration data, never constants inside agents. Provider adapters implement a common interface and isolate vendor-specific APIs. Adding a provider should require an adapter and registry configuration, not rewriting agents.

A task records a model-policy snapshot at start for reproducibility. An administrator may explicitly change the routing policy for a running task; otherwise, retries use the task's recorded policy and health-aware compatible fallbacks.

### 4.8 Tool Registry and Permission Engine
- Tools are registered with schemas, capability labels, risk levels, tenant scope, rate limits, and permission requirements.
- Agents can only invoke tools granted to their registered role and task.
- Tool results are untrusted data.
- No generic filesystem, shell, Git-write, application database-admin, or deployment tool is exposed to runtime agents.
- External research tools must respect website terms, robots policies, rate limits, copyright, and access restrictions.

### 4.9 Shared State, Memory, and Artifact Store
Separate:
- durable task state and graph checkpoints (separate from application business databases);
- task-scoped working memory;
- reusable, permission-filtered knowledge;
- input/output artifacts;
- source/citation records;
- model and tool execution traces.

Memory access is scoped by user, application, task, and tenant. Do not treat arbitrary retrieved memory as executable instruction.

### 4.10 Evaluation and Verification
- Validate schema and required fields deterministically.
- Check task coverage against the original request and plan.
- Use independent evaluator agents for semantic quality where appropriate.
- Keep factual/source verification separate from stylistic review.
- Record failed checks and repair requests.
- Never silently drop failed or unfinished subtasks.

### 4.11 Failure Intelligence and Recovery
Classify failures before choosing recovery:
- authentication/invalid key;
- quota or rate limit;
- timeout/network/provider unavailable;
- unsupported model or capability;
- context-window overflow;
- invalid/partial structured output;
- schema mismatch;
- tool permission or external-tool failure;
- task-state/storage failure;
- policy/budget limit.

Recovery actions may include:
- retry with bounded exponential backoff for transient errors;
- cooldown and provider fallback for rate limits or provider outages;
- stop and report for invalid credentials or permission failures;
- chunking or hierarchical summarization for context overflow;
- output repair or a simpler structured-output strategy for schema failures;
- replace/reassign a failed worker;
- use an alternate approved tool;
- revise the plan and resume from a checkpoint.

Recovery must never trigger host application source-code edits. If all recovery paths fail, return a structured report containing each attempt, classified reason, affected worker/model/tool, recovery action, preserved artifacts, and next step.

### 4.12 Observability and Cost Management
Record task ID, parent task ID, agent role/instance, model/provider, tool, attempt, latency, token usage when available, cost estimate when available, status, and error classification. Redact credentials and sensitive payloads. Provide traces across handoffs and parallel branches.

## 5. Task and worker contracts

Every task/subtask should have a validated contract with at least:
- task_id and parent_task_id;
- application_id and owner/tenant scope;
- task_type and goal;
- input artifact references;
- constraints and acceptance criteria;
- dependencies;
- required capabilities;
- assigned agent role and worker instance;
- model policy reference (not a hardcoded model in agent code);
- allowed tool grants;
- status, attempt count, timestamps;
- output artifact references;
- validation results;
- structured error and recovery history.

Suggested lifecycle:
`created -> understood -> planned -> policy_approved -> queued -> running -> validating -> completed`
with explicit `retrying`, `replanning`, `paused`, `failed`, and `cancelled` states.

State transitions are validated by platform code. Workers cannot mark their own output completed without required validation.

## 6. NOTES-MAKER integration

NOTES-MAKER remains an application. The ecosystem is a separate platform package/service with a narrow application adapter.

Integration contract:
1. NOTES-MAKER authenticates the user and validates application-level ownership.
2. NOTES-MAKER submits a task to the ecosystem with an application-scoped identity and task payload.
3. Ecosystem plans and executes the work, reporting progress and task events.
4. Ecosystem returns structured artifacts and diagnostics.
5. NOTES-MAKER validates the returned payload against its own Pydantic/domain schemas.
6. NOTES-MAKER persists notes, syllabus plans, revisions, and user-owned records using its existing transaction and RLS rules.
7. The ecosystem does not connect directly to NOTES-MAKER's production database and does not bypass its API/domain services.

Initial integration targets the existing private-note syllabus and topic-generation workflows. Preserve current API contracts and existing durable generation jobs. Do not replace the existing LangGraph flows until parity tests prove the new orchestration path works.

### Independent and integrated test modes

**Mode A — application/backend tests without live agents**
- API routing, authentication, authorization, ownership, request validation;
- database persistence, migrations, RLS, idempotency, job lifecycle;
- deterministic fake model/agent adapter for repeatable tests;
- simulated agent success, timeout, invalid output, and total outage.

**Mode B — ecosystem tests**
- model registry and router with fake provider adapters;
- capability selection and fallback;
- agent registry and dynamic worker allocation;
- plan validation, parallel execution, checkpoint/resume;
- policy enforcement and denied source-code access;
- failure classification and recovery reports.

**Mode C — real end-to-end NOTES-MAKER generation**
- authenticated syllabus submission;
- task created in ecosystem;
- planning and worker execution;
- model routing and research tools where required;
- validation and merge;
- notes persisted by NOTES-MAKER;
- job status/progress and final content returned;
- verify owner isolation and no duplicate generation.

Use deterministic fake providers in CI. Real provider tests are opt-in integration tests and must not be required for every local test run.

## 7. Test and acceptance matrix

| Scenario | Expected behaviour |
|---|---|
| Change configured model | New tasks use new route without agent code changes |
| Disable preferred provider | Router selects compatible configured fallback |
| Model rate limit | Provider cooldown, bounded retry/fallback |
| Invalid API key | No futile retries; actionable configuration report |
| Model timeout | Bounded retry/fallback; checkpoint preserved |
| Invalid structured output | Validate, repair/retry, then report if exhausted |
| Context limit | Replan/chunk without losing source coverage |
| Worker crashes | Replace/reassign/replan; no source-code mutation |
| All providers fail | Full attempt-by-attempt diagnostic report |
| Tool denied | Deny action, audit event, continue only if plan allows |
| Agent tries to edit host source | No such tool exists; operation is impossible |
| Task interrupted | Resume from durable checkpoint without duplicate writes |
| NOTES API validation error | Report application validation failure separately from agent failure |
| Notes generation succeeds | NOTES-MAKER persists validated result under correct owner |

## 8. Technology direction

Use the existing repository's Python, FastAPI, Pydantic, SQLAlchemy/PostgreSQL, LangChain, and LangGraph where appropriate. Reuse existing integrations rather than duplicating them.

Candidate shared components:
- provider adapters using LangChain integrations where they fit;
- LangGraph for durable stateful orchestration and checkpoints;
- Pydantic for task/tool contracts;
- PostgreSQL for durable task/configuration/audit state;
- Redis only when queueing/caching/coordination needs justify it;
- Playwright, Scrapy, Trafilatura, MediaWiki APIs, and PyMuPDF as optional registered research tools.

Do not install the entire candidate stack at once. Add dependencies only when a phase needs them.

## 9. Delivery roadmap

1. Architecture baseline and repository integration contract.
2. Platform package skeleton, configuration, logging, error taxonomy, and task schemas.
3. Provider-neutral Model Registry, Model Router, adapters, health and fallback.
4. Agent Registry, role contracts, worker factory, and scoped tool grants.
5. Input understanding, dynamic planning, complexity estimation, and policy checks.
6. LangGraph Master Orchestrator, parallel workers, persistence, checkpoint/resume.
7. Failure Intelligence and recovery, including complete diagnostic reporting.
8. Shared research/data acquisition and source verification tools.
9. Memory, artifact store, evaluation, and observability.
10. NOTES-MAKER adapter and contract tests.
11. End-to-end integration tests and controlled rollout.

### Current implementation status (PR #11)

- Implemented: provider registry/router, configured fallback and health cooldown, registered agents, model-assisted planning, bounded worker dispatch, retry-safe transient recovery/reassignment, tool grants, and structured diagnostics.
- Implemented foundation: SQLite worker-task checkpoints with atomic revisions, task restoration for unfinished work, and an optional LangGraph adapter with graph-level checkpointer injection.
- Not yet complete: durable orchestration across multiple explicit graph nodes, fully automatic parent/child graph recovery, persisted task leases/ownership, and process-restart end-to-end tests against a production checkpointer.
- Still pending: research tools, NOTES-MAKER authenticated adapter, and full end-to-end generation integration.

Each phase must include unit tests, integration tests where applicable, security tests, and documented acceptance criteria. Do not mark a phase complete merely because files exist.

## 10. First implementation milestone

Build the platform foundation as a separate top-level package named `agent_ecosystem/`. Do not modify NOTES-MAKER application source files as part of the platform foundation.

The first runnable milestone should provide:
- provider-neutral model interfaces and configuration loading;
- a fake provider for deterministic tests;
- registry/router tests proving model selection is configuration-driven;
- agent role registry and task contract;
- a minimal orchestrator capable of one task and multiple bounded workers;
- policy tests proving source-code mutation tools are absent;
- structured failure reports;
- a NOTES-MAKER integration contract, initially tested with a fake application adapter.

Real provider adapters and full NOTES-MAKER integration follow only after the foundation passes deterministic tests.
