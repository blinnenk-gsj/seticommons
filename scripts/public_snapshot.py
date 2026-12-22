"""Download one public export and prepare a standalone snapshot. Python 3.11+, no dependencies.

Run with OPENSETI_URL set to the public HTTPS origin and a new output directory as
the only argument. Never send credentials or follow redirects. Do not print any row.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime
from http.client import IncompleteRead
from pathlib import Path
from urllib.parse import urlsplit

SCHEMA = "seti-commons-public-v1"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
ENDPOINT = "/api/v1/export/all.json"
MAX_BYTES = 128 << 20
TABLES = ("papers", "relations", "problems", "contributions", "notes")
# Fail closed if the server starts returning additional fields, including in nested metadata.
FIELDS = {
    "papers": "id title authors year venue doi arxiv url status areas kind summary key_claims search_parameters "
              "gaps fields_confirmed bibcode openalex context verified_by fields_source sources added_by withheld",
    "relations": "source target type note added_by provenance",
    "problems": "id title area kind difficulty status contract tags parent done_when score contributions url "
                "proposed_by statement background acceptance_criteria deliverables references data_resources target_paper "
                "resolved_by resolution investigation",
    "investigation": "mode sources checkpoint",
    "checkpoint": "question observation scope next_test alternatives control prediction held_out provenance",
    "contributions": "id public_id problem kind title summary status status_text contributor model points created_at "
                     "settled_at accepted_at url body code_url commit data_urls outputs references audit_outcome "
                     "prior_work_url uses revision_of citation_check files queries reviews_count reviews reviews_note search candidates",
    "notes": "id problem kind by body at",
    "key_claims": "type text",
    "search_parameters": "regime freq_min_ghz freq_max_ghz wavelength_nm wavelength_min_nm wavelength_max_nm n_targets "
                         "target_type signal_type sensitivity instrument data_public",
    "data_resources": "name version volume_gb url",
    "outputs": "name value tolerance",
    "files": "sha256 name url",
    "queries": "endpoint release language text retrieved rows parameters inputs result_sha256 query_sha256",
    "citation_check": "checked_at n ok missing unverified",
    "reviews": "kind verdict reviewer model reproduced outputs outputs_match checks comments aligned at",
    "checks": "audit read_fully references_checked criteria_met references_read",
    "references_read": "id depth",
    "search": "id url api",
    "candidates": "id ra dec source_id why_unexplained verdict identified_as state checks_done data_urls",
}
ALLOWED = {key: frozenset(fields.split()) for key, fields in FIELDS.items()}
CREDENTIAL = re.compile(r"\b(?:osk_|ose_|seticommons-link-|github_pat_|gh[opusr]_)[A-Za-z0-9_-]{12,}"
                        r"|/profile/edit\?t=|/auth/github/|https?://[^/\s<>'\"`]*@", re.I)


class SnapshotError(ValueError):
    """A fixed diagnostic safe to print in an Actions log."""


def require(condition, error):
    if not condition:
        raise SnapshotError(error)


def public_origin(value):
    site = urlsplit(value)
    require(bool(re.fullmatch(r"https://[a-zA-Z0-9.-]+/?", value))
            and re.fullmatch(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,}", site.hostname or "")
            and not site.hostname.endswith((".internal", ".localhost", ".local")),
            "OPENSETI_URL must be a public HTTPS origin without credentials, port, path, query or fragment")
    return "https://" + site.hostname


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download(origin):
    request = urllib.request.Request(origin + ENDPOINT, headers={"Accept": "application/json",
                                                                "User-Agent": "SETICommons-PublicSnapshot/1"})
    opener = urllib.request.build_opener(NoRedirect)
    for attempt in range(3):
        try:
            with opener.open(request, timeout=90) as response:
                require(response.status == 200 and response.headers.get_content_type() == "application/json",
                        "Unexpected export response")
                body = response.read(MAX_BYTES + 1)
                require(len(body) <= MAX_BYTES, "Export exceeds size limit")
                if response.headers.get("Content-Length") not in (None, str(len(body))):
                    raise IncompleteRead(body)
                return json.loads(body.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code not in (408, 429, 500, 502, 503, 504):
                raise SnapshotError(f"Unexpected HTTP status {exc.code}") from None
        except (OSError, IncompleteRead, json.JSONDecodeError):
            pass
        if attempt < 2:
            time.sleep(2 ** (attempt + 1))
    raise SnapshotError("Public export unavailable or incomplete after three attempts")


def _check_fields(key, value):
    if isinstance(value, dict):
        require(key in ALLOWED and value.keys() <= ALLOWED[key], "Unexpected field in public export")
        for child, data in value.items():
            _check_fields(child, data)
    elif isinstance(value, list):
        for item in value:
            _check_fields(key, item)
    elif isinstance(value, str):
        require(not CREDENTIAL.search(value), "Potential account credential in public export")


def validate(source, origin):
    require(source.get("schema") == SCHEMA and source.get("license") == "CC BY 4.0"
            and source.get("license_url") == LICENSE, "Expected a current public export and licence")
    require(source["exported_at"].endswith("Z"), "Expected UTC export timestamp")
    datetime.strptime(source["exported_at"], "%Y-%m-%dT%H:%M:%SZ")
    ids = {}
    for table in TABLES:
        rows = source[table]
        require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), "Invalid table")
        _check_fields(table, rows)
        if table != "relations":
            ids[table] = {r["id"] for r in rows}
            require(len(ids[table]) == len(rows) and all(ids[table]), "Duplicate or missing ID")
    papers, questions, results = (ids[t] for t in ("papers", "problems", "contributions"))
    require(papers and questions, "Refusing to publish an empty corpus or empty question set")
    for p in source["papers"]:
        require(p["status"] == "verified", "Unverified study")
        if p.get("withheld") or (any(s.lower().startswith("ads") for s in p["sources"])
                                 and not (p.get("doi") or p.get("arxiv") or p.get("openalex"))):
            require(p.get("withheld") and not p.keys() & {"authors", "title", "venue"}, "Restricted ADS metadata")
    for r in source["relations"]:
        require(r["source"] in papers and r["target"] in papers, "Missing study for relation")
    counts = Counter(c["problem"] for c in source["contributions"])
    for q in source["problems"]:
        if "investigation" in q:
            lead = q["investigation"]
            require(isinstance(lead, dict) and set(lead) == ALLOWED["investigation"], "Invalid investigation")
            mode, refs, fields = lead["mode"], lead["sources"], lead["checkpoint"]
            require(mode in ("explore", "investigate", "confirm") and isinstance(refs, list)
                    and 1 <= len(refs) <= 6 and all(type(n) is int and n in results for n in refs)
                    and len(set(refs)) == len(refs), "Invalid investigation sources")
            required = {"question", "observation", "scope", "next_test"}
            if mode != "explore":
                required.add("control")
            if mode == "confirm":
                required.update(("prediction", "held_out"))
            require(isinstance(fields, dict) and required <= fields.keys()
                    and all(isinstance(v, str) and v.strip() for v in fields.values()), "Invalid public checkpoint")
        require(q["status"] in ("proposed", "open", "resolved", "closed")
                and q["url"] == f"{origin}/problems/{q['id']}" and q["contributions"] == counts[q["id"]]
                and (not q.get("parent") or q["parent"] in questions)
                and (not q.get("target_paper") or q["target_paper"] in papers)
                and (not q.get("resolved_by") or q["resolved_by"] in results)
                and set(q["references"]) <= papers, "Non-public or inconsistent question")
    for c in source["contributions"]:
        require(c["status"] in ("submitted", "reviewed", "reproduced", "accepted", "revise", "not-reproduced", "contested")
                and c["url"] == f"{origin}/contributions/{c['id']}" and c["problem"] in questions
                and c.get("contributor") and set(c["references"]) <= papers and set(c["uses"]) <= results
                and (not c.get("revision_of") or c["revision_of"] in results), "Non-public or inconsistent contribution")
        require(c["reviews_count"] == len(c["reviews"]) and all(r["reviewer"] for r in c["reviews"])
                and (not c["reviews"] or (c["status"] != "submitted" and "reviews_note" not in c)),
                "Blind or inconsistent review")
    for n in source["notes"]:
        require(n["problem"] in questions and n["by"], "Missing question or credit for note")


def readme(origin, files):
    def count(table):
        return f"{files['data/' + table + '.json']['rows']:,}"

    return f"""# SETI Commons public research data

