"""Rebuild openseti/static/voyager.bin, the recording at the top of the homepage.

Source: Breakthrough Listen open data, Voyager 1 observed with the Green Bank Telescope on 19 September 2016.
Only the header and a narrow band around the carrier are requested, about 40 KB of a 64 MB file. Needs NumPy.

The output holds 16 rows (time) by 640 columns (frequency, rising to the right), one byte each. A byte b stands
for a power of 2 ** (b / 28 - 3) times the median of its row.
"""
import struct
import sys
import urllib.request
from pathlib import Path

import numpy as np

URL = "http://blpd0.ssl.berkeley.edu/Voyager_data/Voyager1.single_coarse.fine_res.fil"
CARRIER_MHZ, COLUMNS, ROWS = 8419.29698, 640, 16


def read(start: int, size: int) -> bytes:
    request = urllib.request.Request(URL, headers={"Range": f"bytes={start}-{start + size - 1}"})
    with urllib.request.urlopen(request, timeout=30) as response:
        if response.status != 206:
            raise SystemExit("The archive ignored the byte range")
        return response.read(size)


def number(header: bytes, key: str, kind: str = "<d"):
    tag = struct.pack("<i", len(key)) + key.encode()
    return struct.unpack_from(kind, header, header.index(tag) + len(tag))[0]


def main() -> None:
    raw = read(0, 1024)
    header = raw[:raw.index(b"HEADER_END") + 10]
    channels, first, step = number(header, "nchans", "<i"), number(header, "fch1"), number(header, "foff")
    start = round((CARRIER_MHZ - first) / step) - COLUMNS // 2
    rows = np.array([np.frombuffer(read(len(header) + (t * channels + start) * 4, COLUMNS * 4), "<f4")
                     for t in range(ROWS)])
    power = rows / np.median(rows, axis=1, keepdims=True)
    if step < 0:
        power = power[:, ::-1]
    data = np.clip(np.round((np.log2(np.maximum(power, 1e-3)) + 3) * 28), 0, 255).astype(np.uint8)
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parents[1] / "openseti/static/voyager.bin"
    out.write_bytes(data.tobytes())
    peaks = data.argmax(axis=1)
    print(f"{out}: {data.size} bytes; {abs(step) * 1e6:.4f} Hz by {number(header, 'tsamp'):.3f} s; "
          f"carrier moves from column {peaks[0]} to {peaks[-1]}")


if __name__ == "__main__":
    main()
