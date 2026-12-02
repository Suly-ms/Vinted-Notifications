"""Business logic shared by the scraper, the item extractor and the web UI."""

import math
import re
import string
import threading
import time
from collections import OrderedDict
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import requests

import db
from logger import get_logger
from pyVintedVN import Vinted, requester
from version import __version__

logger = get_logger(__name__)

# Only Vinted domains may be queried: the scraper sends requests (and cookies) to the query's host.
_VINTED_HOST_RE = re.compile(r"^(www\.)?vinted\.[a-z]{2,3}(\.[a-z]{2})?$")
_STRIPPED_PARAMS = ("time", "search_id", "disabled_personalization", "page")
MAX_QUERY_NAME_LENGTH = 100

# Default "is new" window in minutes; widened automatically for long refresh delays.
MIN_NEW_ITEM_WINDOW_MINUTES = 20


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


def normalize_query(query):
    """Validate a Vinted search URL and return its canonical form.

    Brand pages are converted to catalog searches, ``order`` is forced to ``newest_first`` and volatile
    parameters are removed. Raises ``ValueError`` for anything that is not an http(s) Vinted URL.
    """
    query = (query or "").strip()
    parsed_url = urlparse(query)
    host = (parsed_url.hostname or "").lower()
    if parsed_url.scheme not in ("http", "https") or not _VINTED_HOST_RE.match(host):
        raise ValueError(
            "The URL must be a Vinted search link (https://www.vinted.xx/...)."
        )
    if parsed_url.port is not None or parsed_url.username or parsed_url.password:
        raise ValueError("The URL must not contain a port or credentials.")

    path_parts = parsed_url.path.strip("/").split("/")
    path = parsed_url.path
    query_params = parse_qs(parsed_url.query)
    if len(path_parts) >= 2 and path_parts[0] == "brand":
        brand_id = path_parts[1].split("-")[0]
        if not brand_id.isdigit():
            raise ValueError("Unrecognised brand URL.")
        path = "/catalog"
        query_params = {"brand_ids[]": [brand_id]}

    query_params["order"] = ["newest_first"]
    for key in _STRIPPED_PARAMS:
        query_params.pop(key, None)

    return urlunparse(
        ("https", host, path, "", urlencode(query_params, doseq=True), "")
    )


def _clean_name(name):
    name = (name or "").strip()
    return name[:MAX_QUERY_NAME_LENGTH] or None


def query_display_name(query_url, query_name):
    """Name shown for a query: its custom name, else its search text, else the URL."""
    if query_name:
        return query_name
    search_text = parse_qs(urlparse(query_url).query).get("search_text", [None])[0]
    return search_text or query_url


def process_query(query, name=None):
    """Add a query. Returns (message, is_new_query)."""
    try:
        processed_query = normalize_query(query)
    except ValueError as e:
        return str(e), False
    if db.add_query_to_db(processed_query, _clean_name(name)):
        return "Query added.", True
    return "Query already exists.", False


def process_remove_query(query_id):
    """Remove one query by id, or every query with ``"all"``. Returns (message, success)."""
    if query_id == "all":
        db.remove_all_queries_from_db()
        return "All queries removed.", True
    if not str(query_id).isdigit():
        return "Invalid query id.", False
    if db.remove_query_from_db(int(query_id)):
        return "Query removed.", True
    return "Query not found.", False


def process_update_query(query_id, query, name):
    """Returns (message, success)."""
    try:
        processed_query = normalize_query(query)
    except ValueError as e:
        return str(e), False
    success, message = db.update_query_in_db(
        query_id, processed_query, _clean_name(name)
    )
    return message, success


# ---------------------------------------------------------------------------
# Allowlist
# ---------------------------------------------------------------------------


def _normalize_country(country):
    country = (country or "").replace(" ", "").upper()
    if len(country) != 2 or not country.isascii() or not country.isalpha():
        return None
    return country


