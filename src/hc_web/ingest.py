"""Ingest of pushed data: validation, run conflicts, points, coverage, events."""

import bisect
import math
import sqlite3

from .query import DEFAULT_INTERVAL, OFFLINE_FACTOR, is_live
from .tokens import TokenInfo, valid_name

KINDS = ("sampled", "state")
DEFAULT_RUN = "external"
MAX_RUN_LENGTH = 128
SKEW_THRESHOLD = 5.0
MAX_INTERVAL = 86400  # seconds; a day is already a very slow publisher
MIN_FUTURE_LIMIT = 60.0  # seconds a time may be ahead of the server's clock
WARNING_INTERVAL = 3600.0
END_OFFSET = 0.001  # seconds from the last value of a channel to its end
CHUNK_SIZE = 5000  # points stored in one transaction


class PushError(Exception):
    """A rejected push. ``status`` is the HTTP status code.

    ``answer`` is the JSON answer: the ``error``, and ``"permanent": true`` if
    the same push will never be accepted.
    """

    def __init__(self, status: int, message: str, **details):
        super().__init__(message)
        self.status = status
        self.message = message
        self.answer = {"error": message, **details}


# ---------------------------------------------------------------------------
# Validation (no database access)
# ---------------------------------------------------------------------------


def _bad(message: str) -> PushError:
    return PushError(400, message, permanent=True)


def _is_number(x) -> bool:
    """True for a finite JSON number that converts to a float (no overflow)."""
    if not isinstance(x, int | float) or isinstance(x, bool):
        return False
    try:
        return math.isfinite(float(x))
    except OverflowError:  # an int too large for a float
        return False


def _text(value: str) -> str:
    """``value`` as it can be stored: half a surrogate pair becomes "?"."""
    return value.encode("utf-8", "replace").decode()


