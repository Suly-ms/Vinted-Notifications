"""Web control panel.

Security model: HTTP Basic authentication on every route except ``/healthz`` and static files, a per-session
CSRF token on every state-changing request, and a restrictive Content-Security-Policy.
"""

import hmac
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime
from urllib.parse import urlparse

from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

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
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_bytes(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    MAX_CONTENT_LENGTH=1024 * 1024,
)

PROCESS_NAMES = ("ntfy",)
SECRET_PLACEHOLDER = "********"
LOG_FILE_PATH = os.path.join("logs", "vinted.log")
LOG_PATTERN = re.compile(
    r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) - (.+?) - ([A-Z]+) - (.*)"
)
LOG_LEVELS = ("all", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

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


# ---------------------------------------------------------------------------
# Authentication, CSRF and headers
# ---------------------------------------------------------------------------


def _credentials():
    return os.environ.get("WEB_UI_USERNAME", "admin"), os.environ.get(
        "WEB_UI_PASSWORD", ""
    )


def _is_authorized():
    username, password = _credentials()
    if not password:
        # Never serve the UI without a password (deal_watcher.py always sets one).
        return False
    auth = request.authorization
    if auth is None or auth.type != "basic":
        return False
    return hmac.compare_digest(
        (auth.username or "").encode(), username.encode()
    ) & hmac.compare_digest((auth.password or "").encode(), password.encode())


def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def enforce_security():
    if request.endpoint in ("healthz", "static"):
        return None
    if not _is_authorized():
        return Response(
            "Authentication required.",
            401,
            {"WWW-Authenticate": 'Basic realm="Deal Watcher", charset="UTF-8"'},
        )
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not hmac.compare_digest(sent, expected):
            logger.warning(f"Rejected request without valid CSRF token: {request.path}")
            abort(400, "Invalid or missing CSRF token. Reload the page and retry.")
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
    }


def _fmt_ts(timestamp):
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")


def _item_url(query_url, item_id):
    parsed = urlparse(query_url)
    return f"{parsed.scheme}://{parsed.netloc}/items/{item_id}"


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


class _StoredItem:
    """The fields of a stored item that core.extra_costs reads."""

    def __init__(self, source, currency, shipping, service_fee):
        self.source = source
        self.currency = currency
        self.shipping = shipping
        self.service_fee = service_fee


def _format_items(rows):
    return [_format_item(row) for row in rows]


def _format_queries(rows, with_builder=False):
    labels = db.get_brand_labels() if with_builder else {}
    countries = db.get_seller_countries() if with_builder else {}
    words = db.get_required_words() if with_builder else {}
    excluded = db.get_excluded_words() if with_builder else {}
    query_sources = db.get_query_sources() if with_builder else {}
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
            query_labels = labels.get(query_id, {})
            query_countries = countries.get(query_id, [])
            query_words = words.get(query_id, [])
            query_excluded = excluded.get(query_id, [])
            names, options = query_sources.get(query_id, (None, None))
            fields = search_builder.parse_url(
                query_url,
                query_labels,
                query_countries,
                query_words,
                query_excluded,
                names,
                options,
            )
            entry["summary"] = search_builder.describe(
                query_url,
                query_labels,
                query_countries,
                query_words,
                query_excluded,
                names,
                options,
            )
            entry["form"] = search_builder.form_values(fields)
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
    params = db.get_all_parameters()
    last_item = db.get_last_found_item()
    stats = {
        "total_items": db.get_total_items_count(),
        "total_queries": db.get_total_queries_count(),
        "items_per_day": db.get_items_per_day(),
        "last_item": _format_items([last_item])[0] if last_item else None,
    }
    return render_template(
        "index.html",
        params=params,
        queries=_format_queries(db.get_queries()),
        items=_format_items(db.get_items(limit=10)),
        ntfy_running=params.get("ntfy_process_running") == "True",
        stats=stats,
    )


def _builder_context():
    return {
        "domains": search_builder.DOMAINS,
        "conditions": search_builder.CONDITIONS,
        "seller_countries": search_builder.SELLER_COUNTRIES,
        "default_domain": search_builder.DEFAULT_DOMAIN,
        "domain_currency": search_builder.DOMAIN_CURRENCY,
        "new_form": search_builder.empty_form_values(),
        "sources": [
            {"name": name, "label": source.label, "setup_error": source.setup_error()}
            for name, source in sources.SOURCES.items()
        ],
        "ebay_marketplaces": MARKETPLACES,
    }


