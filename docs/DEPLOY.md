# Deploying SETI Commons on a Google Cloud VM

From a blank VM to a live HTTPS service with backups, monitoring and a rollback path. The stack is
`deploy/docker-compose.yml`: Postgres 16, the app (`OPENSETI_WORKERS` processes) and Caddy for HTTPS.
Commands use `seticommons.org`, project `my-project` and zone `europe-west4-a`; replace them.
Day-to-day maintainer work (review queue, bans, drain switch) is in [OPERATIONS.md](OPERATIONS.md).

The Compose stack includes a separate AASTeX renderer. Both app replicas use
`OPENSETI_PDF_SOCKET=/renderer/pdf.sock` on a private volume. Build the renderer
with `docker compose --env-file deploy/.env -f deploy/docker-compose.yml build pdf`
or use `scripts/deploy.sh`. The worker image downloads a checksum-pinned AAS class
at build time. The running worker has no network, credentials, uploads or database.
It caches up to 64 MiB of compiled PDFs in memory. Restarting it clears the cache.

Check a public report's `/contributions/ID/draft.pdf` response after deployment.
Without the socket, PDF requests return 503 while HTML, AASTeX and ZIP downloads
remain available. A deployment from before v2.1 needs a renderer image built on
first upgrade. For rollback, restore the previous Compose and deploy files along
with the app tag.

## 1. Machine, address and firewall

| | Normal | Launch week |
|---|---|---|
| Machine | `e2-standard-4` (4 vCPU, 16 GB) | `e2-standard-8` (8 vCPU, 32 GB) |
| `OPENSETI_WORKERS` / `OPENSETI_DB_POOL` | 4 / 25 | 8 / 12 |
| Disk | 100 GB+ `pd-balanced` | same disk |

The free trial allows at most 8 vCPUs running at once, so `e2-standard-8` is the largest launch machine.

```bash
gcloud config set project my-project
gcloud compute addresses create openseti-ip --region europe-west4
gcloud compute addresses describe openseti-ip --region europe-west4 --format='value(address)'   # -> DNS

gcloud compute instances create openseti-1 --zone europe-west4-a \
  --machine-type e2-standard-4 \
  --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud \
  --boot-disk-size 100GB --boot-disk-type pd-balanced \
  --address openseti-ip --tags openseti

# SSH only from your own address; the default network's allow-ssh rule is open to the world.
gcloud compute firewall-rules delete default-allow-ssh
gcloud compute firewall-rules create openseti-ssh --allow tcp:22 --source-ranges 198.51.100.7/32 --target-tags openseti
gcloud compute firewall-rules create openseti-web --allow tcp:80,tcp:443 --source-ranges 0.0.0.0/0 --target-tags openseti
```

Allow artifact storage in the disk size: stage artifacts may grow to `OPENSETI_ARTIFACT_QUOTA_GB` (50 GB), and
local backups keep `KEEP_DAYS` days of database dumps and data-volume archives.

## 2. DNS before the first start

Create an `A` record `seticommons.org -> <static IP>` (and `AAAA` only if the VM has IPv6). Wait until
`dig +short seticommons.org` returns the address: Caddy requests the certificate on first start, and repeated
failed attempts run into Let's Encrypt rate limits.

## 3. Operating system

```bash
gcloud compute ssh openseti-1 --zone europe-west4-a
sudo -i

apt update && apt -y full-upgrade
apt -y install ca-certificates curl git ufw fail2ban unattended-upgrades rclone

# Docker Engine and the compose v2 plugin from Docker's repository
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  > /etc/apt/sources.list.d/docker.list
apt update && apt -y install docker-ce docker-ce-cli containerd.io docker-compose-plugin
docker compose version

dpkg-reconfigure -f noninteractive unattended-upgrades       # security updates daily
ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable
systemctl enable --now fail2ban                              # the sshd jail is on by default on Ubuntu
```

Ports published by Docker (80, 443) bypass ufw; the GCP firewall rules above are the real boundary. Nothing else
is published: Postgres and the app's port 8000 stay on the compose network.

SSH hardening (`gcloud compute ssh` uses keys, so passwords can go):

```bash
cat > /etc/ssh/sshd_config.d/90-openseti.conf <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
EOF
sshd -t && systemctl reload ssh
```

