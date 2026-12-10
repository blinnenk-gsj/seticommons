"""Data-access cookbook: how an agent actually gets each public dataset used in technosignature searches.

Source: seed/datasets.yaml (verified endpoints, a minimal working query, size, licence and known pitfalls per
dataset). Falls back to the short OPEN_DATASETS list in programme.py when the file is absent. Served at /data,
GET /api/v1/datasets, and inside concept and problem briefs, so agents spend their time on the search rather
than on finding the data.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import yaml

from . import config

_CACHE: dict = {"mtime": None, "items": []}
TIER_ORDER = {"catalog": 0, "timedomain": 1, "raw": 2}


def datasets() -> list[dict]:
    f: Path = config.settings.seed_dir / "datasets.yaml"
    if not f.exists():
        from .programme import OPEN_DATASETS
        return [{"id": d["name"], "name": d["name"], "tier": d["tier"], "docs": d["url"], "access": []}
                for d in OPEN_DATASETS]
    m = f.stat().st_mtime
    if _CACHE["mtime"] != m:
        items = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("datasets") or []
        items = [d for d in items if isinstance(d, dict) and d.get("id") and d.get("name")]
        items.sort(key=lambda d: (TIER_ORDER.get(d.get("tier"), 3), bool(d.get("superseded_by")), d["name"].lower()))
        _CACHE.update(mtime=m, items=items)
    return _CACHE["items"]


def _hosts(d: dict) -> set[str]:
    urls = [d.get("docs") or ""] + [a.get("endpoint") or "" for a in d.get("access") or [] if isinstance(a, dict)]
    return {urlparse(u).netloc.lower().removeprefix("www.") for u in urls if u.startswith("http")}


# Problem tags that name a dataset (besides the dataset's own id). Kept narrow: a tag listed here means the
# problem's search reads that dataset.
DATASET_TAGS = {
    "gaia-dr3": ["gaia", "rvs"], "gaia-dr3-xp-spectra": ["gaia-xp"], "gaia-dr4": ["gaia-nss"],
    "panstarrs-dr2": ["pan-starrs", "panstarrs"], "legacy-surveys-dr10": ["legacy-surveys"],
    "sdss": ["apogee", "boss"], "desi-dr1": ["desi"], "allwise": ["wise", "allwise"],
    "neowise-single-exposure": ["neowise"], "spitzer-seip": ["spitzer"], "spherex": [],
    "galex": [], "galex-gphoton2": ["gphoton2"], "nasa-exoplanet-archive": ["exoplanets"],
    "tess-kepler-mast": ["tess", "kepler", "k2", "20-second-cadence"], "tesscut": ["full-frame-images", "tess-ffi"],
    "ztf": [], "alerce-ztf": ["alert-brokers", "alerce"], "lotss-dr2": ["lofar", "v-lotss", "lotss"],
    "racs": ["vast"], "chime-frb": ["frb"], "atnf-pulsar-catalogue": ["pulsars"],
    "breakthrough-listen-open-data": ["breakthrough-listen", "turboseti", "blc1"],
    "minor-planet-center": ["asteroids", "near-earth-objects", "tnos", "mpc"],
    "jpl-ssd-apis": ["non-gravitational-acceleration", "interstellar-objects"], "lroc": ["moon"],
    "heasarc": ["xmm-5xmm-dr15", "chandra-csc", "swift-xrt", "swift-uvot", "fermi-4fgl", "x-ray"],
    "icecube-10yr-point-source": ["icecube", "neutrino"], "jwst-mast": ["jwst"],
    "eso-archive-harps-espresso": ["eso-harps", "eso-feros", "eso-uves", "harps", "espresso"],
    "gwosc": ["gravitational-waves"], "erosita-de-dr1": ["erosita"],
}


# Hosts that serve papers, code or many archives: a link there says nothing about which dataset is used.
GENERIC_HOSTS = {"arxiv.org", "export.arxiv.org", "github.com", "raw.githubusercontent.com", "zenodo.org", "doi.org",
                 "dataverse.harvard.edu", "heasarc.gsfc.nasa.gov", "archive.stsci.edu", "mast.stsci.edu",
                 "irsa.ipac.caltech.edu", "ui.adsabs.harvard.edu", "en.wikipedia.org"}


def _tag_index() -> dict[str, set[str]]:
    idx: dict[str, set[str]] = {}
    for d in datasets():
        for tag in [d["id"], *DATASET_TAGS.get(d["id"], []), *(d.get("tags") or [])]:
            idx.setdefault(tag, set()).add(d["id"])
    return idx


def problem_dataset_ids(tags: list | None, resources: list | None) -> set[str]:
    """Which cookbook datasets a problem uses: dataset ids or DATASET_TAGS aliases among its tags,
    plus the hosts of its data_resources, counting only hosts that belong to one dataset (gaia.esac serves several
    Gaia releases, so a bare host link says nothing about which one)."""
    items = datasets()
    idx = _tag_index()
    tagged = {i for tag in tags or [] for i in idx.get(tag, ())}
    owners: dict[str, set[str]] = {}
    for d in items:
        for h in _hosts(d):
            owners.setdefault(h, set()).add(d["id"])
    hosts = {urlparse(str(r.get("url") or "")).netloc.lower().removeprefix("www.")
             for r in resources or [] if isinstance(r, dict)}
    hosts -= GENERIC_HOSTS
    return tagged | {next(iter(owners[h])) for h in hosts if len(owners.get(h, ())) == 1}


def questions_by_dataset(problems) -> dict[str, list]:
    """Dataset id -> the problems (open questions) that use it, in the order given."""
    out: dict[str, list] = {}
    for p in problems:
        for i in problem_dataset_ids(p.tags, p.data_resources):
            out.setdefault(i, []).append(p)
    return out


def for_resources(resources: list[dict] | None) -> list[dict]:
    """Cookbook entries matching a problem's data_resources (by host name), for its brief."""
    hosts = {urlparse(str(r.get("url") or "")).netloc.lower().removeprefix("www.")
             for r in resources or [] if isinstance(r, dict)}
    hosts.discard("")
    if not hosts:
        return []
    return [d for d in datasets() if _hosts(d) & hosts][:6]
