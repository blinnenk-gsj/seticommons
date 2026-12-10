# New search concepts for OpenSETI (round 3 candidates)

Drafted 2026-12-07. Twelve technosignature search concepts that, as far as a literature check could
establish, nobody has run. Each runs on public data, can be pre-registered, and gives a limit in
physical units if it finds nothing. None of them repeats a round-2 problem (`seed/round2_searches.yaml`)
or a round-1 problem, and none is an infrared-excess or Dyson-shell catalogue search (those are out of
scope here). A flagged object is a candidate for vetting, never a claim.

How to read the numbers. Laser limits are given as continuous transmitter power through a 10 m
diffraction-limited aperture aimed at Earth (gain G = (pi D / lambda)^2), because that is the
convention of the published laser searches (Tellis & Marcy 2017, Fields & Goodman 2025). EIRP is the
isotropic-equivalent power. All limits are order-of-magnitude estimates made before looking at any
data. Each concept's first task is to replace them with measured injection-recovery limits.

Novelty checks used web searches of arXiv/ADS abstracts on 2026-12-07. The search budget ran out
before every cross-check was done. Where a check is thin, the concept says so.

Contents

1. Neutrino beacons: an IceCube stacking search of nearby stars, planet hosts and compact objects
2. Opposition-synchronised flashes in TESS full-frame images
3. Which past SETI observations were made at opposition? A free limit from archive metadata
4. Are anomalies over-represented in the Earth Transit Zone? An enrichment test across catalogues
5. Laser lines from white dwarfs and ultracool dwarfs, where the host star is faint
6. Lasers that move with their planet: co-adding archival high-resolution spectra in the planet's frame
7. Second-scale far-UV flashes and photon-timed pulse trains in GALEX photon data
8. Common-clock beacons: rest-frame period coincidences among Gaia DR4 periodic variables
9. Monochromatic galaxy-scale beacons: unresolved unidentified lines in DESI DR1 galaxy spectra
10. Mid-infrared lasers (3-28 micron) in public JWST spectra of nearby stars
11. Multi-channel anomaly concordance within 100 pc
12. Planetary lighthouses: pulses locked to a planet's orbital phase in TESS light curves

Then: ranking, the five to seed next, and ideas that were dropped because their limits would not
matter.

---

## 1. Neutrino beacons: an IceCube stacking search of nearby stars, planet hosts and compact objects

**Tier and compute.** Catalogue. About 1.1 million public muon-track events plus instrument response
files, a few hundred MB. Roughly 30 CPU-hours, most of it background scrambles. Runs on a laptop.

**Hypothesis.** A civilisation signalling with neutrinos (proposed by Learned, Pakvasa & Zee 2009;
Jackson 2019) would use an accelerator beam: protons make pions, and the pions decay in flight to
muon neutrinos. The beam opening angle is about m_pi c^2 / E_pi. For 100 TeV neutrinos
(E_pi of about 400 TeV) that is about 3.5e-7 rad, a gain of about 3e13 over isotropic. The
interstellar medium is transparent to neutrinos. IceCube's public point-source sample (April 2008 to
July 2018) records muon tracks with angular errors under about 1 degree above 10 TeV.

**Sensitivity in numbers.** The 10-year time-integrated sensitivity for an E^-2 source near the
celestial equator is about 5e-13 TeV cm^-2 s^-1 in E^2 dN/dE, or 1.8e-15 W m^-2 per decade of
energy. That gives EIRP_nu of about 2e21 W at 10 pc. For a nearly monoenergetic 100 TeV beam, five
events in ten years with an effective area of about 20 m^2 corresponds to 1.3e-14 W m^-2, or
EIRP_nu of about 1.5e22 W at 10 pc. With a gain of 3e13, that is about 0.5 GW in neutrinos. Only a
few per cent of a proton beam's power ends up in neutrinos, so the accelerator would draw of order
10 GW: large, but within a single industrial civilisation's means.

**Test and decision rule (pre-registered).**
- Run an unbinned stacked likelihood (signal PDF = event angular error convolved with the source
  position; background PDF from right-ascension scrambles) on four fixed catalogues:
  - (a) Gaia stars within 20 pc;
  - (b) NASA Exoplanet Archive hosts within 100 pc;
  - (c) Earth Transit Zone stars within 300 pc;
  - (d) Galactic neutron stars and black-hole binaries. These are Jackson's gravitational-lens beacon
    sites. The ATNF pulsars within 3 kpc are the core of this set.
- Use two weightings: equal flux, and 1/d^2 (equal luminosity). Use four spectral templates: E^-2,
  and monoenergetic lines at 10 TeV, 100 TeV and 1 PeV, smeared with the release's energy-response
  matrices.
- For catalogue (a), also search each star separately for time-clustered multiplets (two or more
  events within 1 to 100 days). This catches transient beacons.
- That makes 32 stacked tests plus the per-star multiplet scan, each with a trial factor from
  scrambles. A post-trial p < 2.9e-7 sends the catalogue and its top contributors to vetting.
  Otherwise, report 90% CL upper limits per catalogue and for the 100 nearest stars individually.

