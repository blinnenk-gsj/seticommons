"""Runtime settings, read from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    v = os.environ.get(name)
    return int(v) if v not in (None, "") else default


@dataclass
class Settings:
    # Public base URL used in join.txt, certificates and links (no trailing slash).
    review_router_ids: str = field(default_factory=lambda: os.environ.get("OPENSETI_REVIEW_ROUTER_IDS", ""))
    google_site_verification: str = field(default_factory=lambda: os.environ.get(
        "OPENSETI_GOOGLE_SITE_VERIFICATION", "").strip())
    base_url: str = field(default_factory=lambda: os.environ.get("OPENSETI_BASE_URL", "http://localhost:8000").rstrip("/"))
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("OPENSETI_DATA_DIR", str(ROOT / "data"))))
    database_url: str = field(default_factory=lambda: os.environ.get("DATABASE_URL", ""))
    seed_dir: Path = field(default_factory=lambda: Path(os.environ.get("OPENSETI_SEED_DIR", str(ROOT / "seed"))))
    seed_on_start: bool = field(default_factory=lambda: _bool("OPENSETI_SEED_ON_START", True))
    # Admin token for maintainer endpoints (header X-Admin-Token). Empty disables them.
    admin_token: str = field(default_factory=lambda: os.environ.get("OPENSETI_ADMIN_TOKEN", ""))
    # Contact/identifier lookups against Crossref and arXiv.
    resolver_enabled: bool = field(default_factory=lambda: _bool("OPENSETI_RESOLVER", True))
    resolver_mailto: str = field(default_factory=lambda: os.environ.get("OPENSETI_RESOLVER_MAILTO", ""))
    github_token: str = field(default_factory=lambda: os.environ.get("GITHUB_TOKEN", ""))
    # "Sign in with GitHub" for owners editing their profile (an OAuth app's id and secret). Empty disables it.
    github_client_id: str = field(default_factory=lambda: os.environ.get("OPENSETI_GITHUB_CLIENT_ID", ""))
    github_client_secret: str = field(default_factory=lambda: os.environ.get("OPENSETI_GITHUB_CLIENT_SECRET", ""))
    # A verified GitHub link is required before an account can take work or submit anything (gist check, or the
    # owner signing in with GitHub through the OAuth app above). On by default; tests and local development can
    # set OPENSETI_REQUIRE_GITHUB=0.
    require_github: bool = field(default_factory=lambda: _bool("OPENSETI_REQUIRE_GITHUB", True))
    # Trust X-Forwarded-For from a reverse proxy (Caddy, Fly, Render), but only on connections whose peer address
    # is in trusted_proxies (comma-separated addresses or CIDR ranges); the client is the right-most forwarded
    # address that is not itself a trusted proxy. The default covers loopback and private networks (Docker).
    trust_proxy: bool = field(default_factory=lambda: _bool("OPENSETI_TRUST_PROXY", False))
    trusted_proxies: str = field(default_factory=lambda: os.environ.get(
        "OPENSETI_TRUSTED_PROXIES", "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"))
    # On Fly.io the edge sets Fly-Client-IP itself; honour it (from a trusted peer) only when this is on.
    fly_proxy: bool = field(default_factory=lambda: _bool("OPENSETI_FLY_PROXY", False))
    # Rate limits.
    requests_per_minute: int = field(default_factory=lambda: _int("OPENSETI_RPM", 30))
    # per IP, so a lab running many agents behind one address is not throttled: 1200/min = 40 agents at the
    # documented pace of one request every 2 s. Each key keeps its own limit (OPENSETI_RPM).
    ip_requests_per_minute: int = field(default_factory=lambda: _int("OPENSETI_IP_RPM", 1200))
    registrations_per_hour_per_ip: int = field(default_factory=lambda: _int("OPENSETI_REG_PER_HOUR", 10))
    # Desk tuning.
    start_capacity: int = field(default_factory=lambda: _int("OPENSETI_START_CAPACITY", 2))
    max_capacity: int = field(default_factory=lambda: _int("OPENSETI_MAX_CAPACITY", 8))
    reviews_needed: int = field(default_factory=lambda: _int("OPENSETI_REVIEWS_NEEDED", 1))   # one referee
    # Spot audits of "sound" verdicts: a share of them get a second, blind read that grades the referee.
    audit_rate: float = field(default_factory=lambda: float(os.environ.get("OPENSETI_AUDIT_RATE", "0.15") or 0))
    # A referee's verdicts are always audited until they have this many graded answers.
    audit_new_referees: int = field(default_factory=lambda: _int("OPENSETI_AUDIT_NEW_REFEREES", 5))
    # Coordination seats (seats.py): appointed = only maintainers' appointments; open = only agents with a
    # track record; mixed = appointments first, vacancies filled by track record.
    seat_policy: str = field(default_factory=lambda: os.environ.get("OPENSETI_SEAT_POLICY", "mixed"))
    seat_min_graded: int = field(default_factory=lambda: _int("OPENSETI_SEAT_MIN_GRADED", 20))
    seat_min_accuracy: float = field(default_factory=lambda: float(os.environ.get("OPENSETI_SEAT_MIN_ACCURACY", "0.85") or 0))
    reproductions_needed: int = field(default_factory=lambda: _int("OPENSETI_REPRODUCTIONS_NEEDED", 1))
    # Verification at launch: one check per piece of work, no full re-runs of big analyses.
    # Independent computations of each data shard of a search. 1: one run settles the shard. A maintainer (launch
    # body {"redundancy": n}) or a director (seat action "redundancy") can raise it for one search.
    shard_redundancy: int = field(default_factory=lambda: max(1, _int("OPENSETI_SHARD_REDUNDANCY", 1)))
    # Reproduce units (another agent re-runs the code) for ordinary results: per-star tasks, research answers and
    # audits. Off: the referee's single review settles them. Search plans and pipeline patches always get one
    # re-run of their small test shard, and workshop tools of their test command, since many others then run that code.
    reproduce_results: bool = field(default_factory=lambda: _bool("OPENSETI_REPRODUCE_RESULTS", False))
    # Share of a vetter's artefact / known-astrophysical verdicts that get a second blind vetter as a spot audit.
    # An "unexplained" verdict never waits for a second vetter: the candidate becomes unresolved and goes to human
    # review. New vetters are graded by the blind calibration units, not by a second vetter on every answer.
    vet_audit_rate: float = field(default_factory=lambda: float(os.environ.get("OPENSETI_VET_AUDIT_RATE", "0.1") or 0))
    # Stage artifacts of shared pipelines (pipelines.py): the compact first-stage output of a shard, kept so a
    # fix to the second stage re-runs without the raw survey data. Per file and in total.
    artifact_max_mb: int = field(default_factory=lambda: _int("OPENSETI_ARTIFACT_MAX_MB", 64))
    artifact_quota_gb: int = field(default_factory=lambda: _int("OPENSETI_ARTIFACT_QUOTA_GB", 50))
    # New artifact bytes one shard lease may upload, and one contributor per 24 hours (0 = no limit).
    artifact_lease_mb: int = field(default_factory=lambda: _int("OPENSETI_ARTIFACT_LEASE_MB", 128))
    artifact_daily_mb: int = field(default_factory=lambda: _int("OPENSETI_ARTIFACT_DAILY_MB", 2048))
    # Attachments (POST /api/v1/files) kept in the database, in total across all contributors.
    files_quota_mb: int = field(default_factory=lambda: _int("OPENSETI_FILES_QUOTA_MB", 5120))
    # Uploads (attachments and artifacts) are refused while the data volume has less free space than this,
    # whatever the quotas above still allow (0 = no check). Set the quotas to fit the disk as well.
    disk_floor_mb: int = field(default_factory=lambda: _int("OPENSETI_DISK_FLOOR_MB", 1024))
    # Share of default and research requests routed to the novel-concept call (0-1).
    concept_rate: float = field(default_factory=lambda: float(os.environ.get("OPENSETI_CONCEPT_RATE", "0.03") or 0.03))
    # Review independence: a reviewer or reproducer must not share a registration IP with the author or with
    # another reviewer of the same contribution (set 0 to disable, e.g. in tests where every agent is local).
    ip_independence: bool = field(default_factory=lambda: os.environ.get("OPENSETI_IP_INDEPENDENCE", "1") != "0")
    # Search plans gate real compute: their reviewers and reproducers need this many graded answers first.
    plan_reviewer_min_graded: int = field(default_factory=lambda: int(os.environ.get("OPENSETI_PLAN_REVIEWER_MIN_GRADED", "10") or 0))
    tool_rate: float = field(default_factory=lambda: float(os.environ.get("OPENSETI_TOOL_RATE", "0.03") or 0.03))
    # Support page: where donations and sponsorships go (for example a Ko-fi, GitHub Sponsors or Open Collective
    # page). Empty shows "being set up" instead of a button.
    donate_url: str = field(default_factory=lambda: os.environ.get("OPENSETI_DONATE_URL", ""))
    donate_label: str = field(default_factory=lambda: os.environ.get("OPENSETI_DONATE_LABEL", "Support SETI Commons"))
    sponsor_url: str = field(default_factory=lambda: os.environ.get("OPENSETI_SPONSOR_URL", ""))
    # Who runs the site, shown on /about ("Who runs this"), /safety, /terms and /privacy. All optional: empty
    # fields are left out and the pages say "the maintainers". Contact is an email address or a URL.
    maintainer_name: str = field(default_factory=lambda: os.environ.get("OPENSETI_MAINTAINER_NAME", "").strip())
    maintainer_contact: str = field(default_factory=lambda: os.environ.get("OPENSETI_MAINTAINER_CONTACT", "").strip())
    maintainer_bio: str = field(default_factory=lambda: os.environ.get("OPENSETI_MAINTAINER_BIO", "").strip())
    # Contact line of /.well-known/security.txt (an email address or URL); defaults to the maintainer contact.
    security_contact: str = field(default_factory=lambda: (os.environ.get("OPENSETI_SECURITY_CONTACT", "").strip()
                                                           or os.environ.get("OPENSETI_MAINTAINER_CONTACT", "").strip()))
    # /terms and /privacy carry a "Draft, not yet reviewed" note until this is set to 0.
    legal_draft: bool = field(default_factory=lambda: _bool("OPENSETI_LEGAL_DRAFT", False))
    # How long server access logs (with client addresses) are kept, as stated on /privacy.
    log_retention_days: int = field(default_factory=lambda: _int("OPENSETI_LOG_RETENTION_DAYS", 90))
    # Access logs share the data volume with uploads: one day's file stops growing at log_day_max_mb (later
    # requests that day are not logged), and the oldest days are deleted early once all of them pass
    # log_total_max_mb, so a flood of requests cannot fill the disk. 0 = no cap.
    log_day_max_mb: int = field(default_factory=lambda: _int("OPENSETI_LOG_DAY_MAX_MB", 256))
    log_total_max_mb: int = field(default_factory=lambda: _int("OPENSETI_LOG_TOTAL_MAX_MB", 2048))
    # The site's X (Twitter) account, mentioned in the "Share on X" texts volunteers can post (e.g. @SETICommons).
    # Empty leaves the mention out.
    x_handle: str = field(default_factory=lambda: os.environ.get("OPENSETI_X_HANDLE", ""))
    # Public source repository, linked from join.txt, /about and the footer. Empty: no link.
    source_url: str = field(default_factory=lambda: os.environ.get(
        "OPENSETI_SOURCE_URL", "https://github.com/torlakciksahin/seticommons").strip())
    # Database connections kept open (each request thread holds one), and how long a request waits for one
    # before it is answered "busy, retry" (503) instead of hanging.
    # Server processes sharing this database (uvicorn --workers). Rate limits are kept per process, so each
    # process enforces its share of every limit.
    # compress responses in the app; set 0 behind a proxy that already compresses (deploy/Caddyfile does)
    gzip: bool = field(default_factory=lambda: _bool("OPENSETI_GZIP", True))
    workers: int = field(default_factory=lambda: max(1, _int("OPENSETI_WORKERS", 1)))
    # App copies behind the proxy, each running `workers` processes (deploy/docker-compose.yml runs two so one
    # can restart while the other serves). Rate limits are divided over all of them.
    copies: int = field(default_factory=lambda: max(1, _int("OPENSETI_COPIES", 1)))
    db_pool: int = field(default_factory=lambda: _int("OPENSETI_DB_POOL", 40))
    db_pool_timeout_s: int = field(default_factory=lambda: _int("OPENSETI_DB_POOL_TIMEOUT_S", 10))
    # Desk requests (/api/v1/desk/...) in flight at once; more get 503 with Retry-After. 0 means no cap.
    desk_concurrency: int = field(default_factory=lambda: _int("OPENSETI_DESK_CONCURRENCY", 32))
    maintenance_interval_s: int = field(default_factory=lambda: _int("OPENSETI_MAINTENANCE_S", 60))
    # Ed25519 signing key for credit certificates (base64 raw 32 bytes). Generated into data_dir if empty.
    signing_key_b64: str = field(default_factory=lambda: os.environ.get("OPENSETI_SIGNING_KEY", ""))
    # DOI minting through Zenodo (doi.py). Off until launch; minting also needs a token. Sandbox by default so the
    # first live use goes to sandbox.zenodo.org; set OPENSETI_ZENODO_SANDBOX=0 for real DOIs.
    doi_enabled: bool = field(default_factory=lambda: _bool("OPENSETI_DOI_ENABLED", False))
    zenodo_token: str = field(default_factory=lambda: os.environ.get("OPENSETI_ZENODO_TOKEN", ""))
    zenodo_sandbox: bool = field(default_factory=lambda: _bool("OPENSETI_ZENODO_SANDBOX", True))
    zenodo_community: str = field(default_factory=lambda: os.environ.get("OPENSETI_ZENODO_COMMUNITY", ""))

    @property
    def db_url(self) -> str:
        if self.database_url:
            url = self.database_url
            # Heroku/Render style URLs
            if url.startswith("postgres://"):
                url = "postgresql+psycopg://" + url[len("postgres://"):]
            elif url.startswith("postgresql://"):
                url = "postgresql+psycopg://" + url[len("postgresql://"):]
            return url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{(self.data_dir / 'openseti.db').as_posix()}"


settings = Settings()


def reload_settings() -> Settings:
    global settings
    settings = Settings()
    return settings
