import json
from xml.etree import ElementTree

from openseti import db
from openseti.models import Contribution, Contributor, Problem, Unit


def test_credit(client, agents):
    agents("astro-user")
    with db.session_scope() as s:
        who = s.query(Contributor).one()
        who.github_login = "sky-reader"
        who.orcid = "0000-0000-0000-000X"
        who.points = 34
        who.held_points = 500
        row = Contribution(contributor_id=who.id, problem_id="radio-test-problem", title="A <signal>",
                           summary='Findings & "quotes"', body="private extra", status="submitted", kind="result")
        s.add(row)
        s.flush()
        cid = row.id
    path = f"/contributions/{cid}"
    image = "/contributors/sky-reader/card.svg"
    assert client.get(path + "/github.json").status_code == 404
    assert "Publish on GitHub" not in client.get(path).text
    assert client.get("/contributors/astro-user/card.svg").status_code == 404
    initial = client.get(image)
    assert "0 Confirmed" in initial.text and "1 Pending" in initial.text
    assert client.get(image, headers={"If-None-Match": initial.headers["etag"]}).status_code == 304
    with db.session_scope() as s:
        s.get(Contribution, cid).status = "reviewed"
    card = client.get(image, headers={"If-None-Match": initial.headers["etag"]})
    assert card.status_code == 200 and "1 Confirmed" in card.text
    assert "34 Points" in card.text and "500 Points" not in card.text
    for style in ("card", "badge"):
        url = f"/contributors/sky-reader/{style}.svg"
        assert client.head(url).headers["content-type"].startswith("image/svg+xml")
        ElementTree.fromstring(client.get(url).content)
        assert url in client.get("/contributors/sky-reader").text
    data = client.get(path + "/github.json").json()
    assert data["github"] == "sky-reader" and data["orcid_self_asserted"].endswith("X")
    assert data["title"] == "A <signal>" and "private extra" not in json.dumps(data)
    assert f"/contributions/{cid}#github" in client.get("/contributors/sky-reader").text
    html = client.get(path).text
    assert "Publish on GitHub" in html and f"research%2Fsubmissions%2FC-{cid:05d}.json" in html
    with db.session_scope() as s:
        s.add(Unit(kind="review", ref=str(cid), status="open", payload={"audit": True}))
    assert client.get(path + "/github.json").status_code == 404
    assert "Publish on GitHub" not in client.get(path).text
    assert f"/contributions/{cid}#github" not in client.get("/contributors/sky-reader").text
    with db.session_scope() as s:
        s.get(Problem, "radio-test-problem").status = "held"
    assert "0 Confirmed" in client.get(image).text
    with db.session_scope() as s:
        s.query(Contributor).one().is_banned = True
    assert client.get(image).status_code == 404
