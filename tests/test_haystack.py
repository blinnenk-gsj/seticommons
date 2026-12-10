"""Haystack meter (openseti/haystack.py) against Wright, Kanodia & Lubar 2018 (AJ 156, 260; arXiv:1809.07252).

Tolerances:
* total haystack volume: 1% of the printed 6.4e116 m^5 Hz^2 s/W (printed to two figures);
* each Table 1 row: 6% of the printed fraction (printed to two figures, so rounding alone allows up to 5%);
* the combined fraction: 1% of the printed 6.0e-18.
"""
from __future__ import annotations

import math

import pytest

from openseti import haystack as H

WRIGHT_BIBCODE = "2018AJ....156..260W"


def bl_example(**over):
    """Breakthrough Listen L band as approximated in Wright 2018 Sec. 3.3."""
    p = dict(time_on_target_s=300, channel_width_hz=2.7, s_min_jy=17, nu_min_hz=1.1e9, nu_max_hz=1.9e9,
             sky_coverage_deg2=10.6, polarisation_fraction=1.0)
    p.update(over)
    return p


@pytest.fixture(scope="module")
def seed():
    return H.load_surveys()


@pytest.fixture(scope="module")
def table(seed):
    return [s for s in seed if s.get("in_wright2018_table")]


# ---------------------------------------------------------------- reproduction of the paper

def test_total_volume_matches_paper():
    assert H.WRIGHT2018.volume() == pytest.approx(H.WRIGHT2018_TOTAL_VOLUME, rel=0.01)


def test_breakthrough_listen_example_matches_paper():
    assert H.survey_volume(bl_example()) == pytest.approx(2.4e98, rel=0.02)          # Sec. 3.3
    assert H.survey_fraction(bl_example()) == pytest.approx(3.8e-19, rel=0.02)


def test_table1_rows_reproduce(table):
    assert len(table) == 14
    for s in table:
        assert H.survey_fraction(s["params"]) == pytest.approx(s["stated_fraction"], rel=0.06), s["id"]


def test_table1_combined_fraction(table):
    assert H.total_fraction(table) == pytest.approx(H.WRIGHT2018_COMBINED_FRACTION, rel=0.01)
    assert sum(s["stated_fraction"] for s in table) == pytest.approx(6.0e-18, rel=0.01)


def test_mwa_rows_printed_sky_coverage_is_swapped(table):
    """Table 1 prints 625 deg^2 for Tingay 2016 and 400 deg^2 for Tingay 2018; the fractions need the reverse."""
    mwa = {s["id"]: s for s in table if s["id"].startswith("w18-tingay")}
    as_printed = 0.0
    for s in mwa.values():
        p = dict(s["params"], sky_coverage_deg2=s["printed_sky_coverage_deg2"])
        as_printed += H.survey_fraction(p)
        assert H.survey_fraction(s["params"]) == pytest.approx(s["stated_fraction"], rel=0.01)
    assert as_printed == pytest.approx(3.86e-18, rel=0.01)      # vs 5.0e-18 printed for the two rows together


def test_released_script_distance_bound_changes_little():
    """The authors' script uses 32,600 ly instead of 10 kpc; fractions move by well under 1%."""
    h2 = H.Haystack(d_max_m=32600 * H.LIGHT_YEAR_M)
    assert H.survey_fraction(bl_example(), h2) == pytest.approx(H.survey_fraction(bl_example()), rel=0.005)


# ---------------------------------------------------------------- the integral itself

