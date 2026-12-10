# Haystack meter: implementation notes

Roadmap Horizon 1, item 3. Files:

- `openseti/haystack.py`: the calculation, as pure functions with no dependencies beyond the standard library.
- `seed/haystack.yaml`: survey parameters.
- `tests/test_haystack.py`: the tests.

## Source

The meter follows Wright, Kanodia & Lubar 2018, "How Much SETI Has Been Done? Finding Needles in the
n-Dimensional Cosmic Haystack", AJ 156, 260. Identifiers:

- arXiv: 1809.07252
- bibcode: 2018AJ....156..260W
- DOI: 10.3847/1538-3881/aae099
- literature map: `wright2018much`

Equations and Table 1 were read from the arXiv source of the latest version, dated July 2020.

The authors' released code is Kanodia, "shbhuk/SETI_haystack" v1.0. It contains a Mathematica notebook and
`Code/haystack_fraction_calculator.py`.

- Zenodo: https://doi.org/10.5281/zenodo.1409818 (resolves to record 1489138)
- GitHub: https://github.com/shbhuk/SETI_haystack

Zenodo lists its licence as "other-open". The GitHub repository has no licence file. I therefore did not copy
it. `haystack.py` is an independent implementation, and the script was used only as a numerical check.

## What is implemented

### The haystack

The haystack is the paper's example, Sec. 3.3. Its boundaries are:

| Dimension | Range |
|---|---|
| Sensitivity | EIRP ≥ 1e13 W, expressed as S = 4πd²/EIRP |
| Distance | 0–10 kpc |
| Solid angle | 0–4π sr |
| Central frequency | 10 MHz–115 GHz |
| Transmission bandwidth | 0–20 MHz |
| Repetition period | 0–1 yr (Julian) |
| Polarisation fraction | 0–1 |

Modulation is not integrated. It only selects which haystack is meant: constant-strength signals of constant
bandwidth with a modestly drifting centre frequency. The `Haystack` dataclass holds these boundaries with units,
and the comments next to each one give the paper's reason for it.

The total volume is 4π Ω_max d_max⁵ BW_t,max (ν_max − ν_min) T_max / (5 EIRP_min).

### Searched volume of one survey (`survey_volume`)

The model is the paper's:

- Sensitivity is flat across the receiver band. It falls linearly for signals that straddle a band edge, which
  makes a trapezoid in central frequency.
- Against transmission bandwidth t, sensitivity is:
  - flat for t below the channel width c;
  - proportional to √(c/t) up to the instrument bandwidth i;
  - proportional to √(ci)/t beyond i.
- Sensitivity is clipped at the haystack ceiling S_max(d) = 4πd²/EIRP_min. A search gets no credit for
  transmitters weaker than 1e13 W.
- The clipped sensitivity is integrated over central frequency, d²·dd and t, then multiplied by:
  - Ω;
  - min(time on target, 1 yr);
  - η_pol.

The integral over d is done in closed form. The integral over t is an exact sum of power laws on each segment
between c, i, and the bandwidth at which the critical distance equals d_max.

The result agrees with the released script's general closed forms to about 1e-16 (relative). That check covered
ten parameter sets:

- the cases with d_crit both above and below d_max;
- the case BW_t,max < i;
- the case i < BW_t,max.

The tests also compare the closed form against a brute-force numerical integral built without the trapezoid
formulas, to within 1%.

### Combining surveys (`total_fraction`)

Fractions are summed, as in the paper. Overlap between surveys is not removed, so the sum is an upper bound on
the fraction of distinct volume searched. The seed file therefore flags `include_in_total` only for datasets
that are independent of each other.

### Input schema and `validate()`

`SURVEY_FIELDS` lists every field with its unit. A survey gives:

- a band: `nu_min_hz` and `nu_max_hz`;
- `channel_width_hz`;
- `time_on_target_s`;
- exactly one sensitivity: `s_min_jy` (threshold × 1σ per channel), `phi_min_w_m2`, or `eirp_min_w` together
  with `eirp_distance_pc`;
- exactly one sky option: `sky_coverage_deg2`, `sky_coverage_sr`, or `n_targets` with either
  `beam_diameter_arcmin` or `dish_diameter_m`.

