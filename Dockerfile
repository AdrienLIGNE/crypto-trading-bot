FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    BOT_STATE_DIR=/app/state \
    BOT_PORT=8080 \
    BOT_AUTOSTART=true \
    BOT_POLL_SECONDS=30

WORKDIR /app

# Create non-root user (UID/GID 1000 matches Kubernetes securityContext fsGroup: 1000)
RUN groupadd --gid 1000 botuser \
    && useradd --uid 1000 --gid 1000 --create-home --shell /bin/bash botuser

# Install dependencies first for optimal layer caching
COPY pyproject.toml requirements.txt ./
COPY src/ ./src/
RUN pip install --upgrade pip \
    && pip install --no-cache-dir .

# Copy default configs and entrypoint
COPY config/ /app/defaults/config/
COPY docker/entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh \
    && mkdir -p /app/state/config /app/state/data /app/state/logs \
    && chown -R botuser:botuser /app

USER 1000:1000

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)" || exit 1

ENTRYPOINT ["/app/entrypoint.sh"]
