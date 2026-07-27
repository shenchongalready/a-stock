ARG PYTHON_IMAGE=python:3.11.15-slim-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv@sha256:265d074d08ed8080bc578087ca68a8e94611f9c7be671d40e18b3d3b1ad0dad4

FROM scratch AS astock_uv_cache
FROM ${UV_IMAGE} AS uv-tool
FROM ${PYTHON_IMAGE} AS runtime

ARG DEBIAN_MIRROR=deb.debian.org
ARG PYPI_INDEX_URL=https://pypi.org/simple
ARG ASTOCK_UV_OFFLINE=0

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_DEFAULT_INDEX="${PYPI_INDEX_URL}" \
    UV_PROJECT_ENVIRONMENT=/opt/a-stock-venv \
    UV_LINK_MODE=copy \
    PATH="/opt/a-stock-venv/bin:${PATH}"

COPY --from=uv-tool /uv /uvx /usr/local/bin/

RUN if [ "${DEBIAN_MIRROR}" != "deb.debian.org" ]; then \
      sed -i "s|deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources; \
    fi \
    && apt-get \
      -o Acquire::ForceIPv4=true \
      -o Acquire::Retries=5 \
      -o Acquire::http::Timeout=30 \
      update \
    && apt-get \
      -o Acquire::ForceIPv4=true \
      -o Acquire::Retries=5 \
      -o Acquire::http::Timeout=30 \
      install -y --no-install-recommends bash ca-certificates libgomp1 procps \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 astock \
    && useradd --system --uid 10001 --gid astock --home-dir /app --shell /usr/sbin/nologin astock

WORKDIR /app

# Third-party dependencies are keyed only by the lock inputs and immutable
# compatibility artifact. Application source is copied in a later layer.
COPY pyproject.toml uv.lock README.md ./
COPY third_party/mootdx/mootdx-0.11.7+astock.1-py3-none-any.whl ./third_party/mootdx/
RUN --mount=type=cache,id=astock-backend-uv,target=/opt/a-stock-uv-cache \
    --mount=type=bind,from=astock_uv_cache,target=/seed,ro \
    if [ "${ASTOCK_UV_OFFLINE}" = "1" ]; then \
      if ! cmp -s /seed/MANIFEST.sha256 \
        /opt/a-stock-uv-cache/MANIFEST.sha256; then \
        find /opt/a-stock-uv-cache -mindepth 1 -maxdepth 1 \
          -exec rm -rf -- {} +; \
        cp -a /seed/. /opt/a-stock-uv-cache/; \
      fi; \
      cd /opt/a-stock-uv-cache; \
      sha256sum --check --strict --quiet MANIFEST.sha256; \
      cd /app; \
      export UV_CACHE_DIR=/opt/a-stock-uv-cache UV_OFFLINE=1; \
    fi; \
    uv sync --locked --no-install-project --no-editable \
      --extra ai --extra data --extra infra --extra opt

COPY src ./src
COPY alembic.ini ./
COPY alembic ./alembic
COPY scripts ./scripts
COPY data/ashare_mapping.yaml data/rss_track_sources.json data/rss_hint_topic_map.yaml ./data/
COPY resources/governance/beneish-ashare-validation-20260623140953.md \
     resources/governance/factor-direction-monitor-fd2-beta-momentum-20260619.md \
     resources/governance/factor-science-001-fs-prep-1-calibration-20260621230830.json \
     resources/governance/factor-science-001-increment-1a-dedup-admission-20260622100218.json \
     resources/governance/factor-science-001-increment-1a-value-confirmation-20260622100302.json \
     /app/resources/governance/

RUN --mount=type=cache,id=astock-backend-uv,target=/opt/a-stock-uv-cache \
    --mount=type=bind,from=astock_uv_cache,target=/seed,ro \
    if [ "${ASTOCK_UV_OFFLINE}" = "1" ]; then \
      if ! cmp -s /seed/MANIFEST.sha256 \
        /opt/a-stock-uv-cache/MANIFEST.sha256; then \
        find /opt/a-stock-uv-cache -mindepth 1 -maxdepth 1 \
          -exec rm -rf -- {} +; \
        cp -a /seed/. /opt/a-stock-uv-cache/; \
      fi; \
      cd /opt/a-stock-uv-cache; \
      sha256sum --check --strict --quiet MANIFEST.sha256; \
      cd /app; \
      export UV_CACHE_DIR=/opt/a-stock-uv-cache UV_OFFLINE=1; \
    fi; \
    uv sync --locked --no-editable \
      --extra ai --extra data --extra infra --extra opt \
    && uv pip check \
    && python scripts/export_backend_resolved_versions.py \
      --profile production \
      --output /opt/a-stock/backend-resolved-versions.json \
    && find /app/resources/governance -type d -exec chmod 0555 {} + \
    && find /app/resources/governance -type f -exec chmod 0444 {} + \
    && install -d -o astock -g astock -m 0750 \
      /app/reports \
      /app/reports/governance \
      /app/data/import_uploads \
      /app/data/exports \
      /app/data/backups \
    && chmod 0755 scripts/run_dramatiq_worker.sh scripts/run_scheduler.sh \
    && chown -R astock:astock /app /opt/a-stock

USER astock

EXPOSE 8000
STOPSIGNAL SIGTERM

CMD ["python", "-m", "uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers", "--forwarded-allow-ips=*"]

# Repository-policy unit tests invoke Git, but production does not need it.
FROM runtime AS ci-tools
USER root
RUN apt-get \
      -o Acquire::ForceIPv4=true \
      -o Acquire::Retries=5 \
      -o Acquire::http::Timeout=30 \
      update \
    && apt-get \
      -o Acquire::ForceIPv4=true \
      -o Acquire::Retries=5 \
      -o Acquire::http::Timeout=30 \
      install -y --no-install-recommends git \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
USER astock

# Volatile release metadata belongs after all reusable filesystem layers.
FROM ci-tools AS ci-test
ARG ASTOCK_RELEASE_ID=development
ARG ASTOCK_SOURCE_URL=""
LABEL org.opencontainers.image.title="A-stock backend CI" \
      org.opencontainers.image.description="A-stock backend CI unit-test image" \
      org.opencontainers.image.revision="${ASTOCK_RELEASE_ID}" \
      org.opencontainers.image.source="${ASTOCK_SOURCE_URL}"
ENV ASTOCK_RELEASE_ID="${ASTOCK_RELEASE_ID}"

# Keep the default build result minimal; CI selects ci-test explicitly. Release
# metadata is repeated here so a new SHA does not invalidate reusable layers.
FROM runtime AS production
ARG ASTOCK_RELEASE_ID=development
ARG ASTOCK_SOURCE_URL=""
LABEL org.opencontainers.image.title="A-stock backend" \
      org.opencontainers.image.description="FastAPI, Dramatiq workers and standalone scheduler" \
      org.opencontainers.image.revision="${ASTOCK_RELEASE_ID}" \
      org.opencontainers.image.source="${ASTOCK_SOURCE_URL}"
ENV ASTOCK_RELEASE_ID="${ASTOCK_RELEASE_ID}"
