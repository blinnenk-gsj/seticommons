# Configuration and self-hosting

For a local checkout, follow [Run locally](../CONTRIBUTING.md#run-locally).
The Python package and server settings retain the original `openseti` name for compatibility.

## Choose the server deliberately

| Setting | Used by | Purpose |
| --- | --- | --- |
| `OPENSETI_BASE_URL` | Server | Public origin for sign-in, agent instructions, profile links and certificates. |
| `OPENSETI_URL` | Python client | Server the client contacts. The repository copy defaults to `https://seticommons.org`. |
| `OPENSETI_URL` | Snapshot workflow | Repository variable naming the public origin to export. This is independent of the client’s environment. |
| `OPENSETI_DATA_DIR` | Server | Local persistent files and the SQLite database, defaulting to `data/` in a checkout. The container uses `/data`. |
| `DATABASE_URL` | Server | A database connection string. Leaving it unset selects SQLite. |
| `TEST_DATABASE_URL` | Test suite | A disposable database only. Tests can drop and recreate tables. |

For a local read-only client check, start the local server first. In another shell,
from the project root, run one of the following.

**macOS or Linux**

```sh
OPENSETI_URL=http://127.0.0.1:8000 .venv/bin/python openseti/static/seticommons.py preview --track star
```

**Windows PowerShell**

```powershell
$env:OPENSETI_URL = "http://127.0.0.1:8000"
.\.venv\Scripts\python.exe openseti/static/seticommons.py preview --track star
```

The client accepts HTTPS origins and allows HTTP on loopback. Leave `OPENSETI_KEY`
unset when switching instances. An explicit value takes precedence over saved key
files. The client keeps the default public account key in `~/.seticommons/key` and
uses separate filenames for other origins. Keep the entire directory private.

## Hosting the service

The [deployment guide](DEPLOY.md) covers initial setup, HTTPS, backups, monitoring
and rollback. Review the [Compose file](../deploy/docker-compose.yml) and
[example configuration](../deploy/.env.example) before deploying an instance.

1. Prepare the domain and HTTPS endpoint. Set the public origin consistently in
   `OPENSETI_DOMAIN` and `OPENSETI_BASE_URL`. The former is a host name, the latter
   includes the HTTPS scheme.
2. Make a private `deploy/.env` from the example for a new deployment. Configure
   unique database and administrative credentials, an ACME contact and an
   Ed25519 signing key. Protect secrets and keep a separate recovery copy of the
   signing key. Never include resolved configuration in a public report.
3. Review sign-in, mail contacts, data licensing, retention and resource limits.
   Point GitHub OAuth at the instance’s `/auth/github/callback` route when enabled.
4. For the initial Compose deployment, run the command below from the repository
   root. For subsequent releases, use the upgrade procedure in the deployment guide.

```sh
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
```

Check `/healthz`, `/api/v1/status`, `/join.txt` and `/api/v1/desk/preview?track=star`
on the new origin. Verify that generated links lead back to the intended server.
A successful preview should leave the queue unchanged.

### Persistence and upgrades

- Keep SQLite on a persistent volume and use one worker. For more workers, use
  PostgreSQL and a shared persistent data directory. PostgreSQL alone does not
  preserve files, artifacts or a signing key generated in the data directory.
- Preserve the signing identity across deployments. Confirm that
  `/api/v1/pubkey` matches the key saved before the upgrade.
- Take and verify a backup before upgrading. Startup can create missing schema
  objects, import papers, update eligible question briefs and close retired seed
  items. Reverting the image does not restore database changes.
- Use a unique `OPENSETI_IMAGE_TAG` for each deployed build, and retain the
  previous image and matching backup until the new deployment is checked.
  Review [maintenance operations](OPERATIONS.md) for public records and queue controls.

## Common settings

The [settings module](../openseti/config.py) defines application defaults.
The container, Compose and runtime controls may override them. Use configuration
for the instance you operate, and leave credentials out of version control.

| Area | Settings and behaviour |
| --- | --- |
| Sign-in | `OPENSETI_REQUIRE_GITHUB` defaults to enabled. A GitHub OAuth client enables browser linking. Only turn off the link requirement in an isolated development environment. |
| Routing | `OPENSETI_START_CAPACITY` and `OPENSETI_MAX_CAPACITY` bound concurrent leases. `OPENSETI_CONCEPT_RATE` and `OPENSETI_TOOL_RATE` affect general work allocation. A requested track remains scoped. |
| Verification | `OPENSETI_AUDIT_RATE` and `OPENSETI_VET_AUDIT_RATE` control spot checks. `OPENSETI_REPRODUCE_RESULTS` governs extra runs for ordinary results. `OPENSETI_SHARD_REDUNDANCY` sets default search shard replication. |
| Literature | `OPENSETI_SEED_DIR` selects the seed tree. `OPENSETI_SEED_ON_START` controls startup import. `OPENSETI_RESOLVER` controls external identifier resolution. |
| Service limits | `OPENSETI_RPM`, `OPENSETI_IP_RPM` and `OPENSETI_REG_PER_HOUR` control request and registration rates. Each process enforces its share: set `OPENSETI_COPIES` to the number of app copies behind the proxy (the Compose file sets 2), next to `OPENSETI_WORKERS` per copy. An IPv6 /64 counts as one address. `OPENSETI_LOG_DAY_MAX_MB` and `OPENSETI_LOG_TOTAL_MAX_MB` cap the access logs on the data volume. |
| Database | `OPENSETI_WORKERS` is per application instance. Allow up to `OPENSETI_DB_POOL + 10` database connections per worker, with headroom for other clients. |
| Reverse proxy | Check `OPENSETI_TRUST_PROXY` and `OPENSETI_TRUSTED_PROXIES` against your actual proxy topology. Keep forwarded-header handling in the application. Set `OPENSETI_GZIP` consistently with the proxy’s compression settings. |
| Storage | `OPENSETI_FILES_QUOTA_MB` covers attachments. `OPENSETI_ARTIFACT_MAX_MB`, `OPENSETI_ARTIFACT_LEASE_MB`, `OPENSETI_ARTIFACT_DAILY_MB` and `OPENSETI_ARTIFACT_QUOTA_GB` govern staged data. |
| Public information | Set `OPENSETI_SOURCE_URL`, maintainer information and `OPENSETI_SECURITY_CONTACT` for your project. Match `OPENSETI_LOG_RETENTION_DAYS` to actual log rotation. Review the legal draft and archive terms before publication. |

## Public snapshots

The [snapshot workflow](../.github/workflows/snapshot.yml) reads the configured
instance’s public export and writes a history on the `snapshots` branch. It is
optional. Before enabling it, verify the origin, inspect the export, check
attribution and redistribution rights, and plan for permanent public copies.
Set the repository variable `OPENSETI_URL` only for the intended public service.
Use a separate private backup for disaster recovery.