## 4. Code and secrets

The repository is private: add a read-only deploy key for the VM on GitHub, then check out a release tag.

```bash
git clone git@github.com:<owner>/<repo>.git /opt/openseti
cd /opt/openseti && git checkout v1.0.0           # a tag, never a moving branch
cp deploy/.env.example deploy/.env && chmod 600 deploy/.env
```

Edit `deploy/.env`:

| Variable | Value |
|---|---|
| `OPENSETI_DOMAIN`, `OPENSETI_BASE_URL` | `seticommons.org`, `https://seticommons.org` |
| `OPENSETI_ACME_EMAIL` | A real mailbox for Let's Encrypt (required; compose refuses to start without it) |
| `POSTGRES_PASSWORD` | `openssl rand -hex 32` (hex only: it is placed inside `DATABASE_URL`) |
| `OPENSETI_ADMIN_TOKEN` | `openssl rand -hex 32` |
| `OPENSETI_SIGNING_KEY` | `openssl genpkey -algorithm ed25519 -outform DER \| tail -c 32 \| base64` |
| `OPENSETI_IMAGE_TAG` | The checked-out tag, e.g. `v1.0.0` (uncomment the line) |
| `OPENSETI_WORKERS`, `OPENSETI_DB_POOL` | See the table in section 1 |

