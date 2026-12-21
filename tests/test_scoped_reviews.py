"""An author-specific request must never consume the general queue."""
import pytest

from openseti import config
from openseti.db import session_scope
from openseti.models import Contributor, Lease
from openseti.static import seticommons
from test_research_flow import contribution, lease_problem, review

PATH = "/api/v1/desk/next-review"


def submit(agent):
    lease = lease_problem(agent)["lease"]["id"]
    return agent.answer(lease, contribution(code_url=None, commit=None, outputs=[])).json()["contribution"]["id"]


def designate(monkeypatch, agent):
    with session_scope() as db:
        uid = db.query(Contributor).filter_by(handle=agent.handle).one().id
    monkeypatch.setattr(config.settings, "review_router_ids", str(uid))


def test_scoped_batch(client, agents, monkeypatch):
    alice, bob, ref, other = agents("alice", "bob", "referee", "other")
    older = submit(alice)
    wanted = submit(bob)
    with session_scope() as db:
        db.query(Contributor).filter_by(handle="bob").one().github_login = "public-bob"
    designate(monkeypatch, ref)
    assert other.get(PATH, author="bob").status_code == 403
    assert ref.get(PATH, author="bob", track="review").status_code == 400
    assert ref.get("/api/v1/desk/next", author="bob").status_code == 400
    item = ref.get(PATH, author="@PUBLIC-bob", model="test-model").json()
    assert item["unit"]["contribution"]["id"] == wanted
    assert ref.answer(item["lease"]["id"], review()).status_code == 200
    designate(monkeypatch, other)
    with session_scope() as db:
        baseline = db.query(Lease).count()
    for name in ("public-bob", "other", "unknown"):
        empty = other.get(PATH, author=name)
        assert empty.status_code == 404 and empty.json()["stop"] and "retry-after" not in empty.headers
    with session_scope() as db:
        assert db.query(Lease).count() == baseline
    assert ref.next(track="review").json()["unit"]["contribution"]["id"] == older
    assert other.next(track="review").json()["unit"]["contribution"]["id"] == wanted


def test_independence_and_cooldown(client, agents, monkeypatch):
    author, ref = agents("author", "referee")
    submit(author)
    designate(monkeypatch, ref)
    with session_scope() as db:
        db.query(Contributor).update({"register_ip": "192.0.2.123"})
    with monkeypatch.context() as paused:
        paused.setattr("openseti.controls.disabled_kinds", lambda: {"review"})
        assert ref.get(PATH, author="author").json()["stop"] is True
    monkeypatch.setattr(config.settings, "ip_independence", True)
    assert ref.get(PATH, author="author").status_code == 404
    monkeypatch.setattr(config.settings, "ip_independence", False)
    lease = ref.get(PATH, author="author").json()["lease"]["id"]
    assert ref.post("/api/v1/desk/release", lease=lease, reason="other").status_code == 200
    assert ref.get(PATH, author="author").status_code == 404


@pytest.mark.parametrize("status", [404, 429])
def test_client_stops(monkeypatch, status):
    calls = []

    def request(method, path, params, retries):
        calls.append((method, path, params, retries))
        return status, {}

    monkeypatch.setattr(seticommons, "call", request)
    with pytest.raises(SystemExit):
        seticommons.main(["review-next", "--author", "bob", "--model", "example"])
    assert calls == [("GET", PATH, {"author": "bob", "model": "example"}, 0)]
