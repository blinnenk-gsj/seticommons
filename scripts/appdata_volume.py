"""Resolve the named /data volume without printing any sensitive Compose settings."""
from __future__ import annotations

import json
import re
import sys


def appdata_volume(config: dict) -> str:
    for service in ("app", "app2"):
        mounts = [v for v in config["services"][service]["volumes"] if v.get("target") == "/data"]
        if len(mounts) != 1 or mounts[0].get("type") != "volume" or mounts[0].get("source") != "appdata":
            raise ValueError("Unexpected application data mount")
    volume = config["volumes"]["appdata"]["name"]
    if not isinstance(volume, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]+", volume):
        raise ValueError("Unexpected volume name")
    return volume


if __name__ == "__main__":
    try:
        print(appdata_volume(json.load(sys.stdin)))
    except (KeyError, AttributeError, ValueError, TypeError):
        sys.exit("Cannot confirm the application data volume in Docker Compose. Stopping.")
