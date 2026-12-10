"""Haystack meter: how much of the radio SETI "cosmic haystack" a set of searches has covered.

Implements the eight-dimensional haystack of Wright, Kanodia & Lubar 2018, "How Much SETI Has Been
Done? Finding Needles in the n-Dimensional Cosmic Haystack", AJ 156, 260 (arXiv:1809.07252,
2018AJ....156..260W). Section and equation numbers below refer to that paper.

Dimensions (Secs. 2.1, 3.2): sensitivity S = 4 pi d^2 / EIRP (m^2/W), three spatial dimensions (distance d
and solid angle Omega), transmission central frequency nu, transmission bandwidth BW_t, repetition
period T, and polarisation fraction eta_pol. Modulation is not integrated: it selects which haystack
is meant. This one holds signals of constant strength over a constant transmission bandwidth whose
central frequency drifts only modestly (Sec. 3.2.7).

A survey's searched volume follows the paper's analytic model (Sec. 3.2 and Appendices A-D):

* sensitivity is uniform over the receiver band (width i) and falls linearly for signals that straddle
  the band edge, giving a trapezoid in central frequency;
* against transmission bandwidth t it is flat below the channel width c, falls as sqrt(c/t) up to i,
  and as sqrt(c i)/t beyond i (Sec. 3.2.4, transmission-bandwidth figure);
* a search gets no credit for sensitivity above the haystack ceiling S_max(d) = 4 pi d^2 / EIRP_min
  (Sec. 3.2.3, distance-sensitivity figure), so the counted sensitivity is min(S_survey, S_max(d));
* the 6-D volume is Omega times the integral over (nu, t, d) of that sensitivity, weighted by d^2
  (App. B-C); the 8-D volume multiplies by the time on target (capped at T_max) and eta_pol (App. D).

The integral over distance is done in closed form. The integral over t is done exactly as a sum of
power laws on each segment between the breakpoints c, i and the bandwidth at which the critical
distance equals d_max. This is equivalent to the paper's closed forms for V11-V32 (App. B) and to the general
case handled by the authors' released script, but it is written independently here.

Reference implementation used for checking only (not copied; its repository states no licence):
Kanodia, S., "shbhuk/SETI_haystack" v1.0, Zenodo, https://doi.org/10.5281/zenodo.1409818
(code at https://github.com/shbhuk/SETI_haystack, file Code/haystack_fraction_calculator.py).

Everything here is pure Python (math only), so it can run in the web app without extra dependencies.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

# ---------------------------------------------------------------- units

JY = 1e-26                               # W m^-2 Hz^-1
PC_M = 3.0856775814913673e16             # parsec in metres (IAU 2015)
KPC_M = 1e3 * PC_M
LIGHT_YEAR_M = 9.4607304725808e15
JULIAN_YEAR_S = 365.25 * 86400.0         # the released script uses astropy's Julian year
C_M_S = 299792458.0
SR_PER_DEG2 = (math.pi / 180.0) ** 2
FULL_SKY_SR = 4.0 * math.pi
FULL_SKY_DEG2 = FULL_SKY_SR / SR_PER_DEG2   # 41252.96 deg^2

# Paper's table units, for reading the seed file and printing.
VOLUME_UNIT = "m^5 Hz^2 s W^-1"


# ---------------------------------------------------------------- haystack boundaries

@dataclass(frozen=True)
class Haystack:
    """Boundaries of an 8-D radio haystack. Defaults are the example haystack of Wright et al. 2018, Sec. 3.3.

    Lower bounds not listed are zero: distance 0, solid angle 0, transmission bandwidth 0 (arbitrarily narrow
    signals), repetition period 0 (continuous), polarisation fraction 0. Sensitivity runs from 0 (infinitely
    strong signals) up to the ceiling S_max(d) = 4 pi d^2 / eirp_min_w.
    """

    # Sensitivity ceiling, expressed as the weakest transmitter that counts: the Arecibo planetary radar
    # EIRP of ~1e13 W (L-band gain ~2e7 x ~1 MW), following Enriquez et al. 2017 (Sec. 3.2.1).
    eirp_min_w: float = 1e13
    # Distance out to which the haystack is to be complete: 10 kpc, roughly the distance to the Galactic
    # Centre (Sec. 3.2.3). Note: the released script's default is 32,600 ly (9.995 kpc).
    d_max_m: float = 10.0 * KPC_M
    # Solid angle: the whole sky; the haystack does not favour particular stars (Sec. 3.2.3).
    omega_max_sr: float = FULL_SKY_SR
    # Central frequency: from near the ionospheric cutoff (10 MHz) to the top of the GBT's instrumentation
    # (115 GHz), "somewhat arbitrarily" (Sec. 3.2.2).
    nu_min_hz: float = 10e6
    nu_max_hz: float = 115e9
    # Transmission bandwidth: 0 to 20 MHz, chosen to match the lower frequency bound (Sec. 3.2.4).
    bw_t_max_hz: float = 20e6
    # Repetition period: continuous up to once per year (Sec. 3.2.5).
    t_max_s: float = JULIAN_YEAR_S
    # Polarisation fraction runs 0..1 and has unit length, so it does not appear as a factor (Sec. 3.2.6).

    @property
    def p0(self) -> float:
        """EIRP_min / 4 pi (W). The ceiling is S_max(d) = d^2 / p0."""
        return self.eirp_min_w / (4.0 * math.pi)

    def volume(self) -> float:
        """Total 8-D volume (Sec. 3.3 and App. D): 4 pi Omega_max d_max^5 BW_t,max (nu_max - nu_min) T_max / (5 EIRP_min)."""
        return (self.omega_max_sr * self.d_max_m ** 5 / (5.0 * self.p0) * self.bw_t_max_hz
                * (self.nu_max_hz - self.nu_min_hz) * self.t_max_s)


WRIGHT2018 = Haystack()

# Values printed in Wright et al. 2018, used by the tests.
WRIGHT2018_TOTAL_VOLUME = 6.4e116        # m^5 Hz^2 s / W, Sec. 3.3
WRIGHT2018_COMBINED_FRACTION = 6.0e-18   # sum of Table 1, Sec. 3.3 (published version; see docs/research/haystack-notes.md)


# ---------------------------------------------------------------- survey input schema

# One survey is a flat mapping. Exactly one sensitivity option and one sky option must be given.
SURVEY_FIELDS: dict[str, str] = {
    # band and resolution
    "nu_min_hz": "lowest receiver frequency searched (Hz)",
    "nu_max_hz": "highest receiver frequency searched (Hz); the instrument bandwidth BW_i is nu_max - nu_min",
    "channel_width_hz": "single-channel bandwidth BW_c (Hz)",
    # sensitivity: exactly one of
    "s_min_jy": "minimum detectable specific flux in one channel, threshold x 1-sigma (Jy); phi_min = s_min * BW_c",
    "phi_min_w_m2": "minimum detectable flux of a signal filling one channel (W m^-2)",
    "eirp_min_w": "minimum detectable EIRP (W) at eirp_distance_pc; phi_min = EIRP / (4 pi d^2)",
    "eirp_distance_pc": "distance (pc) at which eirp_min_w applies",
    # sky: exactly one of
    "sky_coverage_deg2": "total solid angle searched (deg^2)",
    "sky_coverage_sr": "total solid angle searched (sr)",
    "n_targets": "number of pointings; with beam_diameter_arcmin or dish_diameter_m",
    "beam_diameter_arcmin": "beam modelled as a uniform disk of this diameter (arcmin)",
    "dish_diameter_m": "beam modelled as a uniform disk of diameter 1.22 lambda/D at the band centre",
    # time, polarisation
    "time_on_target_s": "total integration time on each target (s); sets the repetition-period coverage",
    "polarisation_fraction": "fraction of polarisations detectable, 0-1 (1 dual-pol, 0.5 single); default 1",
    # informational, not used in the volume
    "modulation": "signal class; only 'narrowband' (the paper's haystack) is allowed",
    "max_drift_rate_hz_s": "largest drift rate searched (Hz/s); informational",
}

_SENSITIVITY_OPTIONS = (("s_min_jy",), ("phi_min_w_m2",), ("eirp_min_w", "eirp_distance_pc"))
_SKY_OPTIONS = (("sky_coverage_deg2",), ("sky_coverage_sr",), ("n_targets", "beam_diameter_arcmin"),
                ("n_targets", "dish_diameter_m"))
_ALLOWED_MODULATIONS = ("narrowband",)


def _num(x: Any) -> float | None:
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        v = float(x)
        return v if math.isfinite(v) else None
    if isinstance(x, str):
        try:
            v = float(x)
        except ValueError:
            return None
        return v if math.isfinite(v) else None
    return None


def validate(params: Mapping[str, Any], haystack: Haystack = WRIGHT2018) -> list[str]:
    """Return a list of problems with one survey's parameters; empty means usable."""
    if not isinstance(params, Mapping):
        return ["survey parameters must be a mapping"]
    errors: list[str] = []
    for k in params:
        if k not in SURVEY_FIELDS:
            errors.append(f"unknown field {k!r}")

    present = {k for k, v in params.items() if v is not None}
    for k in present & set(SURVEY_FIELDS):
        if k == "modulation":
            continue
        v = _num(params[k])
        if v is None:
            errors.append(f"{k} must be a finite number")
        elif k == "polarisation_fraction":
            if not 0.0 < v <= 1.0:
                errors.append("polarisation_fraction must be in (0, 1]")
        elif k == "max_drift_rate_hz_s":
            if v < 0:
                errors.append("max_drift_rate_hz_s must be >= 0")
        elif v <= 0:
            errors.append(f"{k} must be > 0")
    if errors:
        return errors

    for k in ("nu_min_hz", "nu_max_hz", "channel_width_hz", "time_on_target_s"):
        if k not in present:
            errors.append(f"missing required field {k}")

    sens = [opt for opt in _SENSITIVITY_OPTIONS if any(k in present for k in opt)]
    if not sens:
        errors.append("give one sensitivity: s_min_jy, phi_min_w_m2, or eirp_min_w with eirp_distance_pc")
    elif len(sens) > 1:
        errors.append("give only one sensitivity option (s_min_jy, phi_min_w_m2, eirp_min_w)")
    elif not all(k in present for k in sens[0]):
        errors.append("eirp_min_w and eirp_distance_pc must be given together")

    has_area = [k for k in ("sky_coverage_deg2", "sky_coverage_sr") if k in present]
    has_beam = [k for k in ("beam_diameter_arcmin", "dish_diameter_m") if k in present]
    if len(has_area) > 1 or (has_area and ("n_targets" in present or has_beam)):
        errors.append("give only one sky option: sky_coverage_deg2, sky_coverage_sr, or n_targets with a beam")
    elif not has_area:
        if "n_targets" not in present or not has_beam:
            errors.append("give sky_coverage_deg2, sky_coverage_sr, or n_targets with beam_diameter_arcmin "
                          "or dish_diameter_m")
        elif len(has_beam) > 1:
            errors.append("give beam_diameter_arcmin or dish_diameter_m, not both")
    if "sky_coverage_deg2" in present and _num(params["sky_coverage_deg2"]) > FULL_SKY_DEG2 * (1 + 1e-9):
        errors.append(f"sky_coverage_deg2 exceeds the whole sky ({FULL_SKY_DEG2:.1f} deg^2)")
    if "sky_coverage_sr" in present and _num(params["sky_coverage_sr"]) > FULL_SKY_SR * (1 + 1e-9):
        errors.append("sky_coverage_sr exceeds 4 pi")
    if "n_targets" in present and _num(params["n_targets"]) != int(_num(params["n_targets"])):
        errors.append("n_targets must be a whole number")

    if "nu_min_hz" in present and "nu_max_hz" in present:
        lo, hi = _num(params["nu_min_hz"]), _num(params["nu_max_hz"])
        if hi <= lo:
            errors.append("nu_max_hz must be greater than nu_min_hz")
        else:
            if hi <= haystack.nu_min_hz or lo >= haystack.nu_max_hz:
                errors.append(f"band {lo:.4g}-{hi:.4g} Hz lies outside the haystack "
                              f"({haystack.nu_min_hz:.4g}-{haystack.nu_max_hz:.4g} Hz)")
            if "channel_width_hz" in present and _num(params["channel_width_hz"]) >= hi - lo:
                errors.append("channel_width_hz must be smaller than the band (nu_max_hz - nu_min_hz)")

    if not errors:
        errors += _physical_errors(params)
    mod = params.get("modulation")
    if mod is not None and mod not in _ALLOWED_MODULATIONS:
        errors.append(f"modulation {mod!r} is outside this haystack (allowed: {', '.join(_ALLOWED_MODULATIONS)})")
    return errors