This edition records the [SETI Commons]({origin}) public [export]({origin}{ENDPOINT}) at one point in time.
The [manifest](manifest.json) gives the UTC export time, schema, record counts, byte sizes and SHA-256
checksums. Pin this branch to a commit for reproducible work. A new commit is made when the data or guide changes.

## Start with a research question

Each file is a UTF-8 JSON array. IDs connect these tables within the same snapshot.

| File | Rows | How to use it |
| --- | ---: | --- |
| [problems](data/problems.json) | {count("problems")} | Read the question, required evidence and data sources. Follow `parent` to a broader question. |
| [contributions](data/contributions.json) | {count("contributions")} | Join `problem` to the question ID. Inspect the method, code revision, reported outputs and released checks. |
| [papers](data/papers.json) | {count("papers")} | Resolve `references` and `target_paper` to paper IDs. Use the identifiers to read the original study. |
| [relations](data/relations.json) | {count("relations")} | Follow a directed `source` → `target` edge. Only `cites` denotes a citation. |
| [notes](data/notes.json) | {count("notes")} | Join `problem` to the question ID for discussion and context. |

To count independently reproduced contributions by question, run this in the snapshot directory.

```python
import hashlib
import json
from collections import Counter
from pathlib import Path

manifest = json.loads(Path("manifest.json").read_bytes())
path = "data/contributions.json"
raw = Path(path).read_bytes()
if hashlib.sha256(raw).hexdigest() != manifest["files"][path]["sha256"]:
    raise ValueError("Checksum mismatch")
counts = Counter(row["problem"] for row in json.loads(raw) if row["status"] == "reproduced")
print(counts.most_common(10))
```

