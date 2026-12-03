"""Web control panel: a JSON API under ``/api/`` and the Vue single-page app that uses it.

The app itself (``frontend/``, built into ``web_ui_plugin/dist``) is static: Flask serves its files and returns
``index.html`` for every other path so that the browser router can handle it. All data goes through the API.

Security model:
- Accounts with a login form and a signed session cookie. Every API route except ``/api/session`` and
  ``/api/login`` needs a logged-in account. Changing a password invalidates that account's sessions.
- Every account only sees and changes its own searches, items, allowlist and settings: all data access goes through
  ``g.user.id``. System routes (configuration, users, logs, the ntfy sender) are for admins only.
- A per-session CSRF token, sent in the ``X-CSRF-Token`` header, on every state-changing request, and a
  restrictive Content-Security-Policy (no inline scripts).
"""

import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from typing import NamedTuple
from urllib.parse import urlparse

from flask import Flask, abort, g, jsonify, request, send_from_directory, session
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import HTTPException

import accounts
import core
import db
import search_builder
import sources
from logger import get_logger
from ntfy_plugin import ntfy
from pyVintedVN import requester
from sources.ebay import MARKETPLACES
from wsgi_server import serve_until

logger = get_logger(__name__)

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Built by `npm run build` in frontend/ (the Docker image builds it).
DIST_DIR = os.path.join(_BASE_DIR, "dist")

app = Flask(__name__, static_folder=None)
# Without FLASK_SECRET_KEY, sessions do not survive a restart (everyone logs in again).
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_bytes(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    # Set SESSION_COOKIE_SECURE=true when the UI is served over https (reverse proxy).
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "").lower()
    in ("1", "true", "yes"),
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    MAX_CONTENT_LENGTH=1024 * 1024,
)

LOG_FILE_PATH = os.path.join("logs", "vinted.log")
LOG_PATTERN = re.compile(
    r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) - (.+?) - ([A-Z]+) - (.*)"
)
LOG_LEVELS = ("all", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

# Endpoints anyone may call, logged in or not.
PUBLIC_ENDPOINTS = {"healthz", "spa", "assets", "api_session", "api_login"}

ADMIN_ENDPOINTS = {
    "api_config",
    "api_update_config",
    "api_ntfy_sender",
    "api_set_ntfy_sender",
    "api_logs",
    "api_users",
    "api_add_user",
    "api_delete_user",
    "api_reset_user_password",
    "api_set_user_admin",
}

CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' https: data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'self'"
)


class CurrentUser(NamedTuple):
    id: int
    username: str
    is_admin: bool


# ---------------------------------------------------------------------------
# Authentication, CSRF, headers and errors
# ---------------------------------------------------------------------------


def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def _load_user():
    """The logged-in account, or None. A deleted account or a changed password ends the session."""
    user_id = session.get("uid")
    if not isinstance(user_id, int):
        return None
    row = db.get_user(user_id)
    if row is None or not row[2]:
        return None
    if session.get("pw") != accounts.session_fingerprint(row[2]):
        return None
    return CurrentUser(row[0], row[1], row[3])


