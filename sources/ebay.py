"""eBay source, through the official Browse API (``item_summary/search``).

Needs a free eBay developer account: each user sets their application's Client ID and Client Secret (production
keyset) in their own settings. The app uses the client-credentials OAuth flow (application token, public data only).
The default quota is 5,000 calls a day per keyset, hence ``ebay_min_interval`` between two searches of one query.
"""

import threading
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urlparse

import requests

from logger import get_logger

from .base import Source, SourceError

logger = get_logger(__name__)

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
OAUTH_SCOPE = "https://api.ebay.com/oauth/api_scope"
REQUEST_TIMEOUT = (5, 20)
MAX_LIMIT = 200

# (marketplace id, site, buyer country, currency)
MARKETPLACES = [
    ("EBAY_FR", "ebay.fr", "FR", "EUR"),
    ("EBAY_BE", "befr.ebay.be", "BE", "EUR"),
    ("EBAY_DE", "ebay.de", "DE", "EUR"),
    ("EBAY_AT", "ebay.at", "AT", "EUR"),
    ("EBAY_NL", "ebay.nl", "NL", "EUR"),
    ("EBAY_IT", "ebay.it", "IT", "EUR"),
    ("EBAY_ES", "ebay.es", "ES", "EUR"),
    ("EBAY_IE", "ebay.ie", "IE", "EUR"),
    ("EBAY_GB", "ebay.co.uk", "GB", "GBP"),
    ("EBAY_CH", "ebay.ch", "CH", "CHF"),
    ("EBAY_PL", "ebay.pl", "PL", "PLN"),
    ("EBAY_US", "ebay.com", "US", "USD"),
    ("EBAY_CA", "ebay.ca", "CA", "CAD"),
    ("EBAY_AU", "ebay.com.au", "AU", "AUD"),
]
MARKETPLACE_INFO = {m[0]: m for m in MARKETPLACES}
DEFAULT_MARKETPLACE = "EBAY_FR"
# Vinted site -> closest eBay marketplace, used as the default for new searches.
_MARKETPLACE_BY_COUNTRY = {country: mid for mid, _, country, _ in MARKETPLACES}

# Vinted condition ids (search builder) -> eBay condition ids.
CONDITION_IDS = {
    6: ["1000"],  # New with tags -> New
    1: ["1500", "1750"],  # New without tags -> New other, New with defects
    2: [
        "2000",
        "2500",
        "2750",
        "4000",
    ],  # Very good -> refurbished, Like new, Very good
    3: ["3000", "5000"],  # Good -> Used, Good
    4: ["6000"],  # Satisfactory -> Acceptable
}


def default_marketplace(vinted_domain):
    country = {"co.uk": "GB", "com": "US"}.get(vinted_domain, vinted_domain.upper())
    return _MARKETPLACE_BY_COUNTRY.get(country, DEFAULT_MARKETPLACE)


def _amount(data):
    try:
        return Decimal(str(data["value"]))
    except (KeyError, TypeError, InvalidOperation):
        return None


def _epoch(iso):
    try:
        return int(datetime.fromisoformat(iso).timestamp())
    except (AttributeError, ValueError):
        return None


# Hosts allowed in listing and image links (exact domain or a subdomain of it).
_EBAY_DOMAINS = {site.removeprefix("befr.") for _, site, _, _ in MARKETPLACES} | {
    "ebayimg.com",
    "ebaystatic.com",
}


def _safe_url(url):
    """Only https links to eBay domains are kept: they are rendered as links in the web UI and notifications."""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or parsed.port is not None or parsed.username:
        return None
    if any(host == d or host.endswith("." + d) for d in _EBAY_DOMAINS):
        return url
    return None


class EbayListing:
    """One eBay search result, with the attributes described in ``sources.base``."""

    source = "ebay"
    service_fee = None
    size_title = None
    is_promoted = False

    def __init__(self, data):
        try:
            self.id = str(data["itemId"])
            self.title = str(data["title"])
            price = data["price"]
            self.price = Decimal(str(price["value"]))
            self.currency = str(price["currency"])
        except (KeyError, TypeError, InvalidOperation) as e:
            raise ValueError(f"Unusable eBay item ({e!r})") from e
        self.url = _safe_url(data.get("itemWebUrl"))
        if not self.url:
            raise ValueError("eBay item without a valid link")

        image = (data.get("image") or {}).get("imageUrl") or next(
            (t.get("imageUrl") for t in data.get("thumbnailImages") or [] if t), None
        )
        self.photo = _safe_url(image)
        self.brand_title = ""
        self.seller_id = (data.get("seller") or {}).get("username")
        country = (data.get("itemLocation") or {}).get("country")
        self.seller_country = country.upper() if isinstance(country, str) else None
        self.raw_timestamp = _epoch(data.get("itemCreationDate"))

        # Cheapest shipping option to the buyer's country, in the item's currency.
        costs = [
            _amount(option.get("shippingCost"))
            for option in data.get("shippingOptions") or []
            if (option.get("shippingCost") or {}).get("currency") == self.currency
        ]
        costs = [c for c in costs if c is not None]
        self.shipping = min(costs) if costs else None
        self.total_price = self.price + (self.shipping or Decimal(0))

    def is_new_item(self, minutes=20):
        return True


