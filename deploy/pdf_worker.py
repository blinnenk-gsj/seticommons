"""Offline, single-job AASTeX compiler. Only reachable over the private app socket."""
from collections import OrderedDict
import hashlib
import os
from pathlib import Path
import resource
import socketserver
import subprocess
import tempfile

SOCKET = Path("/renderer/pdf.sock")
CACHE = OrderedDict()
MAX_SOURCE = 3 << 20
MAX_PDF = 8 << 20


def limits():
    resource.setrlimit(resource.RLIMIT_CPU, (5, 6))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_PDF, MAX_PDF))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def render(source):
    key = hashlib.sha256(source).digest()
    if key in CACHE:
        CACHE.move_to_end(key)
        return CACHE[key]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "draft.tex").write_bytes(source)
        for _ in range(2):
            subprocess.run(
                ["pdflatex", "-no-shell-escape", "-halt-on-error", "-interaction=batchmode", "draft.tex"],
                cwd=tmp, timeout=8, check=True, preexec_fn=limits, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin", "HOME": tmp, "openin_any": "p", "openout_any": "p",
                     "TEXMFOUTPUT": tmp, "TZ": "UTC"})
        data = (root / "draft.pdf").read_bytes()
    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise ValueError("invalid PDF")
    CACHE[key] = data
    while len(CACHE) > 256 or sum(map(len, CACHE.values())) > 64 << 20:
        CACHE.popitem(last=False)
    return data


class Job(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self):
        try:
            n = int.from_bytes(self.rfile.read(4), "big")
            if 0 < n <= MAX_SOURCE:
                source = self.rfile.read(n)
                if len(source) == n and source.startswith(b"% SETI Commons working draft."):
                    self.wfile.write(render(source))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            print("PDF job failed:", type(error).__name__, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    SOCKET.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(SOCKET), Job) as server:
        server.serve_forever()
