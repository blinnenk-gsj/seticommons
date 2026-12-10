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