The signing-key command prints base64 of the raw 32-byte Ed25519 private key, which is what the app reads (the
PKCS#8 DER form OpenSSL writes is a fixed 16-byte header followed by those 32 bytes). Alternatives:
`python scripts/genkey.py` on a machine with `cryptography`, or the image's own `cryptography` once it is built
(`scripts/` is not copied into the image):

```bash
docker compose -f deploy/docker-compose.yml --env-file deploy/.env run --rm --no-deps app python -c \
  "import base64;from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K;from cryptography.hazmat.primitives import serialization as s;print(base64.b64encode(K.generate().private_bytes(s.Encoding.Raw,s.PrivateFormat.Raw,s.NoEncryption())).decode())"
```

Store the signing key, admin token and Postgres password in a password manager as well. Every certificate the
service issues is checked against the signing key's public key (`GET /api/v1/pubkey`), so it must never change.

## 5. First start and checks

```bash
cd /opt/openseti
alias dc='docker compose -f /opt/openseti/deploy/docker-compose.yml --env-file /opt/openseti/deploy/.env'
dc up -d --build
dc ps                                   # db and app "healthy", caddy "running"
dc logs app | grep -E 'seed loaded|ERROR|Traceback'
dc logs caddy | grep -i certificate     # "certificate obtained successfully"
curl -fsS https://seticommons.org/healthz
curl -fsS https://seticommons.org/api/v1/status | python3 -m json.tool | head -30   # seeded counts > 0
curl -fsS https://seticommons.org/api/v1/pubkey                                      # matches your key
curl -fsS https://seticommons.org/join.txt | head
```

Caddy sets `Strict-Transport-Security: max-age=604800` on the serving host.
Verify with `curl -fsS -D - -o /dev/null https://seticommons.org/healthz` after a reload.
The seven-day policy excludes subdomains and preload. To retire the policy, serve
`max-age=0` over valid HTTPS before withdrawing TLS.

The app logs one access line per request (`openseti.access`, with the client address used for rate limits) and
its own `openseti.*` messages. Docker keeps at most 5 x 50 MB of logs per service.

## 6. Backups and the restore drill

Backup and restore need Python 3 and Docker Compose v2 with JSON configuration output.
The scripts resolve the named `/data` mount from Compose. Backups cross-check the actual
mount of each running app and stop on a mismatch. Check that at least one copy is running
before taking a backup. The default project uses `seticommons_appdata`.
For installations upgraded from v1.1.5 or earlier, take a fresh backup and verify both
archives. Old application archives may contain an empty volume with the previous name.

`scripts/backup.sh` writes `openseti-db-<stamp>.dump` (pg_dump custom format) and
`openseti-appdata-<stamp>.tar.gz` (the `/data` volume) to `/var/backups/openseti`, deletes local copies older
than `KEEP_DAYS`, and copies the new files to `RCLONE_REMOTE`. Keep the remote off GCP (for example Backblaze B2):
a GCS bucket stops with the trial too.

```bash
rclone config                     # as root: create remote "b2" with an application key limited to one private bucket
rclone lsd b2:                    # the bucket is listed
install -m 644 deploy/openseti.cron /etc/cron.d/openseti   # edit RCLONE_REMOTE / KEEP_DAYS in it first
OPENSETI_DIR=/opt/openseti RCLONE_REMOTE=b2:openseti-backups/vm1 scripts/backup.sh   # first run by hand
rclone ls b2:openseti-backups/vm1
```

Set a lifecycle rule on the bucket (for example keep 30 days). The archives contain contributor data and, if
`OPENSETI_SIGNING_KEY` was ever left empty, `signing_key.b64`; keep the bucket private, or wrap the remote in
`rclone crypt`.

Restore drill (before launch, then monthly): a scratch VM with sections 3 and 4 done, `OPENSETI_DOMAIN=localhost`
in its `deploy/.env` so Caddy does not ask Let's Encrypt for the production name, and the production
`OPENSETI_SIGNING_KEY`.

```bash
rclone copy b2:openseti-backups/vm1 /var/backups/openseti --include '*20261210T031500Z*'
scripts/restore.sh -y /var/backups/openseti/openseti-db-20261210T031500Z.dump \
                      /var/backups/openseti/openseti-appdata-20261210T031500Z.tar.gz
curl -fsSk https://localhost/healthz && curl -fsSk https://localhost/api/v1/status   # counts match production
```

Delete the scratch VM afterwards.

## 7. Monitoring and alerts

Uptime, from outside GCP so it survives a stopped project: a free UptimeRobot account with two HTTPS monitors,
`https://seticommons.org/healthz` and `https://seticommons.org/api/v1/status` (keyword `"accepting"`),
5-minute interval, email alerts. A GCP uptime check (Monitoring > Uptime checks) on the same URLs is a second
opinion while the project is active.

Machine metrics, with the Ops Agent:

```bash
curl -sSO https://dl.google.com/cloudagents/add-google-cloud-ops-agent-repo.sh
bash add-google-cloud-ops-agent-repo.sh --also-install && rm add-google-cloud-ops-agent-repo.sh
systemctl status google-cloud-ops-agent --no-pager
```

In Monitoring > Alerting create policies on the VM, each notifying your email channel:

| Metric | Condition |
|---|---|
| `agent.googleapis.com/disk/percent_used` (device `/`) | > 80 % for 5 min |
| `compute.googleapis.com/instance/cpu/utilization` | > 85 % for 15 min |
| `agent.googleapis.com/memory/percent_used` (state `used`) | > 90 % for 10 min |
| Uptime check failure | 2 consecutive failures |

## 8. Launch-day watch list

```bash
dc ps                                                   # all healthy, no restarts
docker stats --no-stream                                # CPU and memory per container
dc logs -f --since 10m app | grep -E ' 5[0-9][0-9] |ERROR|Traceback'
dc logs --since 10m app | grep -c '" 429 '              # rate limiting; raise OPENSETI_IP_RPM for shared lab addresses
dc logs --since 10m app | grep -c '" 503 '              # "busy": pool exhausted or desk shedding
dc exec db psql -U openseti -c "select count(*), state from pg_stat_activity group by state"
df -h / && du -sh /var/lib/docker/volumes/openseti_*    # disk, artifacts
curl -fsS https://seticommons.org/api/v1/status    # contributors, leases, accepting
```

If connections approach `POSTGRES_MAX_CONNECTIONS`, lower `OPENSETI_DB_POOL` or raise the limit (both in
`deploy/.env`), then `dc up -d`. The drain switch ([OPERATIONS.md](OPERATIONS.md)) stops new work without downtime.

## 9. Resizing the VM

The disk and static IP stay; the service is down for a minute or two.

```bash
gcloud compute instances stop openseti-1 --zone europe-west4-a
gcloud compute instances set-machine-type openseti-1 --zone europe-west4-a --machine-type e2-standard-8
gcloud compute instances start openseti-1 --zone europe-west4-a
```

Containers restart on boot (`restart: unless-stopped`). Then set `OPENSETI_WORKERS` and `OPENSETI_DB_POOL` for
the new size (section 1), and the Postgres memory settings if RAM changed (`POSTGRES_SHARED_BUFFERS` about 1/4
of RAM, `POSTGRES_EFFECTIVE_CACHE_SIZE` about 2/3), and run `dc up -d`. Growing the disk:
`gcloud compute disks resize openseti-1 --size 200GB --zone europe-west4-a`; Ubuntu grows the file system on reboot.

## 10. Deploy and roll back

The site runs two identical app copies (`app`, `app2`). `scripts/deploy.sh` builds the new image first, then
restarts the copies one at a time; Caddy sends every request to whichever copy is up, so visitors and agents see
no interruption. Each build is tagged `openseti:$OPENSETI_IMAGE_TAG`, so older images stay on the VM for rollback.

Before deploying, set the version in `pyproject.toml` and publish the same annotated release tag
in both repositories. Each tag must point to that repository's own release commit. Run the check
below in each checkout with the intended release checked out. Build the production archive from
the private tag only, since the public corpus omits restricted metadata.

```bash
set -e
TAG=v$(python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')
test "$(git rev-parse HEAD)" = "$(git rev-parse "$TAG^{commit}")"
test "$(git rev-parse HEAD)" = "$(git ls-remote origin "refs/tags/$TAG^{}" | cut -f1)"
# In the private checkout only
git archive --format=tar.gz -o "../seticommons-$TAG.tar.gz" "$TAG"
```

Transfer the archive to the VM. Use the same tag on the VM and update `RELEASE` only after both
replicas pass their health checks and the API reports the expected version.

```bash
set -e
cd /opt/openseti
TAG=v1.6.2                                       # replace with the verified tag
PREV=$(cat RELEASE)
sudo scripts/backup.sh                           # dump taken right before the change
tar xzf ~/seticommons-"$TAG".tar.gz
sed -i "s/^#\?OPENSETI_IMAGE_TAG=.*/OPENSETI_IMAGE_TAG=$TAG/" deploy/.env
scripts/deploy.sh
curl -fsS https://seticommons.org/healthz
test "$TAG" = "v$(curl -fsS https://seticommons.org/api/v1/status | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')"
echo "$TAG" > RELEASE
```

When upgrading from v3.2.0 or earlier, or after restoring a backup from such a version, save the permanent GitHub
IDs of older accounts once. Until then their owners cannot sign in or recover a key with GitHub. API keys work
throughout. The first command only counts, the second saves:

```bash
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T app python -m openseti.github_ids
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T app python -m openseti.github_ids --apply
```

Roll back to the previous image (deploy.sh reuses an image whose tag already exists instead of rebuilding):

```bash
sed -i "s/^OPENSETI_IMAGE_TAG=.*/OPENSETI_IMAGE_TAG=$PREV/" deploy/.env
scripts/deploy.sh
echo "$PREV" > RELEASE
```

Only a change to `deploy/Caddyfile` restarts the proxy, which refuses connections for about a second.

Startup only adds missing tables and indexes, so an older version normally runs on the newer schema. If it does
not, restore the `pre-deploy` dump with `scripts/restore.sh -y <dump>` (this loses writes made since the
backup). Prune old images now and then, keeping the last few: `docker image ls openseti`.

## 11. When the free trial ends

At the end of the 90 days (or when the credit runs out) GCP stops the VMs; the project's resources are deleted
about 30 days later unless the billing account is upgraded. Before day 90 either:

- upgrade to a paid billing account (Billing > Upgrade); the VM keeps running with its disk and IP, or
- move: create the new machine (any provider), run sections 3 to 5 there with the same `deploy/.env` secrets,
  enable the drain switch, take a final `scripts/backup.sh`, restore it on the new machine, switch DNS, and
  re-point the uptime monitors.

Either way the off-GCP backups (section 6) and the secrets in your password manager are what let the service
be rebuilt anywhere.

## Paper metadata from NASA ADS

The public repository's `seed/corpus/papers.jsonl` withholds the details of 1,359 papers that reached the corpus only
through the NASA ADS API (their titles show as "details withheld"), because the ADS terms do not allow redistributing
them. Deploy the production site from the private repository, which has the full file, or rebuild it with your own
ADS token (`scripts/corpus/ads.py`, then `scripts/corpus/build_corpus.py`). Bulk exports (`/api/v1/export/papers.json`)
always withhold those details; the site's pages show them with a link to ADS.
