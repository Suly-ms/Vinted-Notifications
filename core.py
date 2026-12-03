"""Business logic shared by the scraper, the item extractor and the web UI."""

import re
import string
import threading
import time
import unicodedata
from collections import OrderedDict
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import requests

import db
import sources
from logger import get_logger
from pyVintedVN import requester
from sources.vinted import (  # noqa: F401 (re-exported)
    MIN_NEW_ITEM_WINDOW_MINUTES,
    new_item_window_minutes,
)
from version import __version__

logger = get_logger(__name__)

# Only Vinted domains may be queried: the scraper sends requests (and cookies) to the query's host.
_VINTED_HOST_RE = re.compile(r"^(www\.)?vinted\.[a-z]{2,3}(\.[a-z]{2})?$")
_STRIPPED_PARAMS = ("time", "search_id", "disabled_personalization", "page")
MAX_QUERY_NAME_LENGTH = 100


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


def process_query(
    query,
    name=None,
    brand_labels=None,
    seller_countries=None,
    required_words=None,
    excluded_words=None,
    search_sources=None,
    source_options=None,
    user_id=None,
):
    """Add a query for ``user_id`` (default: first admin). Returns (message, is_new_query)."""
    try:
        processed_query = normalize_query(query)
    except ValueError as e:
        return str(e), False
    if db.add_query_to_db(
        processed_query,
        _clean_name(name),
        brand_labels,
        seller_countries,
        required_words,
        excluded_words,
        search_sources,
        source_options,
        user_id,
    ):
        return "Query added.", True
    return "Query already exists.", False


def process_remove_query(query_id, user_id):
    """Remove one of the account's queries by id, or all of them with ``"all"``. Returns (message, success)."""
    if query_id == "all":
        db.remove_all_queries_from_db(user_id)
        return "All queries removed.", True
    if not str(query_id).isdigit():
        return "Invalid query id.", False
    if db.remove_query_from_db(int(query_id), user_id):
        return "Query removed.", True
    return "Query not found.", False


