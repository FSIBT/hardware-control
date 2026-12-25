"""JSON API under /api/v1."""

import csv
import io
import logging
import math
import time
from datetime import UTC, datetime

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    jsonify,
    make_response,
    request,
)

from . import auth, db, pictures, query
from .app import get_db
from .ingest import PushError, ingest_push
from .retention import maybe_cleanup
from .tokens import TokenInfo, check_token, valid_name

log = logging.getLogger(__name__)

bp = Blueprint("api", __name__, url_prefix="/api/v1")


def _error(status: int, message: str, **headers):
    response = make_response(jsonify({"error": message}), status)
    response.headers.update(headers)
    return response


def _bearer_token() -> str | None:
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        return None
    return value.strip() or None


def require_token(scope: str) -> TokenInfo:
    """Return the caller's token info, or abort with 401 (no/bad) or 403."""
    info = check_token(get_db(), _bearer_token())
    if info is None:
        abort(_error(401, "missing or invalid token", **{"WWW-Authenticate": "Bearer"}))
    if info.scope != scope:
        abort(_error(403, f"a {scope} token is required"))
    return info


def require_reader() -> None:
    """Allow a token of any scope or a logged-in session; else abort with 401."""
    if check_token(get_db(), _bearer_token()) is not None:
        return
    if auth.current_user() is not None:
        return
    abort(_error(401, "missing or invalid token", **{"WWW-Authenticate": "Bearer"}))


def _number_arg(name: str, default: float | None = None) -> float | None:
    """A finite float query parameter, or ``default`` if absent (400 if bad)."""
    raw = request.args.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        abort(_error(400, f"{name} must be a finite number"))
    return value


def _id_arg(name: str) -> int | None:
    """A non-negative integer query parameter, or None if absent (400 if bad)."""
    raw = request.args.get(name)
    if raw is None:
        return None
    if not (raw.isascii() and raw.isdigit()) or int(raw) > 2**63 - 1:
        abort(_error(400, f"{name} must be a non-negative integer"))
    return int(raw)


@bp.post("/push")
def push():
    token = require_token("write")
    now = time.time()
    try:
        maybe_cleanup(get_db(), now, current_app.config["HC"].retention_days)
    except Exception:
        log.exception("retention cleanup failed")
    try:
        body = request.get_json(force=True, silent=True)
    except RecursionError:  # the JSON decoder gives up on deep nesting
        return _error(400, "body is nested too deeply")
    if not isinstance(body, dict):
        return _error(400, "body must be a JSON object")
    try:
        ingest_push(
            get_db(), token, body, now, current_app.config["HC"].max_push_points
        )
    except PushError as e:
        return jsonify(e.answer), e.status
    return jsonify({"ok": True, "now": now})


def _rejected(status: int, message: str):
    """An error for something that will never be accepted."""
    return jsonify({"error": message, "permanent": True}), status


@bp.post("/pictures/<name>")
def push_picture(name: str):
    """Store the newest picture ``name`` of the experiment of a write token.

    The body is the PNG or JPEG file. ``age`` is how many seconds ago the picture
    was taken, so that the clock of the sender does not matter.
    """
    token = require_token("write")
    if not valid_name(name):
        return _rejected(400, "the name must be 1-64 of A-Z a-z 0-9 _ . -")
    age = _number_arg("age", default=0.0)
    if age < 0:
        return _rejected(400, "age must not be negative")
    label = request.args.get("label")
    if label is not None and len(label) > pictures.MAX_LABEL_LENGTH:
        return _rejected(
            400, f"the label has more than {pictures.MAX_LABEL_LENGTH} characters"
        )
    limit = current_app.config["HC"].max_picture_mb
    data = request.get_data(cache=False)
    if len(data) > limit * 1024 * 1024:
        return _rejected(413, f"the picture is larger than {limit:g} MiB")
    if pictures.picture_type(data) is None:
        return _rejected(400, "only PNG and JPEG pictures are accepted")
    now = time.time()
    try:
        pictures.store_picture(
            get_db(), token.experiment_id, name, data, now - age, label
        )
    except pictures.TooManyPictures:
        return _rejected(
            400, f"an experiment can have at most {pictures.MAX_PICTURES} pictures"
        )
    return jsonify({"ok": True, "now": now})