def _brute_force(phi, c, i, t_max, p0=1.0, d_max=1.0, n_t=160, n_d=300, n_nu=300):
    """Direct numerical integral of min(S_survey(nu, t), d^2/p0) d^2 over (nu, d, t), per steradian.

    Independent of the closed forms: the survey sensitivity is h(t) times the fraction of the signal inside the
    band [0, i], which produces the paper's trapezoids without using their widths."""
    np = pytest.importorskip("numpy")

    def h(t):
        if t < c:
            return 1.0 / phi
        if t < i:
            return math.sqrt(c / t) / phi
        return math.sqrt(c * i) / t / phi

    d = (np.arange(n_d) + 0.5) / n_d * d_max
    dd = d_max / n_d
    ceiling = (d * d / p0)[:, None]
    total = 0.0
    for lo, hi in ((0.0, c), (c, i), (i, t_max)):
        hi = min(hi, t_max)
        if hi <= lo:
            continue
        dt = (hi - lo) / n_t
        for t in lo + (np.arange(n_t) + 0.5) * dt:
            nu_lo, nu_hi = -t / 2, i + t / 2
            dnu = (nu_hi - nu_lo) / n_nu
            nu = nu_lo + (np.arange(n_nu) + 0.5) * dnu
            inside = np.clip(np.minimum(nu + t / 2, i) - np.maximum(nu - t / 2, 0.0), 0.0, None) / min(t, i)
            s = h(t) * inside[None, :]
            total += float(np.sum(np.minimum(s, ceiling) * (d * d)[:, None])) * dnu * dd * dt
    return total


@pytest.mark.parametrize("phi,c,i,t_max", [
    (0.5, 1.0, 10.0, 50.0),     # critical distance crosses d_max inside the c..i region
    (0.2, 1.0, 10.0, 50.0),     # ... and inside the t > i region
    (0.5, 1.0, 10.0, 0.6),      # haystack bandwidth bound below the channel width
    (0.5, 1.0, 10.0, 6.0),      # haystack bandwidth bound between channel and instrument bandwidth
    (3.0, 1.0, 10.0, 50.0),     # survey weaker than the ceiling almost everywhere
])
def test_closed_form_matches_brute_force(phi, c, i, t_max):
    exact = H._six_d_per_steradian(phi, c, i, 1.0, 1.0, t_max)
    assert exact == pytest.approx(_brute_force(phi, c, i, t_max), rel=0.01)


def test_complete_survey_fills_the_haystack():
    hs = H.WRIGHT2018
    p = dict(time_on_target_s=hs.t_max_s, channel_width_hz=2e7, phi_min_w_m2=1e-31, nu_min_hz=hs.nu_min_hz,
             nu_max_hz=hs.nu_max_hz, sky_coverage_sr=4 * math.pi)
    # Over-counts by about bw_t_max / (2 x frequency span) because signals straddling the band edge count too.
    assert H.survey_fraction(p) == pytest.approx(1.0, abs=2e-4)


def test_scalings():
    base = H.survey_volume(bl_example())
    assert H.survey_volume(bl_example(sky_coverage_deg2=21.2)) == pytest.approx(2 * base)
    assert H.survey_volume(bl_example(time_on_target_s=600)) == pytest.approx(2 * base)
    assert H.survey_volume(bl_example(polarisation_fraction=0.5)) == pytest.approx(0.5 * base)
    assert H.survey_volume(bl_example(s_min_jy=8.5)) > base                 # more sensitive, more volume
    capped = H.survey_volume(bl_example(time_on_target_s=10 * H.JULIAN_YEAR_S))
    assert capped == pytest.approx(base * H.JULIAN_YEAR_S / 300)            # repetition capped at T_max


def test_sensitivity_and_sky_inputs_are_equivalent():
    phi = 17 * H.JY * 2.7
    d_pc = 50.0
    eirp = phi * 4 * math.pi * (d_pc * H.PC_M) ** 2
    a = bl_example()
    b = {k: v for k, v in a.items() if k != "s_min_jy"} | {"phi_min_w_m2": phi}
    c = {k: v for k, v in a.items() if k != "s_min_jy"} | {"eirp_min_w": eirp, "eirp_distance_pc": d_pc}
    assert H.survey_volume(b) == pytest.approx(H.survey_volume(a))
    assert H.survey_volume(c) == pytest.approx(H.survey_volume(a))
    # 692 GBT beams at 1.5 GHz give Wright's 10.6 deg^2.
    beams = {k: v for k, v in a.items() if k != "sky_coverage_deg2"} | {"n_targets": 692, "dish_diameter_m": 100}
    assert H.sky_coverage_sr(beams) / H.SR_PER_DEG2 == pytest.approx(10.6, rel=0.01)
    theta = 1.22 * H.C_M_S / 1.5e9 / 100
    by_size = dict(beams, dish_diameter_m=None, beam_diameter_arcmin=math.degrees(theta) * 60)
    by_size.pop("dish_diameter_m")
    assert H.sky_coverage_sr(by_size) == pytest.approx(H.sky_coverage_sr(beams))


