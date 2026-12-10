"""Sky shards for Gaia, from the HEALPix index packed into every Gaia source_id.

Gaia DR3 documentation, gaia_source.source_id: the source_id encodes the HEALPix index of the source in the
nested scheme at level 12 (Nside 4096): "HEALPix index at level 12 = source_id / 34359738368" (= 2**35), and at
level n the index is source_id / (2**35 * 4**(12-n)).
https://gea.esac.esa.int/archive/documentation/GDR3/Gaia_archive/chap_datamodel/sec_dm_main_source_catalogue/ssec_dm_gaia_source.html

So a level-n pixel p holds exactly the source_ids in [p * 2**35 * 4**(12-n), (p+1) * 2**35 * 4**(12-n)), and
the 12 * 4**n pixels of a level tile the whole source_id range without gaps or overlaps. The same holds for
Gaia DR2, EDR3/DR3 and DR4 ids (DR4 checked 2026-12-07: source_id 4295806720 is at ra 45.0, dec 0.0).
"""
from __future__ import annotations

import re

GAIA_L12_DIVISOR = 2 ** 35      # 34359738368
MAX_LEVEL = 12
SERVER_MAX_SHARDS = 50000       # a search may have at most this many shards: level <= 6
_KEY = re.compile(r"^hpx(\d{1,2})-(\d+)$")


def n_pixels(level: int) -> int:
    return 12 * 4 ** level


def ids_per_pixel(level: int) -> int:
    if not 0 <= level <= MAX_LEVEL:
        raise ValueError(f"HEALPix level must be 0-{MAX_LEVEL}")
    return GAIA_L12_DIVISOR * 4 ** (MAX_LEVEL - level)


def source_id_range(level: int, pixel: int) -> tuple[int, int]:
    """Inclusive (min, max) source_id of a level-`level` nested pixel."""
    if not 0 <= pixel < n_pixels(level):
        raise ValueError(f"pixel must be 0-{n_pixels(level) - 1} at level {level}")
    step = ids_per_pixel(level)
    return pixel * step, (pixel + 1) * step - 1


def pixel_of(source_id: int, level: int) -> int:
    return int(source_id) // ids_per_pixel(level)


def shard_key(level: int, pixel: int) -> str:
    return f"hpx{level}-{pixel}"


def spec_for(level: int, pixel: int) -> dict:
    lo, hi = source_id_range(level, pixel)
    return {"level": level, "pixel": pixel, "source_id_min": lo, "source_id_max": hi}


def parse_key(key: str) -> dict | None:
    """The spec of a key made by shard_key, or None if the key is not a sky key."""
    m = _KEY.match(key)
    return spec_for(int(m.group(1)), int(m.group(2))) if m else None


def shards_for_level(level: int, pixels=None) -> list[dict]:
    """[{key, spec}] for every pixel of the level, or only the given pixels."""
    pix = range(n_pixels(level)) if pixels is None else sorted(set(int(p) for p in pixels))
    return [{"key": shard_key(level, p), "spec": spec_for(level, p)} for p in pix]


def adql_where(spec: dict, column: str = "source_id") -> str:
    return f"{column} BETWEEN {int(spec['source_id_min'])} AND {int(spec['source_id_max'])}"


def check_tiling(shards: list[dict]) -> list[str]:
    """Problems with a set of sky shards: wrong count, gaps or overlaps between consecutive ranges."""
    errs = []
    specs = sorted((s["spec"] for s in shards), key=lambda s: s["source_id_min"])
    levels = {s["level"] for s in specs}
    if len(levels) == 1:
        (lvl,) = levels
        if len(specs) != n_pixels(lvl):
            errs.append(f"level {lvl} has {n_pixels(lvl)} pixels, got {len(specs)} shards")
    if specs and specs[0]["source_id_min"] != 0:
        errs.append("the first shard does not start at source_id 0")
    for a, b in zip(specs, specs[1:]):
        if b["source_id_min"] != a["source_id_max"] + 1:
            errs.append(f"gap or overlap between pixel {a['pixel']} and pixel {b['pixel']}")
    if len(levels) == 1 and specs and specs[-1]["source_id_max"] != n_pixels(lvl) * ids_per_pixel(lvl) - 1:
        errs.append("the last shard does not reach the end of the source_id range")
    return errs
