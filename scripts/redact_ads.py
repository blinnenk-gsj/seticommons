"""Write a copy of seed/corpus/papers.jsonl with ADS-only details removed (openseti.licensing), for the public
repository. Usage: python scripts/redact_ads.py <in.jsonl> <out.jsonl>. The full file can be rebuilt with your own
NASA ADS token: scripts/corpus/ads.py, then scripts/corpus/build_corpus.py."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from openseti.licensing import ads_only, redact  # noqa: E402

src, dst = Path(sys.argv[1]), Path(sys.argv[2])
n = r = 0
lines = []
for line in src.read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    d = json.loads(line)
    n += 1
    if ads_only(d):
        r += 1
    lines.append(json.dumps(redact(d), ensure_ascii=False))
dst.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"{n} records, {r} with ADS-only details withheld")