class EbaySource(Source):
    name = "ebay"
    label = "eBay"
    min_interval_setting = "ebay_min_interval"

    def __init__(self):
        # Application tokens per keyset: {(client_id, hash(secret)): (token, expires_at)}.
        self._tokens = {}
        self._lock = threading.Lock()
        self._session = requests.Session()

    # -- configuration ----------------------------------------------------

    @staticmethod
    def _credentials(settings):
        settings = settings or {}
        return (
            (settings.get("ebay_client_id") or "").strip(),
            (settings.get("ebay_client_secret") or "").strip(),
        )

    def setup_error(self, settings):
        client_id, secret = self._credentials(settings)
        if not client_id or not secret:
            return "eBay is not configured: set your Client ID and Client Secret in My settings."
        return None

    def access_token(self, settings, force=False):
        """Application token for the account's keyset, cached until shortly before it expires."""
        client_id, secret = self._credentials(settings)
        if not client_id or not secret:
            raise SourceError(self.setup_error(settings))
        key = (client_id, hash(secret))
        with self._lock:
            cached = self._tokens.get(key)
            if not force and cached and time.monotonic() < cached[1]:
                return cached[0]
            response = self._session.post(
                TOKEN_URL,
                auth=(client_id, secret),
                data={"grant_type": "client_credentials", "scope": OAUTH_SCOPE},
                timeout=REQUEST_TIMEOUT,
            )
            if response.status_code in (400, 401):
                raise SourceError(
                    "eBay rejected the credentials (check the production Client ID and Client Secret)."
                )
            response.raise_for_status()
            data = response.json()
            if len(self._tokens) > 1000:
                self._tokens.clear()
            self._tokens[key] = (
                data["access_token"],
                time.monotonic() + int(data.get("expires_in", 7200)) - 120,
            )
            return data["access_token"]

    # -- search definition -------------------------------------------------

    def default_options(self, fields):
        return {"marketplace": default_marketplace(fields.get("domain", "fr"))}

    def parse_options(self, form, fields, errors):
        marketplace = (
            form.get("ebay_marketplace") or self.default_options(fields)["marketplace"]
        )
        if marketplace not in MARKETPLACE_INFO:
            errors.append("Unknown eBay site.")
            marketplace = DEFAULT_MARKETPLACE
        return {"marketplace": marketplace}

    @staticmethod
    def _marketplace(options):
        marketplace = (options or {}).get("marketplace")
        return (
            MARKETPLACE_INFO.get(marketplace) or MARKETPLACE_INFO[DEFAULT_MARKETPLACE]
        )

    def validate(self, fields, options):
        errors = []
        if not fields.get("search_text"):
            errors.append("eBay: enter keywords (brands only apply to Vinted).")
        _, site, _, currency = self._marketplace(options)
        price_set = (
            fields.get("price_from") is not None or fields.get("price_to") is not None
        )
        if price_set and currency != fields.get("currency"):
            errors.append(
                f"eBay: {site} uses {currency}, but the price range is in {fields.get('currency')}. "
                "Pick an eBay site with the same currency."
            )
        return errors

    def describe(self, fields, options):
        return self._marketplace(options)[1]

    def build_params(self, fields, options, limit):
        """Browse API query parameters and headers for a search definition."""
        marketplace, _, country, currency = self._marketplace(options)
        filters = [
            "buyingOptions:{FIXED_PRICE|BEST_OFFER}",
            f"deliveryCountry:{country}",
        ]
        condition_ids = [
            cid
            for status in fields.get("status_ids") or []
            for cid in CONDITION_IDS.get(status, [])
        ]
        if condition_ids:
            filters.append("conditionIds:{" + "|".join(condition_ids) + "}")
        low, high = fields.get("price_from"), fields.get("price_to")
        if low is not None or high is not None:
            # The item price can't exceed the max total (price + shipping): filtering on it is safe.
            low_text = format(low, "f") if low is not None else ""
            high_text = format(high, "f") if high is not None else ""
            filters.append(f"price:[{low_text}..{high_text}]")
            filters.append(f"priceCurrency:{currency}")
        params = {
            "q": fields.get("search_text") or "",
            "filter": ",".join(filters),
            "sort": "newlyListed",
            "limit": str(max(1, min(MAX_LIMIT, int(limit)))),
        }
        headers = {
            "X-EBAY-C-MARKETPLACE-ID": marketplace,
            # Shipping costs are computed for a buyer in the marketplace's country.
            "X-EBAY-C-ENDUSERCTX": "contextualLocation=" + quote(f"country={country}"),
        }
        return params, headers

    def search(self, query_url, fields, options, limit, settings=None):
        params, headers = self.build_params(fields, options, limit)
        for attempt in (1, 2):
            token = self.access_token(settings, force=attempt == 2)
            headers["Authorization"] = f"Bearer {token}"
            response = self._session.get(
                SEARCH_URL, params=params, headers=headers, timeout=REQUEST_TIMEOUT
            )
            if response.status_code != 401:
                break
        if response.status_code == 429:
            raise SourceError("eBay daily call limit reached (HTTP 429).")
        response.raise_for_status()
        listings = []
        for raw in response.json().get("itemSummaries") or []:
            try:
                listings.append(EbayListing(raw))
            except ValueError as e:
                logger.debug(f"Skipping eBay item: {e}")
        return listings