def _optional_str(value, what: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _bad(f"{what} must be a string or null")
    return _text(value)


def _list(body: dict, key: str, default):
    value = body.get(key, default)
    if not isinstance(value, list):
        raise _bad(f"{key} must be a list")
    return value


def _check_not_future(now: float, limit: float, groups: list) -> None:
    """400 if a time is more than ``limit`` seconds ahead of the server's clock.

    A time far in the future would be taken as the newest data, and a
    publisher with such a clock needs to be told, not silently corrected.
    """
    for what, times in groups:
        ahead = max((t - now for t in times), default=0.0)
        if ahead > limit:
            raise PushError(
                400,
                f"{what} is {ahead:.0f} s ahead of the server's clock (at most "
                f"{limit:.0f} s are accepted); check the clock of the sending "
                "computer",
            )


def _parse(body, now: float) -> dict:
    """Validate the shape and types of a push body and apply the defaults."""
    if not isinstance(body, dict):
        raise _bad("body must be a JSON object")
    if "points" not in body:
        raise _bad("points is required")

    run = body.get("run", DEFAULT_RUN)
    if not isinstance(run, str) or not 0 < len(run) <= MAX_RUN_LENGTH:
        raise _bad(f"run must be a string of 1-{MAX_RUN_LENGTH} characters")

    sent_at = body.get("sent_at", now)
    if not _is_number(sent_at):
        raise _bad("sent_at must be a number")

    interval = body.get("interval", DEFAULT_INTERVAL)
    if not _is_number(interval) or not 0 < interval <= MAX_INTERVAL:
        raise _bad(
            f"interval must be a number of seconds above 0, up to {MAX_INTERVAL}"
        )

    shutdown = body.get("shutdown", False)
    if not isinstance(shutdown, bool):
        raise _bad("shutdown must be a boolean")

    channels = []
    for ch in _list(body, "channels", []):
        if not isinstance(ch, dict) or not valid_name(ch.get("name")):
            raise _bad("channels need a name of 1-64 of A-Z a-z 0-9 _ . -")
        if ch.get("kind") not in KINDS:
            raise _bad(f"channel kind must be one of {KINDS}")
        active = ch.get("active", True)
        if not isinstance(active, bool):
            raise _bad("channel active must be a boolean")
        channels.append(
            {
                "name": ch["name"],
                "kind": ch["kind"],
                "unit": _optional_str(ch.get("unit"), "channel unit"),
                "label": _optional_str(ch.get("label"), "channel label"),
                "active": active,
            }
        )

    points = []
    for p in _list(body, "points", []):
        if not isinstance(p, dict) or not valid_name(p.get("channel")):
            raise _bad("points need a channel name of 1-64 of A-Z a-z 0-9 _ . -")
        if not _is_number(p.get("t")):
            raise _bad("point t must be a number")
        v = p.get("v")
        # Kind-specific checks follow in _normalize_points; here only the type.
        if v is not None and not isinstance(v, str | int | float):
            raise _bad("point v must be a number, string or null")
        if isinstance(v, str):
            v = _text(v)
        points.append((p["channel"], float(p["t"]), v))

    ticks = _list(body, "ticks", [sent_at])
    if not all(_is_number(t) for t in ticks):
        raise _bad("ticks must be numbers")

    events = []
    for e in _list(body, "events", []):
        if not isinstance(e, dict) or not _is_number(e.get("t")):
            raise _bad("events need a numeric t")
        alarm, action = e.get("alarm"), e.get("action")
        if not isinstance(alarm, str) or not alarm:
            raise _bad("events need a non-empty alarm")
        if not isinstance(action, str) or not action:
            raise _bad("events need a non-empty action")
        events.append(
            (
                float(e["t"]),
                _text(alarm),
                _text(action),
                _optional_str(e.get("message"), "message"),
            )
        )

    latched = _list(body, "latched", [])
    if not all(isinstance(a, str) and a for a in latched):
        raise _bad("latched must be a list of alarm names")

    _check_not_future(
        now,
        max(MIN_FUTURE_LIMIT, float(interval)),
        [("sent_at", [sent_at]), ("tick", ticks)]
        + [("point t", [p[1] for p in points]), ("event t", [e[0] for e in events])],
    )

    return {
        "run": _text(run),
        "sent_at": float(sent_at),
        "interval": float(interval),
        "channels": channels,
        "points": points,
        "ticks": sorted(float(t) for t in ticks),
        "events": events,
        "latched": [_text(a) for a in latched],
        "shutdown": shutdown,
    }


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------


def _warn(conn, experiment_id, now, message, once_per: float | None = None) -> None:
    """Add a warning; with ``once_per``, skip it if the same message is recent."""
    if once_per is not None:
        recent = conn.execute(
            "SELECT 1 FROM warnings WHERE experiment_id = ? AND message = ? "
            "AND t > ? LIMIT 1",
            (experiment_id, message, now - once_per),
        ).fetchone()
        if recent is not None:
            return
    conn.execute(
        "INSERT INTO warnings (experiment_id, t, message) VALUES (?, ?, ?)",
        (experiment_id, now, message),
    )


def _segments(ticks, timeout: float) -> list[tuple[float, float]]:
    """Sorted ticks as ``(first, last)`` of each stretch without a gap."""
    segments: list[list[float]] = []
    for t in ticks:
        if segments and t - segments[-1][1] <= timeout:
            segments[-1][1] = t
        else:
            segments.append([t, t])
    return [(a, b) for a, b in segments]


def _joins(conn, experiment_id, run, start: float, timeout: float):
    """The stored coverage that a segment starting at ``start`` continues."""
    row = conn.execute(
        "SELECT id, start, end FROM coverage WHERE experiment_id = ? AND run = ? "
        "AND start <= ? ORDER BY end DESC LIMIT 1",
        (experiment_id, run, start),
    ).fetchone()
    return None if row is None or start - row["end"] > timeout else row


def _store_ticks(conn, experiment_id, run, segments, timeout) -> None:
    for start, end in segments:
        row = _joins(conn, experiment_id, run, start, timeout)
        if row is None:
            conn.execute(
                "INSERT INTO coverage (experiment_id, run, start, end) "
                "VALUES (?, ?, ?, ?)",
                (experiment_id, run, start, end),
            )
        elif end > row["end"]:
            conn.execute("UPDATE coverage SET end = ? WHERE id = ?", (end, row["id"]))


class _Coverage:
    """The stored coverage of an experiment together with that of a push."""

    def __init__(self, conn, experiment_id, run, segments, timeout, since, until):
        spans = [
            (r["start"], r["end"])
            for r in conn.execute(
                "SELECT start, end FROM coverage WHERE experiment_id = ? "
                "AND end >= ? AND start <= ?",
                (experiment_id, since, until),
            )
        ]
        for start, end in segments:
            row = _joins(conn, experiment_id, run, start, timeout)
            spans.append((start if row is None else row["start"], end))
        self._starts: list[float] = []
        self._ends: list[float] = []
        for start, end in sorted(spans):
            if self._ends and start <= self._ends[-1]:
                self._ends[-1] = max(self._ends[-1], end)
            else:
                self._starts.append(start)
                self._ends.append(end)

    def spans(self, t0: float, t1: float) -> bool:
        """True if there is no gap from ``t0`` to ``t1``."""
        i = bisect.bisect_right(self._starts, t0) - 1
        return i >= 0 and self._ends[i] >= t1


def _channel_kinds(conn, experiment_id, declared) -> dict:
    """Map channel name -> kind: declared in the push, else stored."""
    kinds = {
        r["name"]: r["kind"]
        for r in conn.execute(
            "SELECT name, kind FROM channels WHERE experiment_id = ?",
            (experiment_id,),
        )
    }
    kinds.update({ch["name"]: ch["kind"] for ch in declared})
    return kinds


_INT64_MAX = 2**63 - 1


def _normalize_points(points, kinds) -> list:
    """Check and normalise each point's value according to its channel kind.

    - Declared sampled channel: any non-number (string, bool, NaN, inf, an int
      too large for a float) becomes NULL, so a bad reading never rejects the
      batch. Numbers are stored as floats.
    - State channel: null, a string, or a finite number (ints beyond SQLite's
      64-bit range are stored as floats); bool, NaN and inf give 400.
    - Undeclared channel (created as sampled): null or a finite number; any
      other value gives 400, because the kind is unknown.
    """
    out = []
    for name, t, v in points:
        if v is not None:
            numeric = _is_number(v)
            if name not in kinds:
                if not numeric:
                    raise _bad(
                        "undeclared channel needs a numeric value; "
                        "declare it in channels"
                    )
                v = float(v)
            elif kinds[name] == "sampled":
                v = float(v) if numeric else None
            elif not isinstance(v, str):
                if not numeric:
                    raise _bad(f"channel {name} is a state: v must be finite")
                if isinstance(v, int) and abs(v) > _INT64_MAX:
                    v = float(v)
        out.append((name, t, v))
    return out


def _changes(conn, channel_id: int, points: list, coverage: _Coverage) -> list:
    """The points of a state channel to store, from ``(t, v)`` sorted by time.

    A value is stored if it differs from the one before it, or if there was a
    gap in between.
    """
    stored = conn.execute(
        "SELECT t, v FROM points WHERE channel_id = :id AND t <= :last AND t >= "
        "COALESCE((SELECT MAX(t) FROM points WHERE channel_id = :id AND t < :first),"
        " :first) ORDER BY t",
        {"id": channel_id, "first": points[0][0], "last": points[-1][0]},
    ).fetchall()
    result = []
    previous = None
    i = 0
    for t, v in points:
        while i < len(stored) and stored[i]["t"] <= t:
            if previous is None or stored[i]["t"] > previous[0]:
                previous = (stored[i]["t"], stored[i]["v"])
            i += 1
        if previous is not None:
            if previous[0] == t:
                continue  # there is a value for this time already
            if previous[1] == v and coverage.spans(previous[0], t):
                continue
        previous = (t, v)
        result.append((t, v))
    return result


def _new_points(conn, experiment_id, p, points, kinds, segments, timeout) -> list:
    """The points to store as ``(channel name, t, v)``. Only reads."""
    by_channel: dict[str, list] = {}
    for name, t, v in sorted(points, key=lambda point: point[1]):
        by_channel.setdefault(name, []).append((t, v))
    states = [name for name in by_channel if kinds.get(name) == "state"]
    if states:
        ids = {
            r["name"]: r["id"]
            for r in conn.execute(
                "SELECT id, name FROM channels WHERE experiment_id = ?",
                (experiment_id,),
            )
        }
        # The coverage has to start at the oldest value that is compared.
        since = until = by_channel[states[0]][0][0]
        for name in states:
            first, last = by_channel[name][0][0], by_channel[name][-1][0]
            before = conn.execute(
                "SELECT MAX(t) FROM points WHERE channel_id = ? AND t < ?",
                (ids.get(name), first),
            ).fetchone()[0]
            since = min(since, first if before is None else before)
            until = max(until, last)
        coverage = _Coverage(
            conn, experiment_id, p["run"], segments, timeout, since, until
        )
        for name in states:
            by_channel[name] = _changes(conn, ids.get(name), by_channel[name], coverage)
    return [(name, t, v) for name, values in by_channel.items() for t, v in values]


def _claim_run(conn, experiment_id: int, run: str, now: float) -> None:
    """Make ``run`` the current one. 409 if another run is live."""
    current = conn.execute(
        "SELECT current_run FROM experiments WHERE id = ?", (experiment_id,)
    ).fetchone()["current_run"]
    if current is not None and current != run and is_live(conn, experiment_id, now):
        _warn(
            conn,
            experiment_id,
            now,
            f"Rejected push from run {run}: run {current} is still active",
            once_per=WARNING_INTERVAL,
        )
        conn.commit()  # keep the warning although the push is rejected
        # The time the active run covers, so that the other one can drop what
        # it recorded at the same time.
        start = conn.execute(
            "SELECT MIN(start) FROM coverage WHERE experiment_id = ? AND run = ?",
            (experiment_id, current),
        ).fetchone()[0]
        heard = conn.execute(
            "SELECT last_heard FROM experiments WHERE id = ?", (experiment_id,)
        ).fetchone()[0]
        raise PushError(409, "another run is active", now=now, active=[start, heard])
    conn.execute(  # heard now, by the server's clock
        "UPDATE experiments SET current_run = ?, last_heard = ? WHERE id = ?",
        (run, now, experiment_id),
    )


def _store_channels(conn, experiment_id, run, declared, points) -> None:
    """Create or update the channels of a push.

    ``channels.run`` is the last run that published the channel. A channel
    declared with ``"active": false`` is one that the run does not publish any
    more, only its old points are still coming: its run stays as it is.
    """
    newest: dict[str, float] = {}
    for name, t, _v in points:
        newest[name] = max(t, newest.get(name, t))
    for ch in declared:
        conn.execute(
            "INSERT INTO channels (experiment_id, name, kind, unit, label) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (experiment_id, name) DO UPDATE SET "
            "kind = excluded.kind, unit = excluded.unit, label = excluded.label",
            (experiment_id, ch["name"], ch["kind"], ch["unit"], ch["label"]),
        )
    for name in newest.keys() - {ch["name"] for ch in declared}:
        conn.execute(  # undeclared: created as sampled, kept if it exists
            "INSERT OR IGNORE INTO channels (experiment_id, name, kind) "
            "VALUES (?, ?, 'sampled')",
            (experiment_id, name),
        )
    conn.executemany(
        "UPDATE channels SET last_t = MAX(?, COALESCE(last_t, ?)) "
        "WHERE experiment_id = ? AND name = ?",
        [(t, t, experiment_id, name) for name, t in newest.items()],
    )
    old = {ch["name"] for ch in declared if not ch["active"]}
    current = newest.keys() | {ch["name"] for ch in declared}
    conn.executemany(
        "UPDATE channels SET run = ? WHERE experiment_id = ? AND name = ?",
        [(run, experiment_id, name) for name in current - old],
    )
    # An old channel that has no run (a new one, or it had ended) gets the end
    # once its last points are here.
    conn.executemany(
        "UPDATE channels SET run = '' "
        "WHERE experiment_id = ? AND name = ? AND run IS NULL",
        [(experiment_id, name) for name in old],
    )


def _end_channels(conn, experiment_id, run, declared) -> None:
    """Make the channels unknown that ``run`` does not publish any more.

    Another run published them before. Without this their last value would be
    shown as the current one as long as the experiment is online.
    """
    mentioned = {ch["name"] for ch in declared}
    for row in conn.execute(
        "SELECT id, name, last_t FROM channels "
        "WHERE experiment_id = ? AND run IS NOT NULL AND run != ?",
        (experiment_id, run),
    ).fetchall():
        if row["name"] in mentioned:
            continue  # its old points are still coming
        if row["last_t"] is not None:
            conn.execute(
                "INSERT OR IGNORE INTO points (channel_id, t, v) VALUES (?, ?, NULL)",
                (row["id"], row["last_t"] + END_OFFSET),
            )
        conn.execute("UPDATE channels SET run = NULL WHERE id = ?", (row["id"],))


def _store_points(conn, experiment_id, points) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO points (channel_id, t, v) SELECT id, ?, ? "
        "FROM channels WHERE experiment_id = ? AND name = ?",
        [(t, v, experiment_id, name) for name, t, v in points],
    )


