# Where agent-run searches should go next: December 2026 to mid 2028

Written 2026-12-07 for the OpenSETI roadmap. It covers public data only.

## How to read this document

- **Sources.** Every factual claim has a source URL. "Checked 2026-12-07" means someone read that page, or probed that endpoint, on that date. The checks were done by the author or by research sub-agents working from the URLs given.
- **Labels.**
  - **UNVERIFIED** means no official page confirmed the claim.
  - **Planned** means a future date from the latest official statement found.
  - **Estimate** means a number this document worked out itself. The inputs are shown so they can be checked.
- **Scope.**
  - There is no UFO or UAP content.
  - Infrared-excess catalogue searches for Dyson spheres belong to a separate project. They appear here only as context. No opportunity below proposes one.
- **Duplicate check.** Each opportunity was compared with the problem titles in `seed/*.yaml`, as of 2026-12-07. Problem ids are written in `code`.

---

## 0. Summary

1. **Gaia DR4 was published on 2 Dec 2026.**
   - It includes all-sky per-transit and per-CCD epoch photometry, epoch astrometry, and epoch BP/RP (XP) and RVS spectra.
   - This is the largest new time-domain parameter space in this window.
   - Three Gaia DR4 searches are already registered as problems (flashes, grey dips, selection function). They should run first.
   - The new problem worth adding is a search for transient laser lines in the RVS *epoch* spectra.
2. **The Breakthrough Listen (BL) archive still has an unsearched drift-rate range.**
   - The mid-resolution product (2.86 kHz, 1.07 s) has no smearing up to about 2,700 Hz/s.
   - That covers the 200 nHz maximum drift recommended by Sheikh et al. (2019) at every band up to X band.
   - Measured on 2026-12-07, a 0002 file is 50 to 100 times smaller than a 0000 file (0.6 to 1.1 GB against 34 to 69 GB). That makes this search workstation-scale, not petabyte-scale.
3. **Ground-based spectroscopic archives have grown.** LAMOST DR12 (public since 11 Sep 2026), SDSS DR19 and DR20 (Milky Way Mapper APOGEE and BOSS), and DESI DR1 (DR2 planned for early 2027) together hold more than 30 million spectra that have not been searched for laser lines. Three of these searches already exist as problems.
4. **Radio continuum surveys now span several epochs.** VLASS Epoch 4.1 quick-look data are complete (May 2026), LoTSS-DR3 covers 88% of the northern sky (Feb 2026), and RACS-high and VAST extragalactic DR1 are released. Together they allow the first multi-epoch, multi-frequency variability limits on broadband emission from nearby stars.
5. **Rubin (LSST) started its survey around 29 Jun 2026.**
   - Only the alerts are world-public without an account. The Prompt Products Database (PPDB, released 30 Nov 2026) is public in content but is queried on the Rubin Science Platform, which needs data rights.
   - Agent searches therefore have to run as broker filters.
   - DR1 is expected Jul to Nov 2028, which is after this window.
6. **Access risks to plan for.**
   - The TLS certificate of seti.berkeley.edu expired on 2026-12-06. The plain-HTTP API still works.
   - The BL open archive appears to hold mostly data from 2016 to early 2020.
   - Data from BLUSE (MeerKAT), COSMIC (VLA) and FAST SETI are not public.

---

## 1. Data releases, late 2026 to mid 2028

### 1a. Optical, infrared and spectroscopic

