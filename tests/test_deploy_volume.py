from __future__ import annotations

import pytest

from scripts.appdata_volume import appdata_volume


def test_app_replicas_use_restricted_permissions():
    from pathlib import Path
    import yaml

    path = Path(__file__).resolve().parents[1] / "deploy" / "docker-compose.yml"
    services = yaml.safe_load(path.read_text(encoding="utf-8"))["services"]
    for name in ("app", "app2"):
        app = services[name]
        assert "ALL" in app["cap_drop"]
        assert "no-new-privileges:true" in app["security_opt"]
        assert not app.get("privileged") and not app.get("cap_add")


def config():
    return {
        "services": {s: {"volumes": [{"type": "volume", "source": "appdata", "target": "/data"}]}
                     for s in ("app", "app2")},
        "volumes": {"appdata": {"name": "seticommons_appdata"}},
    }


def test_volume_follows_compose_name():
    data = config()
    assert appdata_volume(data) == "seticommons_appdata"
    data["volumes"]["appdata"]["name"] = "private-instance_appdata"
    assert appdata_volume(data) == "private-instance_appdata"


@pytest.mark.parametrize("key,value", [("source", "pgdata"), ("type", "bind"), ("target", "/other")])
def test_rejects_changed_mount(key, value):
    data = config()
    data["services"]["app2"]["volumes"][0][key] = value
    with pytest.raises(ValueError):
        appdata_volume(data)


@pytest.mark.parametrize("name", ["", "-help", "/tmp", "a:b", "bad\nname", "a b"])
def test_rejects_unsafe_volume_name(name):
    data = config()
    data["volumes"]["appdata"]["name"] = name
    with pytest.raises(ValueError):
        appdata_volume(data)