# Physical bounds. Every listed survey lies well inside them (phi_min 8e-27 to 5e-22 W/m^2, channels 0.7 Hz to
# 10 kHz); values outside are typos or attempts to inflate a fraction, and extreme ones overflow the integral.
PHI_MIN_RANGE = (1e-32, 1e-16)          # W m^-2
CHANNEL_MIN_HZ = 1e-3
TIME_MAX_S = 1e9                        # about 30 years on one target
N_TARGETS_MAX = 1e9


def _physical_errors(params: Mapping[str, Any]) -> list[str]:
    errs = []
    try:
        phi = phi_min_w_m2(params)
    except (ArithmeticError, ValueError, TypeError, KeyError):
        return ["the sensitivity fields do not give a usable minimum flux"]
    if not (math.isfinite(phi) and PHI_MIN_RANGE[0] <= phi <= PHI_MIN_RANGE[1]):
        errs.append(f"the minimum detectable flux works out to {phi:.3g} W/m^2; radio surveys lie between "
                    f"{PHI_MIN_RANGE[0]:g} and {PHI_MIN_RANGE[1]:g} (check units: s_min_jy is in Jy per channel)")
    if _num(params.get("channel_width_hz")) < CHANNEL_MIN_HZ:
        errs.append(f"channel_width_hz must be at least {CHANNEL_MIN_HZ:g} Hz")
    if _num(params.get("time_on_target_s")) > TIME_MAX_S:
        errs.append(f"time_on_target_s must be at most {TIME_MAX_S:g} s")
    for k, lo, hi in (("n_targets", 1, N_TARGETS_MAX), ("dish_diameter_m", 0.01, 1e7),
                      ("beam_diameter_arcmin", 1e-6, 1e4), ("eirp_distance_pc", 1e-6, 1e11)):
        v = _num(params.get(k)) if params.get(k) is not None else None
        if v is not None and not lo <= v <= hi:
            errs.append(f"{k} must be between {lo:g} and {hi:g}")
    return errs