| Dataset | Status and date | What it opens for technosignature searches | Access | Licence or rights | Source (checked 2026-12-07) |
|---|---|---|---|---|---|
| **Gaia DR4** | **Released 2 Dec 2026.** The archive reopened at 12:00 CET. | <ul><li>66 months of data; about 2.79 billion processed sources, of which 2.0 billion are in `gaia_source`; total about 400 TB.</li><li>Epoch products: astrometry (62 TB); per-transit photometry (121.8 billion rows, 7.2 TB); per-CCD photometry (23 TB); BP/RP epoch spectra (119 TB); RVS epoch spectra (6.9 billion rows, 49 TB); RVS mean spectra (1.8 TB).</li><li>Tables `vari_summary` (403 million rows) and `gaia_exoplanet_candidates`.</li></ul> | <ul><li>TAP: `https://gea.esac.esa.int/tap-server/tap`</li><li>DataLink for epoch products. Anonymous calls are limited to about 50 sources each, and 5 concurrent jobs.</li><li>Bulk: `cdn.gea.esac.esa.int/Gaia/gdr4/`. Per-CCD, epoch astrometry, RVS and XP epoch spectra are in bulk only as a bright "golden sample" (G < 16 or G_RVS < 14).</li></ul> | CC BY-NC 3.0 IGO (non-commercial) | https://www.cosmos.esa.int/web/gaia/news-2026 ; https://www.cosmos.esa.int/en/web/gaia/dr4 ; https://www.cosmos.esa.int/web/gaia-users/license ; also `seed/datasets.yaml` entry `gaia-dr4`, probed 2026-12-06 |
| Gaia DR5 | Planned "not before the end of 2030" | All 10.5 years of data. Observations ended 15 Jan 2025. | n/a | n/a | https://www.cosmos.esa.int/en/web/gaia/release |
| **Rubin Observatory / LSST** | <ul><li>Data Preview 1 (DP1): 7 fields of about 1 deg² each, about 3.5 TB.</li><li>Early DP2: 27 Jul 2026.</li><li>Complete DP2: target 15 Dec 2026.</li><li>Alerts streaming since Feb 2026.</li><li>PPDB released 30 Nov 2026.</li><li>Prompt images: target Jan to Mar 2027.</li><li>**DR1: expected Jul to Nov 2028.**</li><li>Survey start about 29 to 30 Jun 2026.</li></ul> | <ul><li>Up to 7 million alerts and about 10 TB per night (DOE).</li><li>A world-public alert stream and PPDB.</li><li>Solar-system detections reported to the Minor Planet Center.</li></ul> | <ul><li>Brokers with the full stream: ALeRCE, AMPEL, ANTARES, Babamul, Fink, Lasair, Pitt-Google.</li><li>Individuals cannot take the raw stream.</li><li>PPDB via TAP on the Rubin Science Platform.</li></ul> | <ul><li>Alerts, PPDB and MPC data are world-public.</li><li>DP1 and DP2 are restricted to holders of Rubin data rights for 2 years after release.</li></ul> | https://rubinobservatory.org/for-scientists/resources/early-science (page updated 30 Nov 2026) ; https://rubinobservatory.org/for-scientists/data-products/alerts-and-brokers ; https://rubinobservatory.org/for-scientists/data-products/recent-data-releases ; https://www.energy.gov/science/articles/action-nsf-doe-vera-c-rubin-observatory-begins-capturing-greatest-cosmic-movie ; survey start date from https://www.eurekalert.org/news-releases/1134221 (secondary source) |
| **SPHEREx** | <ul><li>Launched Mar 2025.</li><li>Weekly Quick Releases; QR3 since Sep 2026.</li><li>**Reprocessed images and 102-channel all-sky cube: Nov 2026.**</li><li>Second-year images and cube: Dec 2027.</li><li>High Reliability Source Catalog with time-resolved spectra: Aug 2027 and Jan 2028.</li></ul> | 0.75 to 5.0 µm spectrophotometry at R = 35 to 128 for the whole sky. For technosignatures it is mainly a waste-heat tool, which the separate Dyson project covers. Its time-resolved spectra (2027 to 2028) are a later option. | IRSA: ObsCore `spherex.obscore`, SIA, and S3 bucket `s3://nasa-irsa-spherex/` | data_rights = public. Cite DOIs 10.26131/IRSA678 and 10.26131/IRSA679. | https://spherex.caltech.edu/page/data-products ; https://irsa.ipac.caltech.edu/data/SPHEREx/docs/overview_dr1.html ; https://irsa.ipac.caltech.edu/data/SPHEREx/docs/overview_qr.html |
| Euclid | <ul><li>Q1: 19 Mar 2025, 63 deg².</li><li>**DR1-Foundation: 12 Nov 2026.** About 1,975 deg² Wide plus 77 deg² Deep; spectra for more than 160 million sources; about 1.7 PB.</li><li>Full DR1 (shear and Level-3 products): planned around Jun 2027.</li></ul> | Space-based imaging at 1,900 deg² scale plus NISP slitless near-IR spectra | Euclid Science Archive; IRSA mirror (access details UNVERIFIED) | not checked | https://www.cosmos.esa.int/web/euclid/euclid-dr1 ; https://arxiv.org/abs/2611.16510 ; https://www.cosmos.esa.int/web/euclid/dr1-timeline ; https://arxiv.org/abs/2503.15302 |
| Roman Space Telescope | <ul><li>**Launched 30 Aug 2026.**</li><li>Final commissioning phase began 22 Oct 2026.</li><li>First science images expected by early 2027.</li><li>Start of science operations: UNVERIFIED.</li></ul> | <ul><li>No proprietary period.</li><li>The Galactic Bulge Time Domain Survey: about 15 months in total over 5 years, at 12.1-minute cadence in F146.</li></ul> | STScI (MAST); IPAC for the bulge survey | public, no proprietary period | https://science.nasa.gov/blogs/roman/2026/08/30/nasas-roman-space-telescope-launches/ ; https://science.nasa.gov/blogs/roman/2026/10/22/nasas-roman-space-telescope-enters-final-commissioning-phase/ ; https://arxiv.org/html/2505.10574v2 ; https://roman.gsfc.nasa.gov/science/Galactic_Bulge_Time_Domain_Survey.html |
| TESS | <ul><li>Third extended mission (EM3) planned Sep 2025 to Sep 2028.</li><li>200-s full-frame images (FFIs) proposed.</li><li>Sector 110 began 31 Oct 2026.</li><li>The final EM3 plan and the latest MAST sector were not confirmed.</li></ul> | Continuous all-sky light curves, which give long baselines for Ellipsoid and transit-anomaly work | MAST, no proprietary period | public | https://heasarc.gsfc.nasa.gov/docs/tess/docs/Guide-to-TESS-for-EM-planning.pdf ; https://tess.mit.edu/observations/ |
| ZTF | <ul><li>**DR24: 22 Jan 2026**, covering data to 22 Oct 2025.</li><li>No DR25 announcement and no end-of-operations date found.</li></ul> | g, r and i light curves since 2018 for about 1 billion objects | IRSA TAP and light-curve API; HATS/Parquet on AWS at `s3://ipac-irsa-ztf/` | no licence stated; acknowledge ZTF | https://irsa.ipac.caltech.edu/Missions/ztf.html ; https://registry.opendata.aws/ztf/ |
| DESI | <ul><li>DR1: 19 Mar 2025, 18.7 million spectra.</li><li>**DR2: "by early 2027" (planned).**</li></ul> | Fibre spectra from 360 to 980 nm for millions of stars and galaxies | https://data.desi.lbl.gov | DR1 under CC BY 4.0 | https://data.desi.lbl.gov/doc/releases/ ; https://arxiv.org/pdf/2505.17230 |
| LAMOST | <ul><li>**DR12 v2.0 world-public since 11 Sep 2026.**</li><li>DR13 and DR14 are internal only.</li></ul> | DR12 v1.0 has 15.5 million medium-resolution (R ≈ 7,500) spectra, of which 12.1 million are time-domain | https://www.lamost.org ; https://nadc.china-vo.org | Spectra become public 18 months after each observing year | https://www.lamost.org/lmusers/ ; https://lamost.org/policies/data_policy.html ; https://nadc.china-vo.org/res/r103097?lang=en |
| SDSS-V | <ul><li>DR19: 10 Jul 2025, about 1.2 million APOGEE and 0.8 million BOSS Milky Way Mapper spectra.</li><li>**DR20: 30 Jul 2026**, more than 3 million spectra.</li><li>DR21 planned for 2027.</li></ul> | APOGEE H-band (telecom C-band lies inside it) and BOSS optical spectra | https://dr20.sdss.org/sas | public | https://www.sdss.org/data-releases ; https://www.sdss.org/sdss-launches-dr-twenty/ ; https://arxiv.org/abs/2607.26149 |
| GALAH DR4 | 1 Oct 2024: 917,588 stars, 1,085,520 spectra | High-resolution abundances (used by `r2-art-galah-fission-product-pollution`) | https://galah-survey.org/dr4/overview | public | https://arxiv.org/abs/2409.19858 |
| 4MOST / WEAVE | <ul><li>4MOST first light 18 Oct 2025; 5-year survey began about Nov 2026 (UNVERIFIED).</li><li>No public release schedule for either survey.</li></ul> | Future source of tens of millions of spectra; probably no public data before mid 2028 | n/a | n/a | https://www.4most.eu/ ; https://www.sussex.ac.uk/broadcast/read/71776 ; https://arxiv.org/pdf/2212.03981 |
| WISE / NEOWISE | Final release 14 Nov 2024. Single exposures to 1 Aug 2024, 26.9 million image sets. | 10.5-year W1/W2 time series; source tables only, no new coadds | IRSA and AWS | public | https://irsa.ipac.caltech.edu/data/WISE/docs/release/NEOWISE/ |
| eROSITA-DE | <ul><li>DR1: 31 Jan 2024 (eRASS1 event lists, half the sky).</li><li>**DR2: 31 Jul 2026**, catalogue only, about 1.9 million point sources.</li><li>DR3 planned for H2 2028.</li></ul> | X-ray counterparts for vetting candidates; little direct technosignature space | https://erosita.mpe.mpg.de/dr2/ | acknowledgement required | https://erosita.mpe.mpg.de/dr1/ ; https://erosita.mpe.mpg.de/dr2/ ; https://erosita.mpe.mpg.de/erass/ |

### 1b. Radio and gravitational waves

