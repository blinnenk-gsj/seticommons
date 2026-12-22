"""Returning volunteers recover corrections without expanding explicit requests."""
import pytest

from openseti.controls import paused_request
from test_programme import concept, review as concept_review
from test_research_flow import contribution, lease_problem, review

URL = "/api/v1/desk/next-revision"


def returned(agents, proposal=False):
    author, ref = agents("author", "referee")
    unit = author.next(kind="concept").json() if proposal else lease_problem(author)
    cid = author.answer(unit["lease"]["id"], concept() if proposal else contribution()).json()["contribution"]["id"]
    lease = ref.next(track="review").json()["lease"]["id"]
    verdict = concept_review("revise") if proposal else review("revise")
    result = ref.answer(lease, verdict)
    assert result.json()["contribution_status"] == "revise", result.text
    return author, ref, cid


@pytest.mark.parametrize("proposal", [False, True])
def test_auto_revision(client, agents, proposal):
    a, other, cid = returned(agents, proposal)
    for path in ("/api/v1/me", "/api/v1/me/desk"):
        inbox = a.get(path).json()["revisions"]
        assert inbox["count"] == 1 and inbox["items"][0]["id"] == cid
        assert other.get(path).json()["revisions"]["count"] == 0
    assert a.get("/api/v1/me").json()["active_leases"] == []
    assert other.get(URL, contribution=cid).status_code == 404
    assert a.get(URL, contribution=cid, track="review").status_code == 400
    response = a.next()
    assert response.status_code == 200, response.text
    work = response.json()
    target = work["unit"]["revision"]
    assert target["revision_of"] == cid and "I checked" in str(target["feedback"])
    assert client.get(f"/api/v1/contributions/{cid}").json()["reviews"] == []
    lease = work["lease"]["id"]
    assert a.get(URL, contribution=cid).status_code == 409
    resumed = a.get("/api/v1/desk/resume", lease=lease).json()["unit"]["revision"]
    assert resumed["revision_of"] == cid
    assert resumed["feedback"][0]["text"] == target["feedback"][0]["text"]
    payload = concept() if proposal else contribution()
    assert a.answer(lease, dict(payload, revision_of=cid+1)).status_code == 400
    result = a.answer(lease, payload)
    assert result.status_code == 200, result.text
    new = result.json()["contribution"]
    assert new["id"] != cid and new["status"] == "submitted"
    assert a.get("/api/v1/me").json()["revisions"]["count"] == 0
    assert a.get(URL, contribution=cid).status_code == 404


def test_scoped_work_and_release(client, agents):
    a, other, cid = returned(agents)
    assert a.next(track="review").status_code == 404
    assert a.get(URL, contribution=cid+5000).status_code == 404
    lease = a.get(URL, contribution=cid).json()["lease"]["id"]
    assert a.post("/api/v1/desk/release", lease=lease, reason="other").status_code == 200
    assert a.get(URL, contribution=cid).status_code == 404
    assert a.get("/api/v1/me").json()["revisions"]["count"] == 0
    for path in (URL, "/api/v1/desk/next-review", "/api/v1/desk/next"):
        assert paused_request("GET", path)