@dataclass(frozen=True)
class Resolved:
    """A survey reduced to the quantities the volume integral needs (SI units)."""

    phi_min: float        # W m^-2, minimum detectable flux of a signal filling one channel
    channel: float        # c, Hz
    band: float           # i, Hz, after clipping to the haystack's frequency range
    nu_lo: float          # Hz, clipped
    nu_hi: float          # Hz, clipped
    omega: float          # sr, capped at the haystack's omega_max
    time: float           # s, capped at the haystack's T_max
    eta_pol: float


def beam_solid_angle(diameter_rad: float) -> float:
    """Solid angle (sr) of a cone with full opening angle diameter_rad (uniform-disk beam)."""
    return 2.0 * math.pi * (1.0 - math.cos(diameter_rad / 2.0))


def phi_min_w_m2(params: Mapping[str, Any]) -> float:
    """Minimum detectable flux phi_min (W m^-2) of a survey, from whichever sensitivity field it gives."""
    if params.get("phi_min_w_m2") is not None:
        return float(params["phi_min_w_m2"])
    if params.get("s_min_jy") is not None:
        return float(params["s_min_jy"]) * JY * float(params["channel_width_hz"])
    d = float(params["eirp_distance_pc"]) * PC_M
    return float(params["eirp_min_w"]) / (4.0 * math.pi * d * d)