| Dataset | Status and date | What is public | Access | Licence or rights | Source (checked 2026-12-07) |
|---|---|---|---|---|---|
| **Breakthrough Listen open data** | <ul><li>Data Release 1 (2019) was about 1 PB.</li><li>BL storage holds about 31 PB (Mar 2026).</li><li>The API lists 12,087 target names (measured 2026-12-07).</li><li>Six sampled targets span MJD 57386 to 58860 (Jan 2016 to Jan 2020). No newer data were found in that sample.</li></ul> | GBT and Parkes filterbank and HDF5 products, plus some GUPPI baseband. Products: **0000** = 2.79 Hz × 18.25 s; **0001** = 366 kHz × 349 µs; **0002** = 2.86 kHz × 1.07 s. | <ul><li>`http://seti.berkeley.edu/opendata/api/` (list-targets, query-files?target=). HTTPS fails: the certificate expired 2026-12-06.</li><li>Files are on `bldata.berkeley.edu` and `blpd*.ssl.berkeley.edu`.</li></ul> | no licence on the API; acknowledge BL | https://arxiv.org/abs/1906.07391 (archive paper) ; https://arxiv.org/abs/1906.07750 (product resolutions) ; https://arxiv.org/abs/2610.07482 (BL decade paper, storage figures) ; API probed 2026-12-07 |
| BL hit catalogues | <ul><li>Price et al. 2020 (1,327 stars): turboSETI `.dat` files, an events database and candidate plots, 4.3 GB on Zenodo.</li><li>Enriquez 2017 hit list: about 28.9 million hits.</li></ul> | Catalogue-tier input for recurrence, satellite and machine-learning work | https://zenodo.org/records/7600403 (HTTP 200 on 2026-12-07) ; https://seti.berkeley.edu/lband2017/downloads.html (behind the expired certificate) | Zenodo record CC BY 4.0 | as listed |
| BLUSE (MeerKAT commensal) | About 1.2 million pointings since 2022; UHF, L and S bands; about 1 Hz channels; 64 coherent beams | **Not public.** The data-availability statement says "on request". | n/a | n/a | https://arxiv.org/abs/2607.23651 |
| COSMIC (VLA commensal) | More than 950,000 pointings by Sep 2024 at 2 to 4 GHz, riding VLASS | **No public archive found.** The BL decade paper says hits and stamps "joined the public data stream", but no URL is given (UNVERIFIED). | n/a | n/a | https://arxiv.org/abs/2501.17997 ; https://science.nrao.edu/facilities/vla/observing/cosmic-seti |
| **LoTSS-DR3** (LOFAR) | Feb 2026 (A&A 707, A198) | <ul><li>88% of the northern sky at 120 to 168 MHz; 13,667,877 sources; median rms 92 µJy/beam.</li><li>Stokes I, Q, U and V images, plus calibrated uv data.</li><li>Raw data total 18.6 PB in the LOFAR Long Term Archive (LTA).</li></ul> | https://lofar-surveys.org/dr3_release.html ; https://vo.astron.nl | <ul><li>LOFAR ERIC policy allows non-commercial use only.</li><li>LTA downloads need registration.</li></ul> | https://arxiv.org/abs/2602.15949 ; https://www.lofar.eu/wp-content/uploads/2023/06/Data-policy_LOFAR-ERIC.pdf |
| LOFAR2.0 | LOFAR1 stopped 31 Aug 2024. Full LOFAR2.0 operations planned for "early 2027". | n/a | n/a | n/a | https://science.astron.nl/lofar-newsletter-february-2026/ |
| ASKAP: RACS, VAST, CRACO | <ul><li>RACS-high (1,655.5 MHz): 2.68 million sources, released.</li><li>VAST extragalactic DR1: Mar 2026 (117 variables).</li><li>VAST Galactic release: no date found.</li><li>CRACO is operational, but no public data were found.</li></ul> | Images, catalogues and RACS visibilities | <ul><li>CASDA: search is open, download needs a login.</li><li>CSIRO hosts were unreachable from one test machine (see `seed/datasets.yaml`).</li></ul> | Survey data have no proprietary period | https://arxiv.org/abs/2501.04978 ; https://arxiv.org/abs/2602.22739 ; https://arxiv.org/abs/2409.10316 ; https://www.atnf.csiro.au/resources/observing/data-policies/ |
| **VLASS** | <ul><li>Epochs 1.1 to 3.2 complete.</li><li>**Epoch 4.1 observed Aug 2025 to Feb 2026; quick-look imaging done 7 May 2026**, with a component catalogue.</li><li>Nine southern tiles have flux-scale problems.</li></ul> | Four epochs at 2 to 4 GHz over about 8 years | https://data.nrao.edu ; CADC ; CIRADA. The NRAO webcache has been down since Jul 2026. | public | https://science.nrao.edu/vlass |
| CHIME/FRB Catalog 2 | Published 14 Jan 2026 | <ul><li>4,539 bursts from 3,641 sources, including 83 repeaters, Jul 2018 to Sep 2023.</li><li>CSV of 4.1 MB.</li><li>A first baseband catalogue of 140 bursts exists. Whether the second is public is UNVERIFIED.</li></ul> | https://www.chime-frb.ca/catalog2 | cite the paper only | https://arxiv.org/abs/2601.09399 ; https://arxiv.org/abs/2311.00111 |
| FAST | Quarterly releases about 15 months after observation (DR25 on 1 May 2026) | **By request only**, 12-month proprietary period; no FAST SETI data release | email request to the data centre | n/a | https://fast.bao.ac.cn/cms/article/129 ; https://lssf.cas.cn/en/facilities/sa/fast/notice/ |
| MeerKAT (SARAO) | Open Time data proprietary for 12 months, then downloadable | Visibilities, which become public after the proprietary period | SARAO archive | n/a | https://skaafrica.atlassian.net/wiki/spaces/ESDKB/pages/1451589674 |
| MWA | Raw data proprietary for 18 months (access policy v1.3, Dec 2025) | Archived visibilities. The rules for voltage-capture (VCS) data are UNVERIFIED. | MWA ASVO | n/a | https://www.mwatelescope.org/wp-content/uploads/2025/12/MWA-DATA-ACCESS-POLICY-v1.3.pdf |
| SKA-Low / SKA-Mid | <ul><li>SKA-Low science-verification data planned about mid 2027, to be fully public (uncertain).</li><li>SKA-Mid science verification about 2031.</li></ul> | none yet | n/a | n/a | https://www.skao.int/en/647/timeline-science ; https://www.skao.int/sites/default/files/documents/SKA%20SWG%20Chairs%202025Oct%20Slides.pdf |
| DSA-2000 | First light planned 2027, surveys from 2028, no proprietary period (uncertain; construction funding not final) | none yet | n/a | n/a | https://www.ursi.org/proceedings/procAP25/papers/1971.pdf ; https://physicstoday.aip.org/news/a-radio-telescope-array-takes-shape-with-private-funds |
| LIGO-Virgo-KAGRA | <ul><li>O4 ended 18 Nov 2025.</li><li>O4a and **O4b (released 26 May 2026)** strain data are on GWOSC.</li><li>**O4c planned for 16 Dec 2026.**</li><li>O5 in late 2027 or 2028 (uncertain).</li></ul> | Strain at 4 and 16 kHz sampling | https://gwosc.org | CC BY 4.0 | https://gwosc.org/O4/O4b ; https://dcc.ligo.org/LIGO-M2300059/public |

---

## 2. State of the art, 2023 to 2026

All entries were checked 2026-12-07 on their arXiv abstract pages. "BL-open" means the input data are in the BL open archive.

### Radio, narrowband