def process_update_query(
    query_id,
    query,
    name,
    brand_labels=None,
    seller_countries=None,
    required_words=None,
    excluded_words=None,
    search_sources=None,
    source_options=None,
    user_id=None,
):
    """Returns (message, success). With ``user_id``, only that account's query can be changed."""
    try:
        processed_query = normalize_query(query)
    except ValueError as e:
        return str(e), False
    success, message = db.update_query_in_db(
        query_id,
        processed_query,
        _clean_name(name),
        brand_labels,
        seller_countries,
        required_words,
        excluded_words,
        search_sources,
        source_options,
        user_id,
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


def process_add_country(country, user_id):
    """Returns (message, success)."""
    code = _normalize_country(country)
    if code is None:
        return "Invalid country code.", False
    if code in db.get_allowlist(user_id):
        return f'Country "{code}" already in allowlist.', False
    db.add_to_allowlist(code, user_id)
    return f'Country "{code}" added.', True


def process_remove_country(country, user_id):
    """Returns (message, success)."""
    code = _normalize_country(country)
    if code is None:
        return "Invalid country code.", False
    db.remove_from_allowlist(code, user_id)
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
        # Users are shared between all Vinted domains: use the site whose cookies the session holds.
        site = requester.locale
        response = requester.get(
            f"https://{site}/api/v2/users/{int(profile_id)}?localize=false"
        )
        if response.status_code == 429:
            # This endpoint is slower but rate-limited later. One item is enough to read the country.
            response = requester.get(
                f"https://{site}/api/v2/users/{int(profile_id)}/items?page=1&per_page=1"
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


# Last search time per (query id, source, search signature), for sources with a minimum interval (API quotas).
# Lives in the scraper process. An edited search gets a new signature and runs at once.
_last_search = {}


def _due(source, key, now, settings):
    if not source.min_interval_setting:
        return True
    try:
        interval = int(settings.get(source.min_interval_setting) or 0)
    except ValueError:
        interval = 0
    last = _last_search.get(key)
    return last is None or now - last >= interval


def process_items(queue, stop_event=None):
    """Run every query on each of its sources and put ``(listings, query_id, source_name)`` batches in ``queue``.

    One failing query or source is logged and does not stop the others. Returns early when ``stop_event`` is set.
    """
    import search_builder  # imports core: imported here to avoid a cycle

    items_per_query = int(db.get_parameter("items_per_query") or 20)
    refresh_delay = int(db.get_parameter("query_refresh_delay") or 60)

    try:
        pruned = db.prune_seen_items()
        if pruned:
            logger.info(f"Forgot {pruned} listings not seen for 30 days")
    except Exception as e:
        logger.error(f"Could not prune seen listings: {e!r}")

    started, unavailable, user_settings = set(), {}, {}
    for query_id, query_url, user_id, names, options in db.get_scrape_queries():
        fields = search_builder.parse_url(query_url)
        if user_id not in user_settings:
            user_settings[user_id] = db.get_user_settings(user_id)
        settings = user_settings[user_id]
        for name in names or sources.DEFAULT_SOURCES:
            if stop_event is not None and stop_event.is_set():
                return
            source = sources.get(name)
            if source is None:
                logger.warning(f"Query {query_id}: unknown source {name!r}, skipped")
                continue
            if name not in started:
                started.add(name)
                source.begin_cycle(refresh_delay)
            error = source.setup_error(settings)
            if error:
                unavailable.setdefault((name, error), set()).add(user_id)
                continue
            source_options = options.get(name) or source.default_options(fields)
            key = (query_id, name, query_url, repr(sorted(source_options.items())))
            now = time.monotonic()
            if not _due(source, key, now, settings):
                continue
            _last_search[key] = now
            try:
                data = source.search(
                    query_url, fields, source_options, items_per_query, settings
                )
                queue.put((data, query_id, name))
                logger.info(
                    f"Scraped {len(data)} items for query {query_id} on {source.label}"
                )
            except Exception as e:
                logger.error(
                    f"Error scraping query {query_id} on {source.label}: {e!r}"
                )
    for (name, error), users in unavailable.items():
        logger.warning(
            f"{sources.label(name)} skipped for {len(users)} account(s): {error}"
        )


class _SafeFormatDict(dict):
    """Leaves unknown placeholders such as ``{foo}`` untouched instead of raising KeyError."""

    def __missing__(self, key):
        return "{" + key + "}"


TEMPLATE_FIELDS = (
    "title",
    "price",
    "fee",
    "shipping",
    "costs",
    "total",
    "brand",
    "size",
    "url",
    "image",
    "source",
)


def _money(amount, currency):
    return f"{amount} {currency}" if amount is not None else None


def total_price(item):
    """What the search's max price applies to, as a Decimal, or None if unknown.

    Vinted: price + buyer protection fee (shipping is chosen at checkout). eBay: price + cheapest shipping.
    """
    try:
        if getattr(item, "total_price", None) is not None:
            return Decimal(str(item.total_price))
        if getattr(item, "service_fee", None) is not None:
            return Decimal(str(item.price)) + Decimal(str(item.service_fee))
    except (InvalidOperation, ValueError):
        pass
    return None


def query_max_price(query_url):
    """The search's maximum price (``price_to``), which applies to the total, or None."""
    raw = parse_qs(urlparse(query_url).query).get("price_to", [None])[0]
    try:
        return Decimal(raw) if raw else None
    except InvalidOperation:
        return None


def extra_costs(item):
    """Human summary of what is added to the item price, e.g. '+ 0.95 EUR protection, shipping extra'."""
    fee = getattr(item, "service_fee", None)
    shipping = getattr(item, "shipping", None)
    if getattr(item, "source", "vinted") == "vinted":
        if fee is None:
            return "shipping extra"
        return f"+ {_money(fee, item.currency)} protection, shipping extra"
    if shipping is None:
        return "shipping not included"
    if Decimal(str(shipping)) == 0:
        return "free shipping"
    return f"+ {_money(shipping, item.currency)} shipping"


def format_message(template, item):
    price = _money(item.price, item.currency)
    total = total_price(item)
    values = _SafeFormatDict(
        title=item.title,
        price=price,
        fee=_money(getattr(item, "service_fee", None), item.currency) or "-",
        shipping=_money(getattr(item, "shipping", None), item.currency) or "-",
        costs=extra_costs(item),
        source=sources.label(getattr(item, "source", "vinted")),
        total=_money(total, item.currency) or price,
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
    """Transport-agnostic notification payload consumed by the ntfy plugin."""
    return {
        "title": item.title,
        "message": format_message(template, item),
        "url": item.url,
        "photo_url": item.photo,
        "price": f"{item.price} {item.currency}",
        "total": _money(total_price(item), item.currency),
        "brand": item.brand_title,
        "source": getattr(item, "source", "vinted"),
        "source_label": sources.label(getattr(item, "source", "vinted")),
    }


class _QueryFilters:
    """Filters of one search, loaded once per scraped batch."""

    def __init__(self, query_id, user_id, settings):
        self.banwords = settings.get("banwords") or ""
        self.allowlist = db.get_allowlist(user_id)
        query = db.get_query(query_id)
        self.max_total = query_max_price(query[1]) if query else None
        self.seller_countries = db.get_seller_countries(query_id)
        self.required_words = db.get_required_words(query_id)
        self.excluded_words = db.get_excluded_words(query_id)

    def accepts(self, item):
        """True if the item passes the price, title, banword and seller-country filters."""
        total = total_price(item)
        if self.max_total is not None and total is not None and total > self.max_total:
            return False
        if self.required_words and not contains_all_words(
            item.title, self.required_words
        ):
            return False
        if self.banwords and contains_banwords(item.title, self.banwords):
            return False
        if self.excluded_words and contains_any_word(item.title, self.excluded_words):
            return False
        if self.allowlist or self.seller_countries:
            # Unknown countries ("XX") are let through rather than silently dropped.
            country = getattr(item, "seller_country", None)
            if not country:
                seller_id = item.seller_id
                vinted = getattr(item, "source", "vinted") == "vinted"
                country = get_user_country(seller_id) if seller_id and vinted else "XX"
            if country != "XX" and (
                (self.allowlist and country not in self.allowlist)
                or (self.seller_countries and country not in self.seller_countries)
            ):
                return False
        return True


def clear_item_queue(items_queue, new_items_queue, timeout=1.0):
    """Filter one scraped batch, store the matching listings and notify the new ones.

    Batches are ``(listings, query_id, source_name)`` (``source_name`` defaults to Vinted when omitted).
    A listing is new for a query when its id was never seen in that query's results on that source. On the first
    batch of a query on a source, the matching listings already online are stored (visible in the web UI) but not
    notified.

    Checks per candidate (oldest first): already stored by another query, total price over the search's maximum,
    required title words, banwords, seller country. Errors on one item are logged and skipped.
    """
    try:
        batch = items_queue.get(timeout=timeout)
    except Exception:  # queue.Empty
        return
    data, query_id = batch[0], batch[1]
    source = batch[2] if len(batch) > 2 else "vinted"

    ids = [str(item.id) for item in data]
    seeding = not db.is_query_seeded(query_id, source)
    candidates = set(ids) if seeding else db.filter_unseen(query_id, ids, source)
    db.mark_seen(query_id, ids, source)
    if seeding:
        db.mark_query_seeded(query_id, source)
    if not candidates:
        return

    user_id = db.get_query_owner(query_id)
    if user_id is None:  # query deleted meanwhile
        return
    settings = db.get_user_settings(user_id)
    filters = _QueryFilters(query_id, user_id, settings)
    template = settings.get("message_template") or db.DEFAULT_MESSAGE_TEMPLATE
    found_at = int(time.time())
    stored = 0

    # The API lists newest first: process oldest first.
    for item in reversed(data):
        if str(item.id) not in candidates:
            continue
        try:
            if db.is_item_stored_for_query_owner(
                query_id, item.id, source
            ) or not filters.accepts(item):
                continue
            inserted = db.add_item_to_db(
                id=item.id,
                timestamp=item.raw_timestamp or found_at,
                price=item.price,
                title=item.title,
                photo_url=item.photo,
                query_id=query_id,
                currency=item.currency,
                service_fee=getattr(item, "service_fee", None),
                total_price=total_price(item),
                notified=not seeding,
                source=source,
                url=item.url,
                shipping=getattr(item, "shipping", None),
            )
            if inserted:
                stored += 1
                if not seeding:
                    notification = build_notification(item, template)
                    notification["user_id"] = user_id
                    new_items_queue.put(notification)
        except Exception:
            logger.exception(f"Error processing item {getattr(item, 'id', '?')}")

    if seeding:
        logger.info(
            f"Query {query_id}: first scrape on {sources.label(source)}, {stored} of {len(ids)} listings "
            "online match the filters "
            "(stored without notification)"
        )


def normalize_text(text):
    """Lowercase and strip accents, so 'Écran' matches 'ecran'."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def contains_all_words(title, words):
    """True if every word appears in ``title`` (case and accents ignored)."""
    normalized = normalize_text(title)
    return all(normalize_text(word) in normalized for word in words)


def contains_any_word(title, words):
    """True if any word appears in ``title`` (case and accents ignored)."""
    normalized = normalize_text(title)
    return any(normalize_text(word) in normalized for word in words)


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