@bp.get("/pictures/<experiment>/<name>")
def picture(experiment: str, name: str):
    """The newest picture as a PNG or JPEG file."""
    require_reader()
    found = pictures.get_picture(get_db(), experiment, name)
    if found is None:
        return _error(404, f"unknown picture {experiment}/{name}")
    data, mime_type = found
    response = Response(data, mimetype=mime_type)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["Cache-Control"] = "no-store"
    return response


def _data_params() -> tuple[list[str], float, float | None]:
    """The channels, ``since`` and ``until`` of a data request (400 if bad).

    The channels are ``channels``, or all the ones of ``experiment``.
    """
    names = [c for c in request.args.get("channels", "").split(",") if c]
    experiment = request.args.get("experiment")
    if experiment and not names:  # shorter than a long list of names
        names = query.channel_names(get_db(), experiment)
        if not names:
            abort(_error(404, f"unknown experiment {experiment}"))
    if not names:
        abort(_error(400, "channels is required"))
    since = _number_arg("since")
    if since is None:
        abort(_error(400, "since is required"))
    until = _number_arg("until")
    if until is not None and since > until:
        abort(_error(400, "since must not be after until"))
    return names, since, until


@bp.get("/data")
def data():
    require_reader()
    now = time.time()
    names, since, until = _data_params()
    limit = current_app.config["HC"].max_data_points
    try:
        return jsonify(query.get_data(get_db(), names, since, until, now, limit))
    except query.UnknownChannel as e:
        return _error(404, f"unknown channel {e.args[0]}")
    except query.TooManyPoints:
        return _error(
            413,
            f"more than {limit} points; ask for fewer channels or a shorter time",
        )


def _iso(t: float) -> str:
    try:
        moment = datetime.fromtimestamp(t, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return ""
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _csv_cell(v):
    """A value for a CSV cell: unknown is empty, text cannot become a formula."""
    if v is None:
        return ""
    if isinstance(v, str):
        if v[:1] in ("\t", "\r"):
            return "'" + v
        if v[:1] in ("=", "+", "-", "@"):
            try:
                float(v)  # a number such as "-5" is data, not a formula
            except ValueError:
                return "'" + v
    return v


def _csv_lines(rows) -> str:
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue()


@bp.get("/data.csv")
def data_csv():
    """The points of ``/data`` as a download: ``time,time_iso,channel,value``.

    Channel by channel in the requested order, each oldest first. ``time`` is
    unix seconds, an unknown value is an empty cell. The file is sent while it
    is read from the database, so its size is not limited.
    """
    require_reader()
    names, since, until = _data_params()
    try:
        channels = query.find_channels(get_db(), names)
    except query.UnknownChannel as e:
        return _error(404, f"unknown channel {e.args[0]}")

    database = current_app.config["HC"].database

    def lines():
        # the connection of the request is closed before the file is sent
        conn = db.connect(database)
        try:
            yield _csv_lines([("time", "time_iso", "channel", "value")])
            for name, row in channels:
                for points in query.iter_points(conn, row["id"], since, until):
                    yield _csv_lines(
                        (t, _iso(t), name, _csv_cell(v)) for t, v in points
                    )
        finally:
            conn.close()

    response = Response(lines())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = 'attachment; filename="hc_web_data.csv"'
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/status")
def status():
    require_reader()
    return jsonify(query.get_status(get_db(), time.time()))


@bp.get("/events")
def events():
    """Alarm events with ``t >= since`` (oldest ``t`` first).

    With ``after_id``, only events whose ``id`` is greater, in id order: ids
    grow in the order events reach the server, so a client that remembers the
    last id misses nothing that arrives late with an older ``t``. ``last_id``
    is the newest id of all events (0 if there is none).
    """
    require_reader()
    now = time.time()
    since = _number_arg("since", default=0.0)
    after_id = _id_arg("after_id")
    conn = get_db()
    return jsonify(
        {
            "now": now,
            "last_id": query.last_event_id(conn),
            "events": query.get_events(conn, since, after_id),
        }
    )
