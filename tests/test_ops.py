"""Logging under the Docker command: openseti.* lines reach stdout, and access lines carry the client address."""
import logging


def test_access_log_has_client_ip_and_no_query(client, caplog):
    with caplog.at_level(logging.INFO, logger="openseti.access"):
        client.get("/healthz?token=secret-value")
    lines = [r.getMessage() for r in caplog.records if r.name == "openseti.access"]
    assert any('"GET /healthz" 200' in m and m.startswith("testclient ") for m in lines), lines   # client_ip of the test peer
    assert not any("secret-value" in m for m in lines)


def test_setup_logging_adds_no_second_handler(monkeypatch):
    from openseti.app import setup_logging
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", root.level)
    monkeypatch.setattr(logging.getLogger("openseti"), "level", logging.getLogger("openseti").level)
    setup_logging()
    setup_logging()
    assert len(root.handlers) == 1
    assert logging.getLogger("openseti.maintenance").isEnabledFor(logging.INFO)
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
