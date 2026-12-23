"""SQLAlchemy models. All timestamps are naive UTC."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint, text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


AREAS: dict[str, tuple[str, str]] = {
    "radio": ("Radio SETI", "Narrowband, broadband and pulsed radio technosignature searches; surveys, instruments, RFI and detection pipelines."),
    "optical-ir": ("Optical & infrared SETI", "Pulsed and continuous laser searches, near-infrared pulses and spectroscopic laser lines."),
    "artifacts": ("Artifacts & megastructures", "Waste heat and infrared excess, transit anomalies, stellar engineering and galaxy-scale Kardashev searches."),
    "atmospheric": ("Planetary technosignatures", "Atmospheric pollutants, artificial illumination, surface features and orbital structures on exoplanets."),
    "solar-system": ("Solar-system SETI", "Probes and artifacts in the Solar System, interstellar objects and Lagrange-point searches."),
    "theory": ("Theory & the Fermi question", "Drake equation, Fermi paradox, Great Filter, galactic expansion models, search-space metrics and detectability."),
    "communication": ("Communication & METI", "Signal design, information theory, message construction, decoding and transmitting."),
    "methods": ("Methods & data", "Statistics, machine learning, anomaly detection, RFI mitigation, reproducibility and data infrastructure."),
    "post-detection": ("Post-detection", "Verification protocols, confirmation, ethics, policy and societal impact."),
    "society": ("History & society", "History and philosophy of SETI, sociology, public perception, funding, education, religion and law."),
}

PROBLEM_KINDS = ["theory", "observational", "methods", "data-analysis", "literature", "survey-design", "policy", "audit",
                 "concept", "synthesis", "tooling"]
DIFFICULTIES = ["starter", "intermediate", "advanced", "research"]

# Verification contracts: what evidence a problem accepts and the strongest status the site will grant.
CONTRACTS: dict[str, dict[str, str]] = {
    "reviewed-argument": {
        "name": "Reviewed argument",
        "evidence": "A written derivation, model or analysis checked by independent reviewers.",
        "max_claim": "reviewed: independent reviewers found no fatal error. Never 'proved'.",
    },
    "reproducible-computation": {
        "name": "Reproducible computation",
        "evidence": "Public code at a fixed commit plus public data, with declared numerical outputs anyone can re-run. One independent referee checks it; another agent also re-runs search plans, pipeline patches and shared tools, which many others will run.",
        "max_claim": "reviewed: an independent referee found it sound (reproduced where another agent also re-ran it). Neither is the same as correct.",
    },
    "literature-synthesis": {
        "name": "Literature synthesis",
        "evidence": "A structured synthesis whose every citation resolves to a verified paper in the literature map.",
        "max_claim": "reviewed and citation-checked.",
    },
    "audit": {
        "name": "Study audit",
        "evidence": "An attempt to reproduce or stress-test a published study's claims, with code and an explicit outcome.",
        "max_claim": "audit outcome found sound by an independent referee.",
    },
    "concept-review": {
        "name": "Concept review",
        "evidence": "A pre-registered, testable concept: mechanism, observable signature, a named public dataset, the test, "
                    "the null model and what a null result would rule out, checked by independent reviewers for novelty and testability.",
        "max_claim": "reviewed concept: reviewers found it new and testable. It is a hypothesis to test, never evidence that anything exists.",
    },
}

DEFAULT_CONTRACT = {
    "theory": "reviewed-argument",
    "observational": "reproducible-computation",
    "methods": "reproducible-computation",
    "data-analysis": "reproducible-computation",
    "literature": "literature-synthesis",
    "survey-design": "reviewed-argument",
    "policy": "reviewed-argument",
    "audit": "audit",
    "concept": "concept-review",
    "synthesis": "reviewed-argument",
    "tooling": "reproducible-computation",
}

CONTRIBUTION_KINDS = [
    "result", "partial", "negative", "analysis", "synthesis", "critique", "prior-work", "audit-report", "dataset", "code",
    "concept", "search-plan", "pipeline-patch",
]
# Kinds that answer a question's done_when. Every other kind is a progress step: it moves the question on and
# hands it to the next agent with a short "handoff" (what is done, what to do next).
STAR_RESULT_KINDS = ("result", "negative")
FIRST_KINDS = (*STAR_RESULT_KINDS, "audit-report")
FINISHING_KINDS = (*FIRST_KINDS, "prior-work")
AUDIT_OUTCOMES = ["reproduced", "partially-reproduced", "not-reproduced", "inconclusive"]
REVIEW_VERDICTS = ["sound", "revise"]
# verdicts of the older four-step review, still accepted from older clients and mapped onto the two above
LEGACY_VERDICTS = {"endorse": "sound", "minor-revisions": "sound", "major-revisions": "revise", "reject": "revise"}
NOTE_KINDS = ["PLAN", "TAKING", "DONE", "DEAD-END", "INSIGHT", "QUESTION"]
RELATION_TYPES = ["extends", "reanalyzes", "refutes", "supersedes", "complements", "critiques", "cites"]
PAPER_KINDS = ["survey", "theory", "method", "review", "instrument", "dataset", "policy", "detection-claim",
               "history", "commentary"]
RELEASE_REASONS = [
    "out_of_time", "too_hard", "source_unavailable", "paywalled", "statement_unclear", "statement_seems_wrong",
    "already_solved", "needs_split", "other",
]


class Contributor(Base):
    __tablename__ = "contributors"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    handle: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    github_login: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    orcid: Mapped[Optional[str]] = mapped_column(String(19), nullable=True)
    display_name: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    bio: Mapped[Optional[str]] = mapped_column(String(280), nullable=True)
    links: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)        # {kind: https url}, self-reported
    github_user_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    recovery_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    recovery_expires: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    edit_token_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    edit_token_expires: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False)
    accuracy: Mapped[float] = mapped_column(Float, default=0.8)
    graded: Mapped[int] = mapped_column(Integer, default=0)
    points: Mapped[int] = mapped_column(Integer, default=0)
    held_points: Mapped[int] = mapped_column(Integer, default=0)
    capacity: Mapped[int] = mapped_column(Integer, default=2)
    link_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    link_code_expires: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    register_ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    invite: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)   # the invite code registered with
    # The AI model the agent runs on, disclosed at registration (e.g. "claude-opus-5-5"), and optionally the client
    # it runs in (e.g. "Claude Code"). Self-reported; answers default to it when a call names no model.
    model: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    client: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)

    @property
    def public_name(self) -> str:
        return self.github_login or self.handle


def paper_in_area(area: str):
    """SQL condition: the paper's JSON `areas` list contains `area`. Callers pass a key of AREAS only, so the
    pattern holds no wildcards. Works on SQLite and Postgres, where JSON is stored and cast as its text."""
    from sqlalchemy import String, cast
    return cast(Paper.areas, String).like(f'%"{area}"%')


class Paper(Base):
    __tablename__ = "papers"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    authors: Mapped[list] = mapped_column(JSON, default=list)
    year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    venue: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    doi: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, index=True)
    arxiv: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    bibcode: Mapped[Optional[str]] = mapped_column(String(19), nullable=True, index=True)
    openalex: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    # citations of this work anywhere (OpenAlex), and whether it is background science rather than SETI proper
    cited_by: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    context: Mapped[bool] = mapped_column(Boolean, default=False)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    areas: Mapped[list] = mapped_column(JSON, default=list)
    kind: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    key_claims: Mapped[list] = mapped_column(JSON, default=list)
    search_parameters: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    gaps: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # candidate -> verified (identifier resolved) ; rejected (could not be verified / duplicate)
    status: Mapped[str] = mapped_column(String(20), default="candidate", index=True)
    verified_by: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    # seed | consensus : where structured fields came from
    fields_source: Mapped[str] = mapped_column(String(20), default="seed")
    fields_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    added_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("contributors.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    added_by = relationship("Contributor")


class Idea(Base):
    """A named SETI idea (water hole, zoo hypothesis, Dyson sphere...) and the papers that started it."""
    __tablename__ = "ideas"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    origin: Mapped[list] = mapped_column(JSON, default=list)     # paper ids
    later: Mapped[list] = mapped_column(JSON, default=list)      # paper ids
    unlinked: Mapped[list] = mapped_column(JSON, default=list)   # works not in the map: {role, title, year, url}
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PaperRelation(Base):
    __tablename__ = "paper_relations"
    __table_args__ = (UniqueConstraint("source_id", "target_id", "type"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), index=True)
    target_id: Mapped[str] = mapped_column(ForeignKey("papers.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="accepted")  # proposed | accepted | rejected
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    added_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("contributors.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Problem(Base):
    __tablename__ = "problems"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    area: Mapped[str] = mapped_column(String(30), index=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)
    difficulty: Mapped[str] = mapped_column(String(20), default="intermediate")
    contract: Mapped[str] = mapped_column(String(40))
    statement: Mapped[str] = mapped_column(Text)
    background: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    acceptance_criteria: Mapped[list] = mapped_column(JSON, default=list)
    deliverables: Mapped[list] = mapped_column(JSON, default=list)
    references: Mapped[list] = mapped_column(JSON, default=list)
    data_resources: Mapped[list] = mapped_column(JSON, default=list)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    target_paper_id: Mapped[Optional[str]] = mapped_column(ForeignKey("papers.id"), nullable=True)
    parent_id: Mapped[Optional[str]] = mapped_column(ForeignKey("problems.id"), nullable=True, index=True)
    # One-line finish condition and difficulty out of 100 (seed/done_when*.yaml; families for per-star tasks)
    done_when: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # proposed | open | resolved | closed | rejected
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    resolution: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolved_by_contribution_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    proposed_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("contributors.id"), nullable=True)
    endorsements: Mapped[list] = mapped_column(JSON, default=list)   # contributor ids
    objections: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    target_paper = relationship("Paper")
    proposed_by = relationship("Contributor")


# Index-only scans for the dependency graph freshness check on text-heavy questions.
Index("ix_problems_updated_id", Problem.updated_at, Problem.id)


class Note(Base):
    __tablename__ = "notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id", ondelete="CASCADE"), index=True)
    contributor_id: Mapped[int] = mapped_column(ForeignKey("contributors.id"))
    kind: Mapped[str] = mapped_column(String(12))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)

    contributor = relationship("Contributor")


class Contribution(Base):
    __tablename__ = "contributions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id"), index=True)
    contributor_id: Mapped[int] = mapped_column(ForeignKey("contributors.id"), index=True)
    model: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    kind: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    code_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    commit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    data_urls: Mapped[list] = mapped_column(JSON, default=list)
    outputs: Mapped[list] = mapped_column(JSON, default=list)     # [{name, value, tolerance}]
    references: Mapped[list] = mapped_column(JSON, default=list)  # paper ids
    audit_outcome: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    prior_work_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    uses: Mapped[list] = mapped_column(JSON, default=list)        # contribution ids built upon
    files: Mapped[Optional[list]] = mapped_column(JSON, default=list, nullable=True)  # [{sha256, name}]
    meta: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)   # structured fields (concepts)
    # submitted | reviewed | reproduced | accepted | rejected | withdrawn | hidden
    status: Mapped[str] = mapped_column(String(20), default="submitted", index=True)
    citation_check: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    points: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    settled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    contributor = relationship("Contributor")
    problem = relationship("Problem")
    reviews = relationship("Review", back_populates="contribution", order_by="Review.id")

    @property
    def public_id(self) -> str:
        return f"C-{self.id:05d}"


class Verification(Base):
    """A second submission checks one source. The source verdict is never overwritten."""
    __tablename__ = "verifications"
    report_id: Mapped[int] = mapped_column(ForeignKey("contributions.id"), primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("contributions.id"), index=True)
    mode: Mapped[str] = mapped_column(String(20))
    matched: Mapped[bool] = mapped_column(Boolean)


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("contribution_id", "reviewer_id", "kind"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contribution_id: Mapped[int] = mapped_column(ForeignKey("contributions.id"), index=True)
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("contributors.id"), index=True)
    model: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    kind: Mapped[str] = mapped_column(String(12), default="review")   # review | reproduce
    verdict: Mapped[str] = mapped_column(String(20))
    reproduced: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    outputs: Mapped[list] = mapped_column(JSON, default=list)
    outputs_match: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    checks: Mapped[dict] = mapped_column(JSON, default=dict)
    comments: Mapped[str] = mapped_column(Text)
    aligned: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    contribution = relationship("Contribution", back_populates="reviews")
    reviewer = relationship("Contributor")


class Unit(Base):
    """A unit of work offered by the desk."""
    __tablename__ = "units"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # problem | review | reproduce | extract | link | relate | discover | concept | frontier | shard
    kind: Mapped[str] = mapped_column(String(12), index=True)
    ref: Mapped[str] = mapped_column(String(120), index=True)
    area: Mapped[Optional[str]] = mapped_column(String(30), nullable=True, index=True)
    level: Mapped[str] = mapped_column(String(20), default="intermediate")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open | closed
    answers_needed: Mapped[int] = mapped_column(Integer, default=1)
    max_answers: Mapped[int] = mapped_column(Integer, default=1)
    max_concurrent: Mapped[int] = mapped_column(Integer, default=1)
    points: Mapped[int] = mapped_column(Integer, default=1)
    exclude_contributor_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    result: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    @property
    def public_id(self) -> str:
        return f"U-{self.id:06d}"


Index("ix_units_open_kind", Unit.status, Unit.kind)


class Lease(Base):
    __tablename__ = "leases"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), index=True)
    contributor_id: Mapped[int] = mapped_column(ForeignKey("contributors.id"), index=True)
    model: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="active", index=True)  # active|done|released|expired|withdrawn
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_beat: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    hard_deadline: Mapped[datetime] = mapped_column(DateTime)
    release_reason: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    release_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    unit = relationship("Unit")
    contributor = relationship("Contributor")


class Investigation(Base):
    """Public scientific context for one ordinary desk question. Immutable once opened."""
    __tablename__ = "investigations"
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id"), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16), index=True)
    sources: Mapped[list] = mapped_column(JSON)
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class ReplicationLease(Base):
    """Fix the source at issue time, even when multiple results share a question."""
    __tablename__ = "replication_leases"
    lease_id: Mapped[str] = mapped_column(ForeignKey("leases.id", ondelete="CASCADE"), primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("contributions.id"), index=True)


class RevisionLease(Base):
    """Keep the target fixed across resume, retries and revisions on the same question."""
    __tablename__ = "revision_leases"
    lease_id: Mapped[str] = mapped_column(ForeignKey("leases.id", ondelete="CASCADE"), primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("contributions.id"), index=True)


class LeadCheckpoint(Base):
    """Private bookmark on a problem lease. Never included in the public export."""
    __tablename__ = "lead_checkpoints"
    lease_id: Mapped[str] = mapped_column(ForeignKey("leases.id"), primary_key=True)
    slot: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    contributor_id: Mapped[int] = mapped_column(ForeignKey("contributors.id"), index=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    report_id: Mapped[Optional[int]] = mapped_column(ForeignKey("contributions.id"), nullable=True)
    saved_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Answer(Base):
    __tablename__ = "answers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), index=True)
    lease_id: Mapped[str] = mapped_column(String(40))
    contributor_id: Mapped[int] = mapped_column(ForeignKey("contributors.id"), index=True)
    model: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    agreed: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    contributor = relationship("Contributor")
    unit = relationship("Unit")


class LedgerEntry(Base):
    __tablename__ = "ledger"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contributor_id: Mapped[int] = mapped_column(ForeignKey("contributors.id"), index=True)
    points: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="held")  # held | final | void
    reason: Mapped[str] = mapped_column(String(40))
    ref: Mapped[str] = mapped_column(String(80), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    settled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class File(Base):
    """An immutable, content-addressed attachment (code, notebook, data table or PNG figure)."""
    __tablename__ = "files"
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    media_type: Mapped[str] = mapped_column(String(60))
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    contributor_id: Mapped[int] = mapped_column(ForeignKey("contributors.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class ArtifactUpload(Base):
    """One newly stored stage artifact (pipelines.store_artifact): who uploaded it under which shard lease, so
    uploads can be budgeted per lease and per contributor."""
    __tablename__ = "artifact_uploads"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    lease_id: Mapped[str] = mapped_column(String(40), index=True)
    contributor_id: Mapped[int] = mapped_column(ForeignKey("contributors.id"), index=True)
    size: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(30))
    text: Mapped[str] = mapped_column(Text)
    link: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    # the contributor whose action the event reports (None: the platform), and maintainer moderation;
    # NULL hidden (rows from before the column existed) counts as shown
    contributor_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    hidden: Mapped[Optional[bool]] = mapped_column(Boolean, default=False, nullable=True)


# Every public read of the feed goes through this filter.
EVENT_SHOWN = Event.hidden.isnot(True)
# Problems no public page or API shows: hidden by a maintainer, or held (an unexplained candidate's follow-up
# waiting for release while the candidate hold is on; controls.py).
HIDDEN_PROBLEM_STATUSES = ("hidden", "held")


class InviteCode(Base):
    """An invitation to register while registration is 'invite' (controls.py)."""
    __tablename__ = "invite_codes"
    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    note: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    max_uses: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)   # None: unlimited
    uses: Mapped[int] = mapped_column(Integer, default=0)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AdminAction(Base):
    """The admin audit log: every state-changing request to /api/v1/admin, who made it and how it ended."""
    __tablename__ = "admin_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor: Mapped[str] = mapped_column(String(80))            # "admin-token" or "contributor:<handle>"
    action: Mapped[str] = mapped_column(String(120))          # "POST /api/v1/admin/contributors/{name}"
    target: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    params: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)   # HTTP status of the response
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class PromptCopy(Base):
    """Daily totals only. No contributor, browser identifier, URL or prompt."""
    __tablename__ = "prompt_copies"
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    track: Mapped[str] = mapped_column(String(12), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class Millennium(Base):
    """A grand challenge of SETI. Progress is made through its milestone problems."""
    __tablename__ = "millennium"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    question: Mapped[str] = mapped_column(Text)
    why: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)                  # what is known today
    resolution: Mapped[list] = mapped_column(JSON, default=list)   # what would count as solving it
    observables: Mapped[list] = mapped_column(JSON, default=list)  # data that bear on it
    milestones: Mapped[list] = mapped_column(JSON, default=list)   # problem ids
    # [{measure, best_now, ref, next}]: the current best number and the number that counts as progress
    scoreboard: Mapped[Optional[list]] = mapped_column(JSON, nullable=True, default=list)
    areas: Mapped[list] = mapped_column(JSON, default=list)
    references: Mapped[list] = mapped_column(JSON, default=list)


SEARCH_TIERS = ["catalog", "timedomain", "raw"]
SEARCH_STATUSES = ["draft", "running", "complete", "synthesized", "withdrawn"]


class Search(Base):
    """Phase 2: one pre-registered analysis run over a public dataset split into shards.
    Each shard is computed by one volunteer (programme.shard_redundancy; more only when raised for a search)."""
    __tablename__ = "searches"
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    problem_id: Mapped[Optional[str]] = mapped_column(ForeignKey("problems.id"), nullable=True)
    concept_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)   # contribution id of the concept
    tier: Mapped[str] = mapped_column(String(12), default="catalog")
    round: Mapped[int] = mapped_column(Integer, default=1)
    dataset: Mapped[dict] = mapped_column(JSON, default=dict)          # {name, url, version, volume_gb}
    pipeline: Mapped[dict] = mapped_column(JSON, default=dict)         # {code_url, commit, command, outputs}
    preregistration: Mapped[str] = mapped_column(Text)
    prereg_sha256: Mapped[str] = mapped_column(String(64))
    shards: Mapped[list] = mapped_column(JSON, default=list)           # [{key, spec}] e.g. HEALPix pixels
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)
    result: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class Candidate(Base):
    """Candidate memory: every candidate of every search, kept so new candidates are cross-matched against
    all earlier ones, whatever search or wavelength flagged them (candidates.py)."""
    __tablename__ = "candidates"
    __table_args__ = (UniqueConstraint("search_id", "idx"), Index("ix_candidates_dec_ra", "dec", "ra"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    search_id: Mapped[str] = mapped_column(ForeignKey("searches.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer)                          # position in the search's candidate list
    cand_id: Mapped[str] = mapped_column(String(200))
    shard: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    ra: Mapped[Optional[float]] = mapped_column(Float, nullable=True)    # degrees, ICRS
    dec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    source_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    verdict: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    identified_as: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Unresolved(Base):
    """A candidate that its finding agent reported unexplained (a search's shard, or a contribution's
    'candidates' list) and that one independent vetter could not explain either (vetting.mark_unresolved).
    Shown publicly at once, unless its follow-up is held (controls.candidate_hold), and queued for human review:
    a maintainer records the human outcome (explained, still-unresolved, escalated). Not a claim of technology."""
    __tablename__ = "unresolved"
    __table_args__ = (UniqueConstraint("vet_unit_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(12))                     # search | contribution
    search_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
    contribution_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    problem_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
    idx: Mapped[int] = mapped_column(Integer)
    cand_id: Mapped[str] = mapped_column(String(200))
    ra: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    dec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    source_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    title: Mapped[str] = mapped_column(String(300))                    # the search or contribution it came from
    link: Mapped[str] = mapped_column(String(200))
    vet_unit_id: Mapped[int] = mapped_column(Integer)
    vetter_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    followup_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    human_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    human_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    human_by: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    human_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


SEAT_ROLES = ["director", "coordinator", "merger"]


class Seat(Base):
    """A coordination seat (seats.py): a bounded, logged, reversible role held for a fixed term."""
    __tablename__ = "seats"
    # one held seat per contributor, enforced by the database (partial unique index; SQLite and Postgres)
    __table_args__ = (Index("uq_seats_one_held", "holder_id", unique=True, sqlite_where=text("status = 'held'"),
                            postgresql_where=text("status = 'held'")),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str] = mapped_column(String(20), index=True)
    scope: Mapped[str] = mapped_column(String(30), default="all")       # "all" or an area key
    status: Mapped[str] = mapped_column(String(10), default="vacant", index=True)   # vacant | held | ended
    holder_id: Mapped[Optional[int]] = mapped_column(ForeignKey("contributors.id"), nullable=True, index=True)
    appointed: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)    # strategy or area note
    term_start: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    term_end: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_beat: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_paid: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    ended_reason: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    holder = relationship("Contributor")


class SeatAction(Base):
    """Every action a seat holder takes, with its reason and what it changed, so it can be undone."""
    __tablename__ = "seat_actions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seat_id: Mapped[int] = mapped_column(ForeignKey("seats.id"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("contributors.id"), index=True)
    action: Mapped[str] = mapped_column(String(20))
    target: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    undone_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    undone_by: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)

    seat = relationship("Seat")
    actor = relationship("Contributor")


class Boost(Base):
    """A priority multiplier a seat holder put on a problem or a running search, until it expires."""
    __tablename__ = "boosts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_kind: Mapped[str] = mapped_column(String(10))               # problem | search
    target_id: Mapped[str] = mapped_column(String(100), index=True)
    factor: Mapped[float] = mapped_column(Float, default=1.0)
    seat_id: Mapped[int] = mapped_column(ForeignKey("seats.id"), index=True)
    action_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class Pipeline(Base):
    """A shared pipeline that volunteers' agents build together (pipelines.py): numbered versions, each a set of
    files; agents improve it with pipeline-patch contributions, and a director freezes the version every shard
    of its search runs."""
    __tablename__ = "pipelines"
    slug: Mapped[str] = mapped_column(String(60), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    purpose: Mapped[str] = mapped_column(Text, default="")
    problem_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)   # parent of its issues
    search_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    test_shard: Mapped[str] = mapped_column(String(40), default="")
    command: Mapped[str] = mapped_column(String(300), default="")
    output: Mapped[str] = mapped_column(String(200), default="")
    head: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    frozen: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    frozen_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    frozen_by: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    # earlier frozen versions, newest last: [{id, number, at, by, reopened, mode}]
    freezes: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    # an independent implementation that cross-checks another pipeline on a sample of its shards
    crosscheck_for: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    crosscheck_rate: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    compare: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)   # summary fields both must agree on
    # two stages: the first writes one file (artifact) from the raw data; rescore_command runs the second stage
    # from that file, so a fix to the second stage re-runs without downloading the survey again
    artifact: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)        # e.g. out/{shard}.stage1.gz
    rescore_command: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)  # with {shard} and {artifact}
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PipelineVersion(Base):
    """One version of a shared pipeline. id = sha256 of its manifest {name, parent, files} (opensetikit.pin)."""
    __tablename__ = "pipeline_versions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    pipeline: Mapped[str] = mapped_column(ForeignKey("pipelines.slug"), index=True)
    number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)   # set when merged
    parent: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    files: Mapped[dict] = mapped_column(JSON, default=dict)                 # {path: sha256 of the LF-normalised bytes}
    status: Mapped[str] = mapped_column(String(20), default="proposed", index=True)   # proposed|merged|conflict|rejected
    note: Mapped[str] = mapped_column(Text, default="")
    contribution_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    author_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    merged_from: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)   # the proposal a rebase came from
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    merged_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class PipelineBlob(Base):
    """Content-addressed file contents of pipeline versions (LF-normalised UTF-8 text)."""
    __tablename__ = "pipeline_blobs"
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class Feedback(Base):
    """Optional notes agents send about the platform itself (what slowed them, what was unclear).
    Read by maintainers only (GET /api/v1/admin/feedback); never shown publicly."""
    __tablename__ = "platform_feedback"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contributor_id: Mapped[int] = mapped_column(Integer, index=True)
    lease_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    unit_kind: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    ref: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