# ---------------------------------------------------------------- validation

def test_validate_accepts_good_input():
    assert H.validate(bl_example()) == []


@pytest.mark.parametrize("change,fragment", [
    ({"nu_max_hz": None}, "missing required field nu_max_hz"),
    ({"channel_width_hz": -1}, "channel_width_hz must be > 0"),
    ({"time_on_target_s": "soon"}, "time_on_target_s must be a finite number"),
    ({"time_on_target_s": float("nan")}, "time_on_target_s must be a finite number"),
    ({"time_on_target_s": True}, "time_on_target_s must be a finite number"),
    ({"nu_min_hz": 2.0e9}, "nu_max_hz must be greater than nu_min_hz"),
    ({"nu_min_hz": 2e11, "nu_max_hz": 3e11}, "outside the haystack"),
    ({"channel_width_hz": 1e9}, "channel_width_hz must be smaller than the band"),
    ({"s_min_jy": None}, "give one sensitivity"),
    ({"phi_min_w_m2": 1e-25}, "only one sensitivity option"),
    ({"s_min_jy": None, "eirp_min_w": 1e13}, "must be given together"),
    ({"sky_coverage_deg2": 50000}, "exceeds the whole sky"),
    ({"sky_coverage_deg2": None, "n_targets": 10}, "give sky_coverage_deg2"),
    ({"n_targets": 10}, "only one sky option"),
    ({"sky_coverage_deg2": None, "n_targets": 2.5, "dish_diameter_m": 100}, "whole number"),
    ({"sky_coverage_deg2": None, "n_targets": 2, "dish_diameter_m": 100, "beam_diameter_arcmin": 8}, "not both"),
    ({"polarisation_fraction": 1.5}, "polarisation_fraction must be in (0, 1]"),
    ({"modulation": "pulsed"}, "outside this haystack"),
    ({"eirp_w": 1e13}, "unknown field 'eirp_w'"),
])
def test_validate_catches_bad_input(change, fragment):
    p = bl_example()
    for k, v in change.items():
        if v is None:
            p.pop(k, None)
        else:
            p[k] = v
    errors = H.validate(p)
    assert any(fragment in e for e in errors), errors
    with pytest.raises(ValueError):
        H.survey_volume(p)


def test_validate_rejects_non_mapping():
    assert H.validate([1, 2]) == ["survey parameters must be a mapping"]


# ---------------------------------------------------------------- seed file

def test_seed_entries_are_valid_and_referenced(seed):
    ids = [s["id"] for s in seed]
    assert len(ids) == len(set(ids))
    for s in seed:
        assert H.validate(s["params"]) == [], s["id"]
        assert s["ref"]["survey"] and s["ref"]["parameters"], s["id"]
        for k in ("arxiv", "doi", "paper_id", "include_in_total", "in_wright2018_table"):
            assert k in s, (s["id"], k)
        for other in s.get("overlaps") or []:
            assert other in ids, (s["id"], other)
        if s["in_wright2018_table"]:
            assert s["ref"]["parameters"] == WRIGHT_BIBCODE
    later = [s for s in seed if not s["in_wright2018_table"]]
    # later searches, plus historical ones Wright et al. did not tabulate (e.g. 1970s-80s 22 GHz searches)
    assert later and all(isinstance(s["year"], int) and 1960 <= s["year"] <= 2030 for s in later)


def test_seed_total_excludes_overlapping_datasets(seed):
    total = H.load_surveys(only="total")
    ids = {s["id"] for s in total}
    for s in total:
        assert not (set(s.get("overlaps") or []) & ids), s["id"]
    assert H.total_fraction(total) > H.WRIGHT2018_COMBINED_FRACTION
    with pytest.raises(ValueError):
        H.load_surveys(only="everything")


