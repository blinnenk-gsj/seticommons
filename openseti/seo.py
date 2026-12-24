"""Canonical discovery for public HTML pages. Never copy raw query strings into metadata."""
from urllib.parse import quote, urlencode

from . import config

# Pagination changes results. Sorts, free-text searches and combined facets are
# navigation aids. Keep their many permutations out of the index.
_DEFAULTS = {
    "papers.html": {"sort": "relevant", "context": "0"},
    "problems.html": {"sort": "priority", "status": "open"},
    "stars.html": {}, "board.html": {"state": "all"},
    "activity.html": {"view": "all"}, "findings.html": {}, "contributor.html": {"view": "all"},
}
_FACETS = {"q", "case", "area", "kind", "era", "context", "sort", "access", "family", "distance",
           "status", "difficulty", "tag", "dataset", "stage", "channel", "view", "state"}


def metadata(request, template, ctx):
    base = config.settings.base_url
    path = request.url.path
    noindex = (path == "/join" and bool(request.query_params)) or path.startswith(("/profile", "/auth/"))
    n = 1
    params = {}
    if template == "contributor.html":
        path = "/contributors/" + ctx["c"].public_name
        noindex = not ctx["editable"] or not (ctx["record"]["total"] or ctx["reviews_given"])
    elif template == "contribution.html":
        path = f"/contributions/{ctx['c'].id}"
    elif template == "paper.html":
        noindex = ctx["p"].status != "verified"
    if template in _DEFAULTS:
        defaults = _DEFAULTS[template]
        if template == "papers.html" and ctx.get("reading"):
            params["case"] = ctx["case"]
            defaults = {**defaults, **params}
        noindex |= any(v and k in _FACETS and v != defaults.get(k)
                       for k, v in request.query_params.items())
        if not noindex:
            n = ctx["page_n"]
    if n > 1:
        params["page_n"] = n
    canonical = base + quote(path, safe="/-._~") + ("?" + urlencode(params) if params else "")
    result = dict(canonical=canonical, seo_page=n, noindex=noindex)
    if noindex:
        return result
    schema = {"@context": "https://schema.org"}
    if template == "home.html":
        result["google_tag"] = config.settings.google_site_verification
        project = {"@type": "Organization", "@id": base + "/#project", "name": "SETI Commons",
                   "url": base + "/", "logo": base + "/static/brand/icon-192.png"}
        if ctx.get("SOURCE_URL"):
            project["sameAs"] = [str(ctx["SOURCE_URL"])]
        result["schema"] = {**schema, "@graph": [
            {"@type": "WebSite", "name": "SETI Commons", "url": base + "/",
             "inLanguage": "en", "publisher": {"@id": project["@id"]}}, project]}
        return result
    if template == "paper.html":
        p = ctx["p"]
        parent, section, title = "/papers", "Research library", p.title
        article = {"@type": "ScholarlyArticle", "name": title}
        if p.doi:
            article["sameAs"] = "https://doi.org/" + p.doi
        if p.year:
            article["datePublished"] = str(p.year)
        if p.authors:
            article["author"] = [{"@type": "Person", "name": a} for a in p.authors]
        schema["about"] = article
    elif template == "problem.html":
        parent, section, title = "/problems", "Research questions", ctx["p"].title
        if ctx["p"].kind == "audit":
            parent, section = "/audits", "Audits"
    elif template == "star.html":
        parent, section, title = "/stars", "Nearby stars", ctx["f"]["name"]
    elif template == "contribution.html":
        parent, section, title = "/activity", "Research activity", ctx["c"].title
    else:
        return result
    trail = [("SETI Commons", base + "/"), (section, base + parent), (title, canonical)]
    result["schema"] = {**schema, "@type": "WebPage", "name": title, "url": canonical,
                        "breadcrumb": {"@type": "BreadcrumbList", "itemListElement": [
                            {"@type": "ListItem", "name": label, "item": link, "position": i}
                            for i, (label, link) in enumerate(trail, 1)]}}
    return result
