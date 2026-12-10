"""Access log: one file per UTC day under <data_dir>/logs (access-YYYY-MM-DD.log), deleted after
config.log_retention_days (default 90), as /privacy states. Every worker process appends whole lines to the same
day's file (append mode), so no process rotates or renames files under another; maintenance deletes old days."""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
from pathlib import Path

from . import config

_NAME = re.compile(r"^access-(\d{4}-\d{2}-\d{2})\.log$")


def log_dir() -> Path:
    return Path(config.settings.data_dir) / "logs"


class DailyFileHandler(logging.Handler):
    """Writes each record to access-<UTC date>.log, opening the file per write (cheap at our request rates and safe
    across worker processes)."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record) + "\n"
            d = log_dir()
            d.mkdir(parents=True, exist_ok=True)
            day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
            fd = os.open(d / f"access-{day}.log", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
            try:
                os.write(fd, line.encode("utf-8", "replace"))
            finally:
                os.close(fd)
        except Exception:
            self.handleError(record)


def attach(logger: logging.Logger) -> None:
    if any(isinstance(h, DailyFileHandler) for h in logger.handlers):
        return
    h = DailyFileHandler()
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(h)
    logger.propagate = False   # request lines (with client addresses) go only to the dated files


def prune(today: dt.date | None = None) -> int:
    """Delete access-log files older than the retention period. Returns how many were removed."""
    keep = max(1, int(config.settings.log_retention_days))
    today = today or dt.datetime.now(dt.timezone.utc).date()
    n = 0
    d = log_dir()
    if not d.is_dir():
        return 0
    for f in d.iterdir():
        m = _NAME.match(f.name)
        if m and (today - dt.date.fromisoformat(m.group(1))).days >= keep:
            try:
                f.unlink()
                n += 1
            except OSError:
                pass
    return n
