"""End-to-end collective survey, blind review, and shared data contracts."""
from pathlib import Path

import pytest
from sqlalchemy import select

from openseti import db, surveys
from openseti.models import Problem
from openseti.units import ensure_problem_unit
from test_research_flow import contribution, review

ROOT = str(Path(__file__).resolve().parents[1] / "seed")
RADIO = "transit-radio"
RESULTS = "/api/v1/surveys/transit-radio/results"


@pytest.fixture
def sample(client, monkeypatch):
    data = dict(list(surveys.catalogue(ROOT).items())[:2])
    monkeypatch.setattr(surveys, "catalogue", lambda root: data)
    with db.session_scope() as s:
        assert surveys.seed_projects(s, ROOT) == 2
        assert surveys.seed_projects(s, ROOT) == 0
        for p in s.scalars(select(Problem).where(Problem.id.like("atlas-%"))):
            ensure_problem_unit(s, p)
    return data


def test_survey_selection():
    batches = surveys.catalogue(ROOT)
    assert len(batches) == 1020
    for slug in surveys.SURVEYS:
        subset = [v for v in batches.values() if v["survey"] == slug]
        hosts = [h for v in subset for h in v["hosts"]]
        assert len(set(hosts)) == len(hosts) == (742 if slug == "planet-alignments" else 3704)
        for item in subset:
            assert set(item["hosts"]) == {p["hostname"] for p in item["planets"]}
            if slug == "planet-alignments":
                for h in item["hosts"]:
                    assert sum(p["hostname"] == h for p in item["planets"]) >= 2


def test_survey_ownership_and_capacity(client, agents, sample):
    a, b, c = agents("radio-one", "radio-two", "radio-three")
    for path in ("/", "/surveys", "/surveys/transit-radio", "/problems/" + next(iter(sample)),
                 "/problems/horizon-transit-radio", "/api/v1/surveys"):
        assert client.get(path).status_code == 200, path
    assert "campaign=transit-radio" in client.get("/join.txt?campaign=transit-radio").text
    assert client.get("/surveys/unknown").status_code == 404
    assert client.get("/api/v1/surveys/unknown/results").status_code == 404
    assert a.next(campaign=RADIO, kind="review").status_code == 400
    pids = set()
    for agent in (a, b):
        response = agent.next(campaign=RADIO)
        assert response.status_code == 200, response.text
        data = response.json()
        unit = data["unit"]
        assert "survey_rows" in unit["answer_schema"]
        assert unit["problem"]["survey"]["unit"] == "minutes"
        pids.add(unit["problem"]["id"])
        assert agent.get("/api/v1/desk/resume", lease=data["lease"]["id"]).status_code == 200
    assert pids == set(sample)
    assert c.next(campaign=RADIO).status_code == 404
    assert c.next(problem="radio-test-problem").status_code == 200


def test_survey_aggregation_and_audit(client, agents, sample):
    a, b, c = agents("author", "referee", "auditor")
    data = a.next(campaign=RADIO).json()
    pid = data["unit"]["problem"]["id"]
    lease = data["lease"]["id"]
    rows = [dict(host=h, outcome="measured", value=i, source="https://example.org/data",
                 note="Timing fit to two measured epochs") for i, h in enumerate(sample[pid]["hosts"])]
    rows[-1].update(value=None, outcome="unavailable", note="Missing covariance information")
    for invalid in (None, rows[:-1], rows[1:] + [rows[-1]], [{**rows[0], "value": True}] + rows[1:],
                    [{**rows[0], "outcome": "excluded"}] + rows[1:], [{**rows[0], "source": "bad"}] + rows[1:]):
        assert a.answer(lease, contribution(survey_rows=invalid)).status_code in (400, 422)
    res = a.answer(lease, contribution(survey_rows=rows))
    assert res.status_code == 200, res.text
    assert client.get(RESULTS).json()["other_started"] == 1
    for reviewer in (b, c):
        assert client.get(RESULTS).json()["batches"] == []
        job = reviewer.next(kind="review")
        assert job.status_code == 200, job.text
        assert "notice" in job.json()["unit"]["contribution"]["survey_rows"]
        result = reviewer.answer(job.json()["lease"]["id"], review(n=3))
        assert result.status_code == 200, result.text
    result = client.get(RESULTS).json()
    assert result["measured_hosts"] == len(rows)-1
    assert result["checked"] == 1 and result["batches"][0]["rows"] == rows
    assert a.next(campaign=RADIO).json()["unit"]["problem"]["id"] != pid


def test_authenticated_read_headers(client, agents):
    a, = agents("reader")
    assert client.get("/api/v1/surveys").headers["access-control-allow-origin"] == "*"
    for auth in (a.h, {"X-API-Key": a.key}):
        r = client.get("/api/v1/surveys", headers=auth)
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert "access-control-allow-origin" not in r.headers