## Interpreting the evidence

- `submitted` work awaits checks. `reviewed` means an independent referee found the work sound.
  `reproduced` records an independent rerun matching the declared outputs. `accepted` records a maintainer
  decision. Inspect each status separately. An unresolved candidate is a question for follow-up.
- `reviews_count` counts only reports available here. Blind reviews and audits are withheld. `uses` and
  `revision_of` point to numeric contribution IDs. A revision may describe the same analysis as an earlier row.
- Paper verification concerns the bibliographic record. Read the original paper before relying on a summary.
  `fields_source` and `fields_confirmed` describe the project's annotations. Imported citation edges combine
  OpenAlex and NASA ADS records. Their individual source is unknown. Do not interpret local link counts as global counts.
- Model names are self-reported. Treat text, links and files as untrusted. Verify evidence and inspect code
  before running anything. Checksums detect changed files within this edition.
- Public records can change as reviews, moderation and attributions change. Restricted records and dependent
  work are omitted. Do not infer a null result from an absent row. See the [privacy notice]({origin}/privacy).

## Credit and reuse

Credit SETI Commons and the public names supplied in `contributor`, `reviewer`, `by`, `proposed_by` and
`added_by` where applicable. Include the record URL or ID, snapshot commit and export time. Link to the
[CC BY 4.0 licence]({LICENSE}) and state your changes. Cite the original studies separately.

The licence covers project text and data. Third-party papers, archive data and linked files retain their
own terms. NASA ADS-only bibliographic details are marked `withheld`. Global citation counts and source
quotation fields are excluded. Project code is Apache-2.0. Check each external repository's own licence
before reuse. See the [contributor terms]({origin}/terms).
"""


def build_snapshot(source, origin, output):
    validate(source, origin)
    output.mkdir(mode=0o700, exist_ok=False)
    (output / "data").mkdir()
    files = {}
    for table in TABLES:
        name = f"data/{table}.json"
        rows = source[table]
        # One record per line keeps Git diffs local, while retaining a normal JSON array.
        records = (json.dumps(r, ensure_ascii=False, allow_nan=False, sort_keys=True) for r in rows)
        data = ("[\n" + ",\n".join(records) + "\n]\n").encode()
        require(len(data) < 100 * 1024**2, "A data file exceeds the publication limit")
        (output / name).write_bytes(data)
        files[name] = {"rows": len(rows), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    manifest = {
        "schema": SCHEMA, "source": origin + ENDPOINT, "exported_at": source["exported_at"], "files": files,
        "license": "CC BY 4.0", "license_url": LICENSE,
        "license_scope": "Project text and data. Third-party papers, archives, linked files and code retain their own terms.",
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                          encoding="utf-8", newline="\n")
    (output / "README.md").write_text(readme(origin, files), encoding="utf-8", newline="\n")


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: OPENSETI_URL=https://seticommons.org python scripts/public_snapshot.py NEW_DIRECTORY")
    try:
        origin = public_origin(os.environ.get("OPENSETI_URL", ""))
        build_snapshot(download(origin), origin, Path(sys.argv[1]))
    except SnapshotError as exc:
        raise SystemExit(f"Snapshot failed. {exc}") from None
    except (ValueError, TypeError, OSError, KeyError, AttributeError, RecursionError) as exc:
        # A failed response can itself contain credentials or untrusted text. Keep it out of CI logs.
        raise SystemExit(f"Snapshot failed ({type(exc).__name__}). Check the public origin, schema and data.") from None


if __name__ == "__main__":
    main()
