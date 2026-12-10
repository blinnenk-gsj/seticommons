"""Dedispersion and single-pulse detection for the BL negative-DM pulse search (numpy only).

FDMT (fast dispersion measure transform, Zackay & Ofek 2017, ApJ 835, 11) over positive delays; negative DMs are
searched by running the same transform on the time-reversed data. Then boxcar matched filters, a robust S/N per
DM trial and width, and the maximum over DM at each band-centre arrival time.

Conventions: channel 0 is the lowest frequency; the FDMT output row d is the total delay in samples between the
top and the bottom of the band, and its time index is the arrival time at the bottom of the band. A pulse's
reference time t_c is its arrival time at the band-centre frequency f_c = (f_lo + f_hi) / 2 (channel centres).
"""
from __future__ import annotations

import math

import numpy as np

K_DM = 4.148808e3   # dispersion constant, s MHz^2 pc^-1 cm^3


def fdmt(img: np.ndarray, f_min: float, f_max: float, max_dt: int) -> np.ndarray:
    """FDMT of img (n_chan, n_t), channel 0 lowest; f_min/f_max are the band edges (MHz). Returns (max_dt, n_t):
    row d sums along the dispersion curve whose bottom-of-band arrival is at t and top-of-band arrival at t - d.
    n_chan must be a power of two."""
    n_f, n_t = img.shape
    if n_f & (n_f - 1):
        raise ValueError("FDMT needs a power-of-two number of channels")
    inv = 1.0 / f_min ** 2 - 1.0 / f_max ** 2
    df = (f_max - f_min) / n_f
    dt0 = int(math.ceil((max_dt - 1) * (1.0 / f_min ** 2 - 1.0 / (f_min + df) ** 2) / inv))
    state = np.zeros((n_f, dt0 + 1, n_t), dtype=np.float32)
    state[:, 0, :] = img
    for i in range(1, dt0 + 1):
        state[:, i, i:] = state[:, i - 1, i:] + img[:, :-i]
    for it in range(1, int(round(math.log2(n_f))) + 1):
        state = _fdmt_iteration(state, max_dt, n_f, f_min, f_max, it)
    return state[0]


def _fdmt_iteration(inp: np.ndarray, max_dt: int, n_f: int, f_min: float, f_max: float, it: int) -> np.ndarray:
    n_sub = inp.shape[0] // 2
    n_t = inp.shape[2]
    inv = 1.0 / f_min ** 2 - 1.0 / f_max ** 2
    dF = (f_max - f_min) / n_f
    delta_f = 2 ** it * dF
    dt_out = int(math.ceil((max_dt - 1) * (1.0 / f_min ** 2 - 1.0 / (f_min + delta_f) ** 2) / inv))
    out = np.zeros((n_sub, dt_out + 1, n_t), dtype=np.float32)
    corr = dF / 2.0
    for i_f in range(n_sub):
        f_start = (f_max - f_min) / n_sub * i_f + f_min
        f_end = (f_max - f_min) / n_sub * (i_f + 1) + f_min
        f_mid = (f_end - f_start) / 2.0 + f_start - corr
        f_mid_l = (f_end - f_start) / 2.0 + f_start + corr
        dt_local = int(math.ceil((max_dt - 1) * (1.0 / f_start ** 2 - 1.0 / f_end ** 2) / inv))
        span = 1.0 / f_end ** 2 - 1.0 / f_start ** 2
        lo, hi = inp[2 * i_f], inp[2 * i_f + 1]
        for i_dt in range(min(dt_local, dt_out) + 1):
            d_mid = int(round(i_dt * (1.0 / f_mid ** 2 - 1.0 / f_start ** 2) / span))
            d_mid_l = int(round(i_dt * (1.0 / f_mid_l ** 2 - 1.0 / f_start ** 2) / span))
            d_rest = i_dt - d_mid_l
            row = out[i_f, i_dt]
            row[:d_mid_l] = lo[d_mid, :d_mid_l]
            row[d_mid_l:] = lo[d_mid, d_mid_l:] + hi[d_rest, :n_t - d_mid_l]
    return out


def band(f_lo_c: float, f_hi_c: float, n_chan: int) -> dict:
    """Band geometry from the lowest and highest channel centres (MHz)."""
    df = (f_hi_c - f_lo_c) / (n_chan - 1)
    f_min, f_max = f_lo_c - df / 2, f_hi_c + df / 2
    f_c = (f_lo_c + f_hi_c) / 2
    freqs = f_lo_c + df * np.arange(n_chan)
    return {"df": df, "f_min": f_min, "f_max": f_max, "f_c": f_c, "freqs": freqs,
            "frac_c": (1 / f_min ** 2 - 1 / f_c ** 2) / (1 / f_min ** 2 - 1 / f_max ** 2),
            "k_band": K_DM * (1 / f_min ** 2 - 1 / f_max ** 2)}   # seconds of sweep per unit DM


