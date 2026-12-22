from copy import deepcopy

import pytest
from sqlalchemy import select

from conftest import ADMIN
from openseti import db, github_sync
from openseti.consensus import compare_extract, validate_extract, AnswerError
from openseti.models import Answer, Contribution, Lease
from test_literature import extract, take, _same_paper
from test_research_flow import contribution, lease_problem, review


def test_independent_scientific_gates():
    a = extract()
    a["search_parameters"].update(sensitivity="2 Jy", n_targets=10, signal_type="line")
    def agrees(b):
        return compare_extract(validate_extract(a), validate_extract(b))[0]
    for updates in ({"n_targets": 10000}, {"freq_min_ghz": 10, "freq_max_ghz": 11},
                    {"instrument": "Parkes"}, {"sensitivity": "2000 Jy"}, {"signal_type": "pulsed"},
                    {"sensitivity": "2 MJy"}, {"sensitivity": "2 Jy per 3 Hz channel"}):
        b = deepcopy(a)
        b["search_parameters"].update(updates)
        assert not agrees(b)
    b = deepcopy(a)
    b["search_parameters"]["sensitivity"] = "2000 mJy"
    assert agrees(b)
    b["key_claims"][0]["text"] = "Narrowband emission was detected above the threshold."
    assert not agrees(b)
    b["key_claims"].extend(a["key_claims"])
    assert not agrees(b)
    for v in (float("inf"), float("nan"), 3.5, 2**53):
        b["search_parameters"]["n_targets"] = v
        with pytest.raises(AnswerError):
            validate_extract(b)


@pytest.mark.parametrize("split", [False, True])
def test_blind_field_resolution(client, agents, split):
    one, two, third = agents("read-one", "read-two", "read-three")
    u = take(one, "extract")
    pid = u["unit"]["paper"]["id"]
    initial = extract()
    initial["source_locations"] = {"n_targets": "Table 2"}
    if split:
        initial["search_parameters"]["instrument"] = "VLA"
    assert one.answer(u["lease"]["id"], initial).status_code == 200
    other = extract()
    other["search_parameters"]["n_targets"] = 10000
    assert two.answer(_same_paper(two, pid)["lease"]["id"], other).json()["status"] == "waiting_for_more_answers"
    req = _same_paper(third, pid)
    assert req["unit"]["disputed_fields"] == (["instrument", "n_targets"] if split else ["n_targets"])
    assert req["unit"]["source_locations"]["n_targets"] == ["Table 2"]
    assert "search_parameters" not in req["unit"]["paper"]
    data = dict(source_read="full-text", source_location="Section 3, sample", resolve={"n_targets": 692})
    assert third.answer(req["lease"]["id"], dict(data, resolve={"instrument": "GBT"})).status_code == 400
    if split:
        data["resolve"]["instrument"] = "GBT"
    assert third.answer(req["lease"]["id"], data).json()["status"] == "consensus"
    assert client.get(f"/api/v1/papers/{pid}").json()["search_parameters"]["n_targets"] == 692
    with db.session_scope() as s:
        answer = s.scalar(select(Answer).where(Answer.lease_id == req["lease"]["id"]))
        assert answer.payload == data and answer.agreed
    assert two.get("/api/v1/me").json()["points"] == 0


def test_positive_review_retry_and_independence(client, agents):
    owner, reader = agents("writing", "checking")
    assert client.get("/api/v1/me/desk").status_code in (401, 403)
    owner.answer(lease_problem(owner)["lease"]["id"], contribution())
    assert owner.get("/api/v1/me/desk").json()["eligible"]["review"] == 0
    snapshot = reader.get("/api/v1/me/desk").json()
    assert snapshot["eligible"]["review"] == 1 and snapshot["suggested_track"] == "review"
    task = reader.next(track="review").json()
    lease = task["lease"]["id"]
    assert task["unit"]["criteria_count"] == 2
    for checks in (dict(read_fully=False), dict(references_checked=False), dict(criteria_met=[]),
                   dict(criteria_met=[True, False]), dict(criteria_met=[True] * 3)):
        data = review("endorse")
        data["checks"].update(checks)
        assert reader.answer(lease, data).status_code == 400
        with db.session_scope() as s:
            assert s.get(Lease, lease).status == "active"
            assert not s.scalar(select(Answer).where(Answer.lease_id == lease))
    assert reader.answer(lease, review()).status_code == 200


def test_copy_totals_do_not_accept_private_payloads(client):
    url = "/api/v1/participation/copy"
    headers = {"sec-fetch-site": "same-origin"}
    assert client.post(url, headers=headers, json={"track": "review", "prompt": "private"}).status_code == 400
    for agent in ("Real browser", "Real browser", "CrawlerBot"):
        assert client.post(url, headers={**headers, "user-agent": agent}, json={"track": "review"}).status_code == 204
    assert client.post(url, json={"track": "review"}).status_code == 204
    data = client.get("/api/v1/admin/participation", headers=ADMIN).json()
    assert data["prompt_copies_by_track"] == {"review": 2}
    assert "private" not in str(data)


def test_pr_receipt_requires_author_repo_single_file_and_exact_blob(client, agents):
    (owner,) = agents("writer")
    owner.answer(lease_problem(owner)["lease"]["id"], contribution())
    with db.session_scope() as s:
        c = s.scalar(select(Contribution))
        c.contributor.github_login = "outside"
        pr = dict(user={"login": "outside"}, number=8, state="open", head={"user": {"login": "outside"}},
                  base={"ref": "main", "repo": {"full_name": github_sync.REPO}})
        f = dict(filename=f"research/submissions/{c.public_id}.json", status="added", sha=github_sync.blob(c))
        record = github_sync.match(pr, [f], c)
        assert record["number"] == 8
        assert not github_sync.match(pr, [f, f], c)
        assert not github_sync.match(pr, [dict(f, sha="0"*40)], c)
        assert not github_sync.match(dict(pr, user={"login": "other"}), [f], c)
        assert not github_sync.match(dict(pr, base={"ref": "dev"}), [f], c)
        c.summary += " changed"
        assert not github_sync.receipt({str(c.id): record}, c)


def test_pr_sync_advances_past_first_page_of_checks(client, agents):
    from types import SimpleNamespace
    (owner,) = agents("writer")
    owner.answer(lease_problem(owner)["lease"]["id"], contribution())
    with db.session_scope() as s:
        c = s.scalar(select(Contribution))
        c.contributor.github_login = "outside"
        login = {"login": "outside"}
        prs = [dict(user=login, number=i, state="open",
                    head={"user": login, "sha": f"{i:040x}", "ref": f"seti/submission-{c.public_id}"},
                    base={"ref": "main", "sha": "1"*40, "repo": {"full_name": github_sync.REPO}})
               for i in range(1, 14)]
        checks = []

        def get(url):
            result = prs
            if "/files?" in url:
                checks.append(url)
                result = [{"status": "added", "filename": f"research/submissions/{c.public_id}.json",
                           "sha": github_sync.blob(c), "patch": "must stay out of cache"}] if "/13/" in url else []
            return SimpleNamespace(raise_for_status=lambda: SimpleNamespace(json=lambda: result))

        cli = SimpleNamespace(get=get)
        assert github_sync.sync(s, cli) == 0 and len(checks) == 12
        s.flush()
        assert github_sync.sync(s, cli) == 1 and len(checks) == 13
        s.flush()
        assert "must stay out" not in str(s.get(github_sync.Setting, github_sync.KEY).value)
        prs[-1]["head"]["sha"] = "a"*40
        assert github_sync.sync(s, cli) == 1 and len(checks) == 14
