"""Short definitions and the published observations that illustrate them."""
TERMS = {
    "technosignature": ("Technosignature", "An observable consequence of technology. In SETI we ask which natural sources or instruments could produce the same observable.", "Smith et al. (2021)", "smith2021radio", "A narrowband candidate toward Proxima Centauri"),
    "haystack": ("Cosmic haystack", "The space of possible signal properties. A search covers a particular range of sky positions, frequencies, times, sensitivities and other parameters.", "Wright et al. (2018)", "wright2018much", "How to define the volume searched"),
    "eirp": ("Equivalent isotropic radiated power (EIRP)", "The power an isotropic transmitter would need to produce the measured flux at a given distance. A detection threshold in watts depends on bandwidth and distance.", "Price et al. (2020)", "price2020breakthrough", "Compare sensitivity across radio targets"),
    "drift": ("Doppler drift rate", "The observed change in frequency per second, in Hz/s. Relative acceleration can move a narrowband signal through many frequency channels during a scan.", "Smith et al. (2021)", "smith2021radio", "The drifting signal blc1"),
    "rfi": ("Radio frequency interference (RFI)", "Radio emission of terrestrial or human origin, including satellite emissions and instrumental products. Compare on-source scans with reference pointings and related frequencies.", "Sheikh et al. (2021)", "sheikh2021analysis", "How the blc1 signal was traced to interference"),
    "cadence": ("Observing cadence", "The timing and spacing of exposures. An on–off sequence alternates the target with reference directions to test whether emission is localised on the sky.", "Price et al. (2020)", "price2020breakthrough", "Breakthrough Listen observing sequences"),
    "window": ("Window function", "The times at which usable observations exist. A signal arriving entirely within a data gap contributes no sample to the light curve.", "Cabrales et al. (2024)", "cabrales2024searching", "Which crossings fell inside TESS observations"),
    "recovery": ("Injection–recovery completeness", "Add synthetic signals of known strength to real data, then run the full selection. The fraction recovered estimates sensitivity for that signal population.", "Tellis & Marcy (2017)", "tellis2017search", "Calibrating laser detection thresholds"),
    "laser": ("Optical SETI spectroscopy", "Search high-resolution spectra for narrow emission lines compatible with a laser. Compare the stellar and observatory rest frames and inspect the detector image.", "Marcy (2021)", "marcy2021search", "Optical spectra of Proxima Centauri"),
    "pulse": ("Pulsed optical SETI", "Search for short light pulses. A fast detector can resolve a nanosecond pulse. Survey photometry integrates the flux over a longer exposure.", "Acharyya et al. (2023)", "acharyya2023veritas", "The VERITAS optical pulse search"),
    "ellipsoid": ("SETI Ellipsoid", "A surface of constant total light travel time from a reference event to a possible transmitter and then to Earth. An immediate response is a scheduling hypothesis.", "Davenport et al. (2022)", "davenport2022searching", "Using supernova SN 1987A as a timing reference"),
    "etz": ("Earth Transit Zone (ETZ)", "The band of sky from which a distant observer could see Earth pass in front of the Sun. Stellar motion changes which systems lie in this band.", "Kaltenegger & Faherty (2021)", "kaltenegger2021past", "Past and future transit visibility"),
    "ephemeris": ("Transit ephemeris", "A reference transit time and orbital model that predict future transits. Uncertainty in the period accumulates as the number of orbits increases.", "Sheikh et al. (2023)", "sheikh2023green", "Scheduling a narrowband search around transits"),
    "ppo": ("Planet–planet occultation (PPO)", "Two planetary discs overlap in projection as seen from Earth. A radio beam sent between the planets could extend beyond the receiver along our line of sight.", "Tusay et al. (2024)", "tusay2024radio", "TRAPPIST-1 observations with the Allen Telescope Array"),
    "chromaticity": ("Chromatic dimming", "The fractional loss of light varies with wavelength. Comparing depths in different passbands can distinguish some dust models from opaque occultation.", "Deeg et al. (2018)", "deeg2018non", "Colour dependence in KIC 8462852"),
    "waste-heat": ("Waste heat", "Energy used by a technological system can emerge as thermal radiation. A search can constrain the fraction of starlight reradiated at an assumed temperature.", "Suazo et al. (2024)", "suazo2024project", "The Project Hephaistos infrared selection"),
    "confusion": ("Source confusion", "Two objects can contribute flux to the same resolution element. Compare image centroids, angular resolution and proper motion before attributing infrared emission to a star.", "Ren et al. (2024)", "ren2024background", "Background sources near infrared candidates"),
    "iso": ("Interstellar object (ISO)", "An object travelling through the Solar System on an unbound interstellar trajectory. A targeted radio search must follow its changing position and velocity.", "Sheikh et al. (2026)", "sheikh2026search", "Radio observations of 3I/ATLAS"),
    "lens": ("Gravitational lens time delay", "Light from a background source can reach Earth along multiple paths. Geometry and gravitational potential determine the difference in arrival times.", "Biggs & Browne (2018)", "biggs2018delay", "Radio time delay in JVAS B0218+357"),
}

GROUPS = {
    "radio": ("drift", "rfi", "eirp"), "lasers": ("laser", "recovery"), "optical": ("laser", "pulse"),
    "stars": ("chromaticity", "window"), "flashes": ("pulse", "ellipsoid", "window"),
    "visitors": ("iso", "drift"), "solar-system": ("iso", "drift"),
    "infrared": ("waste-heat", "confusion"), "artifacts": ("waste-heat", "confusion"),
    "transit-radio": ("ephemeris", "cadence"), "planet-alignments": ("ppo", "ephemeris"),
    "thermal-excess": ("waste-heat", "confusion"), "transit-shadows": ("recovery", "chromaticity", "window"),
    "lens": ("lens", "drift", "eirp"), "binary": ("confusion", "waste-heat"),
    "transit-zone": ("etz", "ephemeris"), "star": ("laser", "recovery"),
    "coverage": ("haystack", "eirp", "recovery"), "haystack": ("haystack", "eirp"),
    "tess_coverage": ("ellipsoid", "window"), "candidates": ("technosignature", "rfi"),
    "review": ("rfi", "confusion"), "measure": ("recovery", "window"),
}
PAGES = set("about desk join problems problem channel star stars survey surveys coverage haystack paper papers "
            "tess_coverage candidates unresolved data focus workshop millennium board campaigns campaign "
            "background network programme contribution search safety tools live activity dead_ends".split())


def reading(name, ctx):
    page = name.removesuffix(".html")
    if page not in PAGES:
        return []
    p = ctx.get("p")
    key = ((ctx.get("project") or {}).get("slug") or (ctx.get("batch") or {}).get("survey")
           or getattr(p, "area", None) or next(iter(getattr(p, "areas", None) or []), None))
    if page == "channel":
        key = ctx["c"]["id"]
    if page in ("star", "stars"):
        key = {"flash": "flashes", "laser": "lasers", "ir": "infrared"}.get(
            (ctx.get("filters") or {}).get("family"), "stars")
    for field in ("s", "selected", "ch", "channel"):
        val = ctx.get(field)
        if isinstance(val, dict):
            key = key or val.get("slug") or val.get("track") or val.get("id")
    group = GROUPS.get(key, GROUPS.get(page, ("technosignature", "haystack")))
    return [(slug, *TERMS[slug]) for slug in group]