When the sky is given as `n_targets` with `dish_diameter_m`, each beam is a uniform disk 1.22λ/D across at the
band centre. This is the paper's rule.

Optional fields are `polarisation_fraction` (default 1), `modulation` (only `narrowband` is allowed) and
`max_drift_rate_hz_s` (informational only). `validate()` reports unknown fields, missing or ambiguous options,
non-finite or non-positive numbers, inverted or out-of-haystack bands, a channel wider than the band, and sky
coverage larger than the whole sky.

### Coverage by dimension

- **`frequency_coverage`:** the searched fraction of the haystack in each log-spaced bin of central frequency.
  - Each survey's volume is spread evenly over its band.
  - Weighted by bin width, the bins sum exactly to `total_fraction`.
  - Bins with no survey are flagged `untouched`.
- **`coverage_grid` and `eirp_coverage`:** a slice of the haystack at fixed transmitter EIRP, for narrowband
  (unresolved) signals.
  - A survey with minimum flux φ_min reaches d_E = √(E/4πφ_min).
  - It covers (Ω/4π)·(min(d_E, d_max)/d_max)³·(band overlap / bin width)·(T/T_max)·η_pol of the slice.
  - The grid is frequency × EIRP. Its frequency marginal equals `eirp_coverage`.
  - Bins below the 1e13 W floor are reported with `inside_haystack: false`.
- **`coverage_summary`:** bundles all of the above for a future `/haystack` page or API.

## Reproduction of the paper

| Quantity | Paper | This code |
|---|---|---|
| Total 8-D volume (m⁵ Hz² s W⁻¹) | 6.4e116 | 6.412e116 |
| Breakthrough Listen L band, searched volume | 2.4e98 | 2.430e98 |
| Breakthrough Listen L band, fraction | 3.8e-19 | 3.789e-19 |
| Sum of the 14 Table 1 rows | 6.0e-18 | 6.002e-18 |

The twelve non-MWA rows each agree with the printed two-figure values to within 5%. The two MWA rows agree to
within 0.2%, once the sky-coverage swap described below is corrected.

The released script sets d_max to 32,600 ly (9.995 kpc) rather than 10 kpc. With that value the total volume
falls by 1.2%, and every fraction changes by less than 0.1%.

## Discrepancies with the paper's numbers, and why

1. **Combined fraction.** The brief quoted about 5.8e-18. The final arXiv source gives 6.0e-18 (Sec. 3.3),
   which equals the sum of Table 1. The abstract states no number. I found no 5.8e-18 in the version I read; it
   may come from an earlier arXiv version, which I did not check.
2. **MWA sky coverage is swapped in Table 1.** Table 1 prints 625 deg² for Tingay et al. 2016 and 400 deg² for
   Tingay et al. 2018.
   - The survey papers state about 400 deg² (2016, Galactic Centre) and 625 deg² (2018, Orion field).
   - The printed fractions (0.72e-18 and 4.28e-18) are reproduced only with the survey papers' values.
   - With the printed values the two rows sum to 3.86e-18 instead of 5.0e-18, and the table total becomes
     4.87e-18.
   - The seed uses the survey papers' values and keeps the printed values as `printed_sky_coverage_deg2`.
3. **MWA bands.** Table 1 uses 104–135 MHz and 99.2–130 MHz. The survey abstracts give 103–133 MHz and
   99–122 MHz. The table's values are kept, because they reproduce the printed fractions.
4. **Units of "sensitivity".** Table 1 forms φ_min = (sensitivity in Jy) × (channel width).
   - For rows taken from Enriquez et al. 2017 Table 3, that sensitivity already assumes a 1 Hz-wide signal
     (Table 3 note). So the product is not the physical minimum flux unless the channel is 1 Hz wide.
   - Breakthrough Listen L band: the physical φ_min is about 1.7e-25 W/m². Table 1 effectively uses 4.6e-25
     W/m², which makes that row about 2.6× too small.
   - ATA (0.7 Hz channels): the effect goes the other way, by about 0.7×.
   - The Table 1 entries are kept as printed so the paper can be reproduced. Later entries use the minimum flux
     each survey paper states.
   - Price et al. 2020 followed Wright's convention. Their stated fractions are therefore about 2.6× lower than
     the meter's values for the same surveys (L band: 1.23e-18 stated vs 3.21e-18 here).
