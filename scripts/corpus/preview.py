"""Build the homepage illustration from the published layout and citation list.

Run after refreshing either seed file. No titles, paper IDs or live report data are shipped.
The full interactive /network view still uses the verified graph API.
"""
from collections import Counter
from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
import struct

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "seed" / "corpus"
OUTPUT = ROOT / "openseti" / "static" / "network-preview.bin"


def build() -> bytes:
    layout = json.loads((CORPUS / "network.json").read_text(encoding="utf8"))["pos"]
    points = sorted(pid for pid, (_, _, group) in layout.items() if group >= 0)
    indices = {pid: i for i, pid in enumerate(points)}
    links = []
    counts = Counter()
    for line in (CORPUS / "citations.tsv").read_text(encoding="utf8").splitlines():
        source, target = line.split("\t")
        if source in indices and target in indices and source != target:
            links.append((source, target))
            counts[target] += 1
    # Two coordinate bytes, four bits each for cluster and radius. Scale uniformly
    # about the layout origin. Only use actual links, sampled without file-order bias.
    scale = 126 / max(abs(v) for pid in points for v in layout[pid][:2])
    data = bytearray(struct.pack("<H", len(points)))
    for pid in points:
        x, y, group = layout[pid]
        radius = min(15, round(sqrt(counts[pid])))
        data.extend((127 + round(x * scale), 127 + round(y * scale), group * 16 + radius))
    for source, target in sorted(links, key=lambda e: sha256("\t".join(e).encode()).digest())[:768]:
        data.extend(struct.pack("<HH", indices[source], indices[target]))
    return bytes(data)


if __name__ == "__main__":
    OUTPUT.write_bytes(build())
