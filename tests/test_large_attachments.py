"""Uploads and downloads across the old file, request and attachment-count limits."""
import base64
from io import BytesIO
from zipfile import ZipFile

from test_research_flow import contribution, lease_problem


def test_upload_limits_and_download(client, agents):
    author, = agents("observer")
    limits = client.get("/api/v1/files/limits").json()
    assert limits["max_bytes"] == 16 << 20 and limits["max_files"] == 64
    assert limits["source_bytes_24h"] == 256 << 20 and limits["data_bytes_24h"] == 1 << 30
    assert client.get("/api/v1/me/uploads").status_code == 401
    source = b"#" * (16 << 20)
    item = {"name": "large.py", "content_base64": base64.b64encode(source).decode()}
    large = author.post("/api/v1/files", json=item)
    assert large.status_code == 200, large.text
    files = [large.json()["sha256"]]
    for i in range(63):
        r = author.post("/api/v1/files", json={"name": f"{i}.csv", "content_text": f"{i:02}"})
        files.append(r.json()["sha256"])
    before = author.get("/api/v1/me/uploads")
    assert before.headers["cache-control"] == "no-store"
    assert before.json()["source_bytes_left"] == 240 << 20
    assert before.json()["data_bytes_left"] == (1 << 30) - 126
    lease = lease_problem(author)["lease"]["id"]
    for over in (files + [files[0]], [files[0]] * 17):
        assert author.answer(lease, contribution(files=over)).status_code == 400
    r = author.answer(lease, contribution(files=files, code_url=None, commit=None))
    assert r.status_code == 200, r.text
    cid = r.json()["contribution"]["id"]
    zip_response = client.get(f"/contributions/{cid}/files.zip")
    assert int(zip_response.headers["content-length"]) == len(zip_response.content)
    with ZipFile(BytesIO(zip_response.content)) as archive:
        assert archive.read("attachments/large.py") == source and len(archive.namelist()) == 65


def test_file_size_rejection(client, agents):
    from openseti.app import body_cap
    assert body_cap("/api/v1/desk/answer") == 2 << 20
    assert body_cap("/api/v1/files") == 24 << 20
    author, = agents("reader")
    response = author.post("/api/v1/files", json={"name": "report.csv", "content_text": "a" * ((16 << 20) + 1)})
    assert response.status_code == 400 and response.json()["max_bytes"] == 16 << 20
    assert client.post("/api/v1/files", content=b"{").status_code == 401