@app.route("/queries")
def queries():
    return render_template(
        "queries.html",
        queries=_format_queries(db.get_queries(), with_builder=True),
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
        url,
        request.form.get("query_name"),
        fields["brands"],
        fields["seller_countries"],
        fields["required_words"],
        fields["excluded_words"],
        fields["sources"],
        fields["source_options"],
    )
    if is_new_query and _request_scrape():
        message += " Searching now: results appear in Items within a few seconds."
    flash(message, "success" if is_new_query else "warning")
    return redirect(url_for("queries"))


@app.route("/remove_query/<int:query_id>", methods=["POST"])
def remove_query(query_id):
    message, success = core.process_remove_query(query_id)
    flash(message, "success" if success else "error")
    return redirect(url_for("queries"))


@app.route("/remove_query/all", methods=["POST"])
def remove_all_queries():
    message, success = core.process_remove_query("all")
    flash(message, "success" if success else "error")
    return redirect(url_for("queries"))


@app.route("/update_query/<int:query_id>", methods=["POST"])
def update_query(query_id):
    existing = db.get_query(query_id)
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
        fields["brands"],
        fields["seller_countries"],
        fields["required_words"],
        fields["excluded_words"],
        fields["sources"],
        fields["source_options"],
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
    limit = _int_arg("limit", 50, 1, 500)
    sort = request.args.get("sort", "newest")
    if sort not in ITEM_SORT_LABELS:
        sort = "newest"
    selected = request.args.get("query", "")
    query_id = int(selected) if selected.isdigit() else None

    formatted_queries = _format_queries(db.get_queries())
    selected_query_display = next(
        (q["display"] for q in formatted_queries if q["query_id"] == query_id), None
    )
    return render_template(
        "items.html",
        items=_format_items(db.get_items(limit=limit, query_id=query_id, sort=sort)),
        queries=formatted_queries,
        selected_query=selected,
        selected_query_display=selected_query_display,
        limit=limit,
        sort=sort,
        sort_options=ITEM_SORT_LABELS,
    )


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@app.route("/config")
def config():
    params = db.get_all_parameters()
    has_ntfy_token = bool(params.get("ntfy_token"))
    has_ebay_secret = bool(params.get("ebay_client_secret"))
    # Never send secrets back to the browser.
    params["ntfy_token"] = ""
    params["ebay_client_secret"] = ""
    return render_template(
        "config.html",
        params=params,
        has_ntfy_token=has_ntfy_token,
        has_ebay_secret=has_ebay_secret,
        secret_placeholder=SECRET_PLACEHOLDER,
    )


# eBay keys look like "Name-App-PRD-0a1b2c3d4-5e6f7a8b" (Client ID) or "PRD-0a1b2c3d4e5f-..." (Client Secret).
EBAY_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{8,200}$")


def _validate_int(form, key, minimum, maximum, label, errors):
    raw = form.get(key, "").strip()
    if not raw.isdigit() or not minimum <= int(raw) <= maximum:
        errors.append(f"{label} must be an integer between {minimum} and {maximum}.")
        return None
    return str(int(raw))