5. **Time on target.** Sec. 3.2.5 says the repetition axis uses the total integration time across all
   observations. For Enriquez 2017, however, Table 1 uses a single 300 s scan, although most targets had three.
   The seed follows the table: it uses the integration time at which the stated sensitivity is reached. For
   Smith et al. 2021 (Proxima), using the full 26 h would raise that survey's fraction about 50-fold.
6. **Polarisation.** The text assigns η_pol = 0.5 to single-polarisation searches. The table reproduces only with
   η_pol = 1 for every row.
7. **Typographical errors in the appendix.** The closed form for V21 (App. B) has an unbalanced parenthesis. In the one for V31 the integration
   limits are written as c to i, where they should be i to t_max. The code does not transcribe the appendix.
   It derives the same integrals and is checked against the released script, which is correct.
8. **Fractions stated by later papers that the meter does not reproduce exactly:**
   - Sheikh et al. 2023 state 4.42e-20 but do not give their sky coverage. The meter gives 9.2e-20 with
     12 × (1.22λ/D) beams.
   - Price et al. 2020, Parkes, state 3.37e-19. Wright's convention gives about 5e-20 from the paper's
     parameters, and the stated EIRP gives 1.0e-19.
   - Tremblay & Tingay 2020 state about 2e-16. The meter gives 1.2e-16 with the mean rms and 1.8e-16 with the
     best rms.

## Seed contents (`seed/haystack.yaml`)

The seed has 48 entries:

- **14 rows of Wright 2018 Table 1.** Their parameters are as printed, apart from the MWA sky correction.
- **34 entries from 2018–2026 papers.** Their parameters come from the survey papers:
  - UCLA GBT (Margot 2018, 2021, 2023);
  - Breakthrough Listen GBT and Parkes (Price 2020, Sheikh 2020, Traas 2021, Gajjar 2021, Smith 2021, Choza 2024,
    Brzycki 2024, Painter 2025);
  - Sheikh 2023 (Kepler transits);
  - MWA (Tremblay 2020, 2022, 2024);
  - FAST (Tao 2022, Luan 2023, Tao 2023, Luan 2025, Song 2026);
  - LOFAR (Johnson 2023).

Every entry carries `ref.survey`, `ref.parameters`, `arxiv`, `doi`, and a ledger `paper_id` where one exists. The
only entry without a ledger match is Cullers 2000. Any value that is not stated directly in the source has a
`derived` note.

**Excluded from `include_in_total` as overlapping datasets:**

- Enriquez 2017, superseded by Price 2020 L band (same programme; the subset relation is likely but not
  confirmed);
- Brzycki 2024 Galactic Centre pointings (Gajjar 2021 positions);
- the four Painter 2025 entries (archive re-analysis);
- Tremblay 2024 (the same Vela data);
- Luan 2023 (the same FAST data as Tao 2022).

**Combined fraction of the 40 included entries: 1.41e-16.** 95% of it comes from MWA (Tremblay 2020 Vela alone is
1.2e-16), because a wide field combined with a 17 h integration dominates the d⁵-weighted volume. Without MWA the
total is 7.6e-18.

**Surveys found but not entered,** because a needed parameter is not stated:

- Pinchuk 2019: time per target;
- Franz 2022: flux, or the distance for its EIRP;
- Ma 2023: no flux limit, and the same data as Price 2020;
- COSMIC/VLASS (Tremblay 2025) and the K2-18 b paper (2026): beam and sky coverage;
- ATA TRAPPIST-1 (Tusay 2024): the beam varies by a factor of 6 across 0.9–9.3 GHz;
- the FAST globular-cluster survey (Huang 2026): sky coverage;
- SRT (Manunza 2025): flux limit;
- OVRO-LWA (Kosogorov 2026): only the abstract was read;
- MeerKAT BLUSE (Czech et al. preprint): flux and beam.

