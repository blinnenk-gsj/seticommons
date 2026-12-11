#!/bin/sh
# Restore a SETI Commons backup made by scripts/backup.sh into the Docker deployment on this machine. Meant for a
# scratch VM (restore drill) or a replacement VM: it REPLACES the database and the app data volume.
#   scripts/restore.sh -y openseti-db-<stamp>.dump [openseti-appdata-<stamp>.tar.gz]
# Fetch files first if needed: rclone copy "$RCLONE_REMOTE" /var/backups/openseti --include '*<stamp>*'
# Needs deploy/.env (any POSTGRES_PASSWORD; set OPENSETI_SIGNING_KEY to the production key unless the appdata tar
# holds signing_key.b64). Run as root. Settings: OPENSETI_DIR (default /opt/openseti).
set -eu

OPENSETI_DIR=${OPENSETI_DIR:-/opt/openseti}
HELPER_IMAGE=postgres:16-alpine
APP_UID=10001   # the openseti user in the Dockerfile

if [ "${1:-}" != "-y" ] || [ -z "${2:-}" ]; then
	echo "usage: $0 -y <db.dump> [<appdata.tar.gz>]   (-y: replace this machine's database and data volume)" >&2
	exit 2
fi
dump=$2
data=${3:-}
[ -r "$dump" ] || { echo "cannot read $dump" >&2; exit 1; }
[ -z "$data" ] || [ -r "$data" ] || { echo "cannot read $data" >&2; exit 1; }

compose() {
	docker compose -f "$OPENSETI_DIR/deploy/docker-compose.yml" --env-file "$OPENSETI_DIR/deploy/.env" "$@"
}
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) restore: $*"; }

# Check both input archives and the destination before replacing any data.
if [ -n "$data" ]; then
	VOLUME=$(compose config --format json | python3 -I "$OPENSETI_DIR/scripts/appdata_volume.py")
	tar -tzf "$data" >/dev/null
	tar -tzf "$data" | grep -q '[^/]$' || { echo "empty application backup; omit the archive for a database-only restore" >&2; exit 1; }
fi
docker run --rm -i --network none "$HELPER_IMAGE" pg_restore -l <"$dump" >/dev/null

if [ -n "$data" ]; then
	# Compose assigns the correct project labels when creating a fresh volume.
	compose create --no-recreate app >/dev/null
	docker volume inspect "$VOLUME" >/dev/null
fi

log "stopping both application copies and caddy"
compose stop app app2 caddy
compose up -d db
i=0
until compose exec -T db pg_isready -U openseti -q; do
	i=$((i + 1))
	[ "$i" -lt 60 ] || { echo "database did not become ready" >&2; exit 1; }
	sleep 2
done

log "database <- $dump"
compose exec -T db dropdb -U openseti --if-exists openseti
compose exec -T db createdb -U openseti -O openseti openseti
compose exec -T db pg_restore -U openseti -d openseti --no-owner --exit-on-error <"$dump"

if [ -n "$data" ]; then
	log "volume $VOLUME <- $data"
	docker run --rm -i --network none -v "$VOLUME:/data" "$HELPER_IMAGE" \
		sh -c "find /data -mindepth 1 -delete && tar -C /data -xzf - && chown -R $APP_UID /data" <"$data"
fi

log "starting the stack"
compose up -d
log "done; check: curl -fsS https://\$OPENSETI_DOMAIN/healthz and /api/v1/status"