def sky_coverage_sr(params: Mapping[str, Any]) -> float:
    """Solid angle searched (sr), before capping at the haystack boundary."""
    if params.get("sky_coverage_sr") is not None:
        return float(params["sky_coverage_sr"])
    if params.get("sky_coverage_deg2") is not None:
        return float(params["sky_coverage_deg2"]) * SR_PER_DEG2
    n = float(params["n_targets"])
    if params.get("beam_diameter_arcmin") is not None:
        theta = math.radians(float(params["beam_diameter_arcmin"]) / 60.0)
    else:
        # Wright et al. 2018, Table 1 sky-coverage note and Sec. 3.2.3: uniform disk of diameter 1.22 lambda / D at band centre.
        nu_mid = 0.5 * (float(params["nu_min_hz"]) + float(params["nu_max_hz"]))
        theta = 1.22 * (C_M_S / nu_mid) / float(params["dish_diameter_m"])
    return n * beam_solid_angle(theta)


def resolve(params: Mapping[str, Any], haystack: Haystack = WRIGHT2018) -> Resolved:
    errors = validate(params, haystack)
    if errors:
        raise ValueError("; ".join(errors))
    lo = max(float(params["nu_min_hz"]), haystack.nu_min_hz)
    hi = min(float(params["nu_max_hz"]), haystack.nu_max_hz)
    pol = params.get("polarisation_fraction")
    return Resolved(
        phi_min=phi_min_w_m2(params),
        channel=float(params["channel_width_hz"]),
        band=hi - lo, nu_lo=lo, nu_hi=hi,
        omega=min(sky_coverage_sr(params), haystack.omega_max_sr),
        time=min(float(params["time_on_target_s"]), haystack.t_max_s),
        eta_pol=1.0 if pol is None else float(pol),
    )


