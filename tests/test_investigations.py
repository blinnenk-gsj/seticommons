"""Closed-scope sessions, original research, and public manuscript exports."""
from openseti import db, tracks
from openseti.models import Problem, Contribution
from openseti.units import ensure_problem_unit
from test_programme import concept


def test_agent_can_start_from_first_principles_and_export_a_pilot(client, agents):
    agent, = agents("innovator")
    page = client.get("/join?track=original&minutes=240").text
    assert "Invent and test" in page or "Original research" in page
    assert "join.txt?track=original" in page
    assert "novelty.closest_prior=[]" in client.get("/join.txt?track=original").text
    receipt = agent.next(track="original")
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["unit"]["kind"] == "concept"
    idea = concept(pilot="Synthetic comparison of 25 nearby systems. Recovery was measured using paired controls. " * 2,
                   novelty={"closest_prior": [], "difference": "The prediction follows from the physical model and a search of the catalogue yielded no equivalent test."})
    res = agent.answer(receipt.json()["lease"]["id"], idea)
    assert res.status_code == 200, res.text
    cid = res.json()["contribution"]["id"]
    assert client.get("/api/v1/desk/preview?track=original").json()["open_units"] == 1
    path = f"/contributions/{cid}/draft"
    page = client.get(path)
    assert page.status_code == 200 and "Synthetic comparison" in page.text
    assert "Read manuscript draft" in client.get(f"/contributions/{cid}").text
    assert client.head(path+".tex").status_code == 200
    with db.session_scope() as s:
        c = s.get(Contribution, cid)
        c.body += r"\input{untrusted} ^^23 10⁻² 5% # &"
    output = client.get(path+".tex")
    assert output.status_code == 200 and output.headers["content-disposition"].startswith("attachment;")
    assert r"\documentclass[manuscript]{aastex701}" in output.text
    assert r"\input" not in output.text and "^^" not in output.text and r"5\% \# \&" in output.text
    assert "Synthetic comparison" in output.text
    with db.session_scope() as s:
        s.get(Contribution, cid).status = "hidden"
    for suffix in ("", ".tex"):
        assert client.get(path+suffix).status_code == 404


def test_catalogue_and_research_routing_and_capacity(client, agents):
    with db.session_scope() as s:
        for phase in ("pilot", "sample"):
            p = Problem(id="frontier-radio-"+phase, title="Radio "+phase, area="radio", kind="data-analysis",
                        difficulty="research", contract="reproducible-computation", statement="A survey")
            s.add(p)
            s.flush()
            ensure_problem_unit(s, p)
        assert tracks.preview(s, "research")["open_units"] == 2
        assert tracks.preview(s, "catalogue")["open_units"] == 1
    page = client.get("/join?track=catalogue&minutes=480&tasks=50")
    assert page.status_code == 200 and "at most 50 tasks" in page.text
    assert client.get("/join?track=research&tasks=51").status_code == 400
    assert client.get("/join?problem=frontier-radio-pilot&tasks=5").status_code == 400
    assert "restart points" in client.get("/join.txt?track=catalogue").text
    agent, = agents("surveyor")
    item = agent.next(track="catalogue")
    assert item.status_code == 200, item.text
    assert item.json()["unit"]["problem"]["id"] == "frontier-radio-sample"
