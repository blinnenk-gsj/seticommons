"""Build the offline test fixture from the saved FITS files of the test shard (run once; output committed).

    python tests/make_fixture.py --input cache/spectra

Writes tests/fixtures/spectra/<dp_id>.fits (the first N_SPECTRA usable spectra of the test shard, cut to
LAM_LO-LAM_HI Angstrom, WAVE and FLUX as float32, ERR dropped, the header cards the pipeline reads kept) and
tests/fixtures/shards.json (the test shard's spec, with that band). Real ESO HARPS data (ESO data policy:
public archive data, credit the programmes listed in the headers' PROG_ID).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import archives   # noqa: E402
import search   # noqa: E402
from opensetikit.plan import shard_spec   # noqa: E402

KEY = "h2603090003484152064-HARPS03-b1"
N_SPECTRA = 16
LAM_LO, LAM_HI = 5500.0, 5550.0      # Angstrom: 50 A, about 4500 pixels per spectrum
KEEP = ["OBJECT", "INSTRUME", "SPECSYS", "SNR", "PROG_ID", "MJD-OBS", "ESO DRS BJD", "ESO DRS BERV"]


def card(key: str, value) -> bytes:
    if isinstance(value, str):
        v = f"'{value:<8}'"
        s = f"{key:<8}= {v:<20}" if not key.startswith("ESO ") else f"HIERARCH {key} = {v}"
    elif isinstance(value, bool):
        s = f"{key:<8}= {'T' if value else 'F':>20}"
    else:
        v = repr(float(value)) if isinstance(value, float) else str(value)
        s = f"{key:<8}= {v:>20}" if not key.startswith("ESO ") else f"HIERARCH {key} = {v}"
    return s.ljust(80).encode("ascii")[:80]


def block(cards: list[bytes]) -> bytes:
    b = b"".join(cards) + b"END".ljust(80)
    return b + b" " * ((2880 - len(b) % 2880) % 2880)


def write_fits(path: Path, header: dict, wave: np.ndarray, flux: np.ndarray) -> None:
    n = len(wave)
    prim = [card("SIMPLE", True), card("BITPIX", 8), card("NAXIS", 0), card("EXTEND", True)]
    prim += [card(k, header[k]) for k in KEEP if k in header]
    ext = [card("XTENSION", "BINTABLE"), card("BITPIX", 8), card("NAXIS", 2), card("NAXIS1", 8 * n),
           card("NAXIS2", 1), card("PCOUNT", 0), card("GCOUNT", 1), card("TFIELDS", 2),
           card("TTYPE1", "WAVE"), card("TFORM1", f"{n}E"), card("TTYPE2", "FLUX"), card("TFORM2", f"{n}E")]
    data = wave.astype(">f4").tobytes() + flux.astype(">f4").tobytes()
    data += b"\0" * ((2880 - len(data) % 2880) % 2880)
    path.write_bytes(block(prim) + block(ext) + data)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=str(ROOT / "cache" / "spectra"))
    a = ap.parse_args()
    spec = shard_spec(KEY, ROOT / "shards.json")
    out = HERE / "fixtures" / "spectra"
    out.mkdir(parents=True, exist_ok=True)
    kept = []
    for dp in spec["spectra"][::4] + spec["spectra"][1::4]:   # spread over the block's time span
        raw = (Path(a.input) / archives.cache_name(dp)).read_bytes()
        s = archives.read_adp(raw)
        h = s["header"]
        if not isinstance(h.get("SNR"), (int, float)) or h["SNR"] < search.SNR_MIN:
            continue
        m = (s["wave"] >= LAM_LO - 1) & (s["wave"] <= LAM_HI + 1)
        write_fits(out / archives.cache_name(dp), h, s["wave"][m], s["flux"][m])
        kept.append(dp)
        if len(kept) == N_SPECTRA:
            break
    fspec = dict(spec, spectra=kept, band=[LAM_LO, LAM_HI])
    (HERE / "fixtures" / "shards.json").write_text(json.dumps({KEY: fspec}, indent=1) + "\n", encoding="utf-8")
    size = sum(p.stat().st_size for p in out.iterdir())
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        search.main(["--shard", KEY, "--input", str(out), "--out", tmp,
                     "--shards-file", str(HERE / "fixtures" / "shards.json")])
        from opensetikit import canonical
        dig = canonical.digest(Path(tmp) / f"{KEY}.csv")
    (HERE / "fixtures" / "expected.json").write_text(json.dumps({"digest": dig}) + chr(10), encoding="utf-8")
    print(f"wrote {len(kept)} spectra, {size / 1e3:.0f} kB, fixture digest {dig}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
