"""Passkey login, invites and session handling.

Every POST under ``/auth/`` must be ``application/json``. A cross-site form
cannot send that content type, and a cross-site ``fetch`` with it triggers a
CORS preflight that this server never approves; together with the
``SameSite=Lax`` cookie that is the CSRF guard.
"""

import base64
import functools
import json
import logging
import math
import secrets
import sqlite3
import time

from flask import (
    Blueprint,
    current_app,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
    InvalidRegistrationResponse,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from . import challenges, users
from .app import get_db
from .ratelimit import client_key

log = logging.getLogger(__name__)

bp = Blueprint("auth", __name__)

# Credential ids are at most 1023 bytes, 1364 base64url characters.
MAX_CREDENTIAL_ID_LENGTH = 1400


def _error(status: int, message: str):
    return make_response(jsonify({"error": message}), status)


def current_user() -> sqlite3.Row | None:
    """Return the logged-in user, or None.

    A session is cleared if its user no longer exists, or was logged out
    everywhere, which gives the user a new ``session_key``.
    """
    user_id = session.get("user_id")
    if user_id is None:
        return None
    user = users.get_user(get_db(), user_id) if isinstance(user_id, int) else None
    if user is None or not _same_key(session.get("session_key"), user["session_key"]):
        session.clear()
        return None
    return user


def _same_key(ours: object, stored: str | None) -> bool:
    return (
        isinstance(ours, str)
        and isinstance(stored, str)
        and secrets.compare_digest(ours.encode(), stored.encode())
    )


def wants_json() -> bool:
    """Whether the current route is a JSON route (errors are JSON, not HTML)."""
    return request.path.startswith(("/api/", "/admin/api/"))


def _deny():
    if wants_json():
        return _error(401, "login required")
    # No ``next`` parameter: nothing user-controlled ends up in the redirect.
    return redirect(url_for("auth.login_page"))


def login_required(view):
    """HTML routes redirect to /login, /api routes get a 401 JSON error."""

    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if current_user() is None:
            return _deny()
        return view(*args, **kwargs)

    return wrapper


def admin_required(view):
    """Like ``login_required``, and a 403 for users who are not admins."""

    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        user = current_user()
        if user is None:
            return _deny()
        if user["role"] != "admin":
            if wants_json():
                return _error(403, "admin required")
            return make_response("admin required", 403)
        return view(*args, **kwargs)

    return wrapper


def require_json_post():
    """``before_request`` guard: a POST must be ``application/json`` (else 415).

    Shared by every blueprint with browser-driven POST routes.
    """
    if request.method == "POST" and not request.is_json:
        return _error(415, "Content-Type must be application/json")
    return None


@bp.before_request
def _require_json():
    if request.path.startswith("/auth/"):
        return require_json_post()
    return None


@bp.before_request
def _limit_logins():
    """Refuse a client that sends too many login or registration requests."""
    limiter = current_app.extensions["hc_login_limiter"]
    if limiter is None or not request.path.startswith(
        ("/auth/login/", "/auth/register/")
    ):
        return None
    wait = limiter.wait(client_key(request.remote_addr), time.monotonic())
    if not wait:
        return None
    seconds = math.ceil(wait)
    response = _error(429, f"too many attempts, try again in {seconds} s")
    response.headers["Retry-After"] = str(seconds)
    return response


def json_body() -> dict | None:
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _log_in(user_id: int) -> bool:
    """Start a session; False if the user was deleted in the meantime."""
    session.clear()  # never keep anything from before the login (fixation)
    user = users.get_user(get_db(), user_id)
    if user is None:
        return False
    session.permanent = True
    session["user_id"] = user_id
    session["session_key"] = user["session_key"]
    return True


def _reported_origin(body: object) -> str:
    """The origin the browser put into ``clientDataJSON``, safe to log.

    Only that one field is read; the challenge and everything else in the
    client data stay out of the log. ``repr`` and the length cap keep a
    hostile value from forging log lines. ``unknown`` if it can't be read.
    """
    try:
        raw = body["response"]["clientDataJSON"]
        padded = raw + "=" * (-len(raw) % 4)
        origin = json.loads(base64.urlsafe_b64decode(padded))["origin"]
    except Exception:  # untrusted input of any shape
        return "unknown"
    if not isinstance(origin, str):
        return "unknown"
    return repr(origin[:100])


def _log_verify_failure(what: str, e: Exception, body: object, config) -> None:
    """Warn about a failed verification.

    A wrong ``origin`` in the config is the usual cause and otherwise shows
    up only as "login failed" in the browser, so the log gives the origin
    the server expected next to the one the browser reported.
    """
    log.warning(
        "passkey %s failed: %s: %s (expected origin %r, reported origin %s)",
        what,
        type(e).__name__,
        e,
        config.origin,
        _reported_origin(body),
    )


def _options_response(options):
    response = make_response(options_to_json(options))
    response.mimetype = "application/json"
    return response


# --- pages -----------------------------------------------------------------


def render_page(template: str, *, inline_styles: bool = False, **context):
    """Render an HTML page with the security headers every page gets.

    The policy is ``default-src 'self'`` (so scripts, styles and connections
    are same-origin only, with no inline code and no ``eval``). Pico draws
    select chevrons and checkbox ticks as ``data:`` backgrounds, hence
    ``img-src``. ``inline_styles`` is for the experiment page alone: Plotly
    injects a ``<style>`` element at runtime. Scripts are never widened.
    """
    csp = ["default-src 'self'", "img-src 'self' data:"]
    if inline_styles:
        csp.append("style-src 'self' 'unsafe-inline'")
    csp.append("frame-ancestors 'none'")
    response = make_response(render_template(template, **context))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "; ".join(csp)
    return response


@bp.get("/login")
def login_page():
    return render_page("login.html")


@bp.get("/invite/<code>")
def invite_page(code: str):
    valid = users.invite_is_valid(get_db(), code, time.time())
    return render_page("invite.html", code=code, valid=valid)


# --- registration ----------------------------------------------------------


@bp.post("/auth/register/options")
def register_options():
    config = current_app.config["HC"]
    session.pop("challenge_id", None)
    body = json_body()
    if body is None:
        return _error(400, "body must be a JSON object")

    pending = {}
    exclude = []
    if "code" in body:
        # New user with an invite. The invite is checked but not redeemed yet.
        code, name = body["code"], body.get("name")
        if not isinstance(code, str) or not code:
            return _error(400, "invalid invite")
        name = name.strip() if isinstance(name, str) else name
        if not users.valid_name(name):
            return _error(
                400, f"name must be 1-{users.MAX_NAME_LENGTH} printable characters"
            )
        conn = get_db()
        if not users.invite_is_valid(conn, code, time.time()):
            return _error(400, "invite is invalid or has expired")
        if conn.execute("SELECT 1 FROM users WHERE name = ?", (name,)).fetchone():
            return _error(400, "that name is already taken")
        pending.update(invite_hash=users.hash_code(code), name=name)
        user_name = name
    else:
        # A logged-in user adds another passkey to their own account.
        user = current_user()
        if user is None:
            return _error(401, "login required")
        pending["user_id"] = user["id"]
        user_name = user["name"]
        exclude = [
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(c["id"]))
            for c in users.list_credentials(get_db(), user["id"])
        ]

    options = generate_registration_options(
        rp_id=config.rp_id,
        rp_name=config.site_name,
        user_name=user_name,
        # A random handle: a stable one would make some authenticators replace
        # an existing passkey of the same user instead of adding a new one.
        user_id=secrets.token_bytes(32),
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
        exclude_credentials=exclude,
    )
    session["challenge_id"] = challenges.create_challenge(
        get_db(), "register", options.challenge, time.time(), **pending
    )
    return _options_response(options)