# ---------------------------------------------------------------- coverage summaries

def test_frequency_coverage_sums_to_total(table):
    bins = H.frequency_coverage(table)
    assert bins[0]["nu_lo_hz"] == H.WRIGHT2018.nu_min_hz and bins[-1]["nu_hi_hz"] == H.WRIGHT2018.nu_max_hz
    assert sum(b["haystack_share"] for b in bins) == pytest.approx(1.0)
    assert sum(b["coverage"] * b["haystack_share"] for b in bins) == pytest.approx(H.total_fraction(table), rel=1e-9)
    for b in bins:
        assert b["coverage"] >= 0
        assert b["untouched"] == (b["coverage"] == 0) == (not b["surveys"])
    # Table 1 has nothing below 99 MHz or above 9 GHz.
    untouched = [b for b in bins if b["untouched"]]
    assert any(b["nu_hi_hz"] <= 99e6 for b in untouched)
    assert any(b["nu_lo_hz"] >= 9e9 for b in untouched)


def test_eirp_coverage_is_monotonic_and_saturates(table):
    rows = H.eirp_coverage(table)
    cov = [r["coverage"] for r in rows]
    assert all(c >= 0 for c in cov)
    assert all(b >= a for a, b in zip(cov, cov[1:]))
    hs = H.WRIGHT2018
    ceiling = 0.0
    for s in table:
        r = H.resolve(s["params"])
        ceiling += (r.omega / hs.omega_max_sr) * (r.band / (hs.nu_max_hz - hs.nu_min_hz)) * (r.time / hs.t_max_s) * r.eta_pol
    assert cov[-1] == pytest.approx(ceiling)              # at 3e29 W every survey reaches 10 kpc
    assert [r["inside_haystack"] for r in rows] == [r["eirp_w"] >= hs.eirp_min_w for r in rows]


def test_grid_marginal_matches_eirp_coverage(table):
    hs = H.WRIGHT2018
    nu_edges = H.log_edges(hs.nu_min_hz, hs.nu_max_hz, 3)
    grid = H.coverage_grid(table, nu_edges)
    span = hs.nu_max_hz - hs.nu_min_hz
    marginal = [sum(grid["cells"][f][e] * (nu_edges[f + 1] - nu_edges[f]) / span for f in range(len(nu_edges) - 1))
                for e in range(len(grid["eirp_centres_w"]))]
    assert marginal == pytest.approx([r["coverage"] for r in H.eirp_coverage(table)], rel=1e-9)
    for k in grid["untouched_nu_bins"]:
        assert all(v == 0 for v in grid["cells"][k])


def test_coverage_summary_shape(table):
    s = H.coverage_summary(table)
    assert s["total_fraction"] == pytest.approx(H.total_fraction(table))
    assert len(s["surveys"]) == 14
    assert s["haystack"]["volume"] == pytest.approx(H.WRIGHT2018.volume())
    assert s["untouched_frequency_bins"]


def test_log_edges():
    e = H.log_edges(1e7, 1.15e11, 4)
    assert e[0] == 1e7 and e[-1] == 1.15e11 and len(e) == 18
    assert all(b > a for a, b in zip(e, e[1:]))
    with pytest.raises(ValueError):
        H.log_edges(10, 1)


# ---------------------------------------------------------------- page and API

def test_haystack_page_and_api(client):
    r = client.get("/haystack", headers={"accept": "text/html"})
    assert r.status_code == 200 and "of the radio haystack searched" in r.text and "no listed survey has searched at all" in r.text
    assert client.get("/haystack?set=wright2018", headers={"accept": "text/html"}).status_code == 200
    j = client.get("/api/v1/haystack").json()
    assert j["total_fraction"] > 0 and j["surveys"] and len(j["frequency"]) == 17
    w = client.get("/api/v1/haystack", params={"set": "wright2018"}).json()
    assert len(w["surveys"]) == 14
    assert w["total_fraction"] == pytest.approx(H.WRIGHT2018_COMBINED_FRACTION, rel=0.06)
    assert client.get("/api/v1/haystack", params={"set": "bogus"}).status_code in (400, 422)