| Paper | What it did | Data and code | Obvious follow-up |
|---|---|---|---|
| Ma et al. 2023, Nat. Astron. — https://arxiv.org/abs/2301.12670 | <ul><li>Autoencoder plus random forest on more than 480 h of GBT L-band data covering 820 stars.</li><li>Found 8 signals of interest; none re-detected.</li></ul> | BL-open. Code at https://github.com/PetchMa/ML_GBT_SETI (no licence). | Run the method across S, C and X bands and Parkes. |
| Painter et al. 2024/25 — https://arxiv.org/abs/2412.05786 | <ul><li>6,630 cadences of 2,623 stars at L, S, C and X bands, using a statistical filter.</li><li>Fewer than 1% of stars host a transmitter brighter than 0.3 Arecibo-radar equivalents.</li></ul> | BL-open | Extend to drift rates beyond about ±4 Hz/s (Opportunity 4). |
| Jacobson-Bell et al. 2025, AJ 169, 206 — https://arxiv.org/abs/2411.16556 | GLOBULAR: HDBSCAN clustering of turboSETI hits cut false-positive events by 99.3% in the 97-galaxy data. | BL-open | Apply to other bands and to Parkes. |
| Pardo et al. 2025, AJ — https://arxiv.org/abs/2505.03927 | <ul><li>About 10^11 GBT and Parkes spectrograms ranked by anomaly score.</li><li>About 20,000 inspected; "no candidate survived basic scrutiny".</li></ul> | BL-open | Benchmark the ranking methods on one shared injection set (overlaps `meth-cnn-detector-cadence-aware-benchmark`). |
| Choza et al. 2024, AJ 167, 10 — https://arxiv.org/abs/2312.03943 | 97 galaxies at 1 to 11 GHz, drift ±4 Hz/s, EIRP about 10^26 W | BL-open | Higher drift rates; pulsed signals |
| Brzycki et al. 2023 — https://arxiv.org/abs/2307.08793 ; 2024, AJ 168, 284 — https://doi.org/10.3847/1538-3881/ad7e18 | <ul><li>Scintillation as a test for a distant origin.</li><li>Galactic Centre search at C band (3.95 to 8 GHz): EIRP above 1.9×10^17 W excluded to 8.5 kpc.</li></ul> | BL-open; `blscint` on GitHub | Score every archival candidate for scintillation. |
| Margot et al. 2023, AJ 166, 206 — https://arxiv.org/abs/2308.02712 ; Margot 2026 — https://arxiv.org/abs/2605.05408 | <ul><li>Ten years of UCLA searches: more than 70,000 stars at 1.15 to 1.73 GHz, drift ±9 Hz/s.</li><li>About 10^8 candidates, all human-made.</li><li>Fewer than 6.3×10^-5 of stars within 20,000 light-years host a transmitter above 5×10^16 W.</li></ul> | GBT data; no public pipeline found | A public labelled RFI corpus |
| Tremblay et al. 2025 (COSMIC) — https://arxiv.org/abs/2501.17997 | About 1 million stars at 2 to 4 GHz, drift ±50 Hz/s, EIRP 10^11 to 10^16 W | not public | Per-star limits from Gaia DR4 distances |
| Czech et al. 2026 (BLUSE) — https://arxiv.org/abs/2607.23651 | System paper on the MeerKAT commensal survey, more than 1.2 million pointings | on request | No population limits published yet |
| Tusay et al. 2024, AJ 168, 283 — https://arxiv.org/abs/2409.08313 | ATA observations of TRAPPIST-1 timed to planet–planet occultations; EIRP 2.17 to 13.3 TW | NBeamAnalysis code public | Timing on geometry (Opportunity 15) |
| Sheikh et al. 2026 — https://arxiv.org/abs/2611.17376 | ATA anti-solar-point pilot survey at 1 to 2.4 GHz | ? | Earth-visibility prior (`thy-earth-visibility-target-prior`) |
| Barrett et al. 2025, PASA — https://arxiv.org/abs/2506.13459 | Parkes UWL observations of 27 TESS eclipsing planets, looking for signals that stop during eclipse; all RFI | BL-open | — |
| FAST: Song et al. 2025 — https://arxiv.org/abs/2509.06310 ; Li et al. 2026, AJ 171, 78 — https://arxiv.org/abs/2509.09654 | <ul><li>Multibeam coincidence searches.</li><li>TRAPPIST-1: EIRP_min 2.04×10^10 W.</li><li>Seven planet hosts: 3.98×10^8 W (narrowband); periodic signals limited to 1.8×10^10 W.</li></ul> | proprietary | — |
| Johnson et al. 2023 — https://arxiv.org/abs/2310.15704 | International LOFAR stations at 110 to 190 MHz, two-site coincidence; 1.6 million TESS and Gaia targets | ? | — |
| Tremblay & Tingay 2024 — https://arxiv.org/abs/2408.10372 | MWA: more than 1,300 galaxies in one field | MWA data public after 18 months | — |
| 3I/ATLAS searches, 2025–26: GBT https://arxiv.org/abs/2512.19763 ; ATA https://arxiv.org/abs/2512.18142 ; FAST https://arxiv.org/abs/2603.19023 ; review https://arxiv.org/abs/2508.16825 | Null results at 0.1 W (GBT) to milliwatt (FAST) scale | Parkes products at https://seti.berkeley.edu/atlas | Already covered by `rad-3i-atlas-ephemeris-matched-joint-search` |
| Méndez et al. 2024 — https://arxiv.org/abs/2408.08513 ; 2025 — https://arxiv.org/abs/2508.10657 | Hydrogen-maser-flare explanation for the Wow! signal; revised Wow! properties | — | Covered by `radio-wow-followup-recompute` |

### Time-domain optical, laser and other

| Paper | What it did | Follow-up |
|---|---|---|
| Nilipour et al. 2023, AJ 166, 79 — https://arxiv.org/abs/2308.00066 | <ul><li>SETI Ellipsoid applied to more than 10 million Gaia DR3 variables, using four historical supernovae.</li><li>Fewer than 0.01% of stars have crossing times inside the Gaia DR3 window.</li></ul> | Gaia DR4 doubles the window (`thy-seti-ellipsoid-gaia-dr4-schedule`). |
| Cabrales et al. 2024, AJ 167, 101 — https://arxiv.org/abs/2402.11037 | SN 1987A ellipsoid applied to 32 TESS targets; null | All TESS sectors plus ZTF DR24 |
| Seto 2024 — https://arxiv.org/abs/2404.00840 ; 2025 — https://arxiv.org/abs/2509.20718 ; 2026 — https://arxiv.org/abs/2604.06807 | <ul><li>Synchronised signalling keyed to the Galactic Centre and to gamma-ray bursts (GRBs).</li><li>First TESS test with GRB 221009A: 58 stars, null.</li></ul> | All bright anchors (Opportunity 10) |
| Acharyya et al. 2023 (VERITAS), AJ 166, 84 — https://arxiv.org/abs/2306.17680 | Nanosecond optical pulses: 136 targets plus 249 archival runs | Raw Cherenkov-array data are not public. |
| Tellis & Marcy 2023 — https://arxiv.org/abs/2301.01230 ; 2024 — https://arxiv.org/abs/2405.13246 | Galactic-plane imaging laser search (973 deg² plus a 6° swath); null | — |
| Lipman et al. 2023 — https://arxiv.org/abs/2301.06971 | Laser-line pipeline on the Automated Planet Finder: 1,983 spectra of 388 stars | <ul><li>The paper suggests APOGEE and Gaia as next targets.</li><li>No published Gaia RVS or LAMOST laser search was found.</li></ul> |
| Zuckerman et al. 2023 — https://arxiv.org/abs/2312.07903 | Transit-by-transit anomalies in 218 Kepler systems | Apply the method to TESS (Opportunity 12). |
| Sheikh et al. 2025, AJ 169 — https://arxiv.org/abs/2502.02614 | "Earth Detecting Earth": planetary radar is the most detectable human technosignature. | — |
| Fan, Wright & Lazio 2025, ApJL 990, L1 — https://arxiv.org/abs/2508.15425 | Deep Space Network uplink geometry: the duty cycle seen from the Earth Transit Zone is 20 times the ecliptic average. | Timing on conjunctions (Opportunity 15) |
| Schwieterman et al. 2024, ApJ 969, 20 — https://arxiv.org/abs/2405.11149 | Fluorinated technosignature gases are detectable with JWST in about 25 transits. | Covered by `plan-jwst-rocky-technogas-limits` |
| Solano et al. 2022 (VASCO, methods only) — https://arxiv.org/abs/2206.00907 ; critique — https://arxiv.org/abs/2507.15896 | Disappearing sources on POSS-I plates; the critique attributes most to plate defects. | Run a modern null with Gaia DR4 (Opportunity 11). |
| **Context only, Dyson IR excess:** Suazo et al. 2024 — https://arxiv.org/abs/2405.02927 ; Ren et al. 2024 — https://arxiv.org/abs/2405.14921 ; Contardo & Hogg 2024 — https://arxiv.org/abs/2403.18941 | Seven M-dwarf candidates; contamination by hot, dust-obscured background galaxies | Out of scope here (separate project) |
| Reviews: Vidal et al. 2026 — https://arxiv.org/abs/2605.21093 ; Croft 2026 (AI in SETI) — https://arxiv.org/abs/2610.04449 | Survey of the field; machine learning in BL and Rubin-era archive mining | — |

Note: arXiv:2610.41775, the PANOSETI "Dark100" first-light paper, is about gamma rays and dark matter. It has no optical-SETI limits. No refereed PANOSETI optical-pulse limits paper was found.

---

## 3. Reusable open-source tools

All rows were checked 2026-12-07 through the GitHub API (licence, last push, archived flag) and PyPI. "Maintained" means commits in 2025 or 2026.

