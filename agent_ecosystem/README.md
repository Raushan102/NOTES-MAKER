# Agent Ecosystem — Foundation

A provider-neutral, configuration-driven multi-agent runtime. This package is deliberately separate from the NOTES-MAKER application.

## Current foundation

- Model catalog and routing are loaded from TOML configuration; agents never instantiate provider SDK clients or hardcode model IDs.
- Provider adapters are registered by application/bootstrap code. The included deterministic fake provider is for tests and local development.
- Agent roles are registered in code by trusted platform bootstrap. Runtime models cannot register executable code or grant tools.
- Task contracts, bounded parallel worker execution, validation hooks, and structured failure reports.
- A deny-by-default tool policy. No host filesystem, shell, Git-write, migration, or application-source editing tools are provided.
- Standard-library-only runtime (Python 3.11+).

## Quick start

From this directory:

```powershell
python -m pip install -e ".[dev]"
pytest
```

Copy `config/models.example.toml` to a private local configuration file and set provider credentials in environment variables. Never commit API keys.

## Model configuration

The TOML file declares provider/model catalog entries and role preferences. The model router resolves logical roles and required capabilities at runtime. Changing the configured model does not require changing an agent implementation.

The included fake adapter is intentionally not a production LLM provider. A real provider adapter can be added behind the `ModelProvider` protocol and registered during trusted application bootstrap. Provider-specific model IDs and credentials belong in configuration/environment, not agent source code.

## Security boundary

Runtime workers receive only explicitly granted registered tools. This foundation does not expose arbitrary filesystem or shell operations. In particular, no tool can write to the NOTES-MAKER or ecosystem source tree. The platform's own source changes remain in the normal developer-controlled Git workflow.

## NOTES-MAKER integration

The future adapter should call NOTES-MAKER's authenticated application/domain API and return structured results. It must not connect directly to the application's production database or bypass its ownership, validation, or RLS rules. The initial integration should be contract-tested with a fake adapter before any live generation flow is enabled.

See `../docs/AGENT_ECOSYSTEM_MASTER_ARCHITECTURE.md` for the full design.
