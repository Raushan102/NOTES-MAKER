# Private agent ecosystem deployment

Build the service image from the repository root:

```sh
docker build -f agent_ecosystem/Dockerfile -t notes-agent-ecosystem .
```

Supply the variables in `agent-ecosystem.env.example` through your secret manager
(not by committing an environment file). Mount the trusted model registry read-only
at the configured path and mount a persistent, private volume at
`/var/lib/agent-ecosystem` for checkpoints.

## Network and identity requirements

- Do not publish port 8010 to the public internet. Allow inbound traffic only from
  the NOTES-MAKER backend or its authenticated private proxy.
- The backend and agent service must share the same 32+ character service secret.
  Rotate it in both services together.
- Configure `NOTES_MAKER_API_BASE_URL` as an HTTPS origin reachable from the
  container. Do not weaken HTTPS validation to accommodate private HTTP routing.
- Restrict outbound network access to the NOTES-MAKER API and explicitly approved
  model-provider endpoints. Research fetches must continue through the pinned
  acquisition transport and domain policy.
- If Playwright is deployed, run Chromium in a separate hardened worker/container
  with OS-level outbound egress denied. Application request interception alone
  is not a network firewall. This service image intentionally does not install
  Chromium or Tesseract.
- Run with a read-only root filesystem where supported, drop Linux capabilities,
  apply seccomp/AppArmor, and keep the checkpoint volume writable only by UID 10001.
- Store provider credentials in the deployment secret manager, not in TOML,
  image layers, environment files committed to Git, or task/checkpoint content.

The container health check only verifies that the private service process responds.
It does not prove that provider credentials, NOTES-MAKER authentication, or
live generation are working. Use the authenticated end-to-end smoke test before
enabling the backend feature flag in a production environment.

## Browser worker network boundary

The browser worker must be a separate deployment unit from both NOTES-MAKER
and the agent service. Do not attach it to a network with a default internet
route. Its only allowed egress is the private browser-gateway API. The gateway
must be the only component permitted to contact approved research hosts, and
must itself use the pinned research transport and domain/robots/terms policy.

The repository provides a deployable gateway bootstrap at
`agent_ecosystem.browser_gateway_service:create_browser_gateway_service`.
Build it separately with:

```sh
docker build -f agent_ecosystem/Dockerfile.browser-gateway -t notes-browser-gateway .
```

Configure it from `browser-gateway.env.example`. It requires an explicit
research-domain allow-list and a separate operator-maintained terms-approval
list. The gateway checks each URL against robots.txt using the DNS-pinned
transport; robots server/network failures fail closed. A 4xx unavailable
robots.txt is treated as no restrictions per RFC 9309. Terms approval is a
manual operator attestation, not an automatic legal assessment. The sample
domains are configuration examples only; review each site's current terms
before adding it. The worker renderer uses `RemoteBrowserNetworkGateway` and
the dedicated worker image. Use different 32+ character secrets for the
gateway API and worker API, distinct from the NOTES-MAKER service token.
For remote deployments, require TLS between worker and gateway.

Required network policy (illustrative; adapt to your orchestrator):

- Browser worker: deny all ingress except the private worker API listener;
  deny all egress except TCP to the gateway service address and port.
- Gateway: allow ingress only from the browser worker identity;
  allow egress only to the approved research destinations and DNS resolver.
- Agent service: do not expose the browser gateway to public ingress.
- Browser worker: no mounted secrets other than its gateway credential;
  never mount model-provider credentials, NOTES-MAKER tokens, or checkpoint DB.

A Docker network marked `internal` is a useful baseline for the worker, but
verify the actual host/orchestrator routing and firewall behavior. Do not rely
on Playwright route interception, container labels, or this illustrative list
as proof of egress isolation. Build the dedicated worker image separately:

```sh
docker build -f agent_ecosystem/Dockerfile.browser-worker -t notes-browser-worker .
```

Run it with the variables from `browser-worker.env.example`, supplied by your
secret manager. The worker exposes port 8020 only on a private network. The
calling orchestrator must use `BROWSER_WORKER_TOKEN` to call
`POST /internal/render`; the worker uses its distinct
`BROWSER_GATEWAY_TOKEN` only when calling the gateway. Do not expose this API
to the public internet.

Example Docker network attachment (illustrative):

```yaml
networks:
  browser_private:
    internal: true
services:
  browser-worker:
    image: notes-browser-worker
    env_file: browser-worker.env
    read_only: true
    cap_drop: [ALL]
    security_opt:
      - no-new-privileges:true
    tmpfs:
      - /tmp:size=256m,noexec,nosuid
    networks: [browser_private]
    # No published ports. Only a private caller/gateway network may connect.
```

Attach the gateway to `browser_private` plus a separately controlled egress
network. Do not attach the worker to that egress network. The gateway must use
the `browser-gateway.env.example` settings and only approved outbound hosts. Apply a host or
orchestrator firewall that denies all worker egress except the gateway address;
verify this from inside the running worker with an explicit negative test
(public DNS and direct HTTPS must fail while gateway calls succeed).

The gateway bootstrap, gateway image, Chromium worker image, worker API, and
network topology template are now included. Platform firewall policy remains
environment-specific and must be installed and tested before enabling browser rendering.


## Agent-to-browser tool integration

