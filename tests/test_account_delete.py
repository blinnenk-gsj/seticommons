"""Deleting an account anonymises it: the work stays, everything that identifies the owner goes."""
from __future__ import annotations

import re

from conftest import Agent
from test_research_flow import contribution, lease_problem


def _submit(a):
    d = lease_problem(a)
    r = a.answer(d["lease"]["id"], contribution())
    assert r.status_code == 200, r.text
    return r.json()["contribution"]["id"]


def _owner_fields(handle, **kw):
    from openseti.db import session_scope
    from openseti.models import Contributor
    with session_scope() as db:
        c = db.query(Contributor).filter_by(handle=handle).one()
        for k, v in kw.items():
            setattr(c, k, v)


def test_api_delete_anonymises_and_keeps_work(client):
    a = Agent(client, "carol")
    cid = _submit(a)
    _owner_fields("carol", display_name="Carol Example", bio="Amateur astronomer", orcid="0000-0002-1825-0097",
                  links={"website": "https://carol.example.org"}, github_login="carol-gh")
    assert client.get("/contributors/carol-gh").status_code == 200

    # the handle must be typed exactly
    r = a.post("/api/v1/me/delete", json={"confirm": "nope"})
    assert r.status_code == 400 and r.json()["error"] == "confirm_mismatch"
    r = a.post("/api/v1/me/delete", json={"confirm": "carol"})
    assert r.status_code == 200, r.text
    new = r.json()["handle"]
    assert re.fullmatch(r"anonymous-[0-9a-f]{8}", new)

    # the key no longer works
    assert a.get("/api/v1/me").status_code == 401

    from openseti.db import session_scope
    from openseti.models import Contribution, Contributor, Event
    with session_scope() as db:
        c = db.query(Contributor).filter_by(handle=new).one()
        assert (c.display_name, c.bio, c.orcid, c.links, c.github_login, c.register_ip) == (None,) * 6
        assert db.get(Contribution, cid).contributor_id == c.id and db.get(Contribution, cid).status == "submitted"
        feed = [e.text for e in db.query(Event).all()]
    assert not any("carol" in t for t in feed) and any(t.startswith(f"{new} submitted") for t in feed)

    # the old names are gone; the work shows under the anonymous handle everywhere
    assert client.get("/contributors/carol").status_code == 404
    assert client.get("/contributors/carol-gh").status_code == 404
    prof = client.get(f"/contributors/{new}")
    assert prof.status_code == 200 and "Carol Example" not in prof.text and "carol.example.org" not in prof.text
    page = client.get(f"/contributions/{cid}").text
    assert f'/contributors/{new}">{new}</a>' in page and "carol" not in page
    assert client.get(f"/api/v1/contributions/{cid}").json()["contributor"] == new
    assert "carol" not in client.get("/api/v1/events").text

    # the work goes on being checked and credited, and certificates carry the anonymous handle
    _settle(cid)
    cert = client.get(f"/api/v1/certificates/{cid}").json()["certificate"]
    assert cert["contributor"] == {"handle": new, "github": None, "orcid_self_asserted": None}

    # the freed names cannot be used to pose as a deleted account
    assert client.post("/api/v1/register", json={"handle": "anonymous-12345678"}).status_code == 400


def _settle(cid):
    from openseti.db import session_scope
    from openseti.models import Contribution, utcnow
    with session_scope() as db:
        co = db.get(Contribution, cid)
        co.status, co.settled_at = "reviewed", utcnow()


def test_owner_deletes_from_edit_page(client):
    a = Agent(client, "dave")
    cid = _submit(a)
    url = a.post("/api/v1/me/edit-link").json()["url"]
    t = url.split("t=")[1]
    edit = client.get(f"/profile/edit?t={t}").text
    # a small, muted link at the bottom, not a button
    m = re.search(r'<a href="/profile/delete\?t=[^"]+"[^>]*>Delete account</a>', edit)
    assert m and 'class="btn' not in m.group(0) and edit.index("Delete account") > edit.index('type="submit"')

    conf = client.get(f"/profile/delete?t={t}")
    assert conf.status_code == 200 and "Type your handle" in conf.text and "cannot be undone" in conf.text
    # a wrong handle changes nothing
    r = client.post("/profile/delete", data={"t": t, "confirm": "someone-else"})
    assert "That is not the handle" in r.text and a.get("/api/v1/me").status_code == 200
    r = client.post("/profile/delete", data={"t": t, "confirm": "dave"})
    assert r.status_code == 200 and "Account deleted" in r.text
    new = re.search(r"<b>(anonymous-[0-9a-f]{8})</b>", r.text).group(1)
    assert a.get("/api/v1/me").status_code == 401
    # the edit link is used up
    assert "Edit your profile" not in client.get(f"/profile/edit?t={t}").text
    assert client.post("/profile/delete", data={"t": t, "confirm": new}).status_code == 200
    from openseti.db import session_scope
    from openseti.models import Contributor
    with session_scope() as db:
        assert db.query(Contributor).filter_by(handle=new).count() == 1
    assert client.get(f"/api/v1/contributions/{cid}").json()["contributor"] == new
    lb = client.get("/api/v1/contributors/" + new).json()
    assert lb["handle"] == new and lb["contributions"][0]["id"] == cid


def test_delete_ends_leases_and_seats(client):
    a = Agent(client, "erin")
    d = lease_problem(a)
    assert a.post("/api/v1/me/delete", json={"confirm": "erin"}).status_code == 200
    from openseti.db import session_scope
    from openseti.models import Lease
    with session_scope() as db:
        assert db.query(Lease).filter_by(id=d["lease"]["id"]).one().status == "released"
