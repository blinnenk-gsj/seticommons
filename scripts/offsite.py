"""Pull the latest complete VM backup to Windows. Only encrypted archives touch the disk."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tarfile
import time
import zipfile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path.home() / ".seticommons-backups"
REMOTE = "/var/backups/openseti/"
STAMP = r"(\d{8}T\d{6}Z(?:-pre-deploy)?)"
MAGIC = b"SETI1"
SYSTEM = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"


def protect(data, decrypt=False):
    method = "Unprotect" if decrypt else "Protect"
    code = ("Add-Type -AssemblyName System.Security;"
            "$x=[Convert]::FromBase64String([Console]::ReadLine());"
            f"$y=[Security.Cryptography.ProtectedData]::{method}($x,$null,'CurrentUser');"
            "if (!$y) {exit 1};[Console]::WriteLine([Convert]::ToBase64String($y))")
    return base64.b64decode(subprocess.check_output(
        [str(SYSTEM / "WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-NonInteractive", "-Command", code],
        input=base64.b64encode(data)+b"\n", timeout=25).strip(), validate=True)


def seal(payload, label):
    key = AESGCM.generate_key(bit_length=256)
    wrapped, nonce = protect(key), secrets.token_bytes(12)
    header = MAGIC + len(wrapped).to_bytes(4, "big") + wrapped + nonce
    return header + AESGCM(key).encrypt(nonce, payload, header + label.encode())


def unseal(data, label):
    n = 9 + int.from_bytes(data[5:9], "big")
    if not data.startswith(MAGIC) or n > 16384 or len(data) < n + 28:
        raise ValueError("Invalid archive format")
    return AESGCM(protect(data[9:n], True)).decrypt(data[n:n+12], data[n+12:], data[:n+12] + label.encode())


def ssh(host, command, data=b""):
    if not re.fullmatch(r"[a-z0-9_]+@[a-zA-Z0-9.-]+", host):
        raise ValueError("Expected user@host")
    return subprocess.check_output([str(SYSTEM / "OpenSSH/ssh.exe"), "-oBatchMode=yes",
                                    "-oStrictHostKeyChecking=yes", "-oConnectTimeout=10", host, command],
                                   input=data, timeout=360)


def latest(names):
    stamps = [m[1] for name in names if (m := re.fullmatch("openseti-db-" + STAMP + r"\.dump", name))
              and f"openseti-appdata-{m[1]}.tar.gz" in names]
    return max(stamps)


def age(stamp):
    return (datetime.now(timezone.utc) - datetime.strptime(stamp[:16], "%Y%m%dT%H%M%SZ")
            .replace(tzinfo=timezone.utc)).total_seconds() / 3600


def read(path):
    with zipfile.ZipFile(io.BytesIO(unseal(path.read_bytes(), path.name))) as archive:
        dump, app = archive.read("database.dump"), archive.read("appdata.tar.gz")
    if not dump.startswith(b"PGDMP"):
        raise ValueError("Not a pg_dump")
    with tarfile.open(fileobj=io.BytesIO(app), mode="r:gz") as tf:
        for item in tf:
            if item.isfile() and len(tf.extractfile(item).read()) != item.size:
                raise ValueError("Invalid appdata")
    return dump, app


def pull(host):
    ROOT.mkdir(exist_ok=True)
    stamp = latest(ssh(host, "sudo -n ls -1 " + REMOTE).decode().splitlines())
    if not -0.1 <= age(stamp) < 36:
        raise RuntimeError("VM backup stale or invalid")
    path = ROOT / (stamp + ".seti")
    if not path.exists():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            for key, name in (("database.dump", f"openseti-db-{stamp}.dump"),
                              ("appdata.tar.gz", f"openseti-appdata-{stamp}.tar.gz")):
                sha = ssh(host, "sudo -n sha256sum " + REMOTE + name).split()[0].decode()
                data = ssh(host, "sudo -n cat " + REMOTE + name)
                if hashlib.sha256(data).hexdigest() != sha:
                    raise ValueError("Transfer checksum mismatch")
                archive.writestr(key, data)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(seal(buf.getvalue(), path.name))
        if unseal(tmp.read_bytes(), path.name) != buf.getvalue():
            raise ValueError("Round trip failed")
        tmp.replace(path)
    read(path)
    for old in ROOT.glob("*.seti"):
        if (m := re.fullmatch(STAMP + r"\.seti", old.name)) and age(m[1]) > 24*30:
            old.unlink()
    return path


def drill(host, path, expected):
    """Restore only into a new disposable, network-isolated container on the source VM."""
    dump, _ = read(path)
    name = "seti-drill-" + secrets.token_hex(8)
    cli = "sudo -n docker exec -i " + name + " "
    ssh(host, "sudo -n docker run -d --name " + name + " --network none --memory 2g "
        "--tmpfs /var/lib/postgresql/data:rw,size=1g -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16-alpine")
    try:
        ssh(host, cli + "sh -c 'until pg_isready -h 127.0.0.1 -U postgres >/dev/null; do sleep 1; done'")
        ssh(host, cli + "pg_restore --exit-on-error --no-owner --no-privileges -U postgres -d postgres", dump)
        query = ("select count(*) from contributions; "
                 "select count(*), count(*) filter(where encode(sha256(data),'hex')<>sha256) "
                 "from (select sha256,data from files union all select sha256,data from pipeline_blobs) f; "
                 "select json_build_object('title',title,'problem',problem_id,'status',status) "
                 "from contributions where id=55;")
        rows = ssh(host, cli + "psql -X -At -v ON_ERROR_STOP=1 -U postgres", query.encode()).decode().splitlines()
        if int(rows[0]) != expected or rows[1].split("|")[1] != "0":
            raise ValueError("Restored report count or file hash mismatch")
        import httpx
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        signed = httpx.get("https://seticommons.org/api/v1/certificates/55", timeout=20).raise_for_status().json()
        cert = signed["certificate"]
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode("j+8TubAEjmQsAHrXiQY3aJhMb/OHnJEmKsC5i+58Rls="))
        key.verify(base64.b64decode(signed["signature"]),
                   json.dumps(cert, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
        if cert["contribution"] != "C-00055" or any(cert[k] != v for k, v in json.loads(rows[2]).items()):
            raise ValueError("Current certificate differs from restored report")
        print("Restored", rows[0], "reports,", rows[1].split("|")[0], "file hashes and verified C-00055")
    finally:
        ssh(host, "sudo -n docker rm -f " + name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--drill-count", type=int)
    parser.add_argument("--alert", action="store_true")
    args = parser.parse_args()
    try:
        path = pull(args.host)
        (ROOT / "last-success.json").write_text(json.dumps({"file": path.name, "verified": int(time.time())}))
        print("Authenticated", path.name, path.stat().st_size)
    except Exception:
        if args.alert:
            stamps = [m[1] for p in ROOT.glob("*.seti") if (m := re.fullmatch(STAMP + r"\.seti", p.name))]
            if not stamps or age(max(stamps)) >= 36:
                import ctypes
                ctypes.windll.user32.MessageBoxW(0, "No fresh encrypted backup. Check the scheduled task.",
                                                 "SETI Commons backup overdue", 48)
        raise
    if args.drill_count is not None:
        drill(args.host, path, args.drill_count)


if __name__ == "__main__":
    main()
