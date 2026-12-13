FROM python:3.12-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    OPENSETI_DATA_DIR=/data OPENSETI_SEED_DIR=/app/seed OPENSETI_TRUST_PROXY=1

WORKDIR /app
COPY pyproject.toml README.md ./
# A version bump changes pyproject.toml and refreshes the Debian layer on each release.
# Fail the build if any package index is unavailable rather than silently using stale data.
RUN sed -i 's|http://deb.debian.org/|https://deb.debian.org/|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o APT::Update::Error-Mode=any -o Acquire::Retries=3 update \
    && DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends upgrade \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# Cache dependencies across application changes. Use a single editable package tree.
RUN python -m pip install --no-cache-dir --upgrade pip==26.3.1
RUN python -c 'import tomllib; print(*tomllib.load(open("pyproject.toml","rb"))["project"]["dependencies"], sep="\n")' > /tmp/requirements.txt \
    && pip install --no-cache-dir -r /tmp/requirements.txt
COPY openseti ./openseti
RUN pip install --no-cache-dir --no-deps -e . && python -m pip check \
    && useradd --create-home --uid 10001 openseti && mkdir -p /data && chown openseti /data
COPY seed ./seed
# pinned pipelines (searches/*/MANIFEST.json) are served from here: /api/v1/pipelines
COPY searches ./searches

USER openseti
VOLUME ["/data"]
COPY deploy/healthcheck.sh /usr/local/bin/openseti-healthcheck
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["bash", "/usr/local/bin/openseti-healthcheck"]
# OPENSETI_WORKERS processes share the database: one runs each maintenance pass (runlock.py) and each enforces its
# share of the rate limits. With SQLite keep 1; with Postgres use about one per CPU core.
ENV OPENSETI_WORKERS=1
# Forwarding headers are read by the app (security.client_ip), only from trusted proxy peers
# (OPENSETI_TRUSTED_PROXIES); uvicorn must not rewrite the peer address from them. The app writes its own access
# lines (logger openseti.access) with that client address, so uvicorn's access log is off.
CMD ["sh", "-c", "exec uvicorn openseti.app:create_app --factory --host 0.0.0.0 --port 8000 --no-proxy-headers --no-access-log --workers ${OPENSETI_WORKERS}"]
