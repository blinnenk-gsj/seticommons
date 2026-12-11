"""Scientific curation is additive and must preserve an active reader's evidence."""
from __future__ import annotations

from datetime import timedelta

import pytest
import yaml
from sqlalchemy import select

from openseti.db import session_scope
from openseti.models import Answer, Contributor, Lease, Paper, Unit, utcnow
from openseti.seed import review_library

TARGET = "gamma2020followup"
READERS = ("place", "extract", "frontier")


def _review(db, temp, *, doi="10.1000/gamma", arxiv="2010.01074", supporting=False):
    version = {"doi": doi, "arxiv": arxiv}
    path = temp / "library_review.yaml"
    path.write_text(yaml.safe_dump({
        "open_versions": {TARGET: version},
        "supporting": [TARGET] if supporting else [],
    }), encoding="utf-8")
    index = {"arxiv:" + p.arxiv: p.id for p in db.scalars(select(Paper)) if p.arxiv}
    stats = {}
    review_library(db, path, index, stats)
    return stats


def _active(db):
    return list(db.scalars(select(Unit).where(Unit.ref == TARGET, Unit.status == "open", Unit.kind.in_(READERS))))


def test_versions_require_matching_doi_and_exclusive_preprint(client, tmp_path):
    with session_scope() as db:
        p = db.get(Paper, TARGET)
        assert _review(db, tmp_path, doi="10.1000/wrong", supporting=True) == {"version_conflicts": 1}
        assert _review(db, tmp_path, arxiv="1701.00001", supporting=True) == {"version_conflicts": 1}
        assert not p.arxiv and not p.context
        assert _review(db, tmp_path, doi="https://doi.org/10.1000/GAMMA",
                       arxiv="arXiv:2010.01074v2") == {"open_versions": 1}
        assert p.arxiv == "2010.01074"
        assert _review(db, tmp_path) == {}
        assert _review(db, tmp_path, arxiv="2101.01234") == {"version_conflicts": 1}
        assert p.arxiv == "2010.01074" and p.doi == "10.1000/gamma"


@pytest.mark.parametrize("protected", ["lease", "first_answer", "confirmed", "contributor", "unverified"])
def test_reclassification_respects_prior_and_pending_readings(client, agents, tmp_path, protected):
    agents("reader")
    with session_scope() as db:
        reader = db.scalar(select(Contributor.id))
        paper = db.get(Paper, TARGET)
        units = _active(db)
        assert any(u.kind == "extract" for u in units)
        if protected == "lease":
            end = utcnow() + timedelta(minutes=30)
            db.add(Lease(id="reading", unit_id=units[0].id, contributor_id=reader, expires_at=end, hard_deadline=end))
        elif protected == "first_answer":
            db.add(Answer(unit_id=units[0].id, contributor_id=reader, lease_id="read-once", payload={}))
        elif protected == "confirmed":
            paper.fields_confirmed = True
        elif protected == "contributor":
            paper.added_by_id = reader
        else:
            paper.status = "candidate"
        assert _review(db, tmp_path, supporting=True) == {}
        assert not paper.context and not paper.arxiv
        assert all(u.status == "open" for u in units)
        if protected == "lease":
            db.get(Lease, "reading").expires_at = utcnow() - timedelta(minutes=1)
            assert _review(db, tmp_path, supporting=True) == {"supporting": 1, "open_versions": 1}
            assert paper.context and paper.arxiv and not _active(db)
            assert _review(db, tmp_path, supporting=True) == {}


def test_optional_science_collections_can_be_absent(client):
    # A small private instance may launch without any case studies or reviewed literature.
    assert client.get("/api/v1/studies").json()["studies"] == []
    for track in ("compare", "measure"):
        preview = client.get("/api/v1/desk/preview", params={"track": track}).json()
        assert preview["open_units"] == 0 and preview["example"] is None


def test_duplicate_yaml_keys_cannot_replace_an_earlier_finish_condition(tmp_path):
    from openseti.seed import load_files

    (tmp_path / "done_when.yaml").write_text(
        "done_when:\n  q: {line: First, score: 8}\n  q: {line: Second, score: 10}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="done_when.yaml: line 3: duplicate YAML key 'q'"):
        load_files(tmp_path)


def test_malformed_linked_collections_are_reported_together():
    from scripts.check_seed import check_edition

    docs = {
        "channels.yaml": {"channels": [None]},
        "studies.yaml": {"studies": [{"channel": "radio", "steps": [None], "reading": "paper"}]},
        "done_when.yaml": {"done_when": ["q"]},
        "library_review.yaml": {"open_versions": {"a": None}},
    }
    errors = []
    check_edition(docs, {}, set(), {"a": {"doi": "10.1000/a"}}, errors)
    report = "\n".join(errors)
    assert "channels.yaml: expected a list" in report
    assert "steps: expected a list" in report and "reading: expected a list" in report
    assert "done_when.yaml: expected a mapping" in report
    assert "DOI does not match" in report and "malformed arXiv" in report


def test_editorial_links_fail_closed_on_broken_references_and_duplicate_steps():
    from scripts.check_seed import check_edition

    questions = {
        "q": {"title": "Test", "_file": "q.yaml", "references": ["a", "b"],
              "statement": "Compare [[a]] with [[b]].", "deliverables": ["Table"]},
    }
    papers = {"a": {"doi": "10.1000/a"}, "b": {"arxiv": "2010.01074"}}
    step = {"id": "q", "stage": "evidence", "label": "Test"}
    docs = {
        "done_when.yaml": {"done_when": {"q": {"line": "Done", "score": 8}}},
        "done_when_more.yaml": {"done_when": {"q": {"line": "a" * 401, "score": 120}}},
        "channels.yaml": {"channels": [{"id": "radio", "questions": [{"id": "q"}],
                                         "next_moves": ["unknown"], "why_now": "[[missing]]"}]},
        "studies.yaml": {"studies": [{"channel": "radio", "steps": [step, step],
                                        "reading": [{"id": "missing", "role": "Test"}]}]},
        "millennium.yaml": {"millennium": [{"id": "m", "title": "Main", "question": "Test",
                                             "milestones": ["retired"], "scoreboard": [{"ref": "missing"}]}]},
        "library_review.yaml": {"open_versions": {"a": {"doi": "10.1000/x", "arxiv": "2010.01074"}}},
    }
    errors = []
    check_edition(docs, questions, set(), papers, errors)
    report = "\n".join(errors)
    for text in ("duplicate finish condition", "at most 400", "score must", "unknown id unknown",
                 "inline citation missing", "expected stages", "duplicate step", "missing why",
                 "unknown id retired", "unresolved benchmark source", "DOI does not match",
                 "arXiv identifier conflicts"):
        assert text in report
