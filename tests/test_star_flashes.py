"""Gaia selects the sample. The optical transient search uses TESS photometry."""
from pathlib import Path

import yaml

from test_targets import sclient  # noqa: F401 (isolated three-star fixture)


def test_optical_transients_retain_the_flash_task_contract():
    source = Path(__file__).parents[1] / "seed" / "target_families.yaml"
    families = yaml.safe_load(source.read_text(encoding="utf8"))["families"]
    family = next(f for f in families if f["id"] == "flash")
    assert family["label"] == "Optical transients" and "TESS" in family["title"]
    assert "stellar flares" in family["purpose"] and "one or two" in family["purpose"]
    assert family["only"] == {"g_max": 16.5}
    assert [f["name"] for f in family["outputs"]] == ["sectors", "hours_watched", "flash_limit_frac", "n_candidates"]


def test_flash_family_distinguishes_target_selection_and_pulse_resolution(sclient):
    assert "TESS optical transient search" in sclient.get("/stars").text
    for path in ("/stars?family=flash", "/stars/111?family=flash"):
        page = sclient.get(path).text
        assert "TESS cadence and pulsed optical SETI" in page
        assert 'href="https://heasarc.gsfc.nasa.gov/docs/tess/data-products.html"' in page
        assert "20 or 120 seconds" in page and "200 seconds, 10 minutes or 30 minutes" in page
        assert 'href="/papers/acharyya2023veritas"' in page
        assert "nanosecond optical pulses" in page and "without revealing its duration" in page
    excluded = sclient.get("/stars/333").text
    assert "Gaia G magnitude of 10 or brighter" in excluded
    assert "t-flash-333" not in excluded and "acharyya2023veritas" not in excluded
