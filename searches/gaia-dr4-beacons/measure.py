"""Run a Python script in this process and report wall time, CPU time (all threads) and peak RAM. Used to measure
the per-shard cost in README.md. (Measuring a child process does not work with a venv's python.exe on Windows,
which is a launcher that starts the real interpreter as a grandchild.)

    python measure.py search.py --shard cc-0102-001-003 --out out
"""
import json
import os
import runpy
import sys
import time


def stats() -> dict:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        h = k32.GetCurrentProcess()
        psapi = ctypes.WinDLL("psapi")
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        m = PMC()
        m.cb = ctypes.sizeof(PMC)
        psapi.GetProcessMemoryInfo(h, ctypes.byref(m), m.cb)
        ft = [wintypes.FILETIME() for _ in range(4)]
        k32.GetProcessTimes(h, *[ctypes.byref(f) for f in ft])
        tick = lambda f: ((f.dwHighDateTime << 32) | f.dwLowDateTime) / 1e7   # noqa: E731
        return {"cpu_s": round(tick(ft[2]) + tick(ft[3]), 1), "peak_ram_mb": round(m.PeakWorkingSetSize / 1e6, 1)}
    import resource
    ru = resource.getrusage(resource.RUSAGE_SELF)
    scale = 1e3 if sys.platform != "darwin" else 1.0
    return {"cpu_s": round(ru.ru_utime + ru.ru_stime, 1), "peak_ram_mb": round(ru.ru_maxrss * scale / 1e6, 1)}


def main():
    script = sys.argv[1]
    sys.argv = sys.argv[1:]
    sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
    t0 = time.time()
    code = 0
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as e:
        code = e.code or 0
    print("MEASURE " + json.dumps({"exit": code, "wall_s": round(time.time() - t0, 1), **stats()}), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
