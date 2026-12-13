"""Reproduce the C-00055 sampling result. Requires astropy and numpy. Reads one public SPOC file."""
import hashlib
import io
from urllib.request import urlopen

import numpy as np
from astropy.io import fits

URL = ("https://stpubdata.s3.amazonaws.com/tess/public/tid/s0008/0000/0002/7961/4617/"
       "tess2019032160000-s0008-0000000279614617-0136-s_lc.fits")


def measure(table):
    t, flux, q, cadence = (np.asarray(table[k]) for k in ("TIME", "PDCSAP_FLUX", "QUALITY", "CADENCENO"))
    if not np.all(np.diff(cadence) > 0):
        raise ValueError("Expected increasing cadence numbers")
    finite = np.isfinite(t) & np.isfinite(flux)
    indices = np.flatnonzero(finite)
    a, b = indices[np.diff(t[indices]).argmax():][:2]
    clean = indices[q[indices] == 0]
    # Control at the rounded decimal year, not a high-precision ephemeris.
    control = 1484.5 + .14 * 365
    nearest = clean[np.abs(t[clean] - control).argmin()]
    return {"six_hour_bins": np.histogram(t[finite], np.arange(1527., 1537.01, .25))[0].tolist(),
            "rows": len(t), "finite": len(indices), "quality_zero": len(clean),
            "cadences": [int(cadence[a]), int(cadence[b])], "missing": int(b-a-1),
            "times_btjd": [float(t[a]), float(t[b])], "gap_days": float(t[b]-t[a]),
            "nearest_clean_btjd": float(t[nearest])}


if __name__ == "__main__":
    with urlopen(URL, timeout=60) as reply:
        data = reply.read(16_000_000)
    print("SHA256", hashlib.sha256(data).hexdigest())
    with fits.open(io.BytesIO(data)) as hdus:
        if hdus[0].header["TICID"] != 279614617 or hdus[0].header["SECTOR"] != 8:
            raise ValueError("Wrong target or sector")
        result = measure(hdus["LIGHTCURVE"].data)
    print(result)
    if (result["cadences"] != [217159, 221431] or result["finite"] != 12921 or
            result["missing"] != 4271 or abs(result["gap_days"] - 5.933314) > 0.000001):
        raise SystemExit("The file differs from the published calculation. Check the version and selection.")
