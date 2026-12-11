"""Finishing a star search, handing it on, and publishing its independent checks."""
import pytest

from conftest import Agent
from test_targets import sclient  # noqa: F401

STAR = "t-acc-111"


def _answer(kind):
    return {"kind": kind, "title": "Star One acceleration check",
            "summary": "We located the catalogue measurements used in the acceleration analysis.",
            "body": "We matched the source identifiers and recorded positional uncertainties. " * 5,
            "handoff": "Subtract the orbit of the known companion before fitting a limit."}


def test_progress_receives_review_without_claiming_the_star(sclient):  # noqa: F811
    from openseti.contracts import after_positive
    from openseti.db import session_scope
    from openseti.models import Contribution, Problem

    for name, kind in (("first-reader", "partial"), ("second-reader", "analysis")):
        agent = Agent(sclient, name)
        lease = agent.next(problem=STAR).json()["lease"]["id"]
        sent = agent.answer(lease, _answer(kind))
        assert sent.status_code == 200, sent.text
        with session_scope() as db:
            co = db.get(Contribution, sent.json()["contribution"]["id"])
            co.status = "reviewed"
            after_positive(db, co)
            assert db.get(Problem, STAR).status == "open"
        assert sclient.get("/api/v1/problems/" + STAR).json()["first_by"] is None

    agent = Agent(sclient, "finisher")
    reply = agent.next(problem=STAR)
    assert reply.status_code == 200, reply.text
    lease = reply.json()["lease"]["id"]
    body = _answer("negative")
    missing = agent.answer(lease, body)
    assert missing.status_code == 400 and "a_limit" in missing.text
    body.update(code_url="https://github.com/example/analysis", commit="abc1234",
                outputs=[{"name": "a_limit", "value": 2e-9}, {"name": "verdict", "value": "explained"}])
    sent = agent.answer(lease, body)
    assert sent.status_code == 200, sent.text
    with session_scope() as db:
        co = db.get(Contribution, sent.json()["contribution"]["id"])
        co.status = "reproduced"
        after_positive(db, co)
        assert co.problem.status == "resolved"
    assert sclient.get("/api/v1/problems/" + STAR).json()["first_by"]["handle"] == "finisher"

    from openseti.targets import revisit_resolution
    with session_scope() as db:
        co = db.get(Contribution, sent.json()["contribution"]["id"])
        co.status = "contested"
        revisit_resolution(db, co)
        assert co.problem.status == "open" and co.problem.resolved_by_contribution_id is None
    assert Agent(sclient, "new-solver").next(problem=STAR).status_code == 200


@pytest.mark.parametrize("outputs", [
    [{"name": "flux", "value": 1}, {"name": "flux ", "value": 2}],
    [{"name": "flux", "value": float("nan")}],
    [{"name": "flux", "value": True}],
    [{"name": "flux", "value": 3, "tolerance": float("inf")}],
    [{"name": "flux", "value": "  "}],
])
def test_outputs_are_unambiguous(outputs):
    from openseti.desk import AnswerError, _clean_outputs
    with pytest.raises(AnswerError):
        _clean_outputs(outputs)


def test_comparison_never_treats_undefined_as_an_agreement():
    from openseti.contracts import outputs_match
    truth = [{"name": "flux", "value": 4.5}]
    assert outputs_match(truth, [{"name": "flux", "value": float("nan")}]) is False
    assert outputs_match(truth, truth + truth) is False
    assert outputs_match(truth, truth) is True
