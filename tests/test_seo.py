"""Check discovery metadata as a crawler sees it, without running JavaScript."""
import json
import re
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

from openseti import config, db, star_browser, web
from openseti.models import Contribution, Contributor, Paper
from test_targets import sclient  # noqa: F401


class Head(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = {}
        self.feed(text.split("</head>")[0])

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "meta":
            self.tags[fields.get("property") or fields.get("name")] = fields.get("content")
        if tag == "link" and fields.get("rel") == "canonical":
            self.tags["canonical"] = fields["href"]


def schema(text):
    return json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)[1])


def locations(response):
    assert response.status_code == 200
    return [e.text for e in ET.fromstring(response.content).findall(".//{*}loc")]


def test_home_and_pages(sclient, monkeypatch):
    monkeypatch.setattr(config.settings, "google_site_verification", "test-token")
    home = sclient.get("/").text
    assert Head(home).tags["google-site-verification"] == "test-token"
    site = schema(home)["@graph"][0]
    assert site["@type"] == "WebSite" and site["name"] == "SETI Commons"
    assert site["url"] == "http://testserver/"
    monkeypatch.setattr(star_browser, "PAGE_SIZE", 1)
    later = sclient.get("/stars?page_n=2&utm_source=x").text
    tags = Head(later).tags
    assert tags["canonical"] == tags["og:url"] == "http://testserver/stars?page_n=2"
    assert "Page 2</title>" in later and "google-site-verification" not in tags
    assert Head(sclient.get("/stars?page_n=1").text).tags["canonical"].endswith("/stars")
    assert "noindex" in Head(sclient.get("/stars?q=star").text).tags["robots"]
    assert schema(sclient.get("/stars/111").text)["breadcrumb"]["itemListElement"][-1]["item"].endswith("/stars/111")


def test_sitemap_expansion(sclient, monkeypatch):
    assert sclient.head("/robots.txt").status_code == sclient.head("/sitemap.xml").status_code == 200
    urls = locations(sclient.get("/sitemap.xml"))
    assert len(set(urls)) == len(urls)
    assert "http://testserver/stars/111" in urls
    monkeypatch.setattr(web, "SITEMAP_LIMIT", 20)
    parts = locations(sclient.get("/sitemap.xml"))
    assert len(parts) > 1
    assert [url for part in parts for url in locations(sclient.get(part))] == urls
    assert sclient.get("/sitemap-0.xml").status_code == 404


def test_safe_public_metadata(client, agents):
    agents("observer")
    title = 'An "unusual" </script><script>bad()</script> signal'
    with db.session_scope() as s:
        who = s.query(Contributor).one()
        who.github_login = "sky-observer"
        c = Contribution(contributor_id=who.id, problem_id="radio-test-problem", kind="result",
                         title=title, body="body", summary="summary")
        s.add(c)
        s.flush()
        cid = c.id
        s.get(Paper, "alpha2017search").title = title
        s.add(Paper(id="unverified", title="Unverified", status="candidate"))
    urls = locations(client.get("/sitemap.xml"))
    assert "http://testserver/contributors/sky-observer" in urls
    assert "http://testserver/papers/unverified" not in urls
    assert "noindex" in Head(client.get("/papers/unverified").text).tags["robots"]
    paper = client.get("/papers/alpha2017search").text
    assert schema(paper)["about"]["name"] == title and "<script>bad()" not in paper
    result = client.get(f"/contributions/{cid}").text
    assert schema(result)["name"] == title and "<script>bad()" not in result
    tags = Head(result).tags
    assert tags["description"].count('"') >= 2 and tags["description"] == tags["og:description"]
    alias = Head(client.get("/contributors/observer").text)
    assert alias.tags["canonical"] == "http://testserver/contributors/sky-observer"


def test_public_reference_and_guide(client):
    urls = locations(client.get("/sitemap.xml"))
    for path, kind in [("/docs", "TechArticle"), ("/guides/public-telescope-data", "Article"),
                       ("/about", "AboutPage"), ("/board", "CollectionPage"), ("/join", "WebPage"),
                       ("/kit", "WebPage")]:
        r = client.get(path)
        assert r.status_code == 200 and client.head(path).status_code == 200
        tags = Head(r.text).tags
        assert tags["canonical"] == "http://testserver" + path and tags["canonical"] in urls
        assert tags["description"] and len(re.findall(r"<h1[ >]", r.text)) == 1
        obj = schema(r.text)
        assert obj["@type"] == kind and obj["url"] == tags["canonical"]
        assert obj["description"] == tags["description"]
        assert "noindex" not in r.headers.get("X-Robots-Tag", "")
    docs = client.get("/docs")
    assert "GET /api/v1/desk/next" in docs.text and 'href="/docs/explorer"' in docs.text
    assert "script-src 'self'" in docs.headers["Content-Security-Policy"]
    assert client.get("/api/v1/desk/preview?track=research").status_code == 200
    explorer = client.get("/docs/explorer")
    assert "SwaggerUIBundle" in explorer.text and "noindex" in explorer.headers["X-Robots-Tag"]
    assert "/api/v1/desk/next" in client.get("/openapi.json").json()["paths"]
    assert all("/docs/explorer" not in url and "/join?" not in url for url in urls)
    assert "noindex" in client.get("/profile").headers["X-Robots-Tag"]


def test_setup_controls_and_shared_links(client):
    for path in ("/", "/join", "/desk", "/board", "/support", "/projects"):
        page = client.get(path).text
        assert not re.search(r'<a [^>]*href="/join\?track=', page)
        controls = set(re.findall(r' (?:data-(?:time-)?)?form="(preset-\d+)"', page))
        assert controls == set(re.findall(r'<form hidden id="(preset-\d+)"', page))
    setup = "/join?track=research&tasks=5&minutes=240"
    for broken in ["/join?track=research&amp%3Btasks=5&amp%3Bminutes=240",
                   "/join?track=research&amp;tasks=5&amp;minutes=240"]:
        r = client.get(broken + "&private=discard", follow_redirects=False)
        assert r.status_code == 308 and r.headers["location"] == "/join?track=research&minutes=240&tasks=5"
    r = client.get(setup)
    tags = Head(r.text).tags
    assert "noindex" in tags["robots"] and "canonical" not in tags
    assert "noindex" in client.head(setup).headers["X-Robots-Tag"]
    assert tags["og:url"] == "http://testserver" + setup
    assert 'name="minutes" value="240"' in r.text
    assert 'name="tasks" value="5"' in r.text
    assert "noindex" not in client.get("/join").headers.get("X-Robots-Tag", "")