The agent service registers `research.browser_render` only when both
`BROWSER_WORKER_URL` and `BROWSER_WORKER_TOKEN` are configured. The browser
worker token is separate from the gateway token and NOTES-MAKER service token.
When configured, the trusted worker role advertises this tool; a generation task
receives the task-level grant from the trusted NOTES-MAKER bridge. The model
cannot grant itself access. A tool invocation must pass both role-level and
task-level authorization, and is bounded by the agent's maximum tool-call count
and response-size limits.

Leave both settings unset to disable the capability. Do not expose the worker
API publicly. The tool accepts only a URL argument; the worker and gateway
continue to enforce URL validation, domain allow-lists, robots/terms checks,
DNS-pinned transport, and network isolation. Tool output includes the source URL
and a stable citation identifier, but the current browser-render tool does not
replace the separate acquisition/evidence registry workflow.


## Private research search tool

The browser gateway service also exposes the authenticated
`POST /internal/research-search` endpoint. It runs MediaWiki, arXiv, Crossref, and Wikimedia Commons image-search
adapters inside the egress-controlled gateway; the agent service does not make
direct provider API calls. Commons image results include direct HTTPS image
URLs, source-page URLs, creator and license metadata. Add
`commons.wikimedia.org` to both the allowed-domain and terms-approved lists
only after reviewing the current Wikimedia Commons API terms. The direct image
host is restricted to `upload.wikimedia.org`; images are linked, not proxied
or copied into the application database. Configure the gateway allow-list and
operator-reviewed terms list in `browser-gateway.env.example`. The sample
includes the API domains, arXiv result domain, and DOI resolver. Review current
terms before approving any domain.

Set `RESEARCH_GATEWAY_URL` and `RESEARCH_GATEWAY_TOKEN` in the agent service
environment to enable `research.search`. Use the same gateway token configured
as `BROWSER_GATEWAY_TOKEN` on the gateway, but keep it distinct from the
NOTES-MAKER service token and browser-worker token. Leave both variables blank
to disable search. The worker role and each generation task must both be
granted the tool; the model cannot grant itself access.

Search results are policy-filtered and registered in a durable SQLite evidence
registry. Citation IDs remain deterministic from the canonical source URL, so
the same source keeps its citation ID after a gateway restart. The database
stores source metadata, provenance, permission statuses, content, SHA-256
content hashes, and task-to-source associations; it never stores user JWTs,
service tokens, or provider secrets.

The authenticated search request includes a task ID supplied by the trusted
agent service. Each result is associated with that worker task and, when
present, its immediate parent task. This lets the master task retrieve evidence
used by its workers while sibling workers remain isolated from one another.

### Durable evidence storage

Set `RESEARCH_EVIDENCE_DB_PATH` (default
`/var/lib/agent-ecosystem/evidence.sqlite3`) and mount a **persistent private
volume** at `/var/lib/agent-ecosystem` in the gateway container. The gateway
image creates this directory and grants its non-root UID 10003 ownership.
Example Docker volume wiring:

```yaml
services:
  browser-gateway:
    image: notes-browser-gateway
    env_file: browser-gateway.env
    volumes:
      - research_evidence:/var/lib/agent-ecosystem
    read_only: true
    cap_drop: [ALL]
    security_opt:
      - no-new-privileges:true
volumes:
  research_evidence:
```

Keep this volume private and persistent across container replacement. SQLite
uses WAL mode, a busy timeout, atomic writes, a schema-version marker, and
restrictive database-file permissions where the filesystem permits. Configure
`RESEARCH_EVIDENCE_MAX_SOURCES` and
`RESEARCH_EVIDENCE_MAX_CONTENT_BYTES` to bound storage. The default limits
are 100,000 sources and 5 MB of content per source. Ensure the mounted volume
has sufficient capacity and is writable only by the gateway service identity.

Back up the database using SQLite's online backup API (or stop the gateway
cleanly before taking a filesystem snapshot). Do not copy only the main
`.sqlite3` file while the gateway is writing: committed data may still reside
in the WAL sidecar. Test restores periodically. Evidence retention/deletion
should follow the deployment's source-license, privacy, and retention policies.

SQLite is intended for a **single gateway instance** with a persistent volume.
Do not mount the same SQLite database read-write into multiple gateway
replicas or across hosts. If the research gateway needs horizontal scaling,
replace the registry adapter with a shared transactional database such as
PostgreSQL before adding replicas. This change deliberately keeps the registry
behind the existing evidence interface so that storage can be changed without
giving agents direct database access.

The registry remains private to the gateway; agents receive bounded citation
records through the authenticated search endpoint and cannot issue SQL or
access the volume.

### Task-scoped evidence retrieval

The gateway also exposes authenticated
`POST /internal/research-evidence`. It accepts a task ID and one to three
citation IDs, and returns source content plus provenance only if every citation
is linked to that task. A citation belonging to another task is indistinguishable
from a missing citation (404). Retrieval is bounded to 2,500 content characters
per source and a small metadata set.

The agent service registers `research.fetch_evidence` alongside
`research.search`. The model supplies only citation IDs; the runtime injects
the trusted current task ID. Search results are linked to the worker and its
parent task, not to sibling tasks. This lets the parent retrieve evidence for
synthesis while a worker cannot use the parent scope to retrieve another
worker's sources. Both role-level and task-level grants are still required.
