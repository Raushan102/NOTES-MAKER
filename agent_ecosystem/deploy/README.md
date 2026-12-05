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