@bp.post("/auth/register/verify")
def register_verify():
    config = current_app.config["HC"]
    conn = get_db()
    # Single use, whatever the outcome: the row is deleted by this call.
    pending = challenges.consume_challenge(
        conn, session.pop("challenge_id", None), "register", time.time()
    )
    body = json_body()
    if pending is None or body is None:
        return _error(400, "no registration in progress")

    user = None
    if pending["invite_hash"] is None:
        # Adding a passkey: the challenge was issued to this very user.
        user = current_user()
        if user is None or user["id"] != pending["user_id"]:
            return _error(400, "no registration in progress")

    try:
        verified = verify_registration_response(
            credential=body,
            expected_challenge=bytes(pending["challenge"]),
            expected_rp_id=config.rp_id,
            expected_origin=config.origin,
        )
        cred_id = bytes_to_base64url(verified.credential_id)
    except Exception as e:
        _log_verify_failure("registration", e, body, config)
        return _error(400, "registration failed")
    if len(cred_id) > MAX_CREDENTIAL_ID_LENGTH:
        return _error(400, "registration failed")

    if pending["invite_hash"] is not None:
        try:
            user_id = users.register_with_invite(
                conn,
                pending["invite_hash"],
                pending["name"],
                cred_id,
                verified.credential_public_key,
                verified.sign_count,
                time.time(),
            )
        except users.RegistrationError as e:
            return _error(400, str(e))
        _log_in(user_id)
        return jsonify({"ok": True})

    try:
        users.add_credential(
            conn,
            user["id"],
            cred_id,
            verified.credential_public_key,
            verified.sign_count,
            "Passkey",
        )
    except sqlite3.IntegrityError:
        return _error(400, "that passkey is already registered")
    return jsonify({"ok": True})


