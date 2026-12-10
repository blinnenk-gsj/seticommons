from openseti.licensing import ads_only, redact


def test_ads_only_records_lose_ads_details_only():
    ads = {"id": "a", "title": "T", "authors": ["X"], "venue": "V", "cited_by": 5, "year": 1990,
           "bibcode": "1990ApJ...1..1A", "areas": ["radio"], "sources": ["ads-bibgroup-seti"]}
    out = redact(ads)
    assert ads_only(ads) and "title" not in out and "cited_by" not in out and "authors" not in out
    assert out["bibcode"] and out["areas"] == ["radio"] and out["year"] == 1990 and out["withheld"]
    openrec = dict(ads, openalex="W1")
    assert not ads_only(openrec) and redact(openrec) == openrec
    other = dict(ads, sources=["openalex-search"])
    assert redact(other) == other