def process_add_country(country):
    """Returns (message, success)."""
    code = _normalize_country(country)
    if code is None:
        return "Invalid country code.", False
    if code in db.get_allowlist():
        return f'Country "{code}" already in allowlist.', False
    db.add_to_allowlist(code)
    return f'Country "{code}" added.', True


def process_remove_country(country):
    """Returns (message, success)."""
    code = _normalize_country(country)
    if code is None:
        return "Invalid country code.", False
    db.remove_from_allowlist(code)
    return f'Country "{code}" removed.', True


# Seller countries never change: cache them to save one API call per item (bounded LRU).
_COUNTRY_CACHE_SIZE = 5000
_country_cache = OrderedDict()


def get_user_country(profile_id):
    """Return the seller's ISO country code, or "XX" when it cannot be determined."""
    if profile_id in _country_cache:
        _country_cache.move_to_end(profile_id)
        return _country_cache[profile_id]

    country = "XX"
    try:
        # Users are shared between all Vinted domains, so any locale works.
        response = requester.get(
            f"https://www.vinted.fr/api/v2/users/{int(profile_id)}?localize=false"
        )
        if response.status_code == 429:
            # This endpoint is slower but rate-limited later. One item is enough to read the country.
            response = requester.get(
                f"https://www.vinted.fr/api/v2/users/{int(profile_id)}/items?page=1&per_page=1"
            )
            if response.status_code == 200:
                country = response.json()["items"][0]["user"]["country_iso_code"]
        elif response.status_code == 200:
            country = response.json()["user"]["country_iso_code"]
        else:
            logger.warning(
                f"Could not get seller country (HTTP {response.status_code})"
            )
    except (
        requests.RequestException,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
    ) as e:
        logger.warning(f"Could not get seller country: {e!r}")

    if country != "XX":
        _country_cache[profile_id] = country
        if len(_country_cache) > _COUNTRY_CACHE_SIZE:
            _country_cache.popitem(last=False)
    return country


# ---------------------------------------------------------------------------
# Scraping and filtering
# ---------------------------------------------------------------------------


def new_item_window_minutes(refresh_delay_seconds):
    """Items older than this are ignored. Always at least two refresh cycles wide."""
    return max(
        MIN_NEW_ITEM_WINDOW_MINUTES, math.ceil(2 * refresh_delay_seconds / 60) + 1
    )


def process_items(queue):
    """Scrape every query once and put ``(new_items, query_id)`` batches in ``queue``.

    One failing query is logged and does not stop the others.
    """
    items_per_query = int(db.get_parameter("items_per_query") or 20)
    refresh_delay = int(db.get_parameter("query_refresh_delay") or 60)
    window = new_item_window_minutes(refresh_delay)
    vinted = Vinted()

    for query_id, query_url, _, _ in db.get_queries():
        try:
            all_items = vinted.items.search(query_url, nbr_items=items_per_query)
            data = [item for item in all_items if item.is_new_item(minutes=window)]
            queue.put((data, query_id))
            logger.info(f"Scraped {len(data)} new items for query {query_id}")
        except Exception as e:
            logger.error(f"Error scraping query {query_id}: {e!r}")


class _SafeFormatDict(dict):
    """Leaves unknown placeholders such as ``{foo}`` untouched instead of raising KeyError."""

    def __missing__(self, key):
        return "{" + key + "}"


TEMPLATE_FIELDS = ("title", "price", "brand", "size", "url", "image")


def format_message(template, item):
    values = _SafeFormatDict(
        title=item.title,
        price=f"{item.price} {item.currency}",
        brand=item.brand_title or "-",
        size=item.size_title or "-",
        url=item.url,
        image=item.photo or "",
    )
    try:
        return string.Formatter().vformat(template, (), values)
    except (ValueError, IndexError, AttributeError) as e:
        logger.warning(f"Invalid message template, using the default one: {e}")
        return f"{values['price']} - {values['brand']}"