The parameters of the later papers were collected by two research passes over the arXiv full texts. They should
get the same two-agent confirmation as other ledger rows before the meter is shown publicly.

## Coverage at a glance (the 40 included surveys, 4 bins per decade)

- **Frequency bins never touched:**
  - below 90 MHz;
  - 271–470 MHz;
  - everything above 12.7 GHz.
- **The 470–815 MHz bin** is covered only by the bottom of the Parkes UWL band (Proxima).
- **Most-searched bins:**
  - 90–156 MHz (MWA), coverage about 2e-13;
  - 0.8–2.4 GHz (19–23 surveys each), about 4e-16.
- **Against EIRP (narrowband):**
  - coverage rises roughly as EIRP^1.5 until about 3e20 W;
  - above that, every survey reaches 10 kpc and coverage levels off at 8e-9.
  - The level-off value is the summed (sky × band × time × polarisation) share, so the binding constraints are sky
    and dwell time, not sensitivity.

## Optical and infrared haystacks later

The same mathematics carries over to optical **communication** searches if each axis is redefined.

**Continuous laser lines** (spectroscopic searches such as Reines & Marcy 2002, Tellis & Marcy 2015 and 2017, and
Marcy et al. 2021–2022) map onto this code almost unchanged:

- φ_min becomes the minimum detectable line flux (W/m²).
- The channel width becomes the spectrograph resolution element, and the band becomes the wavelength coverage
  converted to frequency.
- Transmission bandwidth becomes the laser linewidth.
- The sky becomes the number of targets × slit or fibre solid angle.
- New boundaries would be needed: for example 300–1000 THz, and an EIRP floor set by a fiducial laser.

**Pulsed optical and near-infrared searches** (Harvard all-sky, Howard et al. 2004 and 2007; Lick, Stone et al.
2005; VERITAS; PANOSETI) need two changes:

- the sensitivity axis becomes 4πd²/E_pulse (m² per joule), from a photons-per-pulse threshold;
- transmission bandwidth is replaced by pulse width against the detector time resolution.

That gives the same three regimes:

- unresolved pulses;
- resolved pulses, with noise growing with the number of time bins;
- pulses longer than the coincidence window.

The repetition axis then needs the duty-cycle treatment of Howard et al. 2004, which Wright 2018 cites for
exactly this purpose.

**Infrared waste-heat searches** (Ĝ, Project Hephaistos, Carrigan 2009) are not communication haystacks. Their
natural axes are the fraction of starlight reprocessed, the temperature, distance and sky, with completeness
counted in stars or galaxies.

**Literature that defines axes or haystacks beyond radio:**

- Tarter 2001 (ARA&A 39, 511; doi:10.1146/annurev.astro.39.1.511) and Tarter et al. 2010 (SPIE 7819;
  doi:10.1117/12.863128) give the 9-D cosmic haystack that Wright 2018 makes quantitative.
- Lesh 2015 ("Enumerating the progress of SETI observations", in the literature map as `lesh2015enumerating`)
  extends the Drake figure of merit with polarisation and the number of stars.
- Sheikh 2020, "Nine axes of merit for technosignature searches" (IJA; doi:10.1017/S1473550419000284;
  arXiv:1908.02683), gives modality-agnostic axes.
- Wright 2018 itself (abstract and Sec. 4) presents its formalism as a template for other technosignatures.

I found no paper in the local literature map that defines a complete optical or infrared haystack with boundaries
and a volume integral. A wider web search was not possible in this session because the search budget was used
up, so that question is still open.

## Uncertain points

- Price 2020 L band vs Enriquez 2017 overlap (see above).
- The Traas 2021 Table 1 "minimum flux density" values are read as integrated flux in units of 1e-26 W/m²; the
  arithmetic supports this reading.
- Painter 2025 beam sizes are printed without units and are read as arcmin.
- The Johnson 2023 LOFAR flux limit assumes n_pol = 2, which the paper does not state.
- The FAST entries use a 300 m illuminated aperture for the beam.
- Coverage-by-frequency spreads volume evenly over each band and ignores notch filters and RFI masks. The paper
  makes the same simplification.
