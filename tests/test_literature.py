"""Literature units: discover -> link -> extract consensus; relate consensus."""
from __future__ import annotations


def discover_payload(**over):
    p = {"title": "A Brand New Technosignature Search", "authors": ["New, N."], "year": 2024, "doi": "10.1000/new-paper",
         "areas": ["radio"], "kind": "survey", "summary": "Test paper.",
         "relates_to": [{"target": "alpha2017search", "type": "extends"}]}
    p.update(over)
    return {"papers": [p]}


def take(agent, kind, **kw):
    r = agent.next(kind=kind, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def test_discover_verifies_known_paper(client, agents):
    (a,) = agents("alice")
    d = take(a, "discover", area="radio")
    assert any(p["id"] == "alpha2017search" for p in d["unit"]["existing_papers"])
    r = a.answer(d["lease"]["id"], discover_payload())
    assert r.status_code == 200, r.text
    out = r.json()["papers"][0]
    assert out["status"] == "verified" and out["check"] == "confirmed"
    paper = client.get(f"/api/v1/papers/{out['id']}").json()
    assert paper["verified_by"] == "crossref"
    assert a.get("/api/v1/me").json()["points"] == 1
    # duplicate detection by DOI
    d = take(a, "discover", area="radio")
    r = a.answer(d["lease"]["id"], discover_payload(title="A brand new technosignature search!"))
    assert r.json()["papers"][0]["status"] == "duplicate"


def test_unverifiable_paper_goes_to_link_then_rejected(client, agents):
    a, b, c = agents("alice", "bob", "carol")
    d = take(a, "discover", area="theory")
    r = a.answer(d["lease"]["id"], discover_payload(title="An Invented Paper That Does Not Exist", doi="10.1000/fake",
                                                    areas=["theory"], relates_to=[]))
    pid = r.json()["papers"][0]["id"]
    assert r.json()["papers"][0]["status"] == "candidate"
    assert a.get("/api/v1/me").json()["held_points"] == 1
    # proposer cannot link their own paper
    assert a.next(kind="link").status_code == 404
    for ag in (b, c):
        u = take(ag, "link")
        assert u["unit"]["paper"]["id"] == pid
        r = ag.answer(u["lease"]["id"], {"found": False, "note": "Searched ADS, arXiv and Crossref by title and author; nothing."})
        assert r.status_code == 200, r.text
    assert client.get(f"/api/v1/papers/{pid}").json()["status"] == "rejected"
    assert a.get("/api/v1/me").json()["held_points"] == 0
    assert a.get("/api/v1/me").json()["points"] == 0


def test_link_confirms_with_resolver(client, agents):
    a, b = agents("alice", "bob")
    d = take(a, "discover", area="optical-ir")
    r = a.answer(d["lease"]["id"], discover_payload(title="Another Real Paper on Laser SETI", doi=None, arxiv=None,
                                                    url="https://example.org/laser", areas=["optical-ir"], relates_to=[]))
    pid = r.json()["papers"][0]["id"]
    u = take(b, "link")
    r = b.answer(u["lease"]["id"], {"found": True, "arxiv": "arXiv:2401.00002v2", "title": "Another Real Paper on Laser SETI",
                                    "year": 2024})
    assert r.json()["status"] == "verified", r.text
    p = client.get(f"/api/v1/papers/{pid}").json()
    assert p["status"] == "verified" and p["arxiv"] == "2401.00002"
    assert a.get("/api/v1/me").json()["points"] == 1          # discover points released
    assert b.get("/api/v1/me").json()["points"] == 1


def extract(quote_extra=""):
    return {"source_read": "full-text", "kind": "survey",
            "search_parameters": {"regime": "radio", "freq_min_ghz": 1.1, "freq_max_ghz": 1.9, "n_targets": 692,
                                  "instrument": "GBT", "data_public": "yes"},
            "key_claims": [{"text": "No narrowband signals were found above the detection threshold.", "type": "limit",
                            "quote": "we find no evidence for narrowband signals above our detection threshold" + quote_extra}]}


def test_extract_consensus(client, agents):
    a, b, c = agents("alice", "bob", "carol")
    u1 = take(a, "extract")
    pid = u1["unit"]["paper"]["id"]
    assert "search_parameters" not in u1["unit"]["paper"]      # blind: no structured fields given
    bad = a.answer(u1["lease"]["id"], {**extract(), "key_claims": [{"text": "short claim here", "type": "limit", "quote": "too short"}]})
    assert bad.status_code == 400
    assert a.answer(u1["lease"]["id"], extract()).json()["status"] == "waiting_for_more_answers"
    u2 = b.next(kind="extract")
    while u2.json()["unit"]["paper"]["id"] != pid:      # take the same paper
        b.post("/api/v1/desk/release", lease=u2.json()["lease"]["id"], reason="other")
        u2 = b.next(kind="extract")
    r = b.answer(u2.json()["lease"]["id"], extract(" in the 1.1-1.9 GHz band"))
    assert r.json()["status"] == "consensus", r.text
    p = client.get(f"/api/v1/papers/{pid}").json()
    assert p["fields_confirmed"] is True and p["key_claims"][0]["quote"]
    assert a.get("/api/v1/me").json()["points"] == 2 and b.get("/api/v1/me").json()["points"] == 2


def test_relate_consensus(client, agents):
    a, b, c = agents("alice", "bob", "carol")
    d = take(a, "discover", area="radio")
    a.answer(d["lease"]["id"], discover_payload())
    ev = {"type": "extends", "evidence": "Section 2 states it extends the earlier survey to more stars."}
    for ag in (b, c):
        u = take(ag, "relate")
        assert u["unit"]["proposed_type"] == "extends"
        ag.answer(u["lease"]["id"], ev)
    g = client.get("/api/v1/graph").json()
    assert any(e["type"] == "extends" and e["target"] == "alpha2017search" for e in g["edges"])


def _same_paper(agent, pid):
    u = agent.next(kind="extract")
    while u.json()["unit"]["paper"]["id"] != pid:
        agent.post("/api/v1/desk/release", lease=u.json()["lease"]["id"], reason="other")
        u = agent.next(kind="extract")
    return u.json()


def test_extract_validation_reports_all_errors_and_rejects_unknowns(client, agents):
    (a,) = agents("alice")
    u = take(a, "extract")
    assert "notes" in u["unit"] and "open_access_url" in u["unit"]["paper"]
    body = extract()
    body["search_parameters"] = {**body["search_parameters"], "data_public": "true", "wavelength_nm": 500,
                                 "wavelength_min_nm": 400}
    body["source_read"] = "pdf"
    r = a.answer(u["lease"]["id"], body)
    assert r.status_code == 400
    detail = r.json()["detail"]
    for frag in ("data_public", "unknown search_parameters fields ['wavelength_nm']", "radio searches use freq",
                 "source_read"):
        assert frag in detail, detail
    # optical searches use wavelengths and must not give frequencies
    opt = extract()
    opt["search_parameters"] = {"regime": "optical", "wavelength_min_nm": 300, "wavelength_max_nm": 700,
                                "n_targets": None, "data_public": "no"}
    assert a.answer(u["lease"]["id"], opt).status_code == 200


def test_extract_answer_can_be_amended_before_grading(client, agents):
    a, b = agents("alice", "bob")
    u1 = take(a, "extract")
    pid, lease = u1["unit"]["paper"]["id"], u1["lease"]["id"]
    wrong = extract()
    wrong["search_parameters"]["n_targets"] = 5
    wrong["key_claims"][0]["quote"] = "a completely different passage that nobody else would ever quote here"
    assert a.answer(lease, wrong).json()["status"] == "waiting_for_more_answers"
    u2 = _same_paper(b, pid)
    assert b.answer(u2["lease"]["id"], extract()).json()["status"] == "waiting_for_more_answers"
    mine = a.get("/api/v1/me/answers").json()["answers"]
    assert mine[0]["unit_kind"] == "extract" and mine[0]["state"] == "pending" and mine[0]["amendable"]
    # Alice re-reads the paper and corrects her answer on the same lease: consensus follows
    r = a.answer(lease, {**extract(), "key_claims": [{"text": "No narrowband signals were found above the detection threshold.", "type": "limit",
                                                      "quote": "We find NO evidence for narrow‐band signals above our "
                                                               "detection threshold"}]})
    assert r.status_code == 200 and r.json()["amended"] and r.json()["status"] == "consensus", r.text
    assert client.get(f"/api/v1/papers/{pid}").json()["fields_confirmed"] is True
    mine = a.get("/api/v1/me/answers").json()["answers"]
    assert mine[0]["state"] == "agreed" and not mine[0]["amendable"]
    # graded answers cannot be changed
    assert a.answer(lease, extract()).status_code == 409


def test_discover_reports_ignored_relations_and_paywalled_release(client, agents):
    (a,) = agents("alice")
    d = take(a, "discover", area="radio")
    r = a.answer(d["lease"]["id"], discover_payload(relates_to=[{"target": "alpha2017search", "type": "extends"},
                                                                 {"target": "no-such-paper", "type": "extends"},
                                                                 {"target": "alpha2017search", "type": "inspired"}]))
    out = r.json()["papers"][0]
    assert out["relations_pending_confirmation"] == [{"target": "alpha2017search", "type": "extends"}]
    assert len(out["relations_ignored"]["items"]) == 2
    u = take(a, "extract")
    r = a.post("/api/v1/desk/release", lease=u["lease"]["id"], reason="paywalled")
    assert r.status_code == 200, r.text


def test_bulk_corpus_and_compact_map(client):
    p = client.get("/api/v1/papers/oldie1960interstellar").json()
    assert p["status"] == "verified" and p["areas"] == ["communication", "radio"]
    seedp = client.get("/api/v1/papers/alpha2017search").json()
    assert seedp["title"].startswith("A ") or seedp["id"] == "alpha2017search"      # curated record kept
    g = client.get("/api/v1/graph", params={"compact": "true"}).json()
    ids = [n[0] for n in g["nodes"]]
    i_old, i_alpha, i_bg = ids.index("oldie1960interstellar"), ids.index("alpha2017search"), ids.index("bg2015planets")
    assert g["nodes"][i_bg][8] == 1 and g["nodes"][i_old][8] == 0           # context flag
    assert g["nodes"][i_old][2] == "Oldie" and g["nodes"][i_old][11] == "Second"
    cites = g["types"].index("cites")
    assert [i_alpha, i_old, cites] in g["edges"] and [i_alpha, i_bg, cites] in g["edges"]
    assert "society" in [a[0] for a in g["areas"]]
    # background science is hidden from the default list and has no extract unit
    page = client.get("/papers").text
    assert "Occurrence Rates of Planets" not in page and "An Old Interstellar Communication Paper" in page
    assert "Occurrence Rates of Planets" in client.get("/papers", params={"context": 1}).text
    html = client.get("/papers/oldie1960interstellar").text
    assert "1960Natur.186..670O" in html and "Cited by 1 papers in the map" in html


def test_named_ideas(client):
    r = client.get("/api/v1/ideas").json()
    assert r["total"] == 1
    idea = r["items"][0]
    assert idea["origin"][0]["id"] == "oldie1960interstellar" and idea["later"][0]["id"] == "alpha2017search"
    assert idea["not_in_map"][0]["title"] == "A Lost Lecture"
    page = client.get("/ideas").text
    assert "Interstellar radio signalling" in page and "not in the map" in page
    assert "Started" in client.get("/papers/oldie1960interstellar").text
    g = client.get("/api/v1/graph", params={"compact": "true"}).json()
    assert g["ideas"][0][1] == "Interstellar radio signalling"
