# arckit-mcp staging image — stdio MCP server, no HTTP port.
# Build:  docker build -t arckit-mcp:staging .
# Smoke:  docker run --rm --entrypoint python arckit-mcp:staging scripts/dev/mcp_smoke.py
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY arckit_mcp ./arckit_mcp
COPY scripts/dev/mcp_smoke.py ./scripts/dev/mcp_smoke.py

RUN pip install --no-cache-dir . \
    && useradd -m -u 10001 app \
    && chown -R app:app /app

USER app

HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python scripts/dev/mcp_smoke.py --health-only || exit 1

CMD ["arckit-mcp"]