def max_delay(bd: dict, dm_limit: float, dt: float) -> int:
    return int(math.ceil(dm_limit * bd["k_band"] / dt)) + 1


def robust_sd(x: np.ndarray, axis=-1):
    med = np.median(x, axis=axis, keepdims=True)
    return med, 1.4826 * np.median(np.abs(x - med), axis=axis, keepdims=True)


def normalise(x: np.ndarray, clip: float, impulsive_frac: float):
    """x (n_t, n_chan) raw block -> z (n_chan, n_t) float32: per channel (x - median) / robust sd, clipped,
    bad channels zeroed, then the common mode removed (zero-DM filter with a gain per channel): m(t) = mean over
    good channels, and each channel loses beta_c (m(t) - mean m), beta_c fitted by least squares over the block.
    Returns z and the stats (median, sd, good mask, beta) so the same normalisation can be applied again."""
    xf = x.astype(np.float32)
    med = np.median(xf, axis=0)
    sd = 1.4826 * np.median(np.abs(xf - med), axis=0)
    good = sd > 0
    z = np.zeros_like(xf)
    z[:, good] = (xf[:, good] - med[good]) / sd[good]
    good &= (np.abs(z) > 5).mean(axis=0) <= impulsive_frac
    beta = np.zeros(x.shape[1], dtype=np.float64)
    if good.any():
        zc = np.clip(z[:, good], -clip, clip).astype(np.float64)
        m = zc.mean(axis=1)
        m -= m.mean()
        mm = float(m @ m)
        if mm > 0:
            beta[good] = (m @ (zc - zc.mean(axis=0))) / mm
    return apply_norm(x, med, sd, good, clip, beta=beta), (med, sd, good, beta)


def apply_norm(x: np.ndarray, med, sd, good, clip: float, beta=None, zero_dm: bool = True) -> np.ndarray:
    """Apply stored normalisation to raw rows x (n_t, n_chan); with zero_dm the common mode of these rows is
    removed with the stored gains beta (beta None: plain mean subtraction)."""
    xf = x.astype(np.float32)
    z = np.zeros_like(xf)
    if good.any():
        z[:, good] = np.clip((xf[:, good] - med[good]) / sd[good], -clip, clip)
        if zero_dm:
            m = z[:, good].mean(axis=1, keepdims=True)
            if beta is None:
                z[:, good] -= m
            else:
                z[:, good] -= ((m - m.mean()) * beta[good][None, :]).astype(np.float32)
    return np.ascontiguousarray(z.T)


def snr_planes(y: np.ndarray, widths, stat_slice: slice):
    """For each width w: (cumsum boxcar ending at t, normalised by a robust per-row median and sd measured on
    every 4th sample of stat_slice). Returns {w: float32 array (n_rows, n_t)}; the first w samples are invalid."""
    cs = np.zeros((y.shape[0], y.shape[1] + 1), dtype=np.float64)
    np.cumsum(y, axis=1, out=cs[:, 1:])
    out = {}
    for w in widths:
        b = np.zeros_like(y)
        b[:, w:] = (cs[:, w + 1:] - cs[:, 1:-w]).astype(np.float32)
        sub = b[:, stat_slice][:, ::4]
        med, sd = robust_sd(sub, axis=1)
        sd[sd <= 0] = np.inf
        out[w] = (b - med) / sd
    return out


def dedisperse_at(z: np.ndarray, freqs: np.ndarray, f_ref: float, dm: float, dt: float, t_ref: np.ndarray,
                  chan_groups: list[np.ndarray]) -> np.ndarray:
    """Brute-force dedispersion of z (n_chan, n_t) at one DM: for each channel group, the sum over its channels of
    z[c, t + delay_c] at the reference times t_ref (arrival times at f_ref). Returns (n_groups, len(t_ref))."""
    delays = np.rint(K_DM * dm * (1 / freqs ** 2 - 1 / f_ref ** 2) / dt).astype(np.int64)
    n_t = z.shape[1]
    idx = t_ref[None, :] + delays[:, None]
    ok = (idx >= 0) & (idx < n_t)
    vals = np.where(ok, z[np.arange(z.shape[0])[:, None], np.clip(idx, 0, n_t - 1)], 0.0).astype(np.float64)
    return np.stack([vals[chans].sum(axis=0) if len(chans) else np.zeros(len(t_ref)) for chans in chan_groups])