# --- login -----------------------------------------------------------------


@bp.post("/auth/login/options")
def login_options():
    config = current_app.config["HC"]
    options = generate_authentication_options(
        rp_id=config.rp_id,
        # Discoverable credentials: the passkey itself says who is logging in.
        allow_credentials=[],
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    # Not in the database: anybody can ask for one (see ``challenges``).
    session["login"] = {
        "challenge": options.challenge.hex(),
        "expires": time.time() + challenges.CHALLENGE_TTL,
    }
    return _options_response(options)


@bp.post("/auth/login/verify")
def login_verify():
    config = current_app.config["HC"]
    conn = get_db()
    pending = session.pop("login", None)
    body = json_body()
    if pending is None or body is None or time.time() > pending["expires"]:
        return _error(400, "no login in progress")
    challenge = bytes.fromhex(pending["challenge"])

    def failed():
        # One answer for unknown credentials and failed verification alike.
        return _error(401, "login failed")

    cred_id = body.get("id")
    if (
        not isinstance(cred_id, str)
        or not cred_id
        or len(cred_id) > MAX_CREDENTIAL_ID_LENGTH
        or body.get("rawId", cred_id) != cred_id
    ):
        return failed()
    cred = users.get_credential(conn, cred_id)
    if cred is None:
        return failed()
    # Single use, whatever the outcome, also if the cookie was copied.
    if not challenges.use_login_challenge(
        conn, challenge, pending["expires"], time.time()
    ):
        return _error(400, "no login in progress")
    try:
        verified = verify_authentication_response(
            credential=body,
            expected_challenge=challenge,
            expected_rp_id=config.rp_id,
            expected_origin=config.origin,
            credential_public_key=bytes(cred["public_key"]),
            # The library accepts a counter of 0 from authenticators that do
            # not count, and rejects a non-increasing one otherwise.
            credential_current_sign_count=cred["sign_count"] or 0,
        )
    except Exception as e:
        _log_verify_failure("login", e, body, config)
        return failed()

    users.touch_credential(conn, cred_id, verified.new_sign_count, time.time())
    if not _log_in(cred["user_id"]):
        return failed()
    return jsonify({"ok": True})


@bp.post("/auth/logout")
def logout():
    session.clear()
    return jsonify({"ok": True})
