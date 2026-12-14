"""Public archive retrieval instructions. The service never submits a query to an archive."""
from datetime import date
from hashlib import sha256
import json
import re
from urllib.parse import unquote, urlsplit

from .export import _text, _url, _PRIVATE_LINK

FIELDS = ("endpoint", "release", "language", "text", "retrieved", "rows", "parameters", "inputs", "result_sha256")
EXTENSIONS = {"ADQL": "adql", "SQL": "sql", "HTTP": "txt"}
GUIDE = ("For a large public catalogue, share the complete query instead of uploading the raw rows. "
         "Use queries in execution order. Include every join, filter, parameter, row cap and required input. "
         "Attach the analysis code and small derived results. Never include access tokens.")


def validate(items):
    if not isinstance(items, list) or len(items) > 20:
        raise ValueError("queries must be a list of at most 20 archive queries")
    result = []
    size = 0
    for i, item in enumerate(items, 1):
        label = f"queries[{i-1}]"
        if not isinstance(item, dict) or item.keys() - set(FIELDS) - {"query_sha256"}:
            raise ValueError(f"{label} must use only {', '.join(FIELDS)}")
        for key, limit in (("endpoint", 1000), ("release", 200), ("language", 4), ("text", 65536),
                           ("retrieved", 10), ("parameters", 4000), ("inputs", 4000), ("result_sha256", 64)):
            if key not in item and key in ("parameters", "inputs", "result_sha256"):
                continue
            v = item.get(key)
            if not isinstance(v, str) or not v.strip() or len(v) > limit or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", v):
                raise ValueError(f"{label}.{key} must be nonempty text up to {limit} characters")
            if (_text(v) != v or _PRIVATE_LINK.search("?" + unquote(v))
                    or re.search(r"(?i)\b(?:authorization\s*:|bearer\s+\S+|(?:api[-_]?key|password|access_token)\s*[:=])", v)):
                raise ValueError(f"{label}.{key} must be public and free of credentials")
            size += len(v.encode())
        if size > 256 * 1024:
            raise ValueError("Combined archive queries exceed 256 KiB")
        endpoint = item["endpoint"]
        if (not _url(endpoint) or not endpoint.startswith("https://") or re.search(r"[\s?#]", endpoint)
                or urlsplit(endpoint).fragment):
            raise ValueError(f"{label}.endpoint must be a public HTTPS service URL without parameters")
        language = item["language"].upper()
        if language not in EXTENSIONS:
            raise ValueError(f"{label}.language must be ADQL, SQL or HTTP")
        if type(item.get("rows")) is not int or not 0 <= item["rows"] < 2**63:
            raise ValueError(f"{label}.rows must be the nonnegative returned row count")
        try:
            if date.fromisoformat(item["retrieved"]).isoformat() != item["retrieved"]:
                raise ValueError
        except ValueError:
            raise ValueError(f"{label}.retrieved must be YYYY-MM-DD") from None
        if "result_sha256" in item and not re.fullmatch(r"[0-9a-f]{64}", item["result_sha256"]):
            raise ValueError(f"{label}.result_sha256 must be a lowercase SHA-256 digest")
        digest = sha256(item["text"].encode()).hexdigest()
        if item.get("query_sha256", digest) != digest:
            raise ValueError(f"{label}.query_sha256 does not match the supplied query text")
        result.append(dict(item, language=language, query_sha256=digest))
    return result


def manifest(queries):
    return (json.dumps(queries, ensure_ascii=False, indent=2) + "\n").encode()