def _finish(conn, experiment_id, p, segments, timeout, now) -> None:
    """Store everything of a push but its points."""
    run = p["run"]
    # A constant message, so the once-per-hour dedupe holds while the skew
    # jitters; the current offset lives in clock_offset (NULL when in sync).
    skew = now - p["sent_at"]
    skewed = abs(skew) > SKEW_THRESHOLD
    if skewed:
        _warn(
            conn,
            experiment_id,
            now,
            f"clock skew exceeds {SKEW_THRESHOLD:g} s",
            once_per=WARNING_INTERVAL,
        )
    conn.execute(
        "UPDATE experiments SET clock_offset = ?, interval = ? WHERE id = ?",
        (skew if skewed else None, p["interval"], experiment_id),
    )
    _store_ticks(conn, experiment_id, run, segments, timeout)

    conn.executemany(
        "INSERT OR IGNORE INTO events (experiment_id, t, alarm, action, message) "
        "VALUES (?, ?, ?, ?, ?)",
        [(experiment_id, *event) for event in p["events"]],
    )

    conn.execute("DELETE FROM latched WHERE experiment_id = ?", (experiment_id,))
    conn.executemany(
        "INSERT OR IGNORE INTO latched (experiment_id, alarm) VALUES (?, ?)",
        [(experiment_id, alarm) for alarm in p["latched"]],
    )

    _end_channels(conn, experiment_id, run, p["channels"])

    # A run that is heard again after its shutdown is not shut down: scripts
    # share one run id.
    conn.execute(
        "UPDATE experiments SET shutdown_run = ? WHERE id = ?",
        (run if p["shutdown"] else None, experiment_id),
    )