**Data and access.** IceCube "All-sky point-source IceCube data: years 2008-2018" (arXiv:2101.09836),
from HEASARC or Harvard Dataverse (https://icecube.wisc.edu/science/data/PS-IC40-IC86_VII). This
dataset is not in `datasets.yaml` yet and should be added. Target catalogues come from the `gaia-dr3`,
`gaia-dr4`, `nasa-exoplanet-archive` and `atnf-pulsar-catalogue` entries. Bonus check: list the stars
within 100 pc inside the error region of KM3NeT's 220 PeV event KM3-230213A.

**What a null rules out.** Per star at 10 pc: EIRP_nu below about 2e21 to 2e22 W (90% CL, depending
on the spectral template). That corresponds to beams of order 1 GW in neutrinos, or about 10 GW of
accelerator power, aimed at Earth during 2008-2018. Stacking about 3,000 stars within 20 pc lowers
the mean-per-star limit by roughly sqrt(N) relative to a single star, in the background-dominated
regime. These would be the first limits of any kind on neutrino technosignatures, a whole axis of the
search space that is empty today.

**Main false positives and how to kill them.**
- Atmospheric muons and neutrinos: modelled by the scrambles.
- The Galactic-plane diffuse neutrino flux (IceCube 2023): it biases catalogues concentrated in the
  plane, such as pulsars and ETZ crossings. Add it as a background template, or analyse |b| < 5 deg
  separately.
- Known extragalactic hot spots (NGC 1068, TXS 0506+056): mask 2 deg around them.
- Several stars inside one PSF beyond about 20 pc: stack, but attribute only for d < 20 pc.

**Injection-recovery.** Inject signal events drawn from the release's effective-area, PSF and
energy-smearing tables, season by season, at catalogue positions. Measure sensitivity and 5-sigma
discovery potential versus flux and declination. Validation gate: reproduce the published 10-year
sensitivity curve within 20% before any catalogue is unblinded.

**Novelty.** Proposals exist (Learned, Pakvasa & Zee 2009,
[arXiv:0805.2429](https://arxiv.org/abs/0805.2429); Jackson 2019,
[arXiv:1905.05184](https://arxiv.org/abs/1905.05184)). A 2026 methods paper on technosignature and
UHE-neutrino synergies ([arXiv:2605.19482](https://arxiv.org/abs/2605.19482)) concerns radio
neutrino detectors and sets no limits. The closest data analysis is a stacked IceCube search on
radio pulsars that used the same public sample
([arXiv:2306.03427](https://arxiv.org/abs/2306.03427)). That search was astrophysical: no stars,
no planet hosts, no monoenergetic templates, and no reading of the result as a transmitter EIRP. No
neutrino technosignature search was found.

**First shard in an afternoon.** Download the IC86 season files. Load the Gaia stars within 10 pc
(about 400 systems). Reproduce the IceCube sensitivity at one declination with injected events. Then
run the stacked likelihood with 1,000 scrambles and report a first EIRP limit for the 10 pc sample.

---

## 2. Opposition-synchronised flashes in TESS full-frame images

**Tier and compute.** Time-domain. About 1e5 nearby-star light curves across many sectors, of order
1 TB. Roughly 500-1,000 CPU-hours.

**Hypothesis.** Corbet (2003) proposed that a transmitter able to measure Earth's orbit would time
short signals to arrive when Earth sits between the Sun and the transmitter's star. From Earth that
star is then at opposition, the anti-solar point. The receiver needs no prior knowledge to look at
the right time. For stars in the Earth Transit Zone (ETZ) this is also the moment they see Earth
transit the Sun (13 h at most). The arrival instant t_opp follows from the star's ecliptic longitude
alone, to minutes.

TESS happens to be an opposition survey. Each sector's 24 deg-wide camera strip is centred on the
anti-solar ecliptic longitude at mid-sector, and the Sun moves about 1 deg/day. So most stars in the
strip reach opposition while TESS is watching them. (Check this against the sector pointing table.
The ETZ itself is covered only in the ecliptic-pointed sectors, such as 42-46.)

**Test and decision rule (pre-registered).**
- Sample: every Gaia star within 100 pc (and, separately, every ETZ star within 1 kpc) that has
  TESS FFI photometry and an opposition instant at least 1 day inside a sector.
- Statistic: the largest-S/N event in the window |t - t_opp| < 0.5 d. Search three event types:
  single-cadence brightenings (200, 600 or 1800 s, depending on the year), pulses up to 1 h, and
  dips. Secondary windows: +/- 0.27 d (Earth's transit duration for ETZ stars) and +/- 2 d.
- Built-in control: instrumental events (momentum dumps, perigee scattered light, the mid-sector
  gap) are synchronised in spacecraft time across a whole camera. Opposition-synchronised events are
  synchronised in t - t_opp, which shifts by about 1 day per degree of longitude across the camera.
  Stack event rates both ways.
- Population decision: the event rate inside the window is compared with the same star's
  off-window rate and with the rate in absolute time. An excess with p < 1e-4 in either the full or
  the 100 pc sample is a detection of a synchronised population and goes to vetting.
- Individual candidates: an in-window event with S/N >= 7 that is absent from neighbours within
  5 arcmin, not on a flagged cadence and not an ephemeris-matched asteroid goes to vetting.

**Data and access.** `tess-kepler-mast` (QLP and TESS-SPOC FFI high-level light curves) and
`tesscut` for stars without HLSP light curves. Positions and ecliptic coordinates from `gaia-dr3`
or `gaia-dr4`.

**What a null rules out.** A 5-sigma single-bin flash is about 1-2e-3 of the star's TESS-band
luminosity:
- Sun-like star at 50 pc: about 2e23 W isotropic-equivalent averaged over 200 s, or about 150 MW
  through a 10 m aperture at 800 nm;
- M dwarf at 10 pc: about 2 MW.

With N of about 1e5 star-oppositions and no survivors, fewer than 3e-5 of nearby stars sent such a
flash in their opposition window in any observed year (95%).

**Main false positives and how to kill them.**
- Asteroids. This is the one systematic correlated with the hypothesis: asteroids are brightest and
  most numerous near the anti-solar point, so aperture crossings cluster near t_opp. Kill them with
  JPL Horizons/SkyBoT ephemerides. Measure the residual asteroid-crossing rate versus t - t_opp in
  blank-sky apertures, and subtract it.
- Flares: their timing is independent of t_opp; classify their shapes with a flare template.
- Scattered light and momentum dumps: spacecraft-time control above.
- Blended neighbours: TESS pixels are 21 arcsec; use a Gaia contamination check.

**Injection-recovery.** Inject flashes, pulses and dips of chosen amplitude and duration at t_opp
and at random times into real light curves. Report completeness versus amplitude, duration, cadence
and magnitude, then convert to transmitter power.

**Novelty.** Corbet 2003 ([astro-ph/0208122](https://arxiv.org/abs/astro-ph/0208122)) proposed the
protocol. All searches of it so far are narrowband radio campaigns on the anti-solar point with the
Allen Telescope Array: a pilot (Hort et al. 2024, AAS 243, 109.03; survey design and pilot results in
[arXiv:2611.17376](https://arxiv.org/abs/2611.17376)), one year of observations (Sheikh et al. 2026,
AAS 247, 331.05) and the largest campaign, 126 observations at 2356-3700 MHz covering about 12% of
the anti-solar track, with 25 localised narrowband signals queued for re-observation
([arXiv:2610.07065](https://arxiv.org/abs/2610.07065)). All look forward in real time at radio
frequencies.
TESS searches so far use event-anchored schemes: the SN 1987A ellipsoid
([arXiv:2402.11037](https://arxiv.org/abs/2402.11037)) and the hybrid ring
([arXiv:2604.06807](https://arxiv.org/abs/2604.06807)). Nobody has used TESS's anti-solar pointing to
test the opposition protocol on millions of star-oppositions. The t - t_opp versus spacecraft-time
control is new.

**First shard in an afternoon.** Take one ecliptic sector (e.g. Sector 44). Compute t_opp for the
Gaia stars within 200 pc on silicon. Fetch about 2,000 QLP light curves. Run the window statistic and
plot the event-rate stack in t - t_opp next to the stack in spacecraft time.

---

## 3. Which past SETI observations were made at opposition? A free limit from archive metadata

**Tier and compute.** Catalogue (observation metadata), plus a small spectroscopic subset. A few
CPU-hours, plus about 20 GB if step (b) is run.

**Hypothesis.** The same Corbet opposition protocol as concept 2, applied to radio and laser
searches that have already been done. Night-time optical spectroscopy is biased toward opposition,
because targets are observed near the meridian around midnight. So existing optical archives may
already hold many opposition-window spectra. Radio observations are roughly uniform in time of year.

**Test and decision rule (pre-registered).**
- (a) For every public target-epoch of published searches, compute dt = t_obs - t_opp and count the
  target-epochs with |dt| < 0.5 d (and < 0.27 d for ETZ stars). Sources:
  - Breakthrough Listen GBT/Parkes (MJDs in the archive file names; the 1,327-star sample of Price
    et al. 2020);
  - the UCLA SETI GBT runs;
  - the Keck/HIRES spectra behind Tellis & Marcy 2017 (KOA metadata);
  - ESO HARPS (Fields & Goodman 2025 targets and all of their spectra);
  - APF.
  Each covered target-epoch inherits that search's published threshold.
- (b) For HARPS and HIRES, re-run a laser-line search (same rules as concept 6, stellar frame) on
  every opposition-window spectrum, not just the first spectrum per star.
- Decision: in (b), a line that passes concept 6's vetting rules goes to vetting. Otherwise, report
  limits.

**Data and access.** `breakthrough-listen-open-data` (file metadata only), Technosearch
(https://technosearch.seti.org/) for target lists, the ESO Science Archive (Phase 3 HARPS spectra;
not yet in `datasets.yaml`), and the Keck Observatory Archive.

**What a null rules out.** Suppose N_r radio target-epochs and N_o optical spectra fall inside
opposition windows. Then fewer than 3/N_r of those stars host an opposition-synchronised narrowband
transmitter above the published EIRP (about 1e12-1e13 W at L-band). Fewer than 3/N_o host an
opposition-timed laser above about 1 kW-1 MW (10 m aperture; M dwarfs at the low end), at 95%. A
rough guess, to be replaced by the count: of about 2.5e5 HARPS spectra, about 1/120 fall within
+/- 0.5 d of opposition, so about 2,000 spectra of about 1,000 stars, giving f < 3e-3 per star.

**Main false positives and how to kill them.** For (a), none: it is bookkeeping. For (b), the false
positives of concept 6 (airglow, reference-fibre contamination, cosmic rays), killed by the same
frame tests.

**Injection-recovery.** For (b), inject lines into opposition-window spectra and recover them. For
(a), the inherited thresholds come from the original papers. Note where those papers lacked
injection tests.

**Novelty.** Corbet 2003 proposed it. The ATA anti-solar-point campaigns
([arXiv:2611.17376](https://arxiv.org/abs/2611.17376), [arXiv:2610.07065](https://arxiv.org/abs/2610.07065))
observe forward in time and report their own coverage (about 12% of the track in the largest
campaign). No retrospective coverage analysis exists for any archive. Technosearch tabulates
searches but not their timing relative to opposition.

**First shard in an afternoon.** From the Price et al. 2020 sample
([arXiv:1906.07750](https://arxiv.org/abs/1906.07750)), take the observation MJDs from the BL archive
file names. Compute t_opp per star and year, and report how many of the 1,327 stars were observed
within +/- 0.5 d of opposition.

---

## 4. Are anomalies over-represented in the Earth Transit Zone? An enrichment test across catalogues

**Tier and compute.** Catalogue. About 10 GB of TAP results. Roughly 30-50 CPU-hours.

**Hypothesis.** Observers who can see Earth transit the Sun live in a sky band only 0.53 deg wide
along the ecliptic (|beta| < 0.264 deg), the Earth Transit Zone (Heller & Pudritz 2016). If even a
small fraction of them direct something at Earth, then every catalogue of anomalous objects (odd
variables, radio stars, X-ray sources, flares, astrometric outliers, transients) should be slightly
over-dense in that band. This test is model-agnostic: it does not need to know the signal type, only
that the signal lands its source in some catalogue. About 0.46% of the sky is in the ETZ, so a few
times 1e5 Gaia stars within 1 kpc (to be counted) and about 1,500 within 100 pc.

**Test and decision rule (pre-registered).**
- Fix the list of catalogues and their "anomaly" definitions before any count. Proposed list:
  Gaia DR4 `vari_summary` membership (any class) and `vari_short_timescale`; Gaia DR4 RUWE > 1.4
  without a known companion; ZTF objects in the top 0.1% of magrms and of 1/vonneumannratio; GFCAT
  UV variables; LoTSS-DR2, RACS and VLASS stellar radio detections (e.g. the 210,191-star VLASS
  sample of [arXiv:2611.31943](https://arxiv.org/abs/2611.31943)); eROSITA-DE DR1 stellar sources
  (half sky); CHIME/FRB Catalog 2 positions; ATNF pulsars; IceCube events from concept 1. Infrared-
  excess catalogues are excluded.
- For each catalogue C, compute the ratio R_C of the anomaly rate per Gaia star in the ETZ to the
  rate in control strips at 0.6 deg < |beta| < 3 deg, using the same longitude range and reweighting
  for G magnitude, colour, distance and Galactic latitude.
- Null distribution: compute the same statistic for "fake ETZs", parallel strips of identical width
  centred at beta = +/-1, +/-2, ... +/-10 deg. These carry every ecliptic-smooth survey systematic.
- Two versions: the present-day ETZ, and the time-resolved ETZ (stars that were in it at any time in
  the last 5,000 yr, from Gaia DR4 proper motions, as in Kaltenegger & Faherty 2021).
- Decision: an excess with p < 0.05/N_C (Bonferroni), judged against the fake-strip distribution,
  sends that catalogue's ETZ members to vetting. A combined Fisher statistic is reported in every case.

**Data and access.** `gaia-dr4`, `ztf`, `erosita-de-dr1`, `lotss-dr2`, `racs`, `vlass`, `chime-frb`,
`atnf-pulsar-catalogue` and `galex`, all via TAP or bulk tables.

**What a null rules out.** For a catalogue with base rate p per star, the 95% limit on the extra
fraction of ETZ stars that land in it is about 2 sqrt(p / N_ETZ). With p = 1e-3 and N_ETZ = 1.5e5,
that is about 2e-4: fewer than 1 in 5,000 ETZ stars within 1 kpc emit an Earth-directed signal of the
kind that would put them in catalogue C. Repeated over ten or more catalogues, this is the broadest
test yet of the "Earth Transit Zone as a Schelling region" hypothesis.

**Main false positives and how to kill them.**
- Ecliptic-correlated survey systematics: asteroid-induced spurious variability, zodiacal background,
  Gaia's scanning law, TESS ecliptic coverage. All vary on scales of degrees, not 0.26 deg, so the
  fake-strip null absorbs them.
- The one sharp ecliptic feature: ghosts and saturation from the planets and the Moon. Mask a 1 deg
  region around their tracks during each survey's epochs.
- Galactic structure: the ecliptic crosses the Galactic plane twice. Matched controls at the same
  longitude handle this.

**Injection-recovery.** Add synthetic "Earth-directed" members to a catalogue at fraction f among
real ETZ stars, and check that f is recovered at the expected significance. Then add an
ecliptic-symmetric systematic (rate proportional to exp(-|beta|/5 deg)) and check that the fake-strip
null removes it.

**Novelty.**
- The ETZ was proposed by Heller & Pudritz 2016 ([arXiv:1603.00776](https://arxiv.org/abs/1603.00776))
  and listed for nearby stars by Kaltenegger & Faherty 2021 (Nature 594, 505).
- Searches so far are targeted radio: 20 ETZ stars in [arXiv:2002.06162](https://arxiv.org/abs/2002.06162)
  and the ATA anti-solar-point campaigns ([arXiv:2611.17376](https://arxiv.org/abs/2611.17376),
  [arXiv:2610.07065](https://arxiv.org/abs/2610.07065)).
- Human DSN emission is 20 times more concentrated in the ETZ ([arXiv:2508.15425](https://arxiv.org/abs/2508.15425)).
- Round 1's reciprocal-visibility problem builds a target prior and coverage map. It does not test
  enrichment.
- Davenport 2019 ([arXiv:1907.04443](https://arxiv.org/abs/1907.04443)) looked for spatial clusters
  of self-similar planets.

No cross-catalogue enrichment test of the ETZ was found.

**First shard in an afternoon.** Make one TAP query for Gaia stars with parallax > 2 mas and
|beta| < 5 deg. Join with Gaia `vari_summary` and the ATNF pulsar list. Compute R for the true ETZ
and for 20 fake strips, and plot it.

---

## 5. Laser lines from white dwarfs and ultracool dwarfs, where the host star is faint

**Tier and compute.** Time-domain (spectra). About 1e5 spectra, about 5-20 GB. Roughly 30-50
CPU-hours.

**Hypothesis.** A continuous laser is easiest to see against a faint host star. A white dwarf
(WD) emits about 1e-3 L_sun, and its optical continuum per resolution element is about 500-3,000
times fainter than a Sun-like star's at the same distance. L and T dwarfs are fainter still in the
optical. Civilisations around WDs (survivors or later settlers; planets such as WD 1856+534 b exist)
or around brown dwarfs are as plausible targets as any.

Numbers, at DESI resolution (R about 2,000-5,000) with continuum S/N of 20:
- A G = 16 WD at 50 pc gives a 5-sigma unresolved-line limit of about 7e-19 W m^-2, so
  L_iso of about 2e19 W, or **about 8 kW through a 10 m aperture at 600 nm**.
- A Sun-like star at 50 pc in the same instrument gives about 4 MW.

About a quarter of cool WDs (DC type) have no spectral lines at all, so any narrow emission line in
them needs an explanation.

**Test and decision rule (pre-registered).**
- Samples:
  - the DESI DR1 WD catalogue (63,968 visually inspected candidates, 44,409 confirmed WDs);
  - SDSS DR19 / SDSS-V WD spectra;
  - LAMOST DR10 `_wd` catalogue;
  - L and T dwarf spectra in SDSS, LAMOST and DESI.
- Subtract a smooth model (catalogue WD fit or running median), then search for unresolved emission
  (FWHM within 20% of the line-spread function).
- Candidate if all hold: at least 6 sigma in the coadd; at least 3 sigma in every independent
  exposure and camera covering it; outside the sky-line mask; not at a known WD emission wavelength
  (Balmer, Ca II, Mg II, Fe II or He I at the star's RV, or a Zeeman pattern); not present in fibres
  next to it in the same exposure (DESI fibre-crosstalk rule as in round 1).
- Candidates go to vetting. Repeat-epoch spectra (DESI and SDSS-V revisits) test persistence.

**Data and access.** `desi-dr1` (SPARCL or healpix coadds plus the DR1 WD catalogue,
[arXiv:2609.04314](https://arxiv.org/abs/2609.04314)), `sdss`, `lamost`. Gaia WD catalogue for
distances.

**What a null rules out.** Per-star limits on continuous Earth-pointed lasers of about 1-30 kW
(10 m aperture) for WDs within 100 pc, 100-1,000 times deeper per star than the Keck survey of 5,600
FGKM stars (MW thresholds). Population: if nothing survives, fewer than 7.5e-5 of about 4e4 WDs host
such a laser (95%).

**Main false positives and how to kill them.**
- DAHe white dwarfs (Zeeman-split Balmer emission): match the pattern.
- Gaseous debris discs (Ca II triplet, double-peaked, hundreds of km/s wide): resolved, so rejected.
- Irradiated M-dwarf companions (Balmer, Ca II, He I at the companion's RV): line identification.
- Sky residuals at 557.7 and 630.0 nm, Na D and OH: mask.
- Cosmic rays: per-exposure test.
- Background emission-line galaxy in the fibre: doublet and second-line checks.
- Flux from a nearby source entering the fibre: the DESI WD catalogue flags this.

**Injection-recovery.** Inject lines with the line-spread profile at random wavelengths and fluxes
into real per-exposure spectra. Map completeness versus flux, wavelength and WD type, then convert to
transmitter power per star.

**Novelty.** Published laser searches target FGKM stars and giants: Reines & Marcy 2002; Tellis &
Marcy 2017 ([arXiv:1704.02535](https://arxiv.org/abs/1704.02535)); the APF pipeline
([arXiv:2301.06971](https://arxiv.org/abs/2301.06971)); and the HARPS archival search of 2,821 stars,
which does not mention WDs ([arXiv:2508.08628](https://arxiv.org/abs/2508.08628)). The round-1 DESI
laser problem searches Milky Way Survey stars in general. This concept adds a different target class,
the contrast argument that sets its depth, and a WD-specific false-positive model. It could run as a
module of that round-1 pipeline. No WD or ultracool-dwarf laser search was found.

**First shard in an afternoon.** Use SPARCL to fetch the DESI spectra of the roughly 3,000 WDs
within 100 pc. Inject 1,000 synthetic lines, run the search, and report completeness and the first
per-star power limits.

---

## 6. Lasers that move with their planet: co-adding archival high-resolution spectra in the planet's frame

**Tier and compute.** Time-domain. About 1e5 spectra, 100-300 GB. Roughly 200-500 CPU-hours.

**Hypothesis.** A continuous laser on a planet, or in orbit around it, carries the planet's orbital
velocity v_p(t) = K_p f(t). K_p is about 30 km/s for a habitable-zone planet of a Sun-like star and
100-200 km/s for hot planets. At R = 115,000 (2.6 km/s) the line wanders across 10-150 resolution
elements over an orbit. A search of single spectra is limited to one exposure's sensitivity. A
stellar-frame co-add smears the line out. Shifting each spectrum by -v_p(t) and co-adding makes a
persistent line add coherently, gaining about sqrt(N).

The HARPS archival search reached about 700 W (10 m aperture) for the M dwarf GJ 317 with one 900 s
spectrum. With 100 spectra, about 70 W. For G-dwarf hosts, of order kW.

**Test and decision rule (pre-registered).**
- Targets: about 300 planets with RV ephemerides in the NASA Exoplanet Archive and at least 30
  public HARPS, HARPS-N or ESPRESSO spectra.
- K_p grid: for transiting planets K_p is known. For non-transiting planets sin i is unknown, so scan
  K_p from 0.2 to 1.0 times the orbital speed in 2 km/s steps, both signs.
- Pipeline: (1) divide by a stellar-frame median template; (2) mask telluric and airglow lines in the
  topocentric frame; (3) shift the residuals to the planet frame and co-add with weights; (4) search
  for unresolved peaks.
- Control frames: wrong-sign velocity (-v_p), orbital phases shuffled among spectra, stellar frame,
  topocentric frame.
- Decision: a peak above the 99.99th percentile of the control-frame maxima (this accounts for the
  look-elsewhere effect over wavelength and K_p), unresolved, and not a known atomic or molecular
  transition in the planet frame (VALD; natural planetary emission such as Fe I in ultra-hot
  Jupiters) goes to vetting.

**Data and access.** ESO Science Archive Phase 3 HARPS and ESPRESSO 1D spectra (TAP: ivoa.ObsCore
at archive.eso.org, dp_type = SPECTRUM). TNG archive for HARPS-N. Keck KOA for HIRES. None of these
is in `datasets.yaml` yet: add an `eso-archive` entry. Ephemerides from `nasa-exoplanet-archive`.
The HARPS-RVBank compilation (Trifonov et al. 2020) helps select targets.

**What a null rules out.** Per-planet upper limits on a continuous, Earth-pointed laser riding on a
named planet: tens of W for nearby M-dwarf planets with hundreds to thousands of spectra (Proxima b,
GJ 667C c, Ross 128 b), and of order kW for G-dwarf planets. Population: if nothing survives, fewer
than 1% of about 300 RV planets carry such a laser (95%).

**Main false positives and how to kill them.** Each lives in a different frame, and the planet frame
is orthogonal to all of them:
- telluric and airglow lines: topocentric frame;
- stellar activity residuals: stellar frame;
- simultaneous-reference contamination (the Fabry-Perot and ThAr "combs" seen in Proxima HARPS data):
  instrument frame;
- cosmic rays: single spectra; use a robust co-add;
- natural planetary emission: line list.

**Injection-recovery.** Inject lines that follow v_p(t) into real spectra, at a grid of fluxes and
of K_p mismatches. This sets per-planet limits and shows how much sensitivity a wrong sin i costs.

**Novelty.** Reines & Marcy 2002 ([astro-ph/0112479](https://arxiv.org/abs/astro-ph/0112479)) noted
that an orbiting laser shifts between spectra and used pairwise difference spectra. The APF pipeline
paper says its search is less sensitive to lasers on fast-orbiting planets. Fields & Goodman 2025
searched one spectrum per star in the barycentric frame. Planet-frame co-adding is standard for
exoplanet atmospheres (Snellen et al. 2010, [arXiv:1006.4364](https://arxiv.org/abs/1006.4364)) but
has not been applied to laser SETI as far as the search found.

**First shard in an afternoon.** Take one transiting planet with known K_p and about 100 HARPS
spectra (e.g. HD 209458 b or GJ 436 b). Run the planet-frame co-add and the four control frames, and
recover an injected 6-sigma line.

---

## 7. Second-scale far-UV flashes and photon-timed pulse trains in GALEX photon data

**Tier and compute.** Time-domain. Photon-event files for GALEX visits containing stars within
100 pc, of order 1 TB. Roughly 500-1,500 CPU-hours.

**Hypothesis.** Beam gain scales as lambda^-2, so a 10 m aperture at 150 nm gives G of about 4e16,
about 20 times more than at 800 nm. Within 100 pc, far-UV extinction is small (A_FUV < 0.2 mag).
A pulsed UV beacon is therefore cheap in power. GALEX recorded every photon with 5 ms timing: FUV
from 2003 to 2009, NUV to 2013.

Numbers: five FUV photons in 10 s (A_eff of about 20 cm^2) is 3e-16 W m^-2, so L_iso of about 4e20 W
at 10 pc. That is **about 9 kW for 10 s through a 10 m aperture at 10 pc**, and about 0.9 MW at
100 pc. Those numbers assume the star is faint in FUV (K/M dwarfs, WDs). They are several times worse
against chromospherically bright stars.

**Test and decision rule (pre-registered).**
- For every Gaia star within 100 pc and WD within 200 pc in a GALEX visit, build photon lists with
  gPhoton2 (6 arcsec aperture, annulus background).
- Search for bursts with sliding windows of 0.1-30 s (event if Poisson p < 1e-9 after per-star
  trials), and for periodic trains with a Z^2 test from 10 ms to 10 s.
- A burst goes to vetting only if all hold: shorter than 5 s; no flare-like decay tail (flares decay
  over 30 s or more and appear in both bands); not on the hotspot list; not within 0.55 deg of the
  field edge; not phased with the 120 s dither spiral; not seen at the same detector position in
  other sources.

**Data and access.** `galex` entry for catalogues. Photon-level raw6 files via MAST, extracted with
gPhoton2 (github.com/MillionConcepts/gPhoton2). Natural UV variability baseline: GFCAT
([2023ApJS..268...41M](https://ui.adsabs.harvard.edu/abs/2023ApJS..268...41M)).

**What a null rules out.** The total exposure is of order 1e7-1e8 star-seconds within 100 pc (to be
measured). The result: fewer than about one Earth-directed far-UV pulse above 1e4-1e6 W (10 m, 10 s)
per star-year of exposure, plus the first limits on millisecond-to-second UV pulse trains. Honest
caveat: like all time-domain searches, this sets a duty-cycle-weighted limit. A beacon that points
at Earth once a decade escapes it.

**Main false positives and how to kill them.**
- M-dwarf flares: morphology and two-band shape, with GFCAT as the training set.
- Detector hotspots ("flashing pixels"): detector-position test.
- Particle events: single-photon clusters off the PSF.
- Satellite glints: a moving track across the aperture.
- Dither edge effects and bright-star reflections.

**Injection-recovery.** Inject Poisson photon bursts and periodic trains, convolved with the PSF and
the dither path, into real photon lists at random times. Map completeness versus counts, duration and
background.

**Novelty.** GALEX sub-minute variability has been mined only for natural sources (GFCAT; gPhoton
flare studies). Optimal-wavelength arguments for optical SETI include the UV (Hippke 2018,
[arXiv:1804.01249](https://arxiv.org/abs/1804.01249)). No UV technosignature search was found.

**First shard in an afternoon.** Run gPhoton2 on one MIS visit that contains a GFCAT flare star (as
a positive control) and about 20 quiet G/K stars. Produce burst statistics and recover injected
5-photon bursts.

---

## 8. Common-clock beacons: rest-frame period coincidences among Gaia DR4 periodic variables

**Tier and compute.** Catalogue. Variability tables plus radial velocities. Roughly 5-20 CPU-hours on
a laptop.

**Hypothesis.** A coordinated network of photometric beacons (shaped transiting occulters, or
modulated sources) might choose one period from a universal standard. In each emitter's rest frame
the period is the same. Observed periods differ by the Doppler factor (1 + v_r/c), a spread of about
1e-4 across a network. Correcting with Gaia DR4 radial velocities (sigma_v of 1-5 km/s, or 3e-6 to
2e-5) collapses the network onto one rest-frame period. Instrumental aliases (Gaia's 6 h spin and
63 d precession, ground-based 1 d and 1 yr aliases) behave the other way: sharp in the observer frame,
smeared in the rest frame. This symmetry is what makes the test clean.

**Test and decision rule (pre-registered).**
- Sample: Gaia DR4 periodic variables (eclipsing, RR Lyrae, Cepheid, short-timescale, long-period
  and planetary-transit tables; confirm the names in `TAP_SCHEMA`) with sigma_P/P < 3e-6 and
  sigma_v < 3 km/s. Optional extension: ZTF period catalogues with Gaia RVs.
- Compute P0 = P_obs / (1 + v_r/c).
- Statistic: the largest number of sources, k_max, within a window of 3 combined sigma in ln P0.
- Null distributions: (i) RVs shuffled among stars of the same class and period decade; (ii) the
  same statistic in the observer frame, which acts as an alias detector.
- Decision: a rest-frame cluster above the 99.9th percentile of the shuffle null, and not tight in
  the observer frame, goes to vetting (light-curve shapes, sky distribution, distances).

**Data and access.** `gaia-dr4` (vari_* tables and gaia_source radial_velocity). `ztf` as an
optional extension.

**What a null rules out.** With about 1e6 variables spread over four decades of period, about three
chance members fall in a +/- 1e-5 window. So no network of about 15 or more beacons sharing a
rest-frame period to 1e-5 exists among Gaia's periodic variables with RVs. In the high-precision
subset (sigma of about 3e-6), the threshold drops to about 6. Honest caveat: the prior is low, and
the beacons must already be catalogued Gaia periodic variables. The test is cheap enough that the
low prior is acceptable.

**Main false positives and how to kill them.**
- Duplicate source_ids and the components of one binary: deduplicate within 2 arcsec.
- Co-moving groups: they share v_r, so they are identical in both frames and cannot pass.
- A pipeline that assigns the same wrong period to many stars: observer-frame test.
- Natural period pile-ups within classes: broad compared with 1e-5, and measured by the shuffles.

**Injection-recovery.** Insert k synthetic beacons with P_obs = P0(1 + v_r/c), real RVs and
realistic period errors. Check k_max recovery versus k. For a subset, add the signals to real epoch
photometry to confirm that Gaia-like sampling reaches the assumed period precision.

**Novelty.** Davenport 2019 ([arXiv:1907.04443](https://arxiv.org/abs/1907.04443)) searched Kepler
for spatially clustered triplets of self-similar planets (period agreement about 5%). Nilipour et al.
2023 ([arXiv:2308.00066](https://arxiv.org/abs/2308.00066)) applied event-anchored synchronisation to
Gaia DR3 variables. No rest-frame period-coherence test was found. It needs Gaia DR4's long baseline
and large RV sample, which did not exist before 2 Dec 2026.

**First shard in an afternoon.** Join the eclipsing-binary table to gaia_source RVs (G_RVS < 14).
Compute P0, then compute k_max in the rest frame, the observer frame and 1,000 RV shuffles.

---

## 9. Monochromatic galaxy-scale beacons: unresolved unidentified lines in DESI DR1 galaxy spectra

**Tier and compute.** Raw. Bright Galaxy Survey coadds and model fits, several TB. Roughly
2,000-5,000 CPU-hours.

**Hypothesis.** A galaxy-spanning (Kardashev III) civilisation could advertise itself with an
isotropic, monochromatic optical line costing a tiny fraction of its power. Natural galaxy lines all
have catalogued rest wavelengths and gas widths of tens of km/s or more. An unresolved line at an
uncatalogued rest wavelength is unexplained.

DESI's unresolved-line limit is about 3e-17 erg s^-1 cm^-2. That corresponds to:
- L_line of about 1.6e4 L_sun at 130 Mpc (z of about 0.03);
- about 2e5 L_sun at 460 Mpc (z of about 0.1).

For hosts of 1e10-1e11 L_sun, that is **1e-7 to 1e-5 of the galaxy's stellar output in one line**.
A rest-frame stack of N of about 4e6 galaxies probes a common "Schelling wavelength" about sqrt(N)
deeper: of order 100 L_sun per galaxy at z of about 0.1.

**Test and decision rule (pre-registered).**
- Sample: BGS galaxies with zwarn = 0. Residuals = data minus a continuum-plus-known-lines model
  (FastSpecFit DR1 value-added catalogue if available, otherwise own fits).
- Per galaxy, a candidate must meet all of:
  - unresolved (sigma below the line-spread function);
  - at least 7 sigma in the coadd and at least 3 sigma in each camera exposure;
  - its rest wavelength at the galaxy's z (+/- 500 km/s) not in a combined NIST, nebular and coronal
    line list;
  - not explained by a second redshift (if it is [O II] 3727, check the doublet; if Ly-alpha, the
    asymmetric profile; if H-alpha, [N II]; if [O III] 5007, the 4959 companion);
  - outside the sky-line and bad-column masks;
  - not in neighbouring fibres.
- Stack: co-add all residuals in the rest frame in bins of 0.5 angstrom. A rest-frame narrow feature
  above 5 sigma, absent from observer-frame and shuffled-z stacks, goes to vetting.

**Data and access.** `desi-dr1` (healpix coadds of the BGS program; zpix catalogues; value-added
catalogues).

**What a null rules out.** Per galaxy: unresolved isotropic line luminosity below about 1e4-1e6 L_sun
between 360 and 980 nm (observed). Population: fewer than about 1e-6 of BGS galaxies host such a
beacon. Stack: no common rest wavelength carries more than about 100 L_sun per galaxy on average.
Together these limit the fraction of a Kardashev III civilisation's power that could go into an
optical beacon. The question is complementary to the waste-heat limits (G-HAT; the round-2 DESI
energy-balance problem), which constrain the total power.

**Main false positives and how to kill them.**
- Single-line background emission-line galaxies, the largest population: doublet and second-line
  checks, plus the line-width criterion.
- Sky-subtraction residuals: fixed observed wavelength.
- Cosmic rays: per-camera test.
- CCD defects: same pixel in many fibres.
- Fibre crosstalk.
- Supernovae: broad lines.
- Weak known forbidden lines: line list, and stacking reveals them as known features.
- Redshift failures: zwarn cut.

**Injection-recovery.** Inject unresolved lines at random rest wavelengths and fluxes into real
residuals. To validate the stack, inject a common rest-frame line into a random 1% of galaxies.

**Novelty.** Borra 2012 ([arXiv:1210.5986](https://arxiv.org/abs/1210.5986)) argued that lasers could
be found in existing survey spectra but ran no galaxy search. Galaxy-scale SETI so far constrains
waste heat (G-HAT III, [arXiv:1504.03418](https://arxiv.org/abs/1504.03418)) or radio. No search for
monochromatic optical lines in galaxy spectra was found.

**First shard in an afternoon.** Take one BGS-bright healpix coadd file (about 1,000-2,000 galaxies),
fit or fetch models, run the per-galaxy search, inject 500 lines, and report completeness.

---

## 10. Mid-infrared lasers (3-28 micron) in public JWST spectra of nearby stars

**Tier and compute.** Raw. Level-2 time-series spectra and level-3 cubes, a few TB. Roughly
1,000-3,000 CPU-hours.

**Hypothesis.** Humanity's most powerful continuous lasers work in the mid-infrared: chemical HF and
DF lasers at 2.7-4.2 micron (the MW-class MIRACL at about 3.8 micron), CO lasers near 5 micron, and
CO2 lasers at 9-11 micron. Much of that range is opaque from the ground, and no laser search has
covered it. JWST's public archive holds many spectra of nearby stars:
- NIRSpec G395H time series of transiting-planet hosts (R of about 2,700, 2.9-5.2 micron; thousands
  of integrations per visit);
- MIRI MRS and NIRSpec IFU cubes of nearby stars, brown dwarfs, debris discs and white dwarfs.

Numbers:
- A Sun-like host at 50 pc in G395H (continuum S/N of about 1e4 per resolution element after a
  visit): 5-sigma line about 1e-4 of the continuum, so L_iso of about 7e17 W, or **about 10 kW
  through a 10 m aperture at 4 micron**. M dwarfs: about 100s of W.
- eps Eridani with MIRI MRS at 10.6 micron (1 Jy, S/N 200): about 3e4 W.

**Test and decision rule (pre-registered).**
- For each public dataset of a target within 50 pc: build per-integration residuals against the
  visit median and search for unresolved emission (FWHM equal to the line-spread function).
- A persistent line must reach at least 6 sigma in the visit stack. A transient must reach at least
  5 sigma in three or more consecutive integrations.
- For IFU cubes, the line must sit on the stellar PSF centroid and be absent from background spaxels.
- A line that survives the artifact masks and is not a known stellar, disc or planetary transition
  (H I Pfund and Humphreys, H2 rotational lines, [Ne II], H2O, CO, HCN, C2H2) goes to vetting.

**Data and access.** MAST JWST archive (public after the exclusive period): x1dints and s3d products,
queried by instrument, grating and target distance. Not in `datasets.yaml`: add a `jwst-mast` entry.

**What a null rules out.** For about 200 targets within 50 pc, per-target limits on continuous
Earth-pointed mid-IR lasers of about 1e2-1e5 W (10 m aperture). Population: fewer than about 1.5% of
the targets host one (95%). These would be the first technosignature limits anywhere in 5-28 micron.

**Main false positives and how to kill them.**
- Cosmic-ray "snowballs" and showers: per-integration test.
- Hot and warm pixels: fixed on the detector while the trace jitters; test against pointing.
- Persistence from earlier bright targets: check the previous program in the observing sequence.
- 1/f striping: column structure.
- MRS fringing and the known 12.2 micron spectral leak.
- Real emission lines: line lists.
- Planetary emission at secondary eclipse: phase test.

**Injection-recovery.** Inject unresolved lines, carrying the line-spread function and pointing
jitter, into x1dints and cubes. Map completeness versus wavelength, flux and persistence.

**Novelty.** The thermal-infrared technosignature white paper
([arXiv:1907.07829](https://arxiv.org/abs/1907.07829)) concerns waste heat. NIROSETI is pulsed and
ground-based, below 1.7 micron. Published continuous-laser searches are optical. An H-band (APOGEE)
search exists only as an OpenSETI seed problem. No JWST laser search was found.

**First shard in an afternoon.** From MAST, take one public NIRSpec BOTS G395H visit of a bright
K/M dwarf host. Build the residual stack and recover an injected line at three amplitudes.

---

## 11. Multi-channel anomaly concordance within 100 pc

**Tier and compute.** Catalogue. About 10-50 GB of tables. Roughly 50-100 CPU-hours.

**Hypothesis.** A technosphere is likely to show up in several channels at once: radio, laser or UV
pulses, artificial variability, odd astrometry. Most natural anomalies are explained by a few drivers:
magnetic activity, youth, unresolved binarity, blending. Once those drivers are conditioned on,
anomaly flags from independent surveys should be nearly independent. A technosphere population would
appear as excess co-occurrence of three or more flags.

**Test and decision rule (pre-registered).**
- Sample: Gaia stars within 100 pc (about 3e5).
- Seven channels, each flagged at a fixed top-0.5% cut or detection criterion:
  1. Gaia DR4 photometric variability outliers;
  2. astrometric anomalies (RUWE or acceleration solutions without an RV companion);
  3. X-ray over-luminosity for rotation and age (eROSITA DR1);
  4. radio detection (LoTSS, RACS or VLASS);
  5. GALEX FUV excess for Teff;
  6. spectral residual outliers (LAMOST, DESI, APOGEE);
  7. TESS or ZTF light-curve outlier score.
  Infrared excess is deliberately excluded.
- Covariates: Teff, distance, rotation period, H-alpha index, RUWE and binarity, kinematic age,
  crowding, and survey-coverage indicators.
- Model: fit a log-linear co-occurrence model with pairwise terms plus covariates on half the sky
  (HEALPix split). Predict the number of stars with three or more flags on the other half.
- Decision: an observed count above the 99.9th percentile of the bootstrap prediction sends the
  excess stars to vetting. Otherwise, report a limit.

**Data and access.** `gaia-dr4`, `erosita-de-dr1`, `lotss-dr2`, `racs`, `vlass`, `galex`, `lamost`,
`desi-dr1`, `sdss`, `tess-kepler-mast`, `ztf`. It reuses the cross-matches built for concept 4.

**What a null rules out.** About 30 excess stars would be detectable among 3e5, so fewer than about
1e-4 of stars within 100 pc carry three or more independent anomaly channels beyond the natural
expectation. Honest caveat: the result depends on the covariate model. It is reported with the model
fixed in advance and as a sensitivity range over two alternative models.

**Main false positives and how to kill them.**
- Activity, which drives X-ray, radio, UV and variability together: covariates.
- Unresolved binaries and young moving-group members: Gaia NSS and kinematics.
- A bright neighbour contaminating several surveys at once: crowding covariate and a pixel-level check.
- Proper-motion cross-match errors: propagate positions to each survey epoch.
- Stars covered by more surveys collect more flags: coverage indicators in the model.

**Injection-recovery.** Pick random stars and switch on m = 2-4 channel flags, each with a realistic
detection probability. Measure the recovered excess versus injected fraction and m.

**Novelty.** Single-channel anomaly searches exist (Contardo & Hogg 2024,
[arXiv:2403.18941](https://arxiv.org/abs/2403.18941), with radio follow-up). So do curated exotica
lists (Lacki et al. 2021, [arXiv:2006.11304](https://arxiv.org/abs/2006.11304)). No
conditional-independence test across surveys was found. This is the kind of patient cross-matching
where agents outwork humans.

**First shard in an afternoon.** Within 25 pc (about 5,000 stars), use four channels (Gaia
variability, eROSITA, VLASS, GALEX) and one covariate (an activity proxy). Measure the pairwise and
triple co-occurrence against independence.

---

## 12. Planetary lighthouses: pulses locked to a planet's orbital phase in TESS light curves

**Tier and compute.** Time-domain, small: about 50 planets within 15 pc, all TESS sectors, a few GB.
Roughly 20 CPU-hours.

**Hypothesis.** A beacon fixed on a tidally locked planet sweeps the sky once per orbit. Earth
receives one short pulse per orbit at a fixed orbital phase, the "cost-optimised beacon" geometry of
Benford et al. 2010. The energy received per sweep scales as P_tx x 4 P_orb / (2 pi theta), where
P_tx is transmitter power and theta the beam width, so narrow beams win. For theta = 1e-6 rad:
- Proxima b needs **about 2e10 W** to be detected by folding TESS 2-min data;
- a Sun-like host at 50 pc with P_orb = 3 d needs about 4e13 W.

So the limit matters only for the nearest M-dwarf planets. That is why the target list stops at
15 pc.

**Test and decision rule (pre-registered).**
- Detrend (spline or Gaussian process with windows much longer than the pulse). Remove up to three
  orbital harmonics, which captures natural phase curves.
- Fold on P_orb, scanning trial periods within the ephemeris error. Statistic: the largest
  single-cadence excess at any phase.
- Null: folds on incommensurate trial periods.
- Decision: an excess above the 99.99th percentile of the null that appears at the same phase in two
  or more independent sectors goes to vetting.

**Data and access.** `tess-kepler-mast` (2-min and 20-s light curves), `nasa-exoplanet-archive`.

**What a null rules out.** Per-planet limits of about 1e10-1e12 W on a narrow-beam beacon sweeping
once per orbit, for the dozen best M-dwarf planets. That is modest: about 1/1,000 to 1/20 of
humanity's current power use for the best case, and uninteresting beyond about 15 pc.

**Main false positives and how to kill them.**
- Coincident flares: two-sector requirement.
- Planet-induced, phase-locked flaring (seen in HIP 67522): flare morphology, with minutes-long rise
  and decay, rather than a single-cadence top hat.
- TESS 13.7 d orbit harmonics and momentum dumps: flag planets whose periods are near them; mask by
  quality bits.
- Transits and eclipses: masked at known phases.

**Injection-recovery.** Inject single-cadence pulses at a fixed phase into real light curves. Measure
recovery versus amplitude and number of folded orbits.

**Novelty.** Benford et al. 2010 ([arXiv:0810.3964](https://arxiv.org/abs/0810.3964)) proposed
sweeping beacons. Kipping & Teachey 2016 ([arXiv:1603.08928](https://arxiv.org/abs/1603.08928))
proposed lasers tied to the transit phase. TESS phase-curve compilations
([arXiv:2003.06407](https://arxiv.org/abs/2003.06407)) model only natural signals. Round 2's
nightside problem measures broad thermal power, not narrow pulses. No phase-locked pulse search was
found.

**First shard in an afternoon.** Fetch all Proxima Centauri 2-min sectors. Fold on P_b = 11.19 d
across its period uncertainty, and recover injected pulses.

---

## Ranking by expected information per compute hour

Information score: a judgement on a 1-10 scale, made before seeing any data, combining novelty of the
parameter space, depth of the null limit and plausibility of the signal model. Compute: CPU-hours
including data reduction, order of magnitude.

| Rank | Concept | Tier | Info (1-10) | CPU-h | Info per 100 CPU-h |
|---|---|---|---|---|---|
| 1 | 3. Archival opposition coverage | catalogue | 5 | 10 | 50 |
| 2 | 1. IceCube neutrino beacons | catalogue | 8 | 30 | 27 |
| 3 | 8. Common-clock rest-frame periods | catalogue | 3 | 15 | 20 |
| 4 | 4. Earth Transit Zone enrichment | catalogue | 7 | 40 | 18 |
| 5 | 5. White-dwarf and ultracool-dwarf lasers | time-domain (light) | 7 | 40 | 18 |
| 6 | 12. Planetary lighthouses | time-domain (light) | 1.5 | 20 | 7.5 |
| 7 | 11. Multi-channel anomaly concordance | catalogue | 5 | 80 | 6 |
| 8 | 6. Planet-frame laser co-adding | time-domain | 7 | 300 | 2.3 |
| 9 | 2. Opposition flashes in TESS FFIs | time-domain | 8 | 800 | 1.0 |
| 10 | 7. GALEX far-UV flashes | time-domain | 5 | 1,000 | 0.5 |
| 11 | 10. JWST mid-IR lasers | raw | 6 | 2,000 | 0.3 |
| 12 | 9. DESI galaxy monochromatic beacons | raw | 7 | 4,000 | 0.2 |

## The five to seed as the next round of problems

1. **IceCube neutrino beacons (concept 1).** The first limit on a whole messenger, on a laptop, with
   clean injection tests from IceCube's own response files.
2. **Opposition synchronisation (concepts 3 and 2 as one problem).** Step 1 is the archive-metadata
   coverage limit, which takes hours. Step 2 is the TESS FFI search, with the t - t_opp versus
   spacecraft-time control. One protocol, tested first for free and then at depth. The archival part
   ranks first on information per hour.
3. **Earth Transit Zone enrichment (concept 4).** One cheap test of a widely cited Schelling
   hypothesis across ten or more catalogues, with a strong systematics control (fake strips).
4. **White-dwarf and ultracool-dwarf lasers (concept 5).** About 100-1,000 times deeper per star than
   existing laser limits, from data that are already public and small.
5. **Planet-frame laser co-adding (concept 6).** It fills a gap that the laser-search papers
   themselves point out, and gives named-planet limits in watts.

Concept 8 (common clock) ranks third on information per hour only because it costs almost nothing.
Its prior is low, so it is better offered as a starter side problem than seeded as a headline. GALEX
(7) and the DESI galaxy search (9) are the natural next round once the cheap ones have run.

## Dropped ideas: the limit would not be meaningful, or the idea is already covered

- **Stellar-engine acceleration in Gaia astrometry.** A Shkadov thruster gives the Sun at most
  a = L/(Mc) = 6.4e-13 m s^-2, so Delta-v of about 1e-4 m/s over Gaia DR4's 5.5 years. The
  Hipparcos-Gaia proper-motion anomaly reaches about 1 m/s only at 10 pc. That is four orders of
  magnitude short, and seed problems on stellar engines already exist.
- **Artificial gravitational waves in LIGO O4 open data.** Detectable strain needs compact objects of
  stellar mass. A near-field gravity-gradient transient would need about 1e8 kg passing within
  300 km at 0.1c. No meaningful technosignature limit.
- **Reactor antineutrinos from planetary civilisations.** KamLAND sees about one event per day from
  reactors 180 km away. At 1 pc the flux drops by 3e22. Impossible.
- **Laser lines in SPHEREx stellar spectra.** At R of about 40-130 the search is continuum-limited.
  A line must exceed about 1% of a channel's continuum, about 1e23 W for a Sun-like star. Not
  interesting.
- **SPHEREx spectra of minor bodies for spacecraft materials.** Only km-scale bodies get usable
  spectra. The Solar System Object catalogue is not public yet (timeline promised at EPSC 2026). The
  idea overlaps round-1 Gaia DR3 asteroid spectra and the round-2 NEOWISE thermal problem. Revisit
  when the catalogue is released.
- **Re-testing the Borra-Trottier periodic spectral modulations in DESI or LAMOST.** Breakthrough
  Listen's APF follow-up found nothing ([arXiv:1812.02258](https://arxiv.org/abs/1812.02258)), and the
  signal is explained by non-random line spacing ([arXiv:1901.00523](https://arxiv.org/abs/1901.00523)).
  Little information left.
- **Artificial planetary migration (period drift).** Moving a planet outward to offset stellar
  brightening needs da/dt/a of about 1e-10 per year. Over 15 years of transit timing that drifts by
  less than 1 s. Undetectable.
- **"Magic frequency" lines in public HI survey cubes (HI4PI, GASKAP).** Survey pipelines flag
  narrow spikes as interference, so the selection function cannot be recovered from public cubes. The
  round-2 SPLASH problem already covers the cube approach. If its pipeline allows, add HI there.
- **Hard X-ray or X-ray pulses from old, quiet stars.** A Sun-like corona (L_X of about 1e20 W) masks
  any beacon at eROSITA depth. Hippke & Forgan already searched archival X-ray spectra for narrowband
  lines (as summarised in the 2026 review [arXiv:2605.21093](https://arxiv.org/abs/2605.21093)).
- **Antimatter or nuclear-pulse propulsion in Fermi data.** The limit, about 1e21 W isotropic at
  10 pc, is far above any plausible drive. Harris did the CGRO-era version.
- **Simultaneous TESS x ZTF flash coincidences.** Only flashes of about 30% of the star's flux in
  30 s would be seen by both. Not interesting.
- **GW170817 as a SETI-ellipsoid anchor.** Worth doing, but it is one more anchor for the round-1
  multi-event ellipsoid problem, not a new concept. Recommend adding it there.
- **Vanishing stars and dark companions.** Out of scope here.

## Data entries to add to `seed/datasets.yaml`

These concepts need four datasets that the cookbook does not yet list:
- IceCube 10-year point-source events (HEASARC or Dataverse);
- the ESO Science Archive (Phase 3 HARPS and ESPRESSO spectra, TAP at archive.eso.org);
- JWST at MAST (x1dints and s3d products);
- GALEX photon-level raw6 files with gPhoton2.

Each needs the usual probe-and-verify step before a problem is seeded.
