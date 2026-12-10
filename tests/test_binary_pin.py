"""Binary files in a pinned pipeline are stored and hashed byte for byte; text gets LF line endings.
The server's rule (openseti.pipelines.norm) and the client's (seticommons._norm) must agree."""
import gzip
import importlib.util
from pathlib import Path

from openseti import pipelines

_spec = importlib.util.spec_from_file_location("seticommons_client",
                                               Path(__file__).parent.parent / "openseti/static/seticommons.py")
client = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(client)


def test_gzip_with_crlf_bytes_survives():
    data = gzip.compress(b"a,b\r\n1,2\r\n" * 200, mtime=0)
    data = data + b"\r\n"   # make sure a CRLF pair is present in the binary
    assert pipelines.norm(data) == data
    assert client._norm(data) == data
    assert gzip.decompress(pipelines.norm(data)[:-2]).startswith(b"a,b")


def test_text_is_normalised_the_same_way():
    data = b"print('x')\r\nprint('y')\r\n"
    assert pipelines.norm(data) == b"print('x')\nprint('y')\n" == client._norm(data)


def test_known_binary_magics():
    for head in (b"PK\x03\x04", b"PAR1", b"\x89HDF\r\n\x1a\n", b"\x93NUMPY", b"SIMPLE  =                    T"):
        data = head + b"\r\nrest\r\n"
        assert pipelines.norm(data) == data == client._norm(data)


def test_alert_stream_star_list_is_pinned():
    import yaml
    seed = yaml.safe_load((Path(__file__).parent.parent / "seed/pipelines.yaml").read_text(encoding="utf-8"))
    entry = next(p for p in seed["pipelines"] if p["slug"] == "alert-stream-flashes")
    assert "ellipsoid_stars.csv.gz" in entry["include"]