def ingest_push(
    conn: sqlite3.Connection,
    token: TokenInfo,
    body: dict,
    now: float,
    max_rows: int | None = None,
) -> None:
    """Store a push. Raises ``PushError`` (400, 403, 409, 413).

    What to store is worked out before the write lock is taken. A push of more
    than ``CHUNK_SIZE`` points is stored in several transactions, so that other
    publishers can write in between. The time it covers comes last: nobody sees
    a time as known whose points are still missing. If it fails in between, the
    same push can simply be sent again.

    ``max_rows`` limits the points, ticks and events together.
    """
    if token.scope != "write":
        raise PushError(403, "token is read-only")
    try:
        parsed = _parse(body, now)
    except RecursionError:
        raise _bad("push is nested too deeply") from None
    rows = sum(len(parsed[key]) for key in ("points", "ticks", "events"))
    if max_rows is not None and rows > max_rows:
        raise PushError(
            413, f"{rows} points, ticks and events; at most {max_rows} are accepted"
        )
    experiment_id = token.experiment_id
    kinds = _channel_kinds(conn, experiment_id, parsed["channels"])
    points = _normalize_points(parsed["points"], kinds)
    received = points  # all of them; not every value of a state is stored
    timeout = OFFLINE_FACTOR * parsed["interval"]
    segments = _segments(parsed["ticks"], timeout)
    points = _new_points(conn, experiment_id, parsed, points, kinds, segments, timeout)

    chunks = range(0, max(len(points), 1), CHUNK_SIZE)
    for start in chunks:
        # Take the write lock up front, so the run-conflict check cannot race.
        conn.execute("BEGIN IMMEDIATE")
        try:
            _claim_run(conn, experiment_id, parsed["run"], now)
            if start == 0:
                _store_channels(
                    conn, experiment_id, parsed["run"], parsed["channels"], received
                )
            _store_points(conn, experiment_id, points[start : start + CHUNK_SIZE])
            if start == chunks[-1]:
                _finish(conn, experiment_id, parsed, segments, timeout, now)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
