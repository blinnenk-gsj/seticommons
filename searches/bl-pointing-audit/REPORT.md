# Pointing positions in the Breakthrough Listen open-data archive: an audit

Date: 2026-12-10. Code: `audit.py` (Python standard library only). Outputs: `results/pointings.csv`,
`results/flagged.csv`, `results/summary.json`, `results/off_consistency.json`.

## Summary

The Breakthrough Listen (BL) archive records a sky position (`ra`, `decl`) for every file. We compared these
records with the true positions of the named target stars at the time of observation. For stars north of the
celestial equator the records are right: the median offset is 1.2 arcsec. For stars south of the equator, most
records have the wrong declination: 98% of Parkes records (4,680 of 4,768) and 79% of GBT records (2,798 of
3,523; about 95% in 2016, 67% in 2017, 40% in 2018, 5% in 2019, and all 2021 rawspec products). The RA is right.

Each wrong declination comes from the star's true declination through one of a few fixed formulas. They are
known mistakes in converting signed sexagesimal angles: the minus sign is attached only to the whole-degree field,
or lost. Undoing the formula recovers the star's position to a few arcseconds. These are conversion bugs, not
random pointing errors and not wrong names.

| | count |
|---|---|
| file records listed (whole archive, metadata only) | 859,127 |
| pointings (files of one telescope, target and scan grouped together) | 190,863 |
| ON pointings of named stars checked (GBT + Parkes) | 21,051 (6,609 stars) |
| ... offset > 0.5 FWHM (star outside the half-power beam) | **7,844** (1,774 stars) |
| ... offset > 1 FWHM | **7,269** |
| ... of the 7,844, explained by a sign-conversion formula | 7,225 |
| ... of the 7,844, not explained (mostly 1-4 arcmin at C/X band, 2019-2022) | 619 |
| ... of those, more than 0.5 FWHM off through a sign mechanism | 7,225 radio pointings of 1,413 stars |
| southern-declination GBT/Parkes star pointings | 8,291 |
| ... whose declination matches a sign-conversion formula (including small shifts) | 7,478: Parkes 4,680 of 4,768 (98%), GBT 2,798 of 3,523 (79%) |
| northern-declination star pointings / flagged | 12,760 / 508 (all in the "not explained" group) |
| APF (optical) star pointings / with the same kind of sign error | 2,820 / 640 (every southern APF target) |
| Price et al. 2020 ON scans found in the archive | 8,727 (2,896 of the paper's 3,033 cadences) |
| ... flagged > 0.5 FWHM | **3,738** scans, in **1,243 cadences** |
| ... by sample: GBT L / GBT S / Parkes 10 cm | 217 of 1,006 / 213 of 1,069 / 813 of 821 cadences |

Metadata alone cannot tell us whether the telescope pointed at the wrong place or only the record is wrong. The
evidence in "Telescope or record?" below points to record-side conversion bugs for the two main mechanisms (A and
B). A small sign-loss group (F) also appears in Price et al.'s own published table, so it may have reached the
telescope catalogue.

## Method

1. **Listing the archive.** The API's `query-files` matches `target` as a prefix, so `target=` (empty) matches
   every file. We queried MJD windows (64 d, halved whenever an answer hit the 10,000-row cap; 360 windows in all).
   All 12,087 names from `list-targets` appear in the result. Files are grouped into pointings by telescope,
   target name, MJD (within 1 min) and position (within 1 arcmin).
2. **ON versus OFF.** OFF/reference names were skipped and counted (42,970 pointings): GBT `_OFF`, Parkes `_R`,
   and Parkes multibeam `_B2`-`_B13`. Parkes `_S` ("source") scans are ON scans of the star named before `_S`.
   Also counted and skipped: 306 ON pointings with position (0, 0); 121,730 ON pointings with names SIMBAD cannot
   resolve, mostly Galactic-plane survey fields (`G23.45-0.12`), plus pulsar names, Messier objects and so on;
   1,790 ON pointings of non-stellar objects (galaxies, pulsars).
3. **Name resolution.** Names were matched to exact SIMBAD identifiers (TAP; the CfA mirror, because CDS was
   down). Fallback spellings were tried in order: catalogue prefix and number separated, a component letter
   separated or removed (flagged in the output), Kepler planet names mapped to the host star, and a few hand
   aliases (ALPHACEN -> alf Cen A, PROXCEN -> Proxima Centauri). There was no fuzzy or positional matching.
   SIMBAD's Gaia DR3 identifier was mapped to Gaia DR4 through `gaiadr4.dr3_neighbourhood`. The DR4 astrometry was
   used only when its position, moved back to J2000, lay within 5 arcsec of SIMBAD's. That gave 21,987 pointings
   with DR4 astrometry and 1,884 with SIMBAD's. The star was then moved by its proper motion to the epoch of
   observation.
4. **Offsets.** Each offset is given in arcmin and in beam FWHM. For GBT the FWHM is 12.6'/f[GHz]; for Parkes it
   is 14.0' x 1382 MHz/f. The frequency f is the median centre frequency of the pointing's files. Parkes multibeam
   scans record one position per beam; we kept the beam nearest the star and dropped 196 outer-beam records.
5. **Mechanisms.** For each flagged pointing we tested whether the recorded declination equals, within 0.5 arcmin,
   a fixed function of the star's declination (below), with the star at the epoch of observation and at J2000, and
   with the RA required to agree within max(0.5', FWHM/4).
6. **Price et al. 2020 cross-check.** We used `../bl-bycatch-eirp-limits/published/price2020_cadences.csv`. A
   pointing matches a cadence row when it has the same telescope and star and lies 0-72 min after the cadence
   start.
7. **OFF check.** For each ON pointing with a mechanism error, we took the OFF records of the same cadence (same
   name root, within 1.5 h) and measured their separation from the recorded ON position, from the star, and from
   the star after undoing the same formula on the OFF's own declination.

**Sanity check.** The 12,597 radio pointings with no mechanism error are correct. Their offset from the star has
median 1.2", 90th percentile 10", 99th percentile 38" (0.21 FWHM) and 99.9th percentile 82". The 2,170 correct APF
pointings agree with the star to a median of 1.0". So the resolution and propagation chain is sound at the
arcsecond level.

## The three mechanisms (worked example: HIP 78353, true Dec -08:15:11)

Write the true declination as -(d deg m' s"), with d = 8, m = 15, s = 11.

| mechanism | rule | HIP 78353 gives | where it occurs |
|---|---|---|---|
| **A** sign on degrees only, decimal | -d + m/60 + s/3600 | -7.7469 deg | Parkes 2017-2021 (4,008 pointings, 138 stars); APF 2015-11 to 2019-03 (640 pointings, 183 stars) |
| **B** sign on degrees only, packed | packed as -d*10000 + m*100 + s = -78489, then decoded as 7 deg 84' 89" | -8.4247 deg | GBT HDF5 products 2016-02-04 to 2021-08-07 (2,588 pointings, 1,087 stars); Parkes UWL filterbanks 2019-04/05 (506 pointings) |
| **F1** sign lost at -00 deg | +abs(dec); also what A and B give when d = 0 | | GBT 2016-2021 (145 pointings of stars at -00 deg xx') |
| **F2** full sign flip | +abs(dec) for stars at -10 to -19 deg, 20-40 deg off the star; residuals fit a Hipparcos-epoch (J1991.25) input catalogue | +8.2533 deg | GBT L band, 2016-04-30 to 05-22 (65 pointings); Price's table has the correct sign for these |
| A, odd format | degrees and minutes of the mechanism-A value with the seconds appended as a fraction (HIP 83522: -2920.0074 = A value -29:20:26.5) | | Parkes 10 cm, 2017-01-16 to 01-24 (166 pointings, 39 stars) |

Mechanism B shifts the declination by 2f - 0.6778 deg, where f is the fractional degree; mechanism A shifts it by
2f. So the size of the error depends only on the star's declination: from 0 up to about 1.3 deg (B) or 2 deg (A),
always in Dec. Stars with arcminute values near 20' are barely affected by B, which is why some southern GBT
pointings on the same nights look correct.

The wrong values are identical to the arcsecond across sessions, bands and years for the same star. HIP 33955
(true Dec -06:48:02) is recorded at -05:52:38 in both the L-band session of 2016-02 and the S-band session of
2016-12; the same star at C band on 2017-11-03 is recorded correctly.

## HIP 78353 in context

- **GBT S band, MJD 57902.17 (in Price et al. 2020).** The archive records -8.42472, exactly mechanism B applied to
  -08:15:11: 10.3' or 1.88 FWHM from the star, where the beam gain would be 5.7e-5.
- **APF, 2016 and 2018.** The archive records -7.7469, exactly mechanism A applied to the same -08:15:11.
- There is no other GBT pointing of this star.

So HIP 78353 is not an isolated case. It is one of about 1,100 GBT stars with mechanism B. Price et al.'s table
gives the correct position (-08:15:11), as it does for all 1,227 Price-matched B-family scans and for 2,332 of the
2,350 Price-matched A-family scans.

## Telescope or record?

Metadata alone cannot settle this. Each item below is evidence, not proof.

- **Mechanism A, APF: shown to be record-side.** The APF FITS header of HIP 26563 has DEC = '-7:12:47.0', the
  correct position, while the API gives -6.7869 (mechanism A). The header's elevation, 45.40 deg, matches the true
  declination (the API value would give 45.83 deg). So the APF pointed correctly and the error enters when the
  archive reads the header. (The arcsecond slit already made a 3.5-year mispointing implausible.)
- **Mechanism A, Parkes reference positions.** The `_R` reference positions are 0.5 deg from the recorded ON in
  5,753 cases and 1.5 deg from it in 3,794. Once mechanism A is undone on the `_R` declination, every one lies
  0.500 deg from the true star (`results/off_consistency.json`). So the reference positions were computed from the
  correct ON position, and both then passed through the same faulty conversion after the observing plan was made.
  This points to a record-side error, though it does not by itself rule out the conversion reaching the telescope.
- **Mechanism B: the header writer was given the true position.** A packed value like 7 deg 84' 89" is not valid
  sexagesimal, so it can only come from packing the true position with the sign on the degrees only. A Parkes UWL
  filterbank header for HIP116491_S has src_dej = -476483.0, which is exactly -48*10000 + 35*100 + 17 for the true
  -48:35:17.6 (its `_R` scan has -479483.0, packed the same way). For six GBT and Parkes HDF5 headers checked, the
  header Dec equals the API Dec, so at GBT the wrong value is already in the HDF5 product. Raw GUPPI headers
  (DEC_STR) or antenna logs would settle the telescope's true position; no raw file of an affected scan is in the
  archive. (The GBT `_OFF` positions are a whole number of degrees from the ON, so they shift equally under B and
  give no evidence either way.)
- **Mechanism F (sign lost) also appears in Price et al.'s own table.** For 57 Price-matched F scans the published
  position equals the wrong record. For example, Price lists HIP 99711 at Dec +00:51:56; the star is at -00:51:56.
  So the error is already in the target list the paper used, and may be in the telescope catalogue too, which
  would make these real 1-2 deg mispointings. This group (about 23 Price cadences) is where a real pointing error
  is most plausible.

## Patterns

- **Direction.** Every mechanism error is in Dec only. RA agrees to about 0.1'.
- **Hemisphere.** Mechanism errors occur only for negative declinations. No northern pointing is flagged by a
  mechanism.
- **Eras.** GBT B is heaviest in 2016-2017 (in 2016, 1,688 of 1,780 distinguishable southern pointings are wrong;
  in 2017, 720 of 1,087), rarer from 2018, and returns in 2021 rawspec products (104). Parkes A: 2017-01 to 2018,
  again in 2021. Parkes B: 2019-04/05 (UWL). APF A: 2015-11 to 2019-03.
- **Same star, other pointings.** 1,318 of the 7,844 flagged pointings belong to stars that also have a correctly
  recorded pointing in another band or year (column `same_target_good_bands` in `flagged.csv`).
- **Typo-like digits?** No. The errors are exact formula outputs, often with minutes or seconds of 60 or more
  before normalisation (7 deg 84' 89").
- **Precession or epoch confusion?** Positions without proper motion, mean-of-date positions and B1950 positions
  were tested against every flagged pointing. None explains any (0 within 0.1 FWHM).

## Flagged pointings that no formula explains (619)

Listed in `flagged.csv` with error_family `unexplained` or `unexplained_ra_offset`. For each, SIMBAD was searched
for catalogued stars within half a beam of the recorded position.

- **Small offsets at high frequency (525 of 619).** Under 5 arcmin, mostly at X/C band in 2019-2022 GBT sessions,
  median 2.1' (1.2 FWHM). In 387 of the 619, different compute nodes of the same scan recorded different
  positions, which looks like header positions sampled while the antenna was still settling. We cannot tell how
  much of each scan was on target.
- **GJ 866 cadence, GBT S, MJD 57628.27 (in Price et al. 2020).** The first two ON scans of GJ 866 (EZ Aqr, Dec
  -15.3) and both OFFs (HIP 110663, HIP 110741) are recorded at a fixed azimuth 287.69 deg and elevation 27.00 deg
  (within 0.003 deg): constant apparent Dec +29.6, RA advancing at the sidereal rate. The third ON (scan 0007,
  06:59 UT) is recorded at GJ 866's mechanism-B position, 1.06 FWHM from the star; the archive has no third OFF.
  Either the antenna was stopped or the position feed to the recorder froze. The metadata fit both. This is the
  strongest single candidate for a real pointing problem.
- **HIP 93185, GBT L, 2018-04-02.** The recorded position is 0.02' from HD 174530, a different star 4 deg from
  HIP 93185 (HD 176377): a name/target mismatch, not a coordinate error.
- **HIP 30568 and HIP 30892, 2016-07-10.** Both recorded at the identical position (98.369, +75.551), 50-88' from
  either star. HIP 116819 (2016-08-01) is recorded about 40 deg away, and HIP 52470 (2017-04-28) about 5 deg away.
  Not explained: possibly stale or unrelated header positions.
- **Smaller groups.** The C-band session of 2017-07-05 (LTT 8911, HD 20477, HR 222 and others): 8-50' offsets that
  change from scan to scan. DIAG_HIP88194 X-band raw files, 2016-08-28: RA shifts of +-0.2 deg within one scan,
  apparently a diagnostic map. Parkes ProxCen/AlphaCen raw files: positions given as whole numbers (RA 14.0, Dec
  -60/-62). Parkes multibeam scans where only an outer beam was found.
- **KEPLER-160, 2020-09-11.** Files named `DIAG_KEPLER-160_OFF` carry the API target `KEPLER-160`, so an OFF
  pointing is labelled as the ON star.

## How name resolution was checked for every flagged pointing

- **Mechanism families (7,225 flagged).** The recorded Dec equals a fixed function of the resolved star's Dec to
  within 0.5', the RA agrees within max(0.5', FWHM/4), and undoing the function on the cadence's own OFF records
  puts them at exactly the nominal offset from the star. An object matched to the wrong SIMBAD entry could not
  satisfy all of this. Where Price et al. 2020 lists the cadence, the paper's coordinates agree with our resolved
  star to a median of 0.02' (3,663 of 3,738 flagged Price scans); the exceptions are 57 F-family scans where the
  paper repeats the wrong sign and 18 Parkes scans where the paper's position matches neither.
- **Unexplained (619 flagged).** For each we checked the SIMBAD main identifier and object type, whether the match
  used a fallback spelling (column `matched_spelling`), the high-proper-motion stars (Proxima, alpha Cen, 40 Eri,
  eps Ind, tau Ceti) against J2000 without proper motion, and the SIMBAD cone at the recorded position (column
  `stars_near_recorded_position`). Only 23 of the 619 have any catalogued star (V < 11 or HD/HIP/GJ) within half a
  beam of the recorded position, and only one (HIP 93185 -> HD 174530) points to a different named star. The large
  cases were read by hand. Kepler planet names were resolved to the host star and confirmed against SIMBAD. GJ 166
  BC resolved to GJ 166 A, 83" away, negligible against a 6' or larger beam.
- Binaries and components are flagged by `component_stripped` in the SIMBAD cache. None of the reported patterns
  depends on them.

## Caveats

- **For GBT and Parkes, metadata cannot fully tell us whether the antenna or only the record was wrong.** The APF
  header shows A is record-side there; the invalid packed digits and the UWL header show B's writer had the true
  position; the Parkes reference geometry argues for A being record-side at Parkes. The Price table entries for F1
  argue that F1 may have reached the observing catalogue.
- Beam widths are nominal, with a circular Gaussian model at the median centre frequency. Parkes UWL and multibeam
  outer beams are treated only roughly.
- Names that SIMBAD does not resolve (121,730 pointings, almost all survey fields) were not checked.
- Matching to Price et al. 2020 depends on the cadence-start time in our transcription of their table. 137 of
  3,033 rows found no archive pointing.
- Downloads: about 0.45 GB of API metadata, plus small SIMBAD and Gaia TAP answers. No data files and no file
  headers were read.
- **Independent check (2026-12-10, `VERIFICATION.txt`).** A second agent with its own code re-fetched 32 affected
  and 14 control pointings from the API, re-resolved every star, read 10 file headers and compared the Price et
  al. transcription with the arXiv source tables (3,033 rows, 0 differences). All 28 mechanism cases reproduced
  exactly (median residual 0.4"). Its corrections are applied in this version.

## Files

- `audit.py`: stages `enumerate`, `resolve`, `analyse` (or `all`). Caches in `cache/` (not in the repository).
  With the caches present, `python audit.py analyse` reruns everything offline in under a minute.
- `results/pointings.csv`: every ON star pointing (radio and APF), with recorded and true position, offsets in
  arcmin and FWHM, beam gain, flag, `error_family`, Price 2020 match and alternative-epoch tests.
- `results/flagged.csv`: pointings more than 0.5 FWHM off, with same-star context, OFF partners and the SIMBAD cone
  at the recorded position.
- `results/summary.json`: all counts used above.
- `results/off_consistency.json`: OFF separations before and after undoing each mechanism.
- `results/position_corrections.csv.gz` (from `corrections.py`): one row per southern GBT or Parkes file record the audit could check, with the corrected declination or a note that it cannot be undone. Undoing the mechanism puts the ON records on their stars (median residual 0.01' for B and F, 0.1' for Parkes A). The bycatch search (`../bl-bycatch-eirp-limits`) uses this table.