| Tool | Repo | Licence | Status | Hardware | What it needs for public data |
|---|---|---|---|---|---|
| turboSETI (includes `find_event_pipeline`) | https://github.com/UCBerkeleySETI/turbo_seti | MIT | Dormant: last commit 2022-05; PyPI 2.3.2 | CPU (Numba); GPU optional | BL `.h5` or `.fil`. The reference narrowband search. |
| blimpy | https://github.com/UCBerkeleySETI/blimpy | BSD-3 | Maintained: 2.1.5 (2026-10); PyPI still 2.1.4 | CPU | Needs `hdf5plugin` for bitshuffle-compressed `.h5`. |
| setigen | https://github.com/bbrzycki/setigen | MIT | Maintained: push 2026-05; v2.7.0 | CPU | Signal injection for completeness tests |
| hyperseti | https://github.com/UCBerkeleySETI/hyperseti | MIT in pyproject, no LICENSE file | Maintained: 1.2.0 (2025-12); not on PyPI | **CUDA GPU (cupy)** | `.h5` or `.fil` |
| seticore | https://github.com/lacker/seticore (fork: COSMIC-SETI/seticore) | MIT | Dormant: 2023-08 (fork 2024-12) | **CUDA** | `.h5` in, `.dat` out; built with meson |
| BLISS | https://github.com/UCBerkeleySETI/bliss | BSD-3 | Maintained: 2026-03 | CPU or CUDA (CPU-only mode not verified) | Build from source; reads BL `.h5`. Used in FAST and ATA papers. |
| rawspec | https://github.com/UCBerkeleySETI/rawspec | none | Dormant: 2024-05 | **CUDA** | Only needed for GUPPI RAW voltages |
| blipss | https://github.com/UCBerkeleySETI/blipss | MIT | Maintained: 2026-11 | CPU | Periodic-signal search on BL data |
| blscint | https://github.com/bbrzycki/blscint | MIT | Maintained: 2026-05 | CPU | Scintillation scoring; needs NE2001 |
| NBeamAnalysis | https://github.com/SETIatHCRO/NBeamAnalysis | none | Dormant: 2024-12 | CPU | Multibeam vetting on turboSETI or BLISS hits |
| Ma et al. ML pipeline | https://github.com/PetchMa/ML_GBT_SETI | none | Dormant: 2023-01 | GPU for training | Research code; random-forest weights are not included. |
| PRESTO | https://github.com/scottransom/presto | GPL-2.0 | Maintained: v6.4.0 (2026-11) | CPU | Dedispersion, FFT and FFA periodicity search on `.fil` |
| riptide | https://github.com/v-morello/riptide | MIT | Maintained: 0.2.7 (2026-09) | CPU | FFA periodicity search |
| your / heimdall / FETCH | https://github.com/thepetabyteproject/your ; https://sourceforge.net/projects/heimdall-astro/ ; https://github.com/devanshkv/fetch | GPL-3.0 / not shown / GPL-3.0 | Maintained / dormant / maintained | heimdall needs **CUDA**; FETCH works best on a GPU | Dispersed-pulse search on BL 0001 products |
| sigpyproc | PyPI `sigpyproc` 2.0.0 (2026-10) | MIT | Maintained | CPU | Filterbank reading and dedispersion |
| SETI Ellipsoid code | https://github.com/anilipour/Gaia-DR3-Time-Domain-SETI ; https://github.com/jradavenport/SETI_Ellipsoid | MIT | Dormant | CPU | Gaia epoch photometry plus 3D positions |
| lightkurve, astroquery | https://github.com/lightkurve/lightkurve ; https://github.com/astropy/astroquery | MIT / BSD-3 | Maintained | CPU | TESS, Gaia, IRSA and MAST access |
| fink-client, alerce client | https://github.com/astrolabsoftware/fink-client ; https://github.com/alercebroker/alerce_client | Apache-2.0 / MIT | Maintained (2026-10 and 2026-11) | CPU | Rubin and ZTF alert filters |
| Sorcha | https://github.com/dirac-institute/sorcha | non-SPDX "Other" | Maintained (push 2026-12-06) | CPU | Rubin solar-system forward models |
| panoseti software | https://github.com/panoseti | main repo unlicensed; `pypff` MIT | Maintained | CPU | No public PANOSETI data found |

Gaps:
- No public code was found for the Painter et al. (2024) filter; `UCBerkeleySETI/pickles` (GPL-3.0) may be it (UNVERIFIED).
- No public code was found for the UCLA pipeline, FAST SETI, COSMIC hit processing or Project Hephaistos.
- The Kaggle 2021 "SETI Breakthrough Listen" data need a login and acceptance of the competition rules. That is a step for the user, not an agent. Size and licence are UNVERIFIED.

**Minimal CPU-only narrowband toolchain:** `blimpy` + `hdf5plugin` + `turbo-seti` (search and cadence filter), then `setigen` (completeness) and `blscint` or NBeamAnalysis-style scoring (vetting). A GPU is required only for rawspec (voltages), seticore, hyperseti and heimdall.

---

## 4. Compute reality

Measured sizes come from the BL API (2026-12-07) and the Gaia DR4 pages above. Throughput figures are estimates.

| Tier | Typical inputs, with measured sizes | Hardware | Examples |
|---|---|---|---|
| **Catalogue (laptop)** | <ul><li>CHIME/FRB Catalog 2: 4.1 MB.</li><li>Price 2020 hit tables: 4.3 GB.</li><li>Gaia DR4 TAP queries: MB to GB per query, but only 5 concurrent jobs.</li><li>ZTF object tables via TAP.</li><li>Broker filters on Rubin alerts, which run on the broker's own machines.</li></ul> | 8 to 16 GB RAM, under 100 GB disk, CPU-hours | Opportunities 7, 13, 15, 16, 20 |
| **Time-domain (workstation)** | <ul><li>Gaia DR4 per-transit epoch photometry bulk: **7.2 TB**.</li><li>Gaia golden-sample per-CCD and RVS-epoch subsets: subset size not checked; full products are 23 TB and 49 TB.</li><li>ZTF HATS light curves: tens of TB, best processed inside AWS.</li><li>LAMOST, SDSS and DESI spectra: hundreds of GB to a few TB (estimate).</li><li>BL **0002** mid-resolution files: **0.6 to 1.1 GB per 5-min scan**, measured on BORISOV and TIC154089169.</li></ul> | 16 to 64 cores, 64 to 256 GB RAM, 10 to 50 TB disk, days of CPU | Opportunities 1–6, 8–12, 18 |
| **Raw (GPU, TB-scale)** | <ul><li>BL **0000** fine-resolution spliced files: **34 to 69 GB per 5-min scan**.</li><li>A whole target with all products: 0.5 to 0.8 TB (TIC154089169: 538 GB in 36 files; LHS1140: 777 GB).</li><li>BORISOV, all products: 9.1 TB.</li><li>One Galactic Centre C-band field set: 10.5 TB.</li><li>LoTSS raw data: 18.6 PB.</li><li>Gaia XP epoch spectra: 119 TB.</li></ul> | CUDA GPU for hyperseti, seticore or heimdall; 100 TB+ storage; sustained network | Opportunities 14, 17 |

**Rules of thumb (estimates):**
- At a sustained 50 MB/s, 1 TB takes about 5.6 hours to download, and a 100-target BL fine-resolution reanalysis (50 to 80 TB) takes 12 to 19 days.
- Download time, not CPU time, usually limits BL work. Process each file as it arrives and delete it.
- Cost of a de-Doppler search scales with the number of drift trials. On the 0000 product the drift step is 2.79 Hz / 18.25 s ≈ 0.15 Hz/s. So ±4 Hz/s needs about 52 trials, and ±200 Hz/s needs about 2,600, about 50 times more work per file. This is why high-drift searches should use the 0002 product.
- Gaia DataLink allows about 50 sources per anonymous call. A million-source pull is therefore about 20,000 calls. Use the bulk golden sample wherever it is sufficient.

---

## 5. Ranked opportunities

**How the list is ranked.** Opportunities are ordered by four things:
1. How new the parameter space is, and how strong the case for doing it now is.
2. Whether the data are fully public now.
3. Compute cost.
4. Whether a null result is easy to interpret.

**How null limits are stated.**
- With N independent targets, no detection and completeness C, the 95% upper limit on the fraction of targets hosting the signal is 3/(N·C). This is the "rule of three".
- Example EIRP and luminosity numbers are this document's own arithmetic (estimates). They are there to show scale, not to replace injection-recovery tests.

**What "Dup" means.**
- **Dup** — the problem already exists in the seed; run it.
- **Partial** — it overlaps an existing problem; extend that problem rather than opening a new one.
- **New** — not in the seed.

