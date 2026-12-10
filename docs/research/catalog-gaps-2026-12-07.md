# Overlooked technosignature searches in major star catalogues (2026-12-07)

Five research passes, one per catalogue group, checked which technosignature searches had already been run
on each major catalogue (literature and OpenSETI's own problems) and wrote the missing ones as problems in
`seed/catalog_gaps_*.yaml` (ids `cg-*`). Every problem states its prior searches, data and access route,
shard size, total volume and CPU time on one 2024 laptop (8 cores, 16 GB RAM, 100 Mbit/s), a pre-registrable
test, false positives and the evidence ladder. Nothing is ever called artificial.

Speed tags: **fast** = whole search under ~50 CPU-hours and ~200 GB; **medium** = under ~1000 CPU-hours and
~5 TB; **slow** = more. Fast searches get a higher search priority, so the desk hands them out first; the
problems page can filter to them (Focus: Fast on one laptop).

CPU figures are the drafters' estimates, not benchmarks; each problem's first deliverable measures a test shard.

## Ranked by speed and feasibility

| # | Problem | Catalogue | Signature | Shard | Total | CPU-h | Speed |
|---|---|---|---|---|---|---|---|
| 1 | `cg-atnf-intrinsic-spinup-census` | ATNF pulsars + Gaia DR3 | isolated pulsars that spin up after Shklovskii and Galactic corrections | whole catalogue, <10 MB | <50 MB | <1 | fast |
| 2 | `cg-fermi-4fgl-unassociated-nearby-star-annihilation-limits` | Fermi 4FGL-DR4 + Gaia DR3 | unassociated gamma sources on nearby stars; annihilation spectra; per-star limits | whole search, ~0.1 GB | ~0.1 GB | <1 | fast |
| 3 | `cg-apogee-galah-abundance-concordance-outliers` | APOGEE DR17 x GALAH DR4 | element or fission-product pollution confirmed by two independent surveys | one shard, 2.55 GB | 2.55 GB | <1 | fast |
| 4 | `cg-rave-dr6-laser-lines-fibre-coincidence` | RAVE DR6 | narrow laser lines, vetted against other fibres in the field | one month, ~90 MB | 10.4 GB | <1 | fast |
| 5 | `cg-chime-cat2-repeater-intratransit-commensurability` | CHIME/FRB Catalog 2 | burst gaps at integer multiples of a common period within a transit | whole catalogue, 4 MB | 4 MB | <5 | fast |
| 6 | `cg-stokesv-coherent-unexpected-hosts` | V-LoTSS, RACS-low V, VAST V + Gaia | coherent circular polarisation at quiet AFGK dwarfs and white dwarfs | HEALPix L2 pixel, ~7 MB | <2 GB | <5 | fast |
| 7 | `cg-gleam-subband-spectral-spikes` | GLEAM EGC + GLEAM-X DR2 | one 7.68 MHz sub-band bright, neighbours normal | one catalogue, 0.3-0.85 GB | ~1.25 GB | ~3 | fast |
| 8 | `cg-kepler-tess-transit-sequence-structure` | Kepler TTV catalogue, TESS timings | coded timing, depth or skip patterns in transit sequences | whole catalogue, ~30 MB | <1 GB | <10 | fast |
| 9 | `cg-gaia-dr4-vim-offset-variable-light` | Gaia DR4 VIM solutions | variable light displaced from a star with no detectable companion | whole set, ~0.25 GB | <25 GB | <10 | fast |
| 10 | `cg-hgca-stellar-thrust-25yr-baseline` | Hipparcos-Gaia accelerations + Gaia DR4 | acceleration no allowed companion explains, constant over 25 yr | 5,000 stars, ~5 MB | <1 GB | <10 | fast |
| 11 | `cg-gaia-dr4-light-without-mass-orbits` | Gaia DR4 orbits + RV statistics | light centre moves more than the star's RVs allow | one sky region, 30-60 MB | ~4 GB | <10 | fast |
| 12 | `cg-xmm-nearby-star-nonflare-xray-transients` | XMM 5XMM-DR15 + CSC 2.2 | non-flare X-ray brightenings and strict periodicities of nearby stars | 100 observations, <0.1 GB | ~45 GB | <25 | fast |
| 13 | `cg-eso-technetium-promethium-dwarfs` | ESO HARPS + FEROS | Tc and Pm lines in FGK dwarfs | 400 stars, 1.2-2.2 GB | <=127 GB | ~20 | fast |
| 14 | `cg-apogee-dr17-linelist-stacking-salting` | APOGEE DR17 | stacked residual absorption at every species' lines | one field, 0.1-0.2 GB | 182 GB | ~20 | fast |
| 15 | `cg-gaia-dr4-jerk-free-accelerations` | Gaia DR4 accelerations | accelerations with zero jerk (thrust, not orbit); population limit | injection replicas | ~1.3 GB | 20-30 | fast |
| 16 | `cg-mgps-plane-spectral-spikes` | MeerKAT MGPS-1.3 cubes | compact single-plane spikes, 908-1656 MHz, Galactic plane | one cube, 2.5 GB | 142 GB | 25-30 | fast |
| 17 | `cg-koi-toi-transit-shape-census` | Kepler KOIs + TESS TOIs | non-Keplerian and asymmetric transit shapes, including rejected false positives | 100 stars, ~0.8 GB | ~130 GB | ~45 | fast |
| 18 | `cg-desi-dr1-residual-spectral-comb` | DESI DR1 MWS | frequency comb in model residuals | one HEALPix group, 0.6-1.5 GB | ~610 GB | ~35 | medium |
| 19 | `cg-tess-20s-subminute-flashes` | TESS 20-s light curves | 20-60 s non-flare optical flashes | 150 files, ~1.7 GB | ~1.85 TB | ~25 | medium |
| 20 | `cg-asassn-brightness-steps` | ASAS-SN Sky Patrol v2 + ZTF | abrupt persistent brightness steps (1-50%) | HEALPix L5 pixel, ~100 MB | ~1.1 TB (est.) | 15-30 | medium |
| 21 | `cg-gaia-xp-sampled-unresolved-line-census` | Gaia DR3 XP sampled spectra | unresolved emission bumps 330-1050 nm; EIRP limits per star | 10 files, ~340 MB | 114 GB | ~85 | medium |
| 22 | `cg-eso-feros-uves-laser-lines` | ESO FEROS + UVES | laser lines, with a raw 2-D slit/fibre test | instrument-month, ~1.2 GB | 688 GB | ~115 | medium |
| 23 | `cg-ztf-common-night-coincidences` | ZTF DR24 + ASAS-SN | unrelated stars deviating on the same night | field-CCD, ~170 MB | ~620 GB (stage 1) | 100-170 | medium |
| 24 | `cg-swift-grb-field-paraboloid-uvot` | Swift UVOT/XRT | field stars signalling at their predicted delay after a GRB | one burst, ~150 MB | ~250 GB | ~140 | medium |
| 25 | `cg-xmm-xrb-achromatic-occultations-and-lens-flashes` | XMM X-ray binaries | sharp energy-independent occultations and lens-like flashes | one observation, <=0.3 GB | 150-300 GB | ~170 | medium |
| 26 | `cg-galex-gphoton2-subminute-nonflare-uv-pulses` | GALEX gPhoton2 | 1-120 s non-flare UV pulses from stars within 25 pc | one eclipse, ~0.24 GB | ~1 TB | ~330 | medium |
| 27 | `cg-tess-ffi-occulter-trains` | TESS-SPOC FFI, sectors 56-86 | occulter trains and non-Keplerian single dips | 1/8 CCD, ~1.4 GB | ~5.6 TB | ~400 | slow |

## Considered and left out

- Already in OpenSETI: laser searches in APOGEE, Gaia RVS, DESI, LAMOST, white dwarfs; HARPS spikes; Borra's SDSS stars; GALAH Nd/Pr and Przybylski's star; Gaia epoch-photometry dips and flashes; SETI ellipsoid with Gaia, ZTF and TESS; achromatic dips (ZTF, Gaia DR4); IceCube stacked neutrinos; per-star radio continuum limits; FRB dispersion-law test; untouched radio bands.
- Done by others: Keck HIRES laser lines; X-ray spectral lines (Hippke & Forgan 2017); VLASS on 210,191 nearby stars (arXiv:2611.31943); radio-star proper-motion searches (arXiv:2306.08059); Gaia DR3 stellar-engine accelerations (arXiv:2608.16060); 0.01c hypervelocity stars.
- No public route or too weak for the cost: OGLE (no bulk epoch photometry), Evryscope (no bulk release), INTEGRAL line searches, GWOSC, NEOWISE single-exposure flashes, multi-survey position jumps of faint movers.
- Out of OpenSETI scope by policy: infrared-excess and waste-heat candidate lists.

## Weak points to check first

- APOGEE x GALAH overlap size and the FGK-dwarf count for the technetium search are unmeasured.
- ASAS-SN total volume is an estimate; CASDA (RACS/VAST Stokes V) and the ATNF site could not be reached from the drafting network.
- Gaia DataLink returned HTTP 503 on 2026-12-06/07; the DR4 problems give bulk-file fallbacks.
- The RAVE laser-power example and per-tile MGPS CPU times are illustrative.
