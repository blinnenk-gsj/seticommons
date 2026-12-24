"""Survey images of the places volunteers have studied. Made by scripts/sky_images.py.

`fov` is the width in degrees. `alt` says what the picture shows; `credit` appears beside it.
"""
DECAPS = ("CDS/P/DECaPS/DR2/color", "DECaPS / NOIRLab")
LEGACY = ("CDS/P/DESI-Legacy-Surveys/DR10/color", "DESI Legacy Surveys")
PANSTARRS = ("CDS/P/PanSTARRS/DR1/color-z-zg-g", "Pan-STARRS1")
TWOMASS = ("CDS/P/2MASS/color", "2MASS / UMass / IPAC")


def _picture(survey, ra, dec, fov, label, alt):
    return {"survey": survey[0], "credit": survey[1], "ra": ra, "dec": dec, "fov": fov, "label": label, "alt": alt}


PICTURES = {
    "proxima": _picture(DECAPS, 217.3889, -62.6758, .12, "Proxima Centauri",
                        "Proxima Centauri, a red star glowing in front of a dense field of distant stars"),
    "tabby": _picture(PANSTARRS, 301.5644, 44.4569, .1, "KIC 8462852",
                      "KIC 8462852, a blue-white star in a crowded field in Cygnus"),
    "magellanic": _picture(TWOMASS, 84.2, -69.2, 1.1, "Around SN 1987A",
                           "The Large Magellanic Cloud around supernova 1987A, with the Tarantula Nebula glowing pink"),
    "hephaistos-d": _picture(LEGACY, 351.9637, 5.1072, .026, "Hephaistos D",
                             "Hephaistos D, an orange star among faint galaxies"),
    "hephaistos-e": _picture(LEGACY, 60.5325, -10.9113, .035, "Hephaistos E",
                             "Hephaistos E, a small orange star among faint galaxies"),
    "ngc-4224": _picture(LEGACY, 184.1408, 7.4621, .055, "NGC 4224",
                         "NGC 4224, a spiral galaxy seen nearly edge-on with a dark lane of dust"),
    "trappist-1": _picture(LEGACY, 346.6243, -5.0440, .07, "TRAPPIST-1",
                           "TRAPPIST-1, a small deep-red star"),
    "tic-349374407": _picture(LEGACY, 110.0856, -61.6539, .085, "TIC 349374407",
                              "TIC 349374407, a bright star with others around it"),
}

# The study cards on the homepage, by channel. The other two are drawn in _figures.html.
STUDIES = {"radio": "proxima", "flashes": "magellanic", "stars": "tabby", "infrared": "hephaistos-e"}


def sigil(name: str) -> str:
    """A contributor's mark: five mirrored rows in one of six colours, always the same for the same name."""
    from hashlib import sha256

    from markupsafe import Markup
    seed = sha256(name.lower().encode()).digest()
    colour = ("#f7e463", "#6fe0c8", "#8fb8ff", "#ff9d7e", "#d3a6ff", "#a5d86e")[seed[0] % 6]
    cells = [(x, y) for y in range(5) for x in range(5) if seed[1 + y * 3 + min(x, 4 - x)] % 2]
    return Markup('<svg class="sigil" viewBox="0 0 7 7" aria-hidden="true"><path fill="{}" d="{}"/></svg>').format(
        colour, "".join(f"M{x + 1} {y + 1}h1v1h-1z" for x, y in cells or [(2, 2)]))