# ---------------------------------------------------------------- the volume integral

def _integrate_power(coef: float, p: float, lo: float, hi: float) -> float:
    """Integral of coef * t^p from lo to hi."""
    if coef == 0.0 or hi <= lo:
        return 0.0
    if abs(p + 1.0) < 1e-12:
        return coef * math.log(hi / lo)
    q = p + 1.0
    return coef * (hi ** q - (lo ** q if lo > 0 else 0.0)) / q


def _six_d_per_steradian(phi: float, c: float, i: float, d_max: float, p0: float, t_max: float) -> float:
    """Integral over transmission bandwidth t, distance d and central frequency nu of min(S_survey, S_max(d)) d^2.

    Units: m^5 Hz^2 W^-1 per steradian. Notation follows App. A-B: c channel width, i instrument bandwidth,
    h(t) survey sensitivity (m^2/W), S_max(d) = d^2 / p0 the haystack ceiling.

    For fixed t the sensitivity against central frequency is a trapezoid of height h with ramps of width s and
    flat top of width w (App. A). Writing W = w + 2s (full base) and F = w + s (area / h):
      region T1, t < c:       h = H,              w = i - t, s = t
      region T2, c <= t < i:  h = H sqrt(c/t),    w = i - t, s = t
      region T3, t >= i:      h = H sqrt(c i)/t,  w = t - i, s = i          (H = 1/phi)
    Clipping the trapezoid at the ceiling hmax (App. A, nearby case) gives area hmax W - hmax^2 s / h. Integrating d^2 times
    the area over 0 < d < d_max, with critical distance d_c = sqrt(p0 h) where the ceiling meets h:
      d_c >= d_max:  G(t) = W d_max^5 / (5 p0) - s d_max^7 / (7 p0^2 h)
      d_c <  d_max:  G(t) = p0^(3/2) h^(5/2) (W/5 - s/7 - F/3) + h F d_max^3 / 3
    Each case is a sum of power laws in t, so the t integral is exact on every segment.
    """
    H = 1.0 / phi
    s_ceiling_dmax = d_max * d_max / p0          # S_max at d_max
    k_near1 = d_max ** 5 / (5.0 * p0)
    k_near2 = d_max ** 7 / (7.0 * p0 * p0)
    k_far = p0 ** 1.5
    d3 = d_max ** 3 / 3.0

    # (lo, hi, A, a, (W0, W1), (s0, s1), (F0, F1)) with h = A t^a and linear W, s, F in t.
    regions = [
        (0.0, c, H, 0.0, (i, 1.0), (0.0, 1.0), (i, 0.0)),
        (c, i, H * math.sqrt(c), -0.5, (i, 1.0), (0.0, 1.0), (i, 0.0)),
        (i, math.inf, H * math.sqrt(c * i), -1.0, (i, 1.0), (i, 0.0), (0.0, 1.0)),
    ]
    total = 0.0
    for lo, hi, A, a, (W0, W1), (s0, s1), (F0, F1) in regions:
        hi = min(hi, t_max)
        if hi <= lo:
            continue
        cuts = [lo, hi]
        if a != 0.0:
            t_star = (s_ceiling_dmax / A) ** (1.0 / a)    # h(t_star) = S_max(d_max)
            if lo < t_star < hi:
                cuts = [lo, t_star, hi]
        for a_lo, a_hi in zip(cuts, cuts[1:]):
            mid = 0.5 * (a_lo + a_hi)
            h_mid = A * mid ** a if a != 0.0 else A
            if h_mid >= s_ceiling_dmax:           # survey more sensitive than the ceiling out to d_max
                terms = [(W0 * k_near1, 0.0), (W1 * k_near1, 1.0),
                         (-s0 * k_near2 / A, -a), (-s1 * k_near2 / A, 1.0 - a)]
            else:
                Q0 = W0 / 5.0 - s0 / 7.0 - F0 / 3.0
                Q1 = W1 / 5.0 - s1 / 7.0 - F1 / 3.0
                kA = k_far * A ** 2.5
                terms = [(kA * Q0, 2.5 * a), (kA * Q1, 2.5 * a + 1.0),
                         (A * F0 * d3, a), (A * F1 * d3, a + 1.0)]
            total += sum(_integrate_power(k, p, a_lo, a_hi) for k, p in terms)
    return total


