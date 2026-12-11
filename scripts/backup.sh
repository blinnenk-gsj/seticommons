#!/bin/sh
# Back up a SETI Commons Docker deployment (deploy/docker-compose.yml): a pg_dump of the database and a tar of the
# app data volume (signing key if generated there, uploaded files, stage artifacts), kept in BACKUP_DIR for
# KEEP_DAYS days and copied off the machine with rclone. Run as root on the VM, e.g. from /etc/cron.d/openseti:
#   (see deploy/openseti.cron for the /etc/cron.d line)
# Before a deploy: scripts/backup.sh pre-deploy   (the word is added to the file names)
#
# Settings (environment): OPENSETI_DIR (checkout, default /opt/openseti), BACKUP_DIR (/var/backups/openseti),
# KEEP_DAYS (14), RCLONE_REMOTE (e.g. b2:openseti-backups/vm1 or gcs:openseti-backups/vm1; unset = local copies
# only). Credentials live in rclone's own config (rclone config, /root/.config/rclone/rclone.conf), never here.
# Retention on the remote is set by the bucket's lifecycle rules. Restore: scripts/restore.sh.
set -eu

OPENSETI_DIR=${OPENSETI_DIR:-/opt/openseti}
BACKUP_DIR=${BACKUP_DIR:-/var/backups/openseti}
KEEP_DAYS=${KEEP_DAYS:-14}
RCLONE_REMOTE=${RCLONE_REMOTE:-}
HELPER_IMAGE=postgres:16-alpine  # already on the VM (db service); used only for tar

compose() {
	docker compose -f "$OPENSETI_DIR/deploy/docker-compose.yml" --env-file "$OPENSETI_DIR/deploy/.env" "$@"
}
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) backup: $*"; }

stamp=$(date -u +%Y%m%dT%H%M%SZ)${1:+-$1}
# Resolve the configured volume and compare it with each running application.
# A mount with an outdated name can silently create and archive an empty volume.
VOLUME=$(compose config --format json | python3 -I "$OPENSETI_DIR/scripts/appdata_volume.py")
docker volume inspect "$VOLUME" >/dev/null
apps=$(compose ps -q app app2)
[ -n "$apps" ] || { log "no running app to verify the /data mount"; exit 1; }
for app in $apps; do
	mounted=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' "$app")
	[ "$mounted" = "$VOLUME" ] || { log "application data mount differs from Compose"; exit 1; }
done
db="$BACKUP_DIR/openseti-db-$stamp.dump"
data="$BACKUP_DIR/openseti-appdata-$stamp.tar.gz"

umask 077
mkdir -p "$BACKUP_DIR"
trap 'rm -f "$db.part" "$data.part"' EXIT

log "database -> $db"
compose exec -T db pg_dump -U openseti -d openseti -Fc >"$db.part"
compose exec -T db pg_restore -l <"$db.part" >/dev/null   # the archive is readable
mv "$db.part" "$db"

log "volume $VOLUME -> $data"
docker run --rm --network none -v "$VOLUME:/data:ro" "$HELPER_IMAGE" tar -C /data --exclude=./logs -czf - . >"$data.part"
tar -tzf "$data.part" >/dev/null
mv "$data.part" "$data"

log "pruning local copies older than $KEEP_DAYS days"
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'openseti-*' -mtime +"$KEEP_DAYS" -exec rm -f {} +

if [ -n "$RCLONE_REMOTE" ]; then
	log "uploading to $RCLONE_REMOTE"
	rclone copy "$BACKUP_DIR" "$RCLONE_REMOTE" --include "openseti-*-$stamp.*"
else
	log "WARNING: RCLONE_REMOTE is not set; backups stay on this VM only"
fi
log "done ($(du -ch "$db" "$data" | tail -n 1 | cut -f 1))"
