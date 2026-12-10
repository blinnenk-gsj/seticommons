"""Minimal synchronous TAP client (standard library only). Sends only the query and a generic User-Agent."""
from __future__ import annotations

import csv
import io
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import USER_AGENT

GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap"


def tap_sync(adql: str, url: str = GAIA_TAP, timeout: float = 300, retries: int = 3) -> list[dict]:
    """Run an ADQL query on a TAP service and return the rows as dicts of strings (CSV result).
    Busy archives answer 502/503/504 now and then; those are retried with a growing pause."""
    data = urllib.parse.urlencode({"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql}).encode()
    req = urllib.request.Request(url.rstrip("/") + "/sync", data=data, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                text = r.read().decode("utf-8")
            return list(csv.DictReader(io.StringIO(text)))
        except urllib.error.HTTPError as e:
            if e.code in (502, 503, 504) and attempt < retries:
                time.sleep(10 * (attempt + 1))
                continue
            msg = re.sub(r"<style.*?</style>|<[^>]+>", " ", e.read()[:4000].decode("utf-8", "replace"), flags=re.S)
            raise RuntimeError(f"TAP query failed with HTTP {e.code}: {' '.join(msg.split())[:400]}") from None
    raise AssertionError("unreachable")


def read_csv(path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
