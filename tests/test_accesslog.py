import datetime as dt
import logging

from openseti import accesslog, config


def test_daily_files_and_prune(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(config.settings, "log_retention_days", 90)
    lg = logging.getLogger("openseti.access.test")
    lg.setLevel(logging.INFO)
    accesslog.attach(lg)
    lg.info("GET / 200 1.2.3.4")
    today = dt.datetime.now(dt.timezone.utc).date()
    f = tmp_path / "logs" / f"access-{today.isoformat()}.log"
    assert "1.2.3.4" in f.read_text()
    old = tmp_path / "logs" / f"access-{(today - dt.timedelta(days=90)).isoformat()}.log"
    keep = tmp_path / "logs" / f"access-{(today - dt.timedelta(days=89)).isoformat()}.log"
    other = tmp_path / "logs" / "notes.txt"
    for x in (old, keep, other):
        x.write_text("x")
    assert accesslog.prune(today) == 1
    assert not old.exists() and keep.exists() and other.exists() and f.exists()
    for h in list(lg.handlers):
        lg.removeHandler(h)


def test_log_fields_cannot_forge_lines_or_grow_without_bound():
    """The path and the address come from the request: control characters, terminal escapes, quotes and Unicode
    line breaks are percent-encoded, and a long path is cut."""
    f = accesslog.field
    assert f("/api/v1/status") == "/api/v1/status" and f("2001:db8::1", 64) == "2001:db8::1"
    out = f('/z\x1b[2J\x1b[31mRED X\x0b\x85 " 200 1ms\n127.0.0.1 "GET /')
    assert out.isascii() and out.isprintable() and not any(ch in out for ch in ' "\x1b\n')
    assert out.startswith("/z%1B[2J%1B[31mRED%E2%80%A8X%0B")
    assert len(f("/" + "A" * 7000)) == accesslog.PATH_MAX + 3 and f("/" + "A" * 7000).endswith("...")


def test_one_days_file_and_all_days_together_are_capped(tmp_path, monkeypatch):
    """A flood of requests (each is logged, rate-limited or not) must not fill the data volume."""
    monkeypatch.setattr(config.settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(config.settings, "log_retention_days", 90)
    monkeypatch.setattr(config.settings, "log_day_max_mb", 1)
    monkeypatch.setattr(config.settings, "log_total_max_mb", 3)
    lg = logging.getLogger("openseti.access.captest")
    lg.setLevel(logging.INFO)
    accesslog.attach(lg)
    today = dt.datetime.now(dt.timezone.utc).date()
    f = tmp_path / "logs" / f"access-{today.isoformat()}.log"
    lg.info("first")
    with open(f, "ab") as fh:
        fh.write(b"x" * 2**20)
    size = f.stat().st_size
    lg.info("dropped: the day's file is full")
    assert f.stat().st_size == size
    days = [tmp_path / "logs" / f"access-{(today - dt.timedelta(days=n)).isoformat()}.log" for n in (1, 2, 3)]
    for x in days:
        x.write_bytes(b"y" * 2**20)
    assert accesslog.prune(today) == 2            # 4 MB + today's line: the two oldest days go
    assert days[0].exists() and not days[1].exists() and not days[2].exists() and f.exists()
    monkeypatch.setattr(config.settings, "log_total_max_mb", 0)
    days[0].write_bytes(b"y" * 5 * 2**20)
    assert accesslog.prune(today) == 0            # 0 = no cap
    for h in list(lg.handlers):
        lg.removeHandler(h)
