"""Run one shard and report its cost: bytes downloaded, requests, wall time, CPU time and peak memory.

    python measure.py --shard hpx4-1000 [--save-input cache] [--out out]

Peak memory is the process's peak working set (Windows, GetProcessMemoryInfo) or maximum resident set size
(Linux/macOS, getrusage).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import irdata   # noqa: E402
import search   # noqa: E402


def peak_mb() -> float | None:
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            c = PMC()
            c.cb = ctypes.sizeof(PMC)
            k32 = ctypes.WinDLL("kernel32")
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
            k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
            if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
                return None
            return c.PeakWorkingSetSize / 2 ** 20
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / 2 ** 20 if sys.platform == "darwin" else r / 1024
    except Exception:   # noqa: BLE001
        return None


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    irdata.Counter.reset()
    t0, c0 = time.time(), time.process_time()
    rc = search.main(argv)
    res = {"wall_s": round(time.time() - t0, 1), "cpu_s": round(time.process_time() - c0, 2),
           "peak_ram_mb": None if peak_mb() is None else round(peak_mb(), 1),
           "download_mb": round(irdata.Counter.nbytes / 1e6, 3),
           "upload_mb": round(irdata.Counter.upbytes / 1e6, 3), "requests": irdata.Counter.ncalls}
    print("cost: " + json.dumps(res))
    return rc


if __name__ == "__main__":
    sys.exit(main())