def validate_config_form(form):
    """Return (values_to_save, errors). Nothing is saved when errors is non-empty."""
    errors = []
    values = {
        "ntfy_enabled": str("ntfy_enabled" in form),
        "check_proxies": str("check_proxies" in form),
        "banwords": form.get("banwords", ""),
        "proxy_list": form.get("proxy_list", "").strip(),
    }

    for key, minimum, maximum, label in (
        ("items_per_query", 1, 96, "Items per query"),
        ("query_refresh_delay", 10, 86400, "Query refresh delay"),
        ("ntfy_priority", 1, 5, "ntfy priority"),
        ("ebay_min_interval", 60, 86400, "eBay search interval"),
    ):
        values[key] = _validate_int(form, key, minimum, maximum, label, errors)

    ntfy_url = form.get("ntfy_url", "").strip().rstrip("/")
    ntfy_topic = form.get("ntfy_topic", "").strip()
    for error in (ntfy.validate_server_url(ntfy_url), ntfy.validate_topic(ntfy_topic)):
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

    proxy_list_link = form.get("proxy_list_link", "").strip()
    if proxy_list_link and urlparse(proxy_list_link).scheme not in ("http", "https"):
        errors.append("Proxy list link must be an http(s) URL.")
    values["proxy_list_link"] = proxy_list_link

    template = form.get("message_template", "")
    template_error = core.validate_message_template(template)
    if template_error:
        errors.append(template_error)
    values["message_template"] = template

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
        for error in errors:
            flash(error, "error")
        flash("Configuration not saved.", "warning")
        return redirect(url_for("config"))

    # Force a proxy re-check on next use.
    values["last_proxy_check_time"] = "1"
    db.set_parameters(values)
    logger.info("Configuration updated")
    flash("Configuration updated", "success")
    return redirect(url_for("config"))


@app.route("/ntfy/test", methods=["POST"])
def ntfy_test():
    try:
        ntfy.send_notification(
            {
                "title": "Deal Watcher",
                "message": "Test notification: ntfy is configured correctly.",
                "url": None,
                "photo_url": None,
            }
        )
    except ntfy.NtfyError as e:
        return jsonify({"status": "error", "message": str(e)})
    return jsonify({"status": "success", "message": "Test notification sent."})


@app.route("/ebay/test", methods=["POST"])
def ebay_test():
    source = sources.get("ebay")
    error = source.setup_error()
    if error:
        return jsonify({"status": "error", "message": error})
    try:
        source.access_token(force=True)
    except Exception as e:
        logger.warning(f"eBay test failed: {e!r}")
        message = (
            str(e) if isinstance(e, sources.SourceError) else "Could not reach eBay."
        )
        return jsonify({"status": "error", "message": message})
    return jsonify({"status": "success", "message": "eBay accepted the credentials."})


@app.route("/control/<process_name>/<action>", methods=["POST"])
def control_process(process_name, action):
    if process_name not in PROCESS_NAMES:
        return jsonify({"status": "error", "message": "Invalid process name"})
    if action not in ("start", "stop"):
        return jsonify({"status": "error", "message": "Invalid action"})

    key = f"{process_name}_process_running"
    running = db.get_parameter(key) == "True"
    label = "ntfy notifications"

    if action == "start":
        if running:
            return jsonify({"status": "warning", "message": f"{label} already running"})
        if process_name == "ntfy":
            params = db.get_all_parameters()
            error = ntfy.validate_server_url(
                params.get("ntfy_url")
            ) or ntfy.validate_topic(params.get("ntfy_topic"))
            if error:
                return jsonify(
                    {"status": "error", "message": f"Configure ntfy first: {error}"}
                )
        db.set_parameter(key, "True")
    else:
        if not running:
            return jsonify({"status": "warning", "message": f"{label} not running"})
        db.set_parameter(key, "False")

    logger.info(f"{label} {action} requested")
    return jsonify({"status": "success", "message": f"{label} {action} requested"})


@app.route("/control/status", methods=["GET"])
def process_status():
    params = db.get_all_parameters()
    return jsonify(
        {
            name: params.get(f"{name}_process_running") == "True"
            for name in PROCESS_NAMES
        }
    )


# ---------------------------------------------------------------------------
# Allowlist
# ---------------------------------------------------------------------------


@app.route("/allowlist")
def allowlist():
    return render_template("allowlist.html", countries=db.get_allowlist())


@app.route("/add_country", methods=["POST"])
def add_country():
    country = request.form.get("country", "").strip()
    if not country:
        flash("No country provided", "error")
    else:
        message, success = core.process_add_country(country)
        flash(message, "success" if success else "warning")
    return redirect(url_for("allowlist"))


@app.route("/remove_country/<country>", methods=["POST"])
def remove_country(country):
    message, success = core.process_remove_country(country)
    flash(message, "success" if success else "error")
    return redirect(url_for("allowlist"))


@app.route("/clear_allowlist", methods=["POST"])
def clear_allowlist():
    db.clear_allowlist()
    flash("Allowlist cleared", "success")
    return redirect(url_for("allowlist"))


# ---------------------------------------------------------------------------
# Logs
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
