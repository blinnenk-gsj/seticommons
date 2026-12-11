from __future__ import annotations

import pytest

from scripts.appdata_volume import appdata_volume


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
