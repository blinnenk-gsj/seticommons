"""Run search.py on one shard and report wall time, CPU time, peak RAM and bytes downloaded.

    python measure.py --shard s02-Barnard-s-Star [search.py options]
"""
from __future__ import annotations

import json
import sys
import time

import archives
import search


def peak_rss_mb() -> float | None:
    try:
        import resource   # Unix
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return r / 1024.0 if sys.platform != "darwin" else r / 1048576.0
    except ImportError:
        pass
    try:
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
        k32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if not psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb):
            return None
        return c.PeakWorkingSetSize / 1048576.0
    except Exception:
        return None


if __name__ == "__main__":
    t0, c0 = time.time(), time.process_time()
    rc = search.main(sys.argv[1:])
    print("measure: " + json.dumps({"wall_s": round(time.time() - t0, 1), "cpu_s": round(time.process_time() - c0, 1),
                                    "peak_rss_mb": round(peak_rss_mb() or -1, 1),
                                    "download_mb": round(archives.STATS["bytes"] / 1e6, 2),
                                    "requests": archives.STATS["requests"],
                                    "http_seconds": round(archives.STATS["seconds"], 1)}))
    sys.exit(rc)
