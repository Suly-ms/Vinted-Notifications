"""User accounts: password hashing, validation and login throttling.

Passwords are hashed with werkzeug's ``generate_password_hash`` (scrypt). Accounts are created by admins only;
there is no public sign-up.
"""

import re
import threading
import time

from werkzeug.security import check_password_hash, generate_password_hash

import db

USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 200

# Login throttling: after MAX_FAILURES failed attempts for one username or one client address within
# FAILURE_WINDOW seconds, further attempts are refused until the window has passed.
MAX_FAILURES = 5
FAILURE_WINDOW = 300
_failures = {}
_failures_lock = threading.Lock()
# Verified against when the username does not exist, so both cases take the same time.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def hash_password(password):
    return generate_password_hash(password)


def check_password(password_hash, password):
    return bool(password_hash) and check_password_hash(password_hash, password or "")


def validate_username(username):
    if not USERNAME_RE.match(username or ""):
        return "Usernames are 3 to 32 characters: letters, digits, '.', '_' or '-'."
    return None


def validate_password(password, confirm=None):
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        return f"Passwords need at least {MIN_PASSWORD_LENGTH} characters."
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"Passwords are limited to {MAX_PASSWORD_LENGTH} characters."
    if confirm is not None and password != confirm:
        return "The two passwords differ."
    return None


def _recent_failures(key, now):
    attempts = [t for t in _failures.get(key, []) if now - t < FAILURE_WINDOW]
    if attempts:
        _failures[key] = attempts
    else:
        _failures.pop(key, None)
    return attempts


def is_throttled(username, address):
    now = time.monotonic()
    with _failures_lock:
        return any(
            len(_recent_failures(key, now)) >= MAX_FAILURES
            for key in (("user", (username or "").lower()), ("addr", address))
        )


def _record_failure(username, address):
    now = time.monotonic()
    with _failures_lock:
        for key in (("user", (username or "").lower()), ("addr", address)):
            _failures.setdefault(key, []).append(now)
        if len(_failures) > 10000:  # bound memory under a flood of usernames
            _failures.clear()


def authenticate(username, password, address):
    """Return the user row (id, username, password_hash, is_admin) for valid credentials, else None.

    Returns None without checking while the username or the client address is throttled.
    """
    if is_throttled(username, address):
        return None
    user = db.get_user_by_username(username or "")
    stored = user[2] if user and user[2] else _DUMMY_HASH
    if check_password_hash(stored, password or "") and user and user[2]:
        with _failures_lock:
            _failures.pop(("user", (username or "").lower()), None)
        return user
    _record_failure(username, address)
    return None


def session_fingerprint(password_hash):
    """Short value stored in the session: changing the password invalidates every existing session."""
    return (password_hash or "")[-16:]
