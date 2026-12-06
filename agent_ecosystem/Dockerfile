# Build from the repository root:
#   docker build -f agent_ecosystem/Dockerfile -t notes-agent-ecosystem .
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app/agent_ecosystem

COPY agent_ecosystem/pyproject.toml ./pyproject.toml
COPY agent_ecosystem/agent_ecosystem ./agent_ecosystem

RUN python -m pip install --upgrade pip \
    && python -m pip install -e ".[service,notes-api,langchain,google,langgraph,research-http]" \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /var/lib/agent-ecosystem /app/config \
    && chown -R appuser:appuser /app /var/lib/agent-ecosystem

USER 10001:10001

EXPOSE 8010

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/health', timeout=3).read()" || exit 1

CMD ["uvicorn", "agent_ecosystem.service_app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8010"]
