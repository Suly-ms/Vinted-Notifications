"""Web control panel.

Security model:
- Accounts with a login form and a signed session cookie. Every route except ``/healthz``, ``/login`` and static
  files needs a logged-in account. Changing a password invalidates that account's sessions.
- Every account only sees and changes its own searches, items, allowlist and settings: all data access goes through
  ``g.user.id``. System pages (Configuration, Users, Logs, process control) are for admins only.
- A per-session CSRF token on every state-changing request, and a restrictive Content-Security-Policy.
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

from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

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
app = Flask(
    __name__,
    template_folder=os.path.join(_BASE_DIR, "templates"),
    static_folder=os.path.join(_BASE_DIR, "static"),
)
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

SECRET_PLACEHOLDER = "********"
LOG_FILE_PATH = os.path.join("logs", "vinted.log")
LOG_PATTERN = re.compile(
    r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) - (.+?) - ([A-Z]+) - (.*)"
)
LOG_LEVELS = ("all", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

ADMIN_ENDPOINTS = {
    "config",
    "update_config",
    "process_status",
    "logs",
    "api_logs",
    "users",
    "add_user",
    "delete_user",
    "reset_user_password",
    "set_user_admin",
}

CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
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
# Authentication, CSRF and headers
# ---------------------------------------------------------------------------


def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = csrf_token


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


def _wants_json():
    return request.path.startswith(("/api/", "/control/")) or request.path.endswith(
        "/test"
    )


@app.before_request
def enforce_security():
    g.user = None
    if request.endpoint in ("healthz", "static"):
        return None
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(sent, expected):
            logger.warning(f"Rejected request without valid CSRF token: {request.path}")
            abort(400, "Invalid or missing CSRF token. Reload the page and retry.")
    if request.endpoint == "login":
        return None
    g.user = _load_user()
    if g.user is None:
        session.pop("uid", None)
        if _wants_json() or request.method != "GET":
            return jsonify({"status": "error", "message": "Log in again."}), 401
        return redirect(url_for("login", next=request.full_path.rstrip("?")))
    if request.endpoint in ADMIN_ENDPOINTS and not g.user.is_admin:
        abort(403)
    return None


@app.after_request
def security_headers(response):
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


@app.route("/healthz")
def healthz():
    return "ok"


def _safe_next(target):
    """Only local paths: never redirect to another site after login."""
    if target and target.startswith("/") and not target.startswith(("//", "/\\")):
        return target
    return url_for("index")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        if _load_user() is not None:
            return redirect(_safe_next(request.args.get("next")))
        return render_template("login.html", next=request.args.get("next", ""))

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    address = request.remote_addr or "?"
    if accounts.is_throttled(username, address):
        flash("Too many failed attempts. Wait a few minutes and retry.", "error")
        return render_template("login.html", next=request.form.get("next", "")), 429
    user = accounts.authenticate(username, password, address)
    if user is None:
        logger.warning(f"Failed login for {username[:32]!r} from {address}")
        flash("Invalid username or password.", "error")
        return render_template("login.html", next=request.form.get("next", "")), 401
    # New session on login (no session fixation), with a fresh CSRF token.
    session.clear()
    session.permanent = True
    session["uid"] = user[0]
    session["pw"] = accounts.session_fingerprint(user[2])
    logger.info(f"User {user[1]!r} logged in")
    return redirect(_safe_next(request.form.get("next")))


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Template helpers
# ---------------------------------------------------------------------------


@app.context_processor
def inject_globals():
    is_up_to_date, current_ver, latest_version, github_url = core.check_version()
    return {
        "github_url": github_url,
        "current_version": current_ver,
        "latest_version": latest_version,
        "is_up_to_date": is_up_to_date,
        "current_year": datetime.now().year,
        "current_user": g.get("user"),
    }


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
    return {
        "title": row[1],
        "price": row[2],
        "currency": row[3],
        "timestamp": _fmt_ts(row[4]),
        "query": core.query_display_name(row[5], row[7]),
        "url": stored_url,
        "photo_url": row[6],
        "total": row[8] if len(row) > 8 else None,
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


def _format_queries(rows, user_id, with_builder=False):
    if with_builder:
        labels = db.get_brand_labels(user_id=user_id)
        countries = db.get_seller_countries(user_id=user_id)
        words = db.get_required_words(user_id=user_id)
        excluded = db.get_excluded_words(user_id=user_id)
        query_sources = db.get_query_sources(user_id=user_id)
    formatted = []
    for i, (query_id, query_url, last_item, query_name) in enumerate(rows):
        entry = {
            "id": i + 1,
            "query_id": query_id,
            "query": query_url,
            "display": core.query_display_name(query_url, query_name),
            "name": query_name or "",
            "last_found_item": _fmt_ts(last_item) if last_item else "Never",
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
            entry["summary"] = search_builder.describe(query_url, *details)
            entry["form"] = search_builder.form_values(
                search_builder.parse_url(query_url, *details)
            )
            entry["extra_filters"] = sorted(
                {k.removesuffix("[]") for k, _ in entry["form"]["extra_params"]}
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
# Pages
# ---------------------------------------------------------------------------


@app.route("/")
def index():
    user_id = g.user.id
    settings = db.get_user_settings(user_id)
    last_item = db.get_last_found_item(user_id=user_id)
    stats = {
        "total_items": db.get_total_items_count(user_id=user_id),
        "total_queries": db.get_total_queries_count(user_id=user_id),
        "items_per_day": db.get_items_per_day(user_id=user_id),
        "last_item": _format_items([last_item])[0] if last_item else None,
    }
    return render_template(
        "index.html",
        queries=_format_queries(db.get_queries(user_id=user_id), user_id),
        items=_format_items(db.get_items(limit=10, user_id=user_id)),
        notifications_on=settings.get("notifications_enabled") == "True",
        ntfy_running=db.get_parameter("ntfy_process_running") == "True",
        stats=stats,
    )


def _builder_context():
    settings = db.get_user_settings(g.user.id)
    return {
        "domains": search_builder.DOMAINS,
        "conditions": search_builder.CONDITIONS,
        "seller_countries": search_builder.SELLER_COUNTRIES,
        "default_domain": search_builder.DEFAULT_DOMAIN,
        "domain_currency": search_builder.DOMAIN_CURRENCY,
        "new_form": search_builder.empty_form_values(),
        "sources": [
            {
                "name": name,
                "label": source.label,
                "setup_error": source.setup_error(settings),
            }
            for name, source in sources.SOURCES.items()
        ],
        "ebay_marketplaces": MARKETPLACES,
    }


@app.route("/queries")
def queries():
    return render_template(
        "queries.html",
        queries=_format_queries(
            db.get_queries(user_id=g.user.id), g.user.id, with_builder=True
        ),
        **_builder_context(),
    )


def _request_scrape():
    """Ask the scraper process to run now (shared Event set up by the supervisor)."""
    event = app.config.get("SCRAPE_NOW")
    if event is not None:
        event.set()
        return True
    return False


def _flash_errors(errors):
    for error in errors:
        flash(error, "error")


def _search_args(fields):
    return (
        fields["brands"],
        fields["seller_countries"],
        fields["required_words"],
        fields["excluded_words"],
        fields["sources"],
        fields["source_options"],
    )


@app.route("/add_query", methods=["POST"])
def add_query():
    fields, errors = search_builder.parse_form(request.form)
    if errors:
        _flash_errors(errors)
        return redirect(url_for("queries"))
    try:
        url = search_builder.build_url(fields)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("queries"))
    message, is_new_query = core.process_query(
        url, request.form.get("query_name"), *_search_args(fields), user_id=g.user.id
    )
    if is_new_query and _request_scrape():
        message += " Searching now: results appear in Items within a few seconds."
    flash(message, "success" if is_new_query else "warning")
    return redirect(url_for("queries"))


@app.route("/remove_query/<int:query_id>", methods=["POST"])
def remove_query(query_id):
    message, success = core.process_remove_query(query_id, g.user.id)
    flash(message, "success" if success else "error")
    return redirect(url_for("queries"))


@app.route("/remove_query/all", methods=["POST"])
def remove_all_queries():
    message, success = core.process_remove_query("all", g.user.id)
    flash(message, "success" if success else "error")
    return redirect(url_for("queries"))


@app.route("/update_query/<int:query_id>", methods=["POST"])
def update_query(query_id):
    existing = db.get_query(query_id, user_id=g.user.id)
    if existing is None:
        flash("Query not found.", "error")
        return redirect(url_for("queries"))
    fields, errors = search_builder.parse_form(request.form)
    if errors:
        _flash_errors(errors)
        return redirect(url_for("queries"))
    # Keep filters the builder cannot edit (e.g. from queries created with a pasted link).
    extra = search_builder.parse_url(existing[1])["extra_params"]
    try:
        url = search_builder.build_url(fields, extra)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("queries"))
    message, success = core.process_update_query(
        query_id,
        url,
        request.form.get("query_name"),
        *_search_args(fields),
        user_id=g.user.id,
    )
    if success and _request_scrape():
        message += " Searching now: results appear in Items within a few seconds."
    flash(message, "success" if success else "error")
    return redirect(url_for("queries"))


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


@app.route("/api/brands")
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


ITEM_SORT_LABELS = {
    "newest": "Newest first",
    "oldest": "Oldest first",
    "price_asc": "Price: low to high",
    "price_desc": "Price: high to low",
}


@app.route("/items")
def items():
    user_id = g.user.id
    limit = _int_arg("limit", 50, 1, 500)
    sort = request.args.get("sort", "newest")
    if sort not in ITEM_SORT_LABELS:
        sort = "newest"
    selected = request.args.get("query", "")
    query_id = int(selected) if selected.isdigit() else None

    formatted_queries = _format_queries(db.get_queries(user_id=user_id), user_id)
    selected_query_display = next(
        (q["display"] for q in formatted_queries if q["query_id"] == query_id), None
    )
    return render_template(
        "items.html",
        items=_format_items(
            db.get_items(limit=limit, query_id=query_id, sort=sort, user_id=user_id)
        ),
        queries=formatted_queries,
        selected_query=selected,
        selected_query_display=selected_query_display,
        limit=limit,
        sort=sort,
        sort_options=ITEM_SORT_LABELS,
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


@app.route("/settings")
def settings():
    values = db.get_user_settings(g.user.id)
    has_ntfy_token = bool(values.get("ntfy_token"))
    has_ebay_secret = bool(values.get("ebay_client_secret"))
    # Never send secrets back to the browser.
    values["ntfy_token"] = ""
    values["ebay_client_secret"] = ""
    return render_template(
        "settings.html",
        params=values,
        has_ntfy_token=has_ntfy_token,
        has_ebay_secret=has_ebay_secret,
        secret_placeholder=SECRET_PLACEHOLDER,
    )


@app.route("/update_settings", methods=["POST"])
def update_settings():
    values, errors = validate_settings_form(request.form, is_admin=g.user.is_admin)
    if errors:
        _flash_errors(errors)
        flash("Settings not saved.", "warning")
        return redirect(url_for("settings"))
    db.set_user_settings(g.user.id, values)
    flash("Settings saved.", "success")
    return redirect(url_for("settings"))


@app.route("/settings/password", methods=["POST"])
def change_password():
    row = db.get_user(g.user.id)
    if not accounts.check_password(row[2], request.form.get("current_password", "")):
        flash("The current password is wrong.", "error")
        return redirect(url_for("settings"))
    password = request.form.get("new_password", "")
    error = accounts.validate_password(password, request.form.get("confirm_password"))
    if error:
        flash(error, "error")
        return redirect(url_for("settings"))
    password_hash = accounts.hash_password(password)
    db.set_password_hash(g.user.id, password_hash)
    # Other sessions of this account are logged out; this one stays.
    session["pw"] = accounts.session_fingerprint(password_hash)
    logger.info(f"User {g.user.username!r} changed their password")
    flash("Password changed. Your other sessions are logged out.", "success")
    return redirect(url_for("settings"))


@app.route("/ntfy/test", methods=["POST"])
def ntfy_test():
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
        return jsonify({"status": "error", "message": str(e)})
    return jsonify({"status": "success", "message": "Test notification sent."})


@app.route("/ebay/test", methods=["POST"])
def ebay_test():
    source = sources.get("ebay")
    settings = db.get_user_settings(g.user.id)
    error = source.setup_error(settings)
    if error:
        return jsonify({"status": "error", "message": error})
    try:
        source.access_token(settings, force=True)
    except Exception as e:
        logger.warning(f"eBay test failed: {e!r}")
        message = (
            str(e) if isinstance(e, sources.SourceError) else "Could not reach eBay."
        )
        return jsonify({"status": "error", "message": message})
    return jsonify({"status": "success", "message": "eBay accepted the credentials."})


# ---------------------------------------------------------------------------
# System configuration (admins)
# ---------------------------------------------------------------------------


@app.route("/config")
def config():
    return render_template("config.html", params=db.get_all_parameters())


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


@app.route("/update_config", methods=["POST"])
def update_config():
    values, errors = validate_config_form(request.form)
    if errors:
        _flash_errors(errors)
        flash("Configuration not saved.", "warning")
        return redirect(url_for("config"))

    # Force a proxy re-check on next use.
    values["last_proxy_check_time"] = "1"
    db.set_parameters(values)
    logger.info(f"System configuration updated by {g.user.username!r}")
    flash("Configuration updated", "success")
    return redirect(url_for("config"))


@app.route("/control/<process_name>/<action>", methods=["POST"])
def control_process(process_name, action):
    if action not in ("start", "stop"):
        return jsonify({"status": "error", "message": "Invalid action"})

    if process_name == "notifications":
        # Each account turns its own notifications on or off.
        db.set_user_settings(
            g.user.id, {"notifications_enabled": str(action == "start")}
        )
        state = "on" if action == "start" else "off"
        return jsonify(
            {"status": "success", "message": f"Your notifications are {state}."}
        )

    if process_name != "ntfy":
        return jsonify({"status": "error", "message": "Invalid process name"})
    if not g.user.is_admin:
        return (
            jsonify(
                {"status": "error", "message": "Only admins control the ntfy sender."}
            ),
            403,
        )
    key = "ntfy_process_running"
    running = db.get_parameter(key) == "True"
    label = "ntfy sender"
    if action == "start":
        if running:
            return jsonify({"status": "warning", "message": f"{label} already running"})
        db.set_parameter(key, "True")
    else:
        if not running:
            return jsonify({"status": "warning", "message": f"{label} not running"})
        db.set_parameter(key, "False")
    logger.info(f"{label} {action} requested by {g.user.username!r}")
    return jsonify({"status": "success", "message": f"{label} {action} requested"})


@app.route("/control/status", methods=["GET"])
def process_status():
    return jsonify({"ntfy": db.get_parameter("ntfy_process_running") == "True"})


# ---------------------------------------------------------------------------
# Users (admins)
# ---------------------------------------------------------------------------


@app.route("/users")
def users():
    rows = [
        {
            "id": row[0],
            "username": row[1],
            "is_admin": row[2],
            "created_at": row[3].strftime("%Y-%m-%d"),
            "queries": row[4],
        }
        for row in db.list_users()
    ]
    return render_template("users.html", users=rows)


@app.route("/users/add", methods=["POST"])
def add_user():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    error = accounts.validate_username(username) or accounts.validate_password(password)
    if error:
        flash(error, "error")
        return redirect(url_for("users"))
    is_admin = "is_admin" in request.form
    user_id = db.create_user(
        username, accounts.hash_password(password), is_admin=is_admin
    )
    if user_id is None:
        flash(f'The username "{username}" is taken.', "error")
        return redirect(url_for("users"))
    logger.info(f"User {username!r} created by {g.user.username!r}")
    flash(
        f'Account "{username}" created. Give them the password; '
        "they can change it in My settings.",
        "success",
    )
    return redirect(url_for("users"))


def _other_user(user_id):
    """The target account of an admin action, or None if it does not exist or is the admin themself."""
    if user_id == g.user.id:
        flash("Use My settings for your own account.", "error")
        return None
    row = db.get_user(user_id)
    if row is None:
        flash("Account not found.", "error")
    return row


@app.route("/users/<int:user_id>/delete", methods=["POST"])
def delete_user(user_id):
    row = _other_user(user_id)
    if row is not None:
        db.delete_user(user_id)
        logger.info(f"User {row[1]!r} deleted by {g.user.username!r}")
        flash(f'Account "{row[1]}" and all its data deleted.', "success")
    return redirect(url_for("users"))


@app.route("/users/<int:user_id>/password", methods=["POST"])
def reset_user_password(user_id):
    row = _other_user(user_id)
    if row is not None:
        password = request.form.get("password", "")
        error = accounts.validate_password(password)
        if error:
            flash(error, "error")
        else:
            db.set_password_hash(user_id, accounts.hash_password(password))
            logger.info(f"Password of {row[1]!r} reset by {g.user.username!r}")
            flash(
                f'Password of "{row[1]}" changed; their sessions are logged out.',
                "success",
            )
    return redirect(url_for("users"))


@app.route("/users/<int:user_id>/admin", methods=["POST"])
def set_user_admin(user_id):
    row = _other_user(user_id)
    if row is not None:
        make_admin = request.form.get("is_admin") == "true"
        db.set_admin(user_id, make_admin)
        logger.info(f"User {row[1]!r} admin={make_admin} set by {g.user.username!r}")
        flash(
            f'"{row[1]}" is {"now an admin" if make_admin else "no longer an admin"}.',
            "success",
        )
    return redirect(url_for("users"))


# ---------------------------------------------------------------------------
# Allowlist
# ---------------------------------------------------------------------------


@app.route("/allowlist")
def allowlist():
    return render_template("allowlist.html", countries=db.get_allowlist(g.user.id))


@app.route("/add_country", methods=["POST"])
def add_country():
    country = request.form.get("country", "").strip()
    if not country:
        flash("No country provided", "error")
    else:
        message, success = core.process_add_country(country, g.user.id)
        flash(message, "success" if success else "warning")
    return redirect(url_for("allowlist"))


@app.route("/remove_country/<country>", methods=["POST"])
def remove_country(country):
    message, success = core.process_remove_country(country, g.user.id)
    flash(message, "success" if success else "error")
    return redirect(url_for("allowlist"))


@app.route("/clear_allowlist", methods=["POST"])
def clear_allowlist():
    db.clear_allowlist(g.user.id)
    flash("Allowlist cleared", "success")
    return redirect(url_for("allowlist"))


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


@app.route("/logs")
def logs():
    return render_template("logs.html")


@app.route("/api/logs")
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
