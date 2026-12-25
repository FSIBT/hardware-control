"""Pictures on the server: what is accepted, who can see them, how long they stay."""

import io

import pytest

pytest.importorskip("flask")

from PIL import Image  # noqa: E402

from hc_web import db  # noqa: E402
from hc_web.pictures import MAX_PICTURES  # noqa: E402
from hc_web.retention import cleanup  # noqa: E402
from hc_web.tokens import create_token, delete_experiment  # noqa: E402

DAY = 86400.0
NOW = 1_800_000_000.0


def make(file_format, color=(200, 30, 30)):
    file = io.BytesIO()
    Image.new("RGB", (8, 6), color).save(file, format=file_format)
    return file.getvalue()


PNG, JPEG = make("PNG"), make("JPEG")


@pytest.fixture
def conn(config):
    c = db.connect(config.database)
    yield c
    c.close()


@pytest.fixture
def write_token(conn):
    return create_token(conn, "B", "lab pc")


@pytest.fixture(autouse=True)
def now(monkeypatch):
    monkeypatch.setattr("hc_web.api.time.time", lambda: NOW)


def header(token):
    return {"Authorization": f"Bearer {token}"}


def send(client, token, data=PNG, name="cam", **query):
    return client.post(
        f"/api/v1/pictures/{name}", data=data, headers=header(token), query_string=query
    )


def get(client, token, path="B/cam"):
    return client.get(f"/api/v1/pictures/{path}", headers=header(token))


def listed(client, token):
    status = client.get("/api/v1/status", headers=header(token)).get_json()
    return status["experiments"]["B"]["pictures"]


@pytest.mark.parametrize("data, mime_type", [(PNG, "image/png"), (JPEG, "image/jpeg")])
def test_a_picture_can_be_read_again(client, conn, write_token, data, mime_type):
    r = send(client, write_token, data, label="Beam <b>", age=5)
    assert (r.status_code, r.get_json()) == (200, {"ok": True, "now": NOW})
    # any token can read
    other = create_token(conn, "C", "viewer", scope="read")
    r = get(client, other)
    assert r.data == data
    assert r.mimetype == mime_type
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Cache-Control"] == "no-store"
    assert "sandbox" in r.headers["Content-Security-Policy"]
    assert listed(client, other) == [{"name": "cam", "label": "Beam <b>", "t": NOW - 5}]


def test_only_the_newest_picture_is_kept(client, conn, write_token):
    send(client, write_token, PNG, label="old", age=60)
    send(client, write_token, JPEG)
    assert get(client, write_token).data == JPEG
    assert listed(client, write_token) == [{"name": "cam", "label": None, "t": NOW}]
    assert conn.execute("SELECT COUNT(*) FROM pictures").fetchone()[0] == 1


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"GIF89a" + b"0" * 20,
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b"<html></html>",
    ],
)
def test_other_files_are_rejected(client, write_token, data):
    r = send(client, write_token, data)
    assert r.status_code == 400
    assert r.get_json()["permanent"] is True
    assert get(client, write_token).status_code == 404


def test_a_large_picture_is_rejected(client, config, write_token):
    config.max_picture_mb = 0.001
    limit = int(0.001 * 1024 * 1024)
    assert send(client, write_token, PNG.ljust(limit, b"\0")).status_code == 200
    r = send(client, write_token, PNG.ljust(limit + 1, b"\0"))
    assert r.status_code == 413
    assert "0.001 MiB" in r.get_json()["error"]


@pytest.mark.parametrize(
    "name, query",
    [
        ("a b", {}),
        ("x" * 65, {}),
        ("cam", {"age": "-1"}),
        ("cam", {"age": "nan"}),
        ("cam", {"label": "x" * 201}),
    ],
)
def test_bad_names_and_arguments(client, write_token, name, query):
    assert send(client, write_token, name=name, **query).status_code == 400


def test_the_number_of_pictures_is_limited(client, write_token):
    for i in range(MAX_PICTURES):
        assert send(client, write_token, name=f"p{i}").status_code == 200
    assert send(client, write_token, name="one_more").status_code == 400
    assert send(client, write_token, JPEG, name="p3").status_code == 200


def test_who_can_send_and_read(client, conn, write_token):
    send(client, write_token)
    read_token = create_token(conn, "B", "viewer", scope="read")
    assert send(client, read_token).status_code == 403
    assert send(client, "1.wrong").status_code == 401
    assert client.post("/api/v1/pictures/cam", data=PNG).status_code == 401
    assert client.get("/api/v1/pictures/B/cam").status_code == 401
    assert get(client, read_token, "B/other").status_code == 404
    assert get(client, read_token, "C/cam").status_code == 404
    # a token writes only to its own experiment
    send(client, create_token(conn, "C", "other pc"), JPEG)
    assert get(client, read_token, "C/cam").data == JPEG
    assert get(client, read_token).data == PNG


def test_old_pictures_are_deleted(client, conn, write_token):
    send(client, write_token, name="old", age=8 * DAY)
    send(client, write_token, name="new", age=6 * DAY)
    assert cleanup(conn, NOW, 7)["pictures"] == 1
    assert [p["name"] for p in listed(client, write_token)] == ["new"]
    delete_experiment(conn, "B")
    assert conn.execute("SELECT COUNT(*) FROM pictures").fetchone()[0] == 0