def validate_message_template(template):
    """Return an error message, or None if the template is usable."""
    try:
        for _, field, _, _ in string.Formatter().parse(template):
            if field is not None and field not in TEMPLATE_FIELDS:
                return f"Unknown placeholder {{{field}}}. Allowed: " + ", ".join(
                    "{" + f + "}" for f in TEMPLATE_FIELDS
                )
    except ValueError as e:
        return f"Invalid template: {e}"
    return None


def build_notification(item, template):
    """Transport-agnostic notification payload consumed by the ntfy and RSS plugins."""
    return {
        "title": item.title,
        "message": format_message(template, item),
        "url": item.url,
        "photo_url": item.photo,
        "price": f"{item.price} {item.currency}",
        "brand": item.brand_title,
    }


def clear_item_queue(items_queue, new_items_queue, timeout=1.0):
    """Filter one scraped batch and push notifications for the new items.

    Order of checks per item (oldest first): already seen for this query, already stored by another query,
    seller country not allowed, title contains a banword. Errors on one item are logged and skipped.
    """
    try:
        data, query_id = items_queue.get(timeout=timeout)
    except Exception:  # queue.Empty
        return

    banwords_str = db.get_parameter("banwords") or ""
    template = db.get_parameter("message_template") or ""
    allowlist = db.get_allowlist()

    for item in reversed(data):
        try:
            last_query_timestamp = db.get_last_timestamp(query_id)
            if (
                last_query_timestamp is not None
                and last_query_timestamp >= item.raw_timestamp
            ):
                continue
            if db.is_item_in_db_by_id(item.id):
                db.update_last_timestamp(query_id, item.raw_timestamp)
                continue
            if allowlist:
                seller_id = (item.raw_data.get("user") or {}).get("id")
                country = get_user_country(seller_id) if seller_id else "XX"
                if country != "XX" and country not in allowlist:
                    db.update_last_timestamp(query_id, item.raw_timestamp)
                    continue
            if banwords_str and contains_banwords(item.title, banwords_str):
                db.update_last_timestamp(query_id, item.raw_timestamp)
                continue

            inserted = db.add_item_to_db(
                id=item.id,
                timestamp=item.raw_timestamp,
                price=item.price,
                title=item.title,
                photo_url=item.photo,
                query_id=query_id,
                currency=item.currency,
            )
            if inserted:
                new_items_queue.put(build_notification(item, template))
        except Exception:
            logger.exception(f"Error processing item {getattr(item, 'id', '?')}")


def contains_banwords(title, banwords_str):
    """True if ``title`` contains any banword (case-insensitive). Banwords are separated by ``|||``."""
    banwords = [w.strip().lower() for w in banwords_str.split("|||") if w.strip()]
    title_lower = (title or "").lower()
    return any(word in title_lower for word in banwords)


# ---------------------------------------------------------------------------
# Version check
# ---------------------------------------------------------------------------

_VERSION_CACHE_TTL = 6 * 60 * 60
_version_cache = {"checked_at": 0.0, "latest": None}
_version_lock = threading.Lock()


def check_version():
    """Return (is_up_to_date, current_version, latest_version, github_url).

    The GitHub lookup is cached for 6 hours and uses a short timeout; on failure the app is assumed up to date.
    """
    try:
        github_url = db.get_parameter("github_url") or ""
    except Exception:
        github_url = ""
    with _version_lock:
        now = time.monotonic()
        if github_url and (
            _version_cache["checked_at"] == 0.0
            or now - _version_cache["checked_at"] > _VERSION_CACHE_TTL
        ):
            _version_cache["checked_at"] = now
            _version_cache["latest"] = None
            try:
                response = requests.get(f"{github_url}/releases/latest", timeout=5)
                if response.status_code == 200 and "/releases/tag/" in response.url:
                    _version_cache["latest"] = response.url.rstrip("/").split("/")[-1]
            except requests.RequestException as e:
                logger.info(
                    f"Could not check for a new version: {e.__class__.__name__}"
                )
        latest = _version_cache["latest"]

    if not latest:
        return True, __version__, __version__, github_url
    return (
        latest.lstrip("v") == __version__.lstrip("v"),
        __version__,
        latest,
        github_url,
    )