def survey_volume(params: Mapping[str, Any], haystack: Haystack = WRIGHT2018) -> float:
    """Searched 8-D volume of one survey (m^5 Hz^2 s W^-1): V_6D x min(T, T_max) x eta_pol (App. C-D)."""
    r = resolve(params, haystack)
    v6 = r.omega * _six_d_per_steradian(r.phi_min, r.channel, r.band, haystack.d_max_m, haystack.p0,
                                        haystack.bw_t_max_hz)
    return v6 * r.time * r.eta_pol


def survey_fraction(params: Mapping[str, Any], haystack: Haystack = WRIGHT2018) -> float:
    """Fraction of the haystack searched by one survey."""
    return survey_volume(params, haystack) / haystack.volume()


def _params(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    """Accept either a bare parameter mapping or a seed entry with a 'params' key."""
    p = entry.get("params") if isinstance(entry, Mapping) else None
    return p if isinstance(p, Mapping) else entry


def _sid(entry: Mapping[str, Any], k: int) -> str:
    return str(entry.get("id", f"survey-{k}")) if isinstance(entry, Mapping) else f"survey-{k}"


def total_fraction(surveys: Iterable[Mapping[str, Any]], haystack: Haystack = WRIGHT2018) -> float:
    """Combined fraction as the paper computes it: the plain sum of the surveys' fractions (Sec. 3.3).

    Overlaps between surveys are not removed, so this is an upper bound on the fraction of distinct
    haystack searched. Pass only independent datasets (see `include_in_total` in seed/haystack.yaml).
    """
    return sum(survey_fraction(_params(s), haystack) for s in surveys)


# ---------------------------------------------------------------- coverage by dimension

def log_edges(lo: float, hi: float, per_decade: int = 4) -> list[float]:
    """Logarithmic bin edges from lo to hi, about per_decade bins per decade, ending exactly at hi."""
    if not (0 < lo < hi) or per_decade < 1:
        raise ValueError("need 0 < lo < hi and per_decade >= 1")
    n = max(1, math.ceil(round(math.log10(hi / lo) * per_decade, 9)))
    return [lo * (hi / lo) ** (k / n) for k in range(n)] + [hi]


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def frequency_coverage(surveys: Iterable[Mapping[str, Any]], edges: list[float] | None = None,
                       haystack: Haystack = WRIGHT2018) -> list[dict]:
    """Searched fraction of the haystack in each central-frequency bin.

    Each survey's volume is spread uniformly over its (clipped) band; the out-of-band ramps of half the
    transmission bandwidth (<= 10 MHz) are ignored. coverage = searched volume in the bin divided by the
    haystack volume in the bin, so sum(coverage * haystack_share) over bins that tile the haystack's
    frequency range equals total_fraction(). A bin with coverage 0 is a part of the haystack no listed
    survey has touched.
    """
    edges = edges or log_edges(haystack.nu_min_hz, haystack.nu_max_hz, 4)
    span = haystack.nu_max_hz - haystack.nu_min_hz
    total = haystack.volume()
    surveys = list(surveys)
    items = [(_sid(s, k), resolve(_params(s), haystack), survey_volume(_params(s), haystack))
             for k, s in enumerate(surveys)]
    union = searched_intervals(surveys, haystack)
    out = []
    for lo, hi in zip(edges, edges[1:]):
        share = _overlap(lo, hi, haystack.nu_min_hz, haystack.nu_max_hz) / span
        vol, ids = 0.0, []
        for sid, r, v in items:
            ov = _overlap(lo, hi, r.nu_lo, r.nu_hi)
            if ov > 0:
                vol += v * ov / r.band
                ids.append(sid)
        touched = sum(_overlap(lo, hi, a, b) for a, b in union)
        out.append({"nu_lo_hz": lo, "nu_hi_hz": hi, "haystack_share": share,
                    "coverage": vol / (total * share) if share > 0 else 0.0,
                    "surveys": ids, "untouched": not ids,
                    "band_searched": touched / (hi - lo) if hi > lo else 0.0})
    return out


def searched_intervals(surveys: Iterable[Mapping[str, Any]], haystack: Haystack = WRIGHT2018) -> list[tuple[float, float]]:
    """The union of the surveys' (clipped) frequency bands, as sorted, non-overlapping (lo, hi) in Hz."""
    spans = sorted((r.nu_lo, r.nu_hi) for r in (resolve(_params(s), haystack) for s in surveys) if r.nu_hi > r.nu_lo)
    out: list[list[float]] = []
    for lo, hi in spans:
        if out and lo <= out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return [(a, b) for a, b in out]


def unsearched_intervals(surveys: Iterable[Mapping[str, Any]], haystack: Haystack = WRIGHT2018,
                         min_rel_width: float = 0.005) -> list[tuple[float, float]]:
    """The frequencies inside the haystack that no survey's band covers at all, exactly rather than by bin.
    Gaps narrower than min_rel_width of their own frequency (e.g. between adjacent receiver bands) are left out."""
    gaps, cur = [], haystack.nu_min_hz
    for lo, hi in searched_intervals(surveys, haystack):
        if lo > cur:
            gaps.append((cur, min(lo, haystack.nu_max_hz)))
        cur = max(cur, hi)
    if cur < haystack.nu_max_hz:
        gaps.append((cur, haystack.nu_max_hz))
    return [(a, b) for a, b in gaps if b - a > min_rel_width * b]


def _narrowband_reach(r: Resolved, eirp_w: float, d_max: float) -> float:
    """Fraction of the haystack's distance^3 reached for an unresolved signal of this EIRP: min(d_E, d_max)^3 / d_max^3."""
    d_e = math.sqrt(eirp_w / (4.0 * math.pi * r.phi_min))
    return min(d_e / d_max, 1.0) ** 3


def coverage_grid(surveys: Iterable[Mapping[str, Any]], nu_edges: list[float] | None = None,
                  eirp_edges: list[float] | None = None, haystack: Haystack = WRIGHT2018) -> dict:
    """Coverage in cells of (central frequency, transmitter EIRP) for narrowband (unresolved) signals.

    For a transmitter of EIRP E (taken at the bin's geometric centre) a survey reaches d_E = sqrt(E / 4 pi phi_min),
    so it searches the spatial volume Omega min(d_E, d_max)^3 / 3. A cell's value is the summed fraction of the
    haystack's (space x frequency x repetition x polarisation) sub-volume searched for such transmitters:
        sum over surveys of (Omega / Omega_max) (min(d_E, d_max) / d_max)^3 (band overlap / bin width)
                            (min(T, T_max) / T_max) eta_pol
    This is a slice of the paper's haystack at fixed EIRP, not a re-weighting of the 8-D volume. Bins below the
    haystack's EIRP floor are reported (inside_haystack false) because they show where searches are already deep.
    Overlapping surveys are summed, so a value can exceed 1.
    """
    nu_edges = nu_edges or log_edges(haystack.nu_min_hz, haystack.nu_max_hz, 4)
    eirp_edges = eirp_edges or log_edges(1e10, 1e30, 1)
    items = [(_sid(s, k), resolve(_params(s), haystack)) for k, s in enumerate(surveys)]
    centres = [math.sqrt(a * b) for a, b in zip(eirp_edges, eirp_edges[1:])]
    cells, touched = [], []
    for lo, hi in zip(nu_edges, nu_edges[1:]):
        width = hi - lo
        row, ids = [], []
        for e in centres:
            val = 0.0
            for sid, r in items:
                ov = _overlap(lo, hi, r.nu_lo, r.nu_hi)
                if ov <= 0:
                    continue
                val += ((r.omega / haystack.omega_max_sr) * _narrowband_reach(r, e, haystack.d_max_m)
                        * (ov / width) * (r.time / haystack.t_max_s) * r.eta_pol)
            row.append(val)
        for sid, r in items:
            if _overlap(lo, hi, r.nu_lo, r.nu_hi) > 0:
                ids.append(sid)
        cells.append(row)
        touched.append(ids)
    return {
        "nu_edges_hz": list(nu_edges), "eirp_edges_w": list(eirp_edges), "eirp_centres_w": centres,
        "inside_haystack": [e >= haystack.eirp_min_w for e in centres],
        "cells": cells, "surveys_per_nu_bin": touched,
        "untouched_nu_bins": [k for k, ids in enumerate(touched) if not ids],
    }


def eirp_coverage(surveys: Iterable[Mapping[str, Any]], eirp_edges: list[float] | None = None,
                  haystack: Haystack = WRIGHT2018) -> list[dict]:
    """Coverage against transmitter EIRP for narrowband signals, summed over the whole frequency range.

    Same quantity as coverage_grid() with one frequency bin spanning the haystack:
        sum over surveys of (Omega/Omega_max) (min(d_E, d_max)/d_max)^3 (band / (nu_max - nu_min)) (T/T_max) eta_pol.
    It rises with EIRP and levels off once every survey reaches d_max.
    """
    g = coverage_grid(list(surveys), [haystack.nu_min_hz, haystack.nu_max_hz], eirp_edges, haystack)
    edges = g["eirp_edges_w"]
    return [{"eirp_lo_w": edges[k], "eirp_hi_w": edges[k + 1], "eirp_w": g["eirp_centres_w"][k],
             "inside_haystack": g["inside_haystack"][k], "coverage": g["cells"][0][k]}
            for k in range(len(edges) - 1)]


def coverage_summary(surveys: Iterable[Mapping[str, Any]], haystack: Haystack = WRIGHT2018,
                     nu_per_decade: int = 4, eirp_edges: list[float] | None = None) -> dict:
    """Everything a /haystack page needs: per-survey fractions, the total, and per-dimension coverage."""
    surveys = list(surveys)
    per = [{"id": _sid(s, k), "volume": survey_volume(_params(s), haystack),
            "fraction": survey_fraction(_params(s), haystack)} for k, s in enumerate(surveys)]
    nu_edges = log_edges(haystack.nu_min_hz, haystack.nu_max_hz, nu_per_decade)
    freq = frequency_coverage(surveys, nu_edges, haystack)
    return {
        "haystack": {"volume": haystack.volume(), "unit": VOLUME_UNIT, **haystack.__dict__},
        "total_fraction": sum(p["fraction"] for p in per),
        "surveys": per,
        "frequency": freq,
        "eirp": eirp_coverage(surveys, eirp_edges, haystack),
        "grid": coverage_grid(surveys, nu_edges, eirp_edges, haystack),
        "untouched_frequency_bins": [(b["nu_lo_hz"], b["nu_hi_hz"]) for b in freq if b["untouched"]],
        "unsearched_hz": unsearched_intervals(surveys, haystack),
    }


# ---------------------------------------------------------------- seed file

SEED_PATH = Path(__file__).resolve().parent.parent / "seed" / "haystack.yaml"


def load_surveys(path: str | Path | None = None, only: str | None = None) -> list[dict]:
    """Read seed/haystack.yaml. only="wright2018" keeps the paper's Table 1; only="total" keeps entries
    flagged include_in_total (independent datasets, safe to sum)."""
    import yaml
    with open(path or SEED_PATH, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    surveys = list(doc.get("surveys", []))
    if only == "wright2018":
        surveys = [s for s in surveys if s.get("in_wright2018_table")]
    elif only == "total":
        surveys = [s for s in surveys if s.get("include_in_total")]
    elif only is not None:
        raise ValueError("only must be None, 'wright2018' or 'total'")
    return surveys
