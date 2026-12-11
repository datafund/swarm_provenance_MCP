FROM python:3.10-slim

ARG VERSION=0.3.2

LABEL org.opencontainers.image.title="Swarm Provenance MCP" \
      org.opencontainers.image.description="MCP server that lets AI agents store, sign, anchor and verify data provenance on Swarm." \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.vendor="Datafund" \
      org.opencontainers.image.source="https://github.com/datafund/swarm_provenance_MCP" \
      org.opencontainers.image.licenses="MIT" \
      io.modelcontextprotocol.server.name="io.github.datafund/swarm-provenance-mcp"

ENV PYTHONUNBUFFERED=1
ENV SWARM_GATEWAY_URL=https://provenance-gateway.datafund.io
ENV DEFAULT_STAMP_DURATION_HOURS=25
ENV DEFAULT_STAMP_SIZE=small
ENV PAYMENT_MODE=free

RUN groupadd --gid 1000 mcp \
    && useradd --uid 1000 --gid mcp --create-home mcp

WORKDIR /app

# The dependencies come from uv.lock: the exact versions CI tested, checked
# against their hashes. uv only writes the requirements file; pip installs it.
# The uv image is pinned by version and digest (keep it at the uv version in
# .github/workflows/tests.yml).
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8,source=/uv,target=/usr/local/bin/uv \
    uv export --frozen --no-dev --no-emit-project --format requirements-txt -o /tmp/requirements.txt \
    && pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY swarm_provenance_mcp/ swarm_provenance_mcp/
RUN pip install --no-cache-dir --no-deps .

USER mcp

ENTRYPOINT ["swarm-provenance-mcp"]
