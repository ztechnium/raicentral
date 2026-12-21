FROM python:3.15-slim

ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONPATH="/app/src"

RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Install third-party deps first so src/ edits do not invalidate the lock sync cache.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src/ ./src/
COPY examples/developer_lab/catalog.py ./examples/developer_lab/catalog.py
RUN uv sync --frozen --no-dev

# The app runs from /app/.venv, which uv manages. The base image's own pip is never used
# at runtime, and its bundled copies of msgpack, urllib3 and setuptools show up as
# vulnerabilities in image scans, so remove it. Call the system interpreter explicitly:
# `python` on PATH is /app/.venv/bin/python, which has no pip.
RUN /usr/local/bin/python -m pip uninstall --yes pip

COPY alembic/ ./alembic/
COPY alembic.ini ./
COPY scripts/docker-entrypoint.sh ./scripts/docker-entrypoint.sh
COPY data/ ./data/
COPY scripts/seed_mcp_catalog.py ./scripts/seed_mcp_catalog.py
COPY scripts/seed_policy_library.py ./scripts/seed_policy_library.py
COPY scripts/attach_seeded_mcp_to_version.py ./scripts/attach_seeded_mcp_to_version.py
COPY scripts/demo/ ./scripts/demo/
COPY scripts/e2e/ ./scripts/e2e/
COPY scripts/seed_runtime_scale_fixture.py ./scripts/seed_runtime_scale_fixture.py

RUN groupadd -r appuser && useradd -r -g appuser appuser
RUN sed -i 's/\r$//' /app/scripts/docker-entrypoint.sh && chmod +x /app/scripts/docker-entrypoint.sh
RUN chown -R appuser:appuser /app
# Private original-source storage shared by the API and the onboarding worker.
# A new named volume inherits this ownership, so no world-writable bits are needed.
RUN mkdir -p /var/lib/rai/onboarding-sources     && chown -R appuser:appuser /var/lib/rai     && chmod 700 /var/lib/rai/onboarding-sources
ENV ONBOARDING_SOURCE_STORAGE_ROOT=/var/lib/rai/onboarding-sources
USER appuser

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:8000/health', timeout=5).raise_for_status()"

EXPOSE 8000
CMD ["/app/scripts/docker-entrypoint.sh"]
