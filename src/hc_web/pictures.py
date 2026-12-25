"""Pictures: the newest one of each picture channel, for example of a camera."""

import sqlite3

MAX_PICTURES = 20  # per experiment
MAX_LABEL_LENGTH = 200

# The first bytes of the formats that are accepted. The type is never taken from
# the sender: a browser must not get anything here that it could run, e.g. SVG.
_SIGNATURES = {
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
}


class TooManyPictures(Exception):
    """The experiment already has ``MAX_PICTURES`` pictures."""


def picture_type(data: bytes) -> str | None:
    """The MIME type of a PNG or JPEG file, None for anything else."""
    for signature, mime_type in _SIGNATURES.items():
        if data.startswith(signature):
            return mime_type
    return None


def store_picture(
    conn: sqlite3.Connection,
    experiment_id: int,
    name: str,
    data: bytes,
    t: float,
    label: str | None = None,
) -> None:
    """Replace the picture ``name`` of an experiment. ``data`` is PNG or JPEG."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        others = conn.execute(
            "SELECT COUNT(*) FROM pictures WHERE experiment_id = ? AND name != ?",
            (experiment_id, name),
        ).fetchone()[0]
        if others >= MAX_PICTURES:
            raise TooManyPictures
        conn.execute(
            "INSERT INTO pictures (experiment_id, name, label, t, type, data) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (experiment_id, name) DO UPDATE "
            "SET label = excluded.label, t = excluded.t, type = excluded.type, "
            "data = excluded.data",
            (experiment_id, name, label, t, picture_type(data), data),
        )


def list_pictures(conn: sqlite3.Connection, experiment_id: int) -> list[dict]:
    """The pictures of an experiment, without the data."""
    rows = conn.execute(
        "SELECT name, label, t FROM pictures WHERE experiment_id = ? ORDER BY name",
        (experiment_id,),
    )
    return [dict(row) for row in rows]


def get_picture(
    conn: sqlite3.Connection, experiment: str, name: str
) -> tuple[bytes, str] | None:
    """The data and the MIME type of a picture, or None if there is none."""
    row = conn.execute(
        "SELECT p.data, p.type FROM pictures p "
        "JOIN experiments e ON e.id = p.experiment_id WHERE e.name = ? AND p.name = ?",
        (experiment, name),
    ).fetchone()
    return None if row is None else (row["data"], row["type"])