@app.before_request
def enforce_security():
    g.user = None
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        sent = request.headers.get("X-CSRF-Token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(sent, expected):
            logger.warning(f"Rejected request without valid CSRF token: {request.path}")
            abort(400, "Invalid or missing CSRF token. Reload the page and retry.")
    if request.endpoint in PUBLIC_ENDPOINTS:
        return None
    g.user = _load_user()
    if g.user is None:
        session.pop("uid", None)
        return _reply("error", "Log in again.", 401)
    if request.endpoint in ADMIN_ENDPOINTS and not g.user.is_admin:
        return _reply("error", "Only admins can do this.", 403)
    return None


@app.after_request
def security_headers(response):
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.errorhandler(HTTPException)
def http_error(error):
    """Errors are JSON, like every other API answer."""
    return _reply("error", error.description or error.name, error.code)


def _reply(status, message, code=200, **extra):
    """API answer: ``status`` is success, warning or error; ``message`` is shown to the user."""
    errors = extra.pop("errors", None)
    body = {"status": status, "message": message, **extra}
    if errors:
        body["errors"] = errors
    return jsonify(body), code


def _invalid(errors, message=None):
    return _reply("error", message or errors[0], 400, errors=errors)


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _as_form(data):
    """A JSON object as the MultiDict the form validators read.

    ``true`` becomes a ticked checkbox, ``false`` and ``null`` an absent one, lists repeat their key and objects
    become JSON text (brands).
    """
    form = MultiDict()
    for key, value in data.items():
        for item in value if isinstance(value, list) else [value]:
            if item is None or item is False:
                continue
            if item is True:
                item = "on"
            elif isinstance(item, dict):
                item = json.dumps(item)
            elif not isinstance(item, str):
                item = str(item)
            form.add(key, item)
    return form


def _user_json(user):
    return {"id": user.id, "username": user.username, "is_admin": user.is_admin}


@app.get("/healthz")
def healthz():
    return "ok"


@app.get("/api/session")
def api_session():
    """Who is logged in, the CSRF token for later requests, and the version banner."""
    user = _load_user()
    is_up_to_date, current_ver, latest_version, github_url = core.check_version()
    return jsonify(
        {
            "user": _user_json(user) if user else None,
            "csrf_token": csrf_token(),
            "version": {
                "current": current_ver,
                "latest": latest_version,
                "up_to_date": is_up_to_date,
                "github_url": github_url,
            },
        }
    )


@app.post("/api/login")
def api_login():
    data = _body()
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    address = request.remote_addr or "?"
    if accounts.is_throttled(username, address):
        return _reply(
            "error", "Too many failed attempts. Wait a few minutes and retry.", 429
        )
    user = accounts.authenticate(username, password, address)
    if user is None:
        logger.warning(f"Failed login for {username[:32]!r} from {address}")
        return _reply("error", "Invalid username or password.", 401)
    # New session on login (no session fixation), with a fresh CSRF token.
    session.clear()
    session.permanent = True
    session["uid"] = user[0]
    session["pw"] = accounts.session_fingerprint(user[2])
    logger.info(f"User {user[1]!r} logged in")
    return _reply(
        "success",
        "Logged in.",
        user=_user_json(CurrentUser(user[0], user[1], user[3])),
        csrf_token=csrf_token(),
    )


@app.post("/api/logout")
def api_logout():
    session.clear()
    return _reply("success", "Logged out.", csrf_token=csrf_token())


# ---------------------------------------------------------------------------
# The single-page app
# ---------------------------------------------------------------------------


@app.get("/assets/<path:filename>")
def assets(filename):
    # Vite puts a content hash in every asset name: they never change, so they can be cached for long.
    return send_from_directory(
        os.path.join(DIST_DIR, "assets"), filename, max_age=365 * 24 * 3600
    )


@app.get("/", defaults={"path": ""})
@app.get("/<path:path>")
def spa(path):
    """Files at the root of the build (favicon), else index.html: the browser router handles the path."""
    if path.startswith("api/"):
        abort(404)
    if path and "/" not in path and os.path.isfile(os.path.join(DIST_DIR, path)):
        return send_from_directory(DIST_DIR, path, max_age=24 * 3600)
    if not os.path.isfile(os.path.join(DIST_DIR, "index.html")):
        return (
            "The web UI is not built. Run `npm ci && npm run build` in frontend/.",
            503,
            {"Content-Type": "text/plain; charset=utf-8"},
        )
    response = send_from_directory(DIST_DIR, "index.html", max_age=0)
    response.headers["Cache-Control"] = "no-cache"
    return response


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


def _fmt_ts(timestamp):
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")


def _item_url(query_url, item_id):
    parsed = urlparse(query_url)
    return f"{parsed.scheme}://{parsed.netloc}/items/{item_id}"


class _StoredItem:
    """The fields of a stored item that core.extra_costs reads."""

    def __init__(self, source, currency, shipping, service_fee):
        self.source = source
        self.currency = currency
        self.shipping = shipping
        self.service_fee = service_fee


def _format_item(row):
    source = row[10] if len(row) > 10 else "vinted"
    stored_url = row[11] if len(row) > 11 else None
    if stored_url and not stored_url.startswith("https://"):
        stored_url = None
    if not stored_url and source == "vinted":
        stored_url = _item_url(row[5], row[0])
    total = row[8] if len(row) > 8 else None
    return {
        "title": row[1],
        "price": str(row[2]) if row[2] is not None else None,
        "currency": row[3],
        "timestamp": _fmt_ts(row[4]),
        "query": core.query_display_name(row[5], row[7]),
        "url": stored_url,
        "photo_url": row[6],
        "total": str(total) if total is not None else None,
        "notified": row[9] if len(row) > 9 else True,
        "source": source,
        "source_label": sources.label(source),
        "costs": (
            core.extra_costs(
                _StoredItem(source, row[3], row[12], row[13] if len(row) > 13 else None)
            )
            if len(row) > 12
            else None
        ),
    }


def _format_items(rows):
    return [_format_item(row) for row in rows]


def _form_model(values, name=""):
    """The search form as the web UI edits it (see frontend/src/lib/types.ts, QueryForm)."""
    return {
        "sources": list(values["sources"] or []),
        "domain": values["domain"],
        "search_text": values["search_text"],
        "ebay_marketplace": (values.get("source_options") or {})
        .get("ebay", {})
        .get("marketplace", ""),
        "brands": [
            {"id": brand["id"], "title": brand["title"]}
            for brand in values["brand_items"]
        ],
        "price_from": values["price_from"],
        "price_to": values["price_to"],
        "required_words": values["required_words_text"],
        "excluded_words": values["excluded_words_text"],
        "status_ids": list(values["status_ids"]),
        "seller_countries": list(values["seller_countries"]),
        "query_name": name or "",
    }


def _format_queries(rows, user_id, with_builder=False):
    if with_builder:
        labels = db.get_brand_labels(user_id=user_id)
        countries = db.get_seller_countries(user_id=user_id)
        words = db.get_required_words(user_id=user_id)
        excluded = db.get_excluded_words(user_id=user_id)
        query_sources = db.get_query_sources(user_id=user_id)
    formatted = []
    for query_id, query_url, last_item, query_name in rows:
        entry = {
            "query_id": query_id,
            "display": core.query_display_name(query_url, query_name),
            "name": query_name or "",
            "last_found_item": _fmt_ts(last_item) if last_item else None,
        }
        if with_builder:
            names, options = query_sources.get(query_id, (None, None))
            details = (
                labels.get(query_id, {}),
                countries.get(query_id, []),
                words.get(query_id, []),
                excluded.get(query_id, []),
                names,
                options,
            )
            fields = search_builder.parse_url(query_url, *details)
            entry["summary"] = search_builder.describe(query_url, *details)
            entry["form"] = _form_model(search_builder.form_values(fields), query_name)
            entry["extra_filters"] = sorted(
                {k.removesuffix("[]") for k, _ in fields["extra_params"]}
            )
        formatted.append(entry)
    return formatted


def _int_arg(name, default, minimum, maximum):
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        value = default
    return min(maximum, max(minimum, value))


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


@app.get("/api/dashboard")
def api_dashboard():
    user_id = g.user.id
    settings = db.get_user_settings(user_id)
    last_item = db.get_last_found_item(user_id=user_id)
    return jsonify(
        {
            "stats": {
                "total_items": db.get_total_items_count(user_id=user_id),
                "total_queries": db.get_total_queries_count(user_id=user_id),
                "items_per_day": db.get_items_per_day(user_id=user_id),
                "last_item": _format_item(last_item) if last_item else None,
            },
            "queries": _format_queries(db.get_queries(user_id=user_id), user_id),
            "items": _format_items(db.get_items(limit=12, user_id=user_id)),
            "notifications_on": settings.get("notifications_enabled") == "True",
            "ntfy_running": db.get_parameter("ntfy_process_running") == "True",
        }
    )


# ---------------------------------------------------------------------------
# Searches
# ---------------------------------------------------------------------------


def _builder_options():
    settings = db.get_user_settings(g.user.id)
    return {
        "domains": [
            {"tld": tld, "country": country, "currency": currency}
            for tld, country, currency in search_builder.DOMAINS
        ],
        "conditions": [
            {"id": status_id, "label": label}
            for status_id, label in search_builder.CONDITIONS
        ],
        "seller_countries": [
            {"code": code, "country": country}
            for code, country in search_builder.SELLER_COUNTRIES
        ],
        "sources": [
            {
                "name": name,
                "label": source.label,
                "setup_error": source.setup_error(settings),
            }
            for name, source in sources.SOURCES.items()
        ],
        "ebay_marketplaces": [
            {"id": marketplace, "site": site, "country": country, "currency": currency}
            for marketplace, site, country, currency in MARKETPLACES
        ],
        "new_form": _form_model(search_builder.empty_form_values()),
    }


@app.get("/api/queries")
def api_queries():
    return jsonify(
        {
            "queries": _format_queries(
                db.get_queries(user_id=g.user.id), g.user.id, with_builder=True
            ),
            "builder": _builder_options(),
        }
    )


def _request_scrape():
    """Ask the scraper process to run now (shared Event set up by the supervisor)."""
    event = app.config.get("SCRAPE_NOW")
    if event is not None:
        event.set()
        return True
    return False


def _search_args(fields):
    return (
        fields["brands"],
        fields["seller_countries"],
        fields["required_words"],
        fields["excluded_words"],
        fields["sources"],
        fields["source_options"],
    )


@app.post("/api/queries")
def api_add_query():
    data = _body()
    fields, errors = search_builder.parse_form(_as_form(data))
    if errors:
        return _invalid(errors)
    try:
        url = search_builder.build_url(fields)
    except ValueError as e:
        return _invalid([str(e)])
    message, is_new_query = core.process_query(
        url, data.get("query_name"), *_search_args(fields), user_id=g.user.id
    )
    if not is_new_query:
        return _reply("warning", message, 409)
    if _request_scrape():
        message += " Searching now: results appear in Items within a few seconds."
    return _reply("success", message, 201)


@app.put("/api/queries/<int:query_id>")
def api_update_query(query_id):
    existing = db.get_query(query_id, user_id=g.user.id)
    if existing is None:
        return _reply("error", "Query not found.", 404)
    data = _body()
    fields, errors = search_builder.parse_form(_as_form(data))
    if errors:
        return _invalid(errors)
    # Keep filters the builder cannot edit (e.g. from queries created with a pasted link).
    extra = search_builder.parse_url(existing[1])["extra_params"]
    try:
        url = search_builder.build_url(fields, extra)
    except ValueError as e:
        return _invalid([str(e)])
    message, success = core.process_update_query(
        query_id, url, data.get("query_name"), *_search_args(fields), user_id=g.user.id
    )
    if not success:
        return _reply("error", message, 400)
    if _request_scrape():
        message += " Searching now: results appear in Items within a few seconds."
    return _reply("success", message)


@app.delete("/api/queries/<int:query_id>")
def api_remove_query(query_id):
    message, success = core.process_remove_query(query_id, g.user.id)
    return _reply("success", message) if success else _reply("error", message, 404)


@app.delete("/api/queries")
def api_remove_all_queries():
    message, success = core.process_remove_query("all", g.user.id)
    return _reply("success", message) if success else _reply("error", message, 400)


# Brand suggestions: {(domain, keyword): (timestamp, results)}
_BRAND_CACHE = {}
_BRAND_CACHE_TTL = 3600
_BRAND_CACHE_MAX = 500
_brand_lock = threading.Lock()


def search_brands(domain, keyword, limit=10):
    """Brands matching ``keyword`` on a Vinted site, most popular first. Cached for an hour."""
    key = (domain, keyword.lower())
    now = time.monotonic()
    with _brand_lock:
        cached = _BRAND_CACHE.get(key)
        if cached and now - cached[0] < _BRAND_CACHE_TTL:
            return cached[1]
        site = f"www.vinted.{domain}"
        requester.set_locale(site)
        response = requester.get(
            f"https://{site}/api/v2/brands",
            params={"keyword": keyword, "per_page": limit},
        )
        response.raise_for_status()
        results = [
            {
                "id": int(b["id"]),
                "title": str(b.get("title") or ""),
                "item_count": int(b.get("item_count") or 0),
            }
            for b in response.json().get("brands", [])
            if b.get("id") and b.get("title")
        ][:limit]
        if len(_BRAND_CACHE) >= _BRAND_CACHE_MAX:
            _BRAND_CACHE.clear()
        _BRAND_CACHE[key] = (now, results)
        return results


@app.get("/api/brands")
def api_brands():
    keyword = " ".join(request.args.get("q", "").split())[:50]
    domain = request.args.get("domain", search_builder.DEFAULT_DOMAIN)
    if domain not in search_builder.DOMAIN_CURRENCY:
        domain = search_builder.DEFAULT_DOMAIN
    if len(keyword) < 2:
        return jsonify({"brands": []})
    try:
        return jsonify({"brands": search_brands(domain, keyword)})
    except Exception as e:
        logger.warning(f"Brand lookup failed: {e!r}")
        return (
            jsonify({"brands": [], "error": "Brand search is unavailable right now."}),
            502,
        )


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------

ITEM_SORT_LABELS = {
    "newest": "Newest first",
    "oldest": "Oldest first",
    "price_asc": "Price: low to high",
    "price_desc": "Price: high to low",
}


@app.get("/api/items")
def api_items():
    user_id = g.user.id
    limit = _int_arg("limit", 50, 1, 500)
    sort = request.args.get("sort", "newest")
    if sort not in ITEM_SORT_LABELS:
        sort = "newest"
    selected = request.args.get("query", "")
    query_id = int(selected) if selected.isdigit() else None
    return jsonify(
        {
            "items": _format_items(
                db.get_items(limit=limit, query_id=query_id, sort=sort, user_id=user_id)
            ),
            "queries": _format_queries(db.get_queries(user_id=user_id), user_id),
            "sort_options": [
                {"value": value, "label": label}
                for value, label in ITEM_SORT_LABELS.items()
            ],
            "query": query_id,
            "sort": sort,
            "limit": limit,
        }
    )


# ---------------------------------------------------------------------------
# My settings (every account)
# ---------------------------------------------------------------------------

# eBay keys look like "Name-App-PRD-0a1b2c3d4-5e6f7a8b" (Client ID) or "PRD-0a1b2c3d4e5f-..." (Client Secret).
EBAY_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{8,200}$")


def _validate_int(form, key, minimum, maximum, label, errors):
    raw = form.get(key, "").strip()
    if not raw.isdigit() or not minimum <= int(raw) <= maximum:
        errors.append(f"{label} must be an integer between {minimum} and {maximum}.")
        return None
    return str(int(raw))


def validate_settings_form(form, is_admin=False):
    """Personal settings. Return (values_to_save, errors); nothing is saved when errors is non-empty.

    Only admins may point ntfy at a server on a private or local network.
    """
    errors = []
    values = {
        "notifications_enabled": str("notifications_enabled" in form),
        "banwords": form.get("banwords", ""),
    }
    for key, minimum, maximum, label in (
        ("ntfy_priority", 1, 5, "ntfy priority"),
        ("ebay_min_interval", 60, 86400, "eBay search interval"),
    ):
        values[key] = _validate_int(form, key, minimum, maximum, label, errors)

    ntfy_url = form.get("ntfy_url", "").strip().rstrip("/")
    ntfy_topic = form.get("ntfy_topic", "").strip()
    for error in (ntfy.validate_server_url(ntfy_url), ntfy.validate_topic(ntfy_topic)):
        if error:
            errors.append(error)
    if not errors:
        error = ntfy.check_destination(ntfy_url, allow_private=is_admin)
        if error:
            errors.append(error)
    values["ntfy_url"], values["ntfy_topic"] = ntfy_url, ntfy_topic
    if "ntfy_token_clear" in form:
        values["ntfy_token"] = ""
    elif form.get("ntfy_token", "").strip():
        values["ntfy_token"] = form["ntfy_token"].strip()

    ebay_client_id = form.get("ebay_client_id", "").strip()
    if ebay_client_id and not EBAY_KEY_RE.match(ebay_client_id):
        errors.append("The eBay Client ID looks invalid.")
    values["ebay_client_id"] = ebay_client_id
    if "ebay_client_secret_clear" in form:
        values["ebay_client_secret"] = ""
    elif form.get("ebay_client_secret", "").strip():
        secret = form["ebay_client_secret"].strip()
        if not EBAY_KEY_RE.match(secret):
            errors.append("The eBay Client Secret looks invalid.")
        values["ebay_client_secret"] = secret

    template = form.get("message_template", "")
    template_error = core.validate_message_template(template)
    if template_error:
        errors.append(template_error)
    values["message_template"] = template
    return values, errors


def _settings_json(user_id):
    values = db.get_user_settings(user_id)
    # Never send secrets back to the browser: only whether one is saved.
    return {
        "notifications_enabled": values.get("notifications_enabled") == "True",
        "ntfy_url": values.get("ntfy_url", ""),
        "ntfy_topic": values.get("ntfy_topic", ""),
        "ntfy_priority": values.get("ntfy_priority", "3"),
        "has_ntfy_token": bool(values.get("ntfy_token")),
        "ebay_client_id": values.get("ebay_client_id", ""),
        "has_ebay_secret": bool(values.get("ebay_client_secret")),
        "ebay_min_interval": values.get("ebay_min_interval") or "300",
        "banwords": [w for w in (values.get("banwords") or "").split("|||") if w],
        "message_template": values.get("message_template", ""),
    }


@app.get("/api/settings")
def api_settings():
    return jsonify(_settings_json(g.user.id))


@app.put("/api/settings")
def api_update_settings():
    data = _body()
    banwords = data.get("banwords")
    if isinstance(banwords, list):
        data["banwords"] = "|||".join(
            str(w).strip() for w in banwords if str(w).strip()
        )
    values, errors = validate_settings_form(_as_form(data), is_admin=g.user.is_admin)
    if errors:
        return _invalid(errors, "Settings not saved: " + errors[0])
    db.set_user_settings(g.user.id, values)
    return _reply("success", "Settings saved.", settings=_settings_json(g.user.id))


@app.post("/api/settings/password")
def api_change_password():
    data = _body()
    row = db.get_user(g.user.id)
    if not accounts.check_password(row[2], str(data.get("current_password") or "")):
        return _invalid(["The current password is wrong."])
    password = str(data.get("new_password") or "")
    error = accounts.validate_password(password, data.get("confirm_password"))
    if error:
        return _invalid([error])
    password_hash = accounts.hash_password(password)
    db.set_password_hash(g.user.id, password_hash)
    # Other sessions of this account are logged out; this one stays.
    session["pw"] = accounts.session_fingerprint(password_hash)
    logger.info(f"User {g.user.username!r} changed their password")
    return _reply("success", "Password changed. Your other sessions are logged out.")


@app.put("/api/settings/notifications")
def api_set_notifications():
    """Each account turns its own notifications on or off."""
    enabled = _body().get("enabled") is True
    db.set_user_settings(g.user.id, {"notifications_enabled": str(enabled)})
    return _reply(
        "success",
        f"Your notifications are {'on' if enabled else 'off'}.",
        enabled=enabled,
    )


@app.post("/api/ntfy/test")
def api_ntfy_test():
    config = ntfy.load_config(g.user.id)
    try:
        ntfy.send_notification(
            {
                "title": "Deal Watcher",
                "message": "Test notification: ntfy is configured correctly.",
                "url": None,
                "photo_url": None,
            },
            config,
        )
    except ntfy.NtfyError as e:
        return _reply("error", str(e))
    return _reply("success", "Test notification sent.")


@app.post("/api/ebay/test")
def api_ebay_test():
    source = sources.get("ebay")
    settings = db.get_user_settings(g.user.id)
    error = source.setup_error(settings)
    if error:
        return _reply("error", error)
    try:
        source.access_token(settings, force=True)
    except Exception as e:
        logger.warning(f"eBay test failed: {e!r}")
        message = (
            str(e) if isinstance(e, sources.SourceError) else "Could not reach eBay."
        )
        return _reply("error", message)
    return _reply("success", "eBay accepted the credentials.")


# ---------------------------------------------------------------------------
# System configuration (admins)
# ---------------------------------------------------------------------------

CONFIG_KEYS = (
    "items_per_query",
    "query_refresh_delay",
    "ntfy_enabled",
    "check_proxies",
    "proxy_list",
    "proxy_list_link",
    "user_agents",
    "default_headers",
)
CONFIG_FLAGS = ("ntfy_enabled", "check_proxies")


def _config_json():
    params = db.get_all_parameters()
    values = {key: params.get(key) or "" for key in CONFIG_KEYS}
    for key in CONFIG_FLAGS:
        values[key] = values[key] == "True"
    return values


@app.get("/api/config")
def api_config():
    return jsonify(_config_json())


def validate_config_form(form):
    """System settings. Return (values_to_save, errors); nothing is saved when errors is non-empty."""
    errors = []
    values = {
        "ntfy_enabled": str("ntfy_enabled" in form),
        "check_proxies": str("check_proxies" in form),
        "proxy_list": form.get("proxy_list", "").strip(),
    }
    for key, minimum, maximum, label in (
        ("items_per_query", 1, 96, "Items per query"),
        ("query_refresh_delay", 10, 86400, "Query refresh delay"),
    ):
        values[key] = _validate_int(form, key, minimum, maximum, label, errors)

    proxy_list_link = form.get("proxy_list_link", "").strip()
    if proxy_list_link and urlparse(proxy_list_link).scheme not in ("http", "https"):
        errors.append("Proxy list link must be an http(s) URL.")
    values["proxy_list_link"] = proxy_list_link

    try:
        user_agents = json.loads(form.get("user_agents", "[]") or "[]")
        if not isinstance(user_agents, list) or not all(
            isinstance(ua, str) for ua in user_agents
        ):
            raise ValueError
        values["user_agents"] = json.dumps(user_agents, indent=4)
    except ValueError:
        errors.append("User agents must be a JSON array of strings.")
    try:
        headers = json.loads(form.get("default_headers", "{}") or "{}")
        if not isinstance(headers, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in headers.items()
        ):
            raise ValueError
        values["default_headers"] = json.dumps(headers)
    except ValueError:
        errors.append("Default headers must be a JSON object of strings.")

    return values, errors


@app.put("/api/config")
def api_update_config():
    values, errors = validate_config_form(_as_form(_body()))
    if errors:
        return _invalid(errors, "Configuration not saved: " + errors[0])
    # Force a proxy re-check on next use.
    values["last_proxy_check_time"] = "1"
    db.set_parameters(values)
    logger.info(f"System configuration updated by {g.user.username!r}")
    return _reply("success", "Configuration updated.", config=_config_json())


@app.get("/api/system/ntfy")
def api_ntfy_sender():
    return jsonify({"running": db.get_parameter("ntfy_process_running") == "True"})


@app.put("/api/system/ntfy")
def api_set_ntfy_sender():
    """Start or stop the ntfy sender of every account."""
    start = _body().get("running") is True
    key = "ntfy_process_running"
    running = db.get_parameter(key) == "True"
    label = "ntfy sender"
    if start == running:
        state = "already running" if running else "not running"
        return _reply("warning", f"{label} {state}", running=running)
    db.set_parameter(key, str(start))
    action = "start" if start else "stop"
    logger.info(f"{label} {action} requested by {g.user.username!r}")
    return _reply("success", f"{label} {action} requested", running=start)


# ---------------------------------------------------------------------------
# Users (admins)
# ---------------------------------------------------------------------------


@app.get("/api/users")
def api_users():
    return jsonify(
        {
            "users": [
                {
                    "id": row[0],
                    "username": row[1],
                    "is_admin": row[2],
                    "created_at": row[3].strftime("%Y-%m-%d"),
                    "queries": row[4],
                }
                for row in db.list_users()
            ]
        }
    )


@app.post("/api/users")
def api_add_user():
    data = _body()
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    error = accounts.validate_username(username) or accounts.validate_password(password)
    if error:
        return _invalid([error])
    is_admin = data.get("is_admin") is True
    user_id = db.create_user(
        username, accounts.hash_password(password), is_admin=is_admin
    )
    if user_id is None:
        return _reply("error", f'The username "{username}" is taken.', 409)
    logger.info(f"User {username!r} created by {g.user.username!r}")
    return _reply(
        "success",
        f'Account "{username}" created. Give them the password; '
        "they can change it in My settings.",
        201,
    )


def _other_user(user_id):
    """(row, error reply): the target of an admin action, which must exist and not be the admin themself."""
    if user_id == g.user.id:
        return None, _reply("error", "Use My settings for your own account.", 400)
    row = db.get_user(user_id)
    if row is None:
        return None, _reply("error", "Account not found.", 404)
    return row, None


@app.delete("/api/users/<int:user_id>")
def api_delete_user(user_id):
    row, error = _other_user(user_id)
    if error:
        return error
    db.delete_user(user_id)
    logger.info(f"User {row[1]!r} deleted by {g.user.username!r}")
    return _reply("success", f'Account "{row[1]}" and all its data deleted.')


@app.put("/api/users/<int:user_id>/password")
def api_reset_user_password(user_id):
    row, error = _other_user(user_id)
    if error:
        return error
    password = str(_body().get("password") or "")
    problem = accounts.validate_password(password)
    if problem:
        return _invalid([problem])
    db.set_password_hash(user_id, accounts.hash_password(password))
    logger.info(f"Password of {row[1]!r} reset by {g.user.username!r}")
    return _reply(
        "success", f'Password of "{row[1]}" changed; their sessions are logged out.'
    )


@app.put("/api/users/<int:user_id>/admin")
def api_set_user_admin(user_id):
    row, error = _other_user(user_id)
    if error:
        return error
    make_admin = _body().get("is_admin") is True
    db.set_admin(user_id, make_admin)
    logger.info(f"User {row[1]!r} admin={make_admin} set by {g.user.username!r}")
    return _reply(
        "success",
        f'"{row[1]}" is {"now an admin" if make_admin else "no longer an admin"}.',
    )


# ---------------------------------------------------------------------------
# Allowlist
# ---------------------------------------------------------------------------


@app.get("/api/allowlist")
def api_allowlist():
    return jsonify({"countries": db.get_allowlist(g.user.id)})


@app.post("/api/allowlist")
def api_add_country():
    country = str(_body().get("country") or "").strip()
    if not country:
        return _invalid(["No country provided."])
    message, success = core.process_add_country(country, g.user.id)
    return _reply("success", message, 201) if success else _reply("warning", message)


@app.delete("/api/allowlist/<country>")
def api_remove_country(country):
    message, success = core.process_remove_country(country, g.user.id)
    return _reply("success", message) if success else _reply("error", message, 404)


@app.delete("/api/allowlist")
def api_clear_allowlist():
    db.clear_allowlist(g.user.id)
    return _reply("success", "Allowlist cleared.")


# ---------------------------------------------------------------------------
# Logs (admins)
# ---------------------------------------------------------------------------

# Parsed log entries, newest first, cached until the file changes.
_log_cache = {"key": None, "entries": []}


def _read_log_entries():
    try:
        stat = os.stat(LOG_FILE_PATH)
    except FileNotFoundError:
        return []
    key = (stat.st_mtime_ns, stat.st_size)
    if _log_cache["key"] != key:
        entries = []
        with open(LOG_FILE_PATH, "r", encoding="utf-8", errors="replace") as file:
            for line in file:
                match = LOG_PATTERN.match(line.rstrip("\n"))
                if match:
                    timestamp, module, level, message = match.groups()
                    entries.append(
                        {
                            "timestamp": timestamp,
                            "module": module.strip(),
                            "level": level,
                            "message": message,
                        }
                    )
        entries.reverse()
        _log_cache.update(key=key, entries=entries)
    return _log_cache["entries"]


@app.get("/api/logs")
def api_logs():
    offset = _int_arg("offset", 0, 0, 10**7)
    limit = _int_arg("limit", 100, 1, 1000)
    level_filter = request.args.get("level", "all")
    if level_filter not in LOG_LEVELS:
        level_filter = "all"

    try:
        entries = _read_log_entries()
    except OSError as e:
        logger.error(f"Error reading log file: {e}")
        return jsonify({"logs": [], "total": 0, "error": "Could not read log file"})

    if level_filter != "all":
        entries = [e for e in entries if e["level"] == level_filter]
    return jsonify({"logs": entries[offset : offset + limit], "total": len(entries)})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def web_ui_process(host="127.0.0.1", port=8000, stop_event=None, scrape_now=None):
    logger.info("Web UI process started")
    app.config["SCRAPE_NOW"] = scrape_now
    try:
        serve_until(app, host, port, stop_event, threads=4)
    except KeyboardInterrupt:
        pass
    except Exception:
        logger.exception("Error in web UI process")
    logger.info("Web UI process stopped")