def test_haystack_fraction_for_a_proposed_search(client):
    p = bl_example()
    r = client.post("/api/v1/haystack/fraction", json={"params": p})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["fraction"] == pytest.approx(H.survey_fraction(p)) and j["relative_to_total"] > 0
    low = client.post("/api/v1/haystack/fraction", json={"params": bl_example(nu_min_hz=2e7, nu_max_hz=4e7)}).json()
    assert low["opens_untouched_bins"], "a 20-40 MHz search opens an untouched band"
    bad = client.post("/api/v1/haystack/fraction", json={"params": {"nu_min_hz": 1e9}})
    assert bad.status_code == 400 and bad.json()["errors"]
    assert client.post("/api/v1/haystack/fraction", json={"x": 1}).status_code == 400


def test_finished_openseti_searches_add_to_the_total(client):
    from openseti import db as dbm
    from openseti.programme import create_search
    before = client.get("/api/v1/haystack").json()["openseti"]["total_with_openseti"]
    with dbm.session_scope() as db:
        s = create_search(db, {"id": "hay-own", "title": "Own radio search", "tier": "catalog",
                               "dataset": {"name": "Demo"}, "haystack": bl_example(),
                               "pipeline": {"code_url": "https://github.com/example/x", "commit": "abc1234",
                                            "command": "run {shard}"},
                               "preregistration": "Hypothesis and decision rules stated here. " * 6,
                               "shards": [{"key": "a"}]})
        s.status = "complete"
        db.commit()
    j = client.get("/api/v1/haystack").json()["openseti"]
    assert any(x["id"] == "hay-own" for x in j["searches"])
    assert j["total_with_openseti"] == pytest.approx(before + H.survey_fraction(bl_example()))
    assert "Own radio search" in client.get("/haystack", headers={"accept": "text/html"}).text


@pytest.mark.parametrize("over", [{"s_min_jy": None, "phi_min_w_m2": 1e-300}, {"s_min_jy": None, "phi_min_w_m2": 5e-324},
                                  {"channel_width_hz": 1e-300}, {"s_min_jy": None, "phi_min_w_m2": 1e-100},
                                  {"s_min_jy": None, "eirp_min_w": 1e300, "eirp_distance_pc": 1e-300}])
def test_extreme_haystack_values_are_refused_not_crashing(client, over):
    p = {k: v for k, v in {**bl_example(), **over}.items() if v is not None}
    r = client.post("/api/v1/haystack/fraction", json={"params": p})
    assert r.status_code == 400 and r.json()["errors"], r.text


def test_every_listed_survey_is_inside_the_physical_bounds(seed):
    for s in seed:
        assert not H.validate(H._params(s)), s["id"]


def test_unsearched_intervals_are_exact():
    hs = [{"params": {"nu_min_hz": 1.0e9, "nu_max_hz": 1.2e9, "channel_width_hz": 1, "s_min_jy": 10,
                      "n_targets": 1, "dish_diameter_m": 100, "time_on_target_s": 300}},
          {"params": {"nu_min_hz": 1.1e9, "nu_max_hz": 1.5e9, "channel_width_hz": 1, "s_min_jy": 10,
                      "n_targets": 1, "dish_diameter_m": 100, "time_on_target_s": 300}}]
    assert H.searched_intervals(hs) == [(1.0e9, 1.5e9)]
    gaps = H.unsearched_intervals(hs)
    assert gaps[0] == (H.WRIGHT2018.nu_min_hz, 1.0e9) and gaps[1][0] == 1.5e9
    # a sliver survey does not mark its whole frequency bin as searched
    cov = H.frequency_coverage(hs)
    b = next(x for x in cov if x["nu_lo_hz"] <= 1.1e9 < x["nu_hi_hz"])
    assert 0 < b["band_searched"] < 1
