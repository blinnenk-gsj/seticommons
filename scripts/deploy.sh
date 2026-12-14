#!/bin/sh
# Deploy without downtime: build the new image, then restart the two app copies one at a time. While one restarts,
# Caddy sends every request to the other (deploy/Caddyfile). Run on the server from the checkout:
#   scripts/deploy.sh            # uses OPENSETI_IMAGE_TAG from deploy/.env
# To roll back, set OPENSETI_IMAGE_TAG to the previous tag in deploy/.env and run it again.
set -eu
cd "$(dirname "$0")/.."
dc() { docker compose -f deploy/docker-compose.yml --env-file deploy/.env "$@"; }

wait_healthy() {
	i=0
	until dc exec -T "$1" python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=4)" >/dev/null 2>&1; do
		i=$((i + 1))
		[ "$i" -gt 90 ] && { echo "deploy: $1 did not become healthy; the other copy still serves the site" >&2; exit 1; }
		sleep 2
	done
	sleep 4   # let Caddy's health check (every 3 s) see it before the other copy stops
}

TAG=$(sed -n 's/^OPENSETI_IMAGE_TAG=//p' deploy/.env | tail -1)
TAG=${TAG:-latest}
# An existing tag is reused as it is (a rollback); a new tag is built from this checkout.
if [ "$TAG" != latest ] && docker image inspect "openseti:$TAG" >/dev/null 2>&1; then
	echo "deploy: image openseti:$TAG exists, reusing it"
else
	echo "deploy: building openseti:$TAG"
	dc build app
fi
if [ "$TAG" = latest ] || ! docker image inspect "openseti-pdf:$TAG" >/dev/null 2>&1; then
    dc build pdf
fi
dc up -d db pdf
for svc in app app2; do
	echo "deploy: restarting $svc"
	dc up -d --no-deps "$svc"
	wait_healthy "$svc"
done
# The Caddyfile is bind-mounted as a single file, so a new copy of it is only seen after Caddy is recreated
# (about a second of refused connections; certificates are kept). Done only when the proxy config changed.
if ! dc exec -T caddy cat /etc/caddy/Caddyfile 2>/dev/null | cmp -s - deploy/Caddyfile; then
	echo "deploy: proxy config changed, recreating caddy"
	dc up -d --no-deps --force-recreate caddy
else
	dc up -d --no-deps caddy
fi
echo "deploy: done (openseti:$TAG)"
