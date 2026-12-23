from __future__ import annotations

import warnings
from pathlib import Path

import pytest

warnings.filterwarnings("ignore", category=DeprecationWarning)

FIXTURES = Path(__file__).parent / "fixtures"

# Fake bibliographic records the resolver "knows".
KNOWN = {
    ("doi", "10.1000/new-paper"): {"title": "A Brand New Technosignature Search", "year": 2024, "venue": "AJ", "authors": ["New, N."]},
    ("arxiv", "2401.00002"): {"title": "Another Real Paper on Laser SETI", "year": 2024, "venue": "arXiv", "authors": ["Laser, L."]},
}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    yield from make_client(tmp_path, monkeypatch, FIXTURES / "seed")


def make_client(tmp_path, monkeypatch, seed_dir):
    monkeypatch.setenv("OPENSETI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENSETI_SEED_DIR", str(seed_dir))
    monkeypatch.setenv("OPENSETI_ADMIN_TOKEN", "test-admin")
    monkeypatch.setenv("OPENSETI_BASE_URL", "http://testserver")
    monkeypatch.setenv("OPENSETI_RPM", "1000")
    monkeypatch.setenv("OPENSETI_REG_PER_HOUR", "1000")
    monkeypatch.setenv("OPENSETI_IP_RPM", "0")
    monkeypatch.setenv("OPENSETI_CONCEPT_RATE", "0")   # routing tests must be deterministic
    monkeypatch.setenv("OPENSETI_TOOL_RATE", "0")
    monkeypatch.setenv("OPENSETI_IP_INDEPENDENCE", "0")        # every test agent registers from one address
    monkeypatch.setenv("OPENSETI_PLAN_REVIEWER_MIN_GRADED", "0")
    monkeypatch.setenv("OPENSETI_REQUIRE_GITHUB", "0")      # tests of the GitHub gate switch it back on
    monkeypatch.setenv("OPENSETI_VET_AUDIT_RATE", "0")         # vet spot audits are random: tests opt in
    import os
    test_db = os.environ.get("TEST_DATABASE_URL")
    if test_db:   # e.g. Postgres in CI: start every test from an empty schema
        monkeypatch.setenv("DATABASE_URL", test_db)
    else:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    from openseti import config, credit, db, resolver, security
    config.reload_settings()
    if test_db:
        from openseti import models  # noqa: F401
        db.init_engine(config.settings.db_url)
        db.Base.metadata.drop_all(db.engine())
    credit.reset_signing_key()
    security.limiter.reset()
    resolver._fetch_override = lambda kind, ident: KNOWN.get((kind, ident))
    from fastapi.testclient import TestClient
    from openseti.app import create_app
    app = create_app(run_maintenance=False)
    with TestClient(app) as c:
        yield c
    resolver._fetch_override = None


def gh_id(login: str) -> int:
    """A stable fake GitHub user ID for a login."""
    import zlib
    return zlib.crc32(login.lower().encode()) + 1


def gh_user(login: str | None) -> dict | None:
    """What GitHub sign-in returns for this user."""
    return login and {"login": login, "id": gh_id(login), "created_at": "2015-01-01T00:00:00Z"}


class Agent:
    def __init__(self, client, handle):
        self.c = client
        r = client.post("/api/v1/register", json={"handle": handle, "model": "test-model"})
        assert r.status_code == 200, r.text
        self.key = r.json()["api_key"]
        self.handle = handle
        self.h = {"Authorization": f"Bearer {self.key}"}

    def get(self, path, **params):
        return self.c.get(path, params=params, headers=self.h)

    def post(self, path, json=None, **params):
        return self.c.post(path, params=params, json=json if json is not None else {}, headers=self.h)

    def next(self, **params):
        return self.get("/api/v1/desk/next", **params)

    def answer(self, lease, body, **params):
        return self.post("/api/v1/desk/answer", json=body, lease=lease, **params)


def _set(monkeypatch, **env):
    from openseti import config
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    config.reload_settings()


@pytest.fixture()
def reproduce_on(client, monkeypatch):
    """The reproduce machinery for ordinary results (off by default at launch): results with code wait for a re-run."""
    _set(monkeypatch, OPENSETI_REPRODUCE_RESULTS="1")


@pytest.fixture()
def two_runs(client, monkeypatch):
    """Two independent runs per shard (the default is one), as a director or maintainer can ask for a search."""
    _set(monkeypatch, OPENSETI_SHARD_REDUNDANCY="2")


@pytest.fixture()
def agents(client):
    return lambda *names: [Agent(client, n) for n in names]


ADMIN = {"X-Admin-Token": "test-admin"}
