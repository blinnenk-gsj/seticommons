"""Rebuild openseti/static/sky/*.webp, the survey images on the homepage and /findings.

Each is a cutout centred on a target of volunteer work, made by the CDS hips2fits service from an open sky survey.
Credits are in openseti/pictures.py. Needs Pillow and httpx. Pass names to rebuild only those.
"""
import io
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from PIL import Image

sys.path.insert(0, str(Path(__file__).parents[1]))
from openseti.pictures import PICTURES  # noqa: E402

SERVICE = "https://alasky.cds.unistra.fr/hips-image-services/hips2fits"
OUT = Path(__file__).parents[1] / "openseti/static/sky"


def fetch(name: str) -> str:
    p = PICTURES[name]
    reply = httpx.get(SERVICE, timeout=45, params={
        "hips": p["survey"], "ra": p["ra"], "dec": p["dec"], "fov": p["fov"],
        "width": 1080, "height": 720, "projection": "TAN", "format": "jpg"})
    reply.raise_for_status()
    image = Image.open(io.BytesIO(reply.content)).convert("RGB").resize((810, 540), Image.LANCZOS)
    path = OUT / f"{name}.webp"
    image.save(path, quality=78, method=6)
    return f"{name}: {path.stat().st_size // 1024} KB"


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    with ThreadPoolExecutor(8) as pool:
        print(*pool.map(fetch, sys.argv[1:] or PICTURES), sep="\n")
