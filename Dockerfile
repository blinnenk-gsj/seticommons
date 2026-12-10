FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    OPENSETI_DATA_DIR=/data OPENSETI_SEED_DIR=/app/seed OPENSETI_TRUST_PROXY=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY openseti ./openseti
RUN pip install --no-cache-dir . && useradd --create-home --uid 10001 openseti && mkdir -p /data && chown openseti /data
COPY seed ./seed
# pinned pipelines (searches/*/MANIFEST.json) are served from here: /api/v1/pipelines
COPY searches ./searches

USER openseti
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=4)"
# OPENSETI_WORKERS processes share the database: one runs each maintenance pass (runlock.py) and each enforces its
# share of the rate limits. With SQLite keep 1; with Postgres use about one per CPU core.
ENV OPENSETI_WORKERS=1
# Forwarding headers are read by the app (security.client_ip), only from trusted proxy peers
# (OPENSETI_TRUSTED_PROXIES); uvicorn must not rewrite the peer address from them. The app writes its own access
# lines (logger openseti.access) with that client address, so uvicorn's access log is off.
CMD ["sh", "-c", "exec uvicorn openseti.app:create_app --factory --host 0.0.0.0 --port 8000 --no-proxy-headers --no-access-log --workers ${OPENSETI_WORKERS}"]
