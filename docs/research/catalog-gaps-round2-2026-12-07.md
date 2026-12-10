# Overlooked technosignature searches, round 2 (2026-12-07)

Round 1 (`catalog-gaps-2026-12-07.md`, ids `cg-*`) covered the main astrometric, spectroscopic, time-domain,
high-energy and radio catalogues. Round 2 (ids `cg2-*`, files `seed/catalog_gaps_r2_*.yaml`) fills the datasets that
had no open question, or very few. Each problem states the access route, shard size, total volume and CPU time on
one laptop, and its first deliverable measures a test shard. The CPU figures are the drafters' estimates.

The volunteer's client reports free disk and memory with each request (`python openseti.py machine`), and the desk
offers only shards that fit. The Data page (`/data`) lists every dataset's open questions and the datasets that
still have none.

| Problem | Data | Signature | Total | CPU-h | Speed |
|---|---|---|---|---|---|
| `cg2-gaia-dr4-rvs-epoch-transient-lines` | Gaia DR4 per-transit RVS | laser lines present in one or a few transits | ~10 GB | <10 | fast |
| `cg2-apogee-lamost-persistent-rv-steps` | APOGEE DR17, SDSS-V DR19, LAMOST MRS | persistent radial-velocity steps no orbit explains | <15 GB | <40 | fast |
| `cg2-skymapper-dr4-single-filter-flashes` | SkyMapper DR4 | one filter bright within a minutes-long uvgriz sequence | <10 GB | <10 | fast |
| `cg2-panstarrs-dr2-intranight-single-exposure-flashes` | Pan-STARRS1 DR2 detections | single-exposure flashes on quiet stars; geostationary glint test | <15 GB | <15 | fast |
| `cg2-kepler-transit-synchronised-flashes` | Kepler KOIs, TESScut | brief brightenings at mid-transit and quadrature | <130 GB | <20 | fast |
| `cg2-euclid-nisp-stellar-laser-lines` | Euclid Q1 NISP spectra | unresolved 1.2-1.9 um emission lines in stars | <90 GB | <20 | fast |
| `cg2-erass1-band-confined-xray-sources` | eRASS1, 2RXS | X-ray counts confined to one band | ~1 GB | <15 | fast |
| `cg2-csc-extragalactic-xrb-occultation-census` | Chandra Source Catalog 2.2 | sharp achromatic occultations of X-ray binaries within 15 Mpc | 10-30 GB | ~30 | fast |
| `cg2-radio-band-confined-persistent-sources` | TGSS, LoTSS, SUMSS, RACS, NVSS, FIRST, VLASS | compact sources seen at one frequency only | 6-8 GB | <10 | fast |
| `cg2-radio-comoving-offset-emitters` | FIRST/NVSS, VLASS, RACS, Gaia DR3 | radio emitters offset from, and co-moving with, nearby stars | <5 GB | <5 | fast |
| `cg2-fermi-lat-photon-multiplets-nearby-stars` | Fermi-LAT photon files | untriggered GeV photon clusters at stars within 25 pc | ~115 GB | ~30 | fast |
| `cg2-vast-extragalactic-dr1-on-off-plateaus` | VAST Extragalactic DR1 | two-level on/off radio light curves | <3 GB | <5 | fast |
| `cg2-mpc-itf-geocentric-tracklet-linking` | MPC isolated tracklets | tracklets linking into Earth-Moon-bound orbits | ~0.7 GB | <50 | fast |
| `cg2-mpc-neo-impulsive-orbit-breaks` | MPC, JPL SBDB | one impulsive velocity change between apparitions | 1-4 GB | 20-35 | fast |
| `cg2-lroc-nac-temporal-pair-nonimpact-changes` | LROC NAC pairs | appearances, disappearances or moves with no impact signature | ~1.1 TB | ~250 | medium |
| `cg2-jwst-tso-integration-ir-laser-lines` | JWST NIRSpec/NIRISS time series | unresolved 1-5 um lines per integration | 1.0-1.5 TB | 50-100 | medium |
| `cg2-jwst-miri-mrs-co2-co-laser-combs` | JWST MIRI MRS | CO2 and CO laser combs | <20 GB | <5 | fast |
| `cg2-alerce-periodic-top-hat-brightenings` | ALeRCE ZTF classifier | periodic flat-topped brightenings | <40 GB | <30 | fast |
| `cg2-exoarchive-resonant-chain-integer-sequences` | NASA Exoplanet Archive | period ratios matching integer sequences | <0.1 GB | <5 | fast |
| `cg2-vizier-rv-line-of-sight-thrust` | Geneva-Copenhagen, Nidever RVs, Gaia | secular line-of-sight acceleration | <0.5 GB | ~2 | fast |

New cookbook entries: SkyMapper DR4 and Euclid Q1 (examples run on 2026-12-07).

## Left out

Rubin DP1 (data-rights holders only), ASKAP CRACO (no public release), MIGHTEE/MeerKLASS (too small or no public
catalogue route), Fermi GBM alone (localisations too coarse; used as a veto), VVV/VVVX (single band, searches already
posed for optical surveys), K2 (already in the Earth Transit Zone problems), GWOSC (laptop searches repeat the LVK
collaboration's own or need tens of TB).

## Weak points to check first

- CASDA and the CSIRO portal (RACS, VAST) did not connect from the drafting network.
- Several sample sizes are estimates: Chandra per-observation detections, Euclid Q1 stars with spectra, ALeRCE
  periodic objects, multi-apparition NEAs, the ITF size, and the JWST time-series volume.
- The LAMOST DR12 multi-epoch structure is assumed from DR10 documentation; the SDSS-V APOGEE visit columns were not seen.