### 1. Seconds-long optical flashes in Gaia DR4 per-CCD photometry

| | |
|---|---|
| **Hypothesis** | Some stars show brightenings lasting 4 to 40 s, seen in a run of consecutive CCDs within a single transit, that have no instrumental or astrophysical explanation. |
| **Data and access** | Gaia DR4 `EPOCH_PHOTOMETRY_CCD`: golden sample (G < 16) in bulk; the rest through DataLink. |
| **Tier** | Workstation |
| **A null result rules out** | Flashes above the injection-derived amplitude at a rate above 3/(N_star · N_transit · ~40 s). Example: 10^7 stars × about 80 transits × 40 s ≈ 8.9×10^6 star-hours, giving a limit below about 3×10^-7 flashes per star-hour (estimate). The window comes from 4.42 s per CCD (Gaia DR3 G_RVS paper, https://arxiv.org/abs/2206.05725, checked 2026-12-07) across nine astrometric-field (AF) CCDs. The figure of about 80 transits is an estimate, scaled from roughly 70 field-of-view transits in 5 years to 66 months. |
| **Compute** | Bulk download of a few TB; days of CPU time. |
| **Why now** | Released 2 Dec 2026; first all-sky per-CCD photometry. |
| **Duplicate status** | **Dup:** `r2-oir-gaia-dr4-ccd-subminute-flashes`. Run it together with `r2-meth-gaia-dr4-technosignature-selection-function`. |

### 2. Aperiodic grey dips in Gaia DR4 epoch photometry

| | |
|---|---|
| **Hypothesis** | Occulters larger than dust grains (artificial structures) produce achromatic dips in G, BP and RP together. |
| **Data and access** | Gaia DR4 per-transit epoch photometry (7.2 TB bulk). |
| **Tier** | Workstation |
| **A null result rules out** | A fraction of stars above 3/N_eff showing at least one grey dip deeper than d (for example 5%), with BP and RP depths equal within errors. With N_eff = 10^8 the limit is 3×10^-8 per 5.5 years (estimate). |
| **Compute** | 7.2 TB; about 10^3 to 10^4 CPU-hours (estimate). |
| **Why now** | DR3 epoch photometry covered about 10 million variables only; DR4 covers all sources. |
| **Duplicate status** | **Dup:** `r2-art-gaia-dr4-grey-dips`. |

### 3. Transient laser lines in Gaia DR4 RVS epoch spectra

| | |
|---|---|
| **Hypothesis** | An unresolved emission line present in one transit and absent in the others would average away in mean spectra. A search of the epoch spectra would catch it. |
| **Data and access** | `EPOCH_SPECTRUM_RVS`, 845 to 872 nm at R ≈ 11,500.<ul><li>Each transit records three spectra, one per CCD, 4.42 s each (https://arxiv.org/abs/2206.05725 ; https://arxiv.org/abs/1804.09372, checked 2026-12-07).</li><li>Signal-to-noise per sample is about 0.7 at G_RVS ≈ 14, so the search is only useful for G_RVS ≲ 12.</li><li>The golden sample (G_RVS < 14) is in bulk; the full product (49 TB) needs DataLink.</li></ul> |
| **Tier** | Workstation |
| **A null result rules out** | Pulses longer than one transit with EIRP above roughly 4π d² F_min. For G_RVS ≈ 12 and a line at 30% of the continuum in one resolution element, F_min ≈ 4×10^-18 W m^-2, so EIRP ≈ 5×10^20 W at 100 pc (estimate). The rate limit is 3/(N_star · N_epoch). |
| **Compute** | TB-scale; CPU only. |
| **Why now** | The first epoch RVS spectra, released 2 Dec 2026. |
| **Duplicate status** | **Partial:** extends `oir-gaia-rvs-laser-lines`, which covers DR3 mean spectra. Add it as an epoch-resolved part of that problem. |

### 4. High-drift narrowband search of the BL GBT archive using the mid-resolution product

| | |
|---|---|
| **Hypothesis** | Transmitters on fast-rotating or close-in planets drift by up to 200 nHz × ν (Sheikh et al. 2019, https://arxiv.org/abs/1910.01148). That is up to about 2,300 Hz/s at 11.6 GHz, beyond the ±4 to ±9 Hz/s of most BL searches. |
| **Data and access** | BL open archive, 0002 files at 2.86 kHz × 1.07 s. These do not smear below 2,860 / 1.07 ≈ 2,670 Hz/s. Available for some targets (BORISOV, TIC154089169) but not all (LHS1140 has only 0000 and 0001). |
| **Tier** | Workstation |
| **A null result rules out** | Narrowband transmitters with drift between 4 and 200 nHz·ν. The flux threshold is about √(2860/2.79) ≈ 32 times higher than for the 0000 product. Starting from Painter et al.'s 0.3 Arecibo-radar equivalents, that is about 10 Arecibo-radar equivalents per star (estimate). The fraction-of-stars limit is about 3/N; for N ≈ 2,600 stars that is about 1.2×10^-3. |
| **Compute** | About 6 GB per cadence. Thousands of cadences make 10 to 40 TB of downloads. turboSETI or BLISS on CPU. |
| **Why now** | The drift-rate gap is documented, and the product is small enough for agents. |
| **Duplicate status** | **Partial:** `radio-drift-rate-coverage` measures the gap and `radio-public-data-reanalysis-targets` prioritises targets. Neither runs the search. Add it as a new search problem. |

### 5. Transient laser lines in the LAMOST medium-resolution time-domain survey

| | |
|---|---|
| **Data and access** | LAMOST DR12 v2.0 (world-public since 11 Sep 2026): 12.1 million time-domain spectra at R ≈ 7,500. |
| **Tier** | Workstation |
| **A null result rules out** | Lines above the per-exposure flux limit in a fraction of stars above 3/N_star. |
| **Compute** | Hundreds of GB (estimate); CPU only. |
| **Why now** | DR12 has just become public. |
| **Duplicate status** | **Dup:** `r2-oir-lamost-mrs-timedomain-laser-lines`. |

### 6. Telecom-band laser lines in SDSS-V APOGEE spectra (DR19 and DR20)

| | |
|---|---|
| **Data and access** | Milky Way Mapper APOGEE spectra in DR19 and DR20 (about 1.2 million in DR19). The 1,530 to 1,565 nm telecom C-band falls inside the APOGEE H-band. Access at dr20.sdss.org/sas. |
| **Tier** | Workstation |
| **A null result rules out** | Continuous lasers at telecom wavelengths above the line-flux limit, as a fraction of stars. |
| **Compute** | About 1 TB (estimate). |
| **Why now** | DR20 (30 Jul 2026) expands well beyond DR17. |
| **Duplicate status** | **Dup:** `oseti-apogee-1550nm-laser-lines`. Update its dataset to DR19 and DR20. |

### 7. Live Rubin broker filters for Ellipsoid crossings and strictly periodic optical beacons

| | |
|---|---|
| **Hypothesis** | A star signals at its SETI Ellipsoid crossing time for bright recent transients, or emits flashes with a period stable to better than 10^-6. |
| **Data and access** | Rubin alerts via Fink, Lasair or ALeRCE filters (public), plus the PPDB (released 30 Nov 2026; queried on the Rubin Science Platform, needs data rights). Rubin images are not public. |
| **Tier** | Catalogue (the broker runs the filter). |
| **A null result rules out** | The fraction of ellipsoid-crossing stars that brighten above the alert threshold (5σ difference image) during their crossing window, at a rate above 3/N_crossings. |
| **Compute** | Precompute ellipsoid timing for about 10^5 to 10^6 stars; then negligible. |
| **Why now** | Rubin alerts are in production at up to 7 million per night. |
| **Duplicate status** | **Partial:** `oseti-rubin-technosignature-selection-function` (selection function only) and `oir-seti-ellipsoid-multi-event-ztf`. Add it as a live-filter problem. |

### 8. Multi-epoch broadband radio variability at nearby stars

| | |
|---|---|
| **Hypothesis** | Intermittent broadband emitters appear in one epoch only. |
| **Data and access** | VLASS epochs 1.1 to 4.1 at 2 to 4 GHz (CADC and NRAO), RACS-low and RACS-high (CASDA), and VAST extragalactic DR1. Cross-match with Gaia DR4 stars within 100 pc. |
| **Tier** | Catalogue or workstation (cutouts) |
| **A null result rules out** | Single-epoch spectral luminosity above about 7×10^6 W/Hz at 10 pc. This uses a 5σ threshold of 0.6 mJy, from about 120 µJy rms per VLASS epoch. That rms is derived as 70 µJy/beam (the coadd goal over 3 epochs in Lacy et al. 2020, https://arxiv.org/abs/1907.01981, checked 2026-12-07) × √3. The duty-cycle limit follows from 4 epochs per star (estimate). |
| **Compute** | Cutouts for about 10^4 to 10^5 stars, a few hundred GB. |
| **Why now** | VLASS Epoch 4.1 quick-look data were completed in May 2026. RACS-high and VAST DR1 are released. |
| **Duplicate status** | **Partial:** `r2-rad-stacked-continuum-mean-leakage` and `rad-stellar-continuum-low-frequency-limits` cover stacked, single-epoch data. Variability is new. |

### 9. LoTSS-DR3 update of the stellar low-frequency limits

| | |
|---|---|
| **Data and access** | LoTSS-DR3 at 120 to 168 MHz: 88% of the northern sky, rms 92 µJy/beam. |
| **Tier** | Catalogue |
| **A null result rules out** | Spectral luminosity above about 5.5×10^6 W/Hz at 10 pc (5σ). Stacking gives a deeper limit on the mean per star (estimate). |
| **Compute** | Laptop |
| **Why now** | Sky coverage rose from 27% (DR2) to 88%. |
| **Duplicate status** | **Dup:** `rad-stellar-continuum-low-frequency-limits` and `r2-rad-stacked-continuum-mean-leakage`. Switch both to DR3. |

### 10. Synchronised-signal (Seto) and SETI Ellipsoid tests with every bright anchor event

| | |
|---|---|
| **Data and access** | TESS FFIs, including EM3 data; ZTF DR24; Gaia DR4 epoch photometry. Anchor events: supernovae, GRBs and magnetar flares. |
| **Tier** | Workstation |
| **A null result rules out** | Signalling stars in a fraction above 3/N over all star-window pairs that were observed. Correct for the number of anchors tested. |
| **Compute** | Light curves for about 10^4 to 10^5 stars. |
| **Why now** | Gaia DR4 doubles the time window. Seto (2026) tested a single GRB. |
| **Duplicate status** | **Partial:** `thy-seti-ellipsoid-gaia-dr4-schedule`, `oir-seti-ellipsoid-multi-event-ztf`, `thy-synchronized-signaling-coverage`. Merge into one execution problem. |

### 11. Census of vanished and appeared sources in Gaia DR4 (out of scope for OpenSETI; not to be seeded)

| | |
|---|---|
| **Hypothesis** | Point sources that fade permanently by more than 2 mag within 5.5 years, with no natural class that fits. |
| **Data and access** | Gaia DR4 epoch photometry and `vari_*` tables, cross-matched with Pan-STARRS and Legacy Surveys. |
| **Tier** | Workstation |
| **A null result rules out** | A disappearance rate above 3/N per 5.5 years for stars brighter than G = 19. This also calibrates the expected rate for historical plate claims. |
| **Compute** | 7.2 TB |
| **Why now** | The first modern long-baseline space census of disappearing sources. |
| **Duplicate status** | **Partial:** `artifacts-plate-transient-null-model` and `poss1-transient-artefact-test` concern plates. This is new. |

### 12. Transit-by-transit anomaly census in TESS full-frame images

| | |
|---|---|
| **Hypothesis** | Some transits differ in depth, shape or timing in ways that planets cannot produce (the Kepler method of Zuckerman et al. 2023, applied to TESS). |
| **Data and access** | High-level-science-product light curves on MAST, plus the 200-s FFIs. |
| **Tier** | Workstation |
| **A null result rules out** | The fraction of transiting systems with per-transit depth changes above k·σ. |
| **Compute** | Several TB |
| **Why now** | TESS EM3 adds a long baseline; no TESS version has been published. |
| **Duplicate status** | **Partial:** `artifacts-transit-anomaly-detectability` (an injection study) and `clarke-exobelt-empirical-limits`. |

### 13. Per-star and per-galaxy bycatch EIRP limits for every BL pointing, using Gaia DR4 distances

| | |
|---|---|
| **Data and access** | BL pointing metadata from the API; Gaia DR4 TAP. |
| **Tier** | Catalogue |
| **A null result rules out** | A tighter limit on the transmitter fraction, from about 10^5 to 10^6 extra in-beam stars per survey. |
| **Compute** | Laptop |
| **Why now** | Gaia DR4 parallaxes. |
| **Duplicate status** | **Dup:** `thy-bycatch-limits-all-radio-surveys`. |

### 14. Search of the BL high-time-resolution product for dispersed pulses with negative or unphysical dispersion measure

| | |
|---|---|
| **Data and access** | BL 0001 files (366 kHz × 349 µs; 0.9 to 14 GB per scan, measured). |
| **Tier** | Raw / GPU |
| **A null result rules out** | Pulses above a fluence threshold (Jy ms) with DM < 0, or with DM above the line-of-sight value for nearby stars, at a rate above 3/(target-hours). |
| **Compute** | heimdall needs CUDA; PRESTO and `your` run on CPU but slowly. |
| **Why now** | Tools are maintained, and very few archive searches have used the 0001 product. |
| **Duplicate status** | **Partial:** `radio-non-narrowband-morphology-map` asks to search one uncovered morphology. This is a concrete instance. |

### 15. Conditional limits timed to conjunctions and occultations in archival radio data

| | |
|---|---|
| **Hypothesis** | Leakage from a deep-space network peaks when that system's planets align with Earth (Fan et al. 2025). |
| **Data and access** | BL observation timestamps (API `mjd`); the NASA Exoplanet Archive for known multi-planet systems. |
| **Tier** | Catalogue |
| **A null result rules out** | Earth-level uplink powers in the observed systems during the windows that were actually observed. |
| **Compute** | Laptop |
| **Why now** | Fan et al. (2025) quantified the factor of 20 in duty cycle. |
| **Duplicate status** | **Partial:** `thy-earth-visibility-target-prior`. |

### 16. Structure in arrival times and DMs of CHIME/FRB Catalog 2 repeaters

| | |
|---|---|
| **Hypothesis** | Some repeaters have burst sequences with arithmetic or period structure beyond what Poisson and known periodicity models allow. |
| **Data and access** | `chimefrbcat2.csv` (4.1 MB), 83 repeaters. |
| **Tier** | Catalogue |
| **A null result rules out** | Structure above a pre-registered compressibility threshold in all 83 repeaters. |
| **Compute** | Laptop |
| **Why now** | Catalog 2 was released in Jan 2026. |
| **Duplicate status** | **Partial:** `rad-frb-dispersion-law-artificial-sweep-test` tests the dispersion law, not timing. This is new. |

### 17. Ensemble reanalysis of the BL GBT archive on one shared injection set

| | |
|---|---|
| **Data and access** | BL 0000 files. |
| **Tier** | Raw / GPU |
| **A null result rules out** | It mainly yields a measured completeness for each method. |
| **Compute** | 50 to 80 TB per 100 targets. |
| **Why now** | Four competing methods have been published (Ma, Painter, Pardo, GLOBULAR). |
| **Duplicate status** | **Dup:** `meth-cnn-detector-cadence-aware-benchmark` and `radio-turboseti-selection-function`. |

### 18. Laser lines in DESI DR2 stellar spectra

| | |
|---|---|
| **Tier** | Workstation |
| **Why now** | DR2 is planned for early 2027 (uncertain). Prepare the pipeline on DR1. |
| **Duplicate status** | **Dup:** `oir-desi-dr1-laser-coincidence-search`. |

### 19. Single-line point sources in Euclid DR1 NISP slitless spectra

| | |
|---|---|
| **Hypothesis** | Stars with a single unresolved emission line that matches no atomic transition. |
| **Data and access** | Euclid DR1-Foundation (12 Nov 2026). |
| **Tier** | Workstation |
| **A null result rules out** | Weak limits only: resolution is low (about 450, UNVERIFIED), so the threshold is very high. |
| **Why now** | The first 1,900 deg² of slitless spectra. |
| **Duplicate status** | **New.** Low priority. |

### 20. Census of area-to-mass ratios from non-gravitational accelerations in Rubin-era astrometry

| | |
|---|---|
| **Data and access** | MPC observations (world-public, including Rubin's); JPL SBDB. |
| **Tier** | Catalogue |
| **A null result rules out** | The fraction of tracked objects with area-to-mass ratio A/m above about 0.1 m²/kg (illustrative). |
| **Why now** | Rubin is reporting to the MPC at survey scale. |
| **Duplicate status** | **Dup:** `sol-sbdb-nongrav-area-to-mass-census`, `sol-itf-interstellar-linking-search`. |

**Net new problems to add:** 3, 4, 7, 8, 11 and 14 are new or substantially extend existing problems; 12, 15 and 16 are smaller extensions. Opportunities 1, 2, 5, 6, 9, 10, 13, 17, 18 and 20 should be run as the existing problems, with their datasets updated.

### Considered and set aside

- **Stellar-engine accelerations from Gaia DR4 or Hipparcos–Gaia proper-motion anomalies.**
  - At 10 pc, a proper-motion change of 30 µas/yr over about 12.5 years corresponds to an acceleration of about 4×10^-9 m/s².
  - A photon-pressure thruster on a Sun-like star gives at most L/(Mc) ≈ 6×10^-13 m/s².
  - So a null result is about 10^4 times too weak to matter (estimate).
- **LIGO-Virgo-KAGRA O4 strain data.** Continuous-wave upper limits could be reinterpreted as limits on artificial gravitational-wave transmitters, but the required powers are not physically motivated.
- **SPHEREx waste heat.** This belongs to the separate Dyson project.
- **BLUSE, COSMIC and FAST SETI reanalyses.** Their data are not public.

---

## 6. Risks

### Access bottlenecks

- **BL portal.**
  - The HTTPS certificate for seti.berkeley.edu has expired. On 2026-12-07 curl failed with `SEC_E_CERT_EXPIRED`.
  - The plain-HTTP API works, but it carries no transport security. Check MD5 sums from `query-files`.
  - Files are spread over several hosts (bldata.berkeley.edu over HTTPS; blpd*.ssl.berkeley.edu over HTTP).
- **Age of the BL archive.** The six sampled targets contain only data from 2016 to early 2020. Do not assume newer GBT, MeerKAT or COSMIC data are available.
- **Gaia DR4.**
  - DataLink is limited to about 50 sources per call and 5 concurrent jobs, and returned 503 errors in the first week after release.
  - The full per-CCD, RVS-epoch and XP-epoch products are not in bulk. Requests beyond the golden sample may need the Gaia Helpdesk.
- **Rubin.**
  - Images and DP2 are restricted to holders of Rubin data rights for 2 years.
  - Agents can use only the alerts, through brokers, and the PPDB.
  - DR1 (Jul to Nov 2028) falls outside this window.
- **Other archives.**
  - CASDA and the LOFAR LTA need logins.
  - CSIRO hosts were unreachable from one test machine.
  - The NRAO VLASS webcache has been down since Jul 2026.
  - FAST and LAMOST DR13 and DR14 are by request or internal only.
- **Transfer volume.** A 100-target BL fine-resolution reanalysis means 50 to 80 TB of downloads. Use small products (0002) first.

### Licences

- **Data.**
  - Gaia is non-commercial (CC BY-NC 3.0 IGO), and so is LOFAR (ERIC policy).
  - CHIME, BL and ZTF state no licence; acknowledge and cite.
  - DESI DR1 and GWOSC are CC BY 4.0.
- **Code.**
  - hyperseti (no LICENSE file), rawspec, NBeamAnalysis, ML_GBT_SETI and the main panoseti repo have no licence file. Call them as external dependencies; do not vendor or modify them without asking the authors.
  - PRESTO (GPL-2.0), `your` and FETCH (GPL-3.0) are copyleft. Keep them as separate processes if OpenSETI code is under a permissive licence.
- **Kaggle.** The BL 2021 dataset needs the user to accept the competition rules. Agents must not do this.

### False-positive traps

- **Radio narrowband.**
  - Satellites and intermodulation products (the blc1 case) can pass ON–OFF cadence filters.
  - Many more RFI tracks are expected at high drift rates (Opportunity 4). Budget for a larger visual-vetting load and use satellite Doppler prediction (`satellite-doppler-predictor`).
  - Radio interference can mimic scintillation (Brzycki et al. 2024).
- **Gaia per-CCD and epoch photometry.**
  - Cosmic rays hit a single CCD.
  - Solar-system objects cross the field.
  - Bright neighbours contaminate depending on scan angle.
  - Truncated windows at the start and end of a transit.
  - Spurious-signal and duplicate sources (use the `spurious_signal` table).
- **Spectroscopic laser searches.**
  - Ground surveys: sky emission lines (OH in the red and near-IR), fibre cross-talk (DESI, LAMOST) and cosmic rays.
  - Gaia RVS: no sky lines, but cosmic rays and blends with neighbouring sources (see `oseti-spectroscopic-false-positive-taxonomy`).
- **Ellipsoid and synchronised-signal tests.** The number of anchors × targets × windows multiplies the trials factor; pre-register the anchors.
- **Rubin alerts.** Satellite streaks, artefacts in difference images, and moving objects all produce false alerts.
- **Radio continuum.**
  - Stars produce natural coherent bursts; red-dwarf flares are circularly polarised.
  - VLASS 4.1 has flux-scale problems in nine southern tiles.
  - Background AGN are the main confusion for Gaia cross-matches (context: the Hephaistos rebuttals).
- **CHIME.** Drop rows with `excluded_flag` or `sidelobe_flag` set. Fluences are lower limits.

---

## 7. Items that could not be verified

- **Rubin.** The exact survey start date (29 or 30 Jun 2026, from secondary sources). The exact DP1 release day.
- **SPHEREx.** The exact day of the Nov 2026 release.
- **Roman.** The start date of science operations and the first bulge-survey season.
- **TESS.** The final EM3 observing plan and whether the 200-s FFIs were adopted; the latest sector on MAST.
- **DESI DR2.** Exact date and spectrum counts.
- **4MOST.** Exact survey start; no public release plan from either 4MOST or WEAVE.
- **ZTF.** Any DR25 or end-of-operations date.
- **Breakthrough Listen.**
  - Total public volume and proprietary period.
  - Whether any post-2020 data are in the open archive (only six targets were sampled).
  - Public BLUSE or COSMIC hit and "stamps" products.
- **CHIME.** Public availability of the second baseband catalogue.
- **ASKAP.** Release dates for VAST Galactic, EMU DR1 and POSSUM.
- **SKA-Low and DSA-2000.** Data timelines.
- **LIGO-Virgo-KAGRA.** O4c contents after Jul 2025; the O5 start.
- **Gaia DR4.** The size of the golden-sample bulk subsets for per-CCD and RVS-epoch data.
- **Euclid.** NISP slitless resolution as used in Opportunity 19, and DR1 archive access details.
- **Code.**
  - Whether BLISS runs CPU-only.
  - Whether `pickles` is the Painter et al. code.
  - Size and licence of the Kaggle dataset.
- **Estimates.** All EIRP, luminosity and rate examples marked "estimate" are this document's own arithmetic. Replace them with injection-recovery numbers before any limit is published.
