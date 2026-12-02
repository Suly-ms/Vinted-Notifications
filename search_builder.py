"""Build searches from form fields, so users never have to copy a link from a marketplace.

A search definition is stored as a canonical Vinted catalog URL (keywords, price, conditions, brands), plus its
sources (``queries.sources``) and their options (``queries.source_options``). This module converts between form
fields and that storage, and describes searches for display. Each source (``sources/``) translates the fields into
its own API request.
"""

import json
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl, urlencode, urlparse

import core
import sources

# (top-level domain, country, currency)
DOMAINS = [
    ("fr", "France", "EUR"),
    ("be", "Belgium", "EUR"),
    ("nl", "Netherlands", "EUR"),
    ("lu", "Luxembourg", "EUR"),
    ("de", "Germany", "EUR"),
    ("at", "Austria", "EUR"),
    ("it", "Italy", "EUR"),
    ("es", "Spain", "EUR"),
    ("pt", "Portugal", "EUR"),
    ("ie", "Ireland", "EUR"),
    ("fi", "Finland", "EUR"),
    ("gr", "Greece", "EUR"),
    ("lt", "Lithuania", "EUR"),
    ("lv", "Latvia", "EUR"),
    ("ee", "Estonia", "EUR"),
    ("sk", "Slovakia", "EUR"),
    ("si", "Slovenia", "EUR"),
    ("hr", "Croatia", "EUR"),
    ("pl", "Poland", "PLN"),
    ("cz", "Czechia", "CZK"),
    ("se", "Sweden", "SEK"),
    ("dk", "Denmark", "DKK"),
    ("ro", "Romania", "RON"),
    ("hu", "Hungary", "HUF"),
    ("co.uk", "United Kingdom", "GBP"),
    ("com", "United States", "USD"),
]
DOMAIN_CURRENCY = {tld: currency for tld, _, currency in DOMAINS}

# Seller countries (ISO 3166 codes as returned by Vinted user profiles).
SELLER_COUNTRIES = [
    ("GB" if tld == "co.uk" else "US" if tld == "com" else tld.upper(), country)
    for tld, country, _ in DOMAINS
]
SELLER_COUNTRY_CODES = {code for code, _ in SELLER_COUNTRIES}
DEFAULT_DOMAIN = "fr"

# Vinted item condition ids ("status_ids[]"), best first.
CONDITIONS = [
    (6, "New with tags"),
    (1, "New without tags"),
    (2, "Very good"),
    (3, "Good"),
    (4, "Satisfactory"),
]
CONDITION_LABELS = dict(CONDITIONS)

MAX_SEARCH_TEXT_LENGTH = 200
MAX_BRANDS = 20
MAX_REQUIRED_WORDS = 10
MAX_WORD_LENGTH = 50
MAX_PRICE = Decimal(1000000)
_BUILDER_KEYS = {
    "search_text",
    "brand_ids[]",
    "status_ids[]",
    "price_from",
    "price_to",
    "currency",
    "order",
}
_PRICE_RE = re.compile(r"^\d+([.,]\d{1,2})?$")


def domain_of(url):
    host = (urlparse(url).hostname or "").lower()
    domain = host.removeprefix("www.").removeprefix("vinted.")
    return domain if domain in DOMAIN_CURRENCY else DEFAULT_DOMAIN


def _parse_price(raw, label, errors):
    raw = (raw or "").strip()
    if not raw:
        return None
    if not _PRICE_RE.match(raw):
        errors.append(f"{label} must be a number with at most 2 decimals.")
        return None
    value = Decimal(raw.replace(",", "."))
    if value > MAX_PRICE:
        errors.append(f"{label} is too large.")
        return None
    return value


def _format_price(value):
    return format(value.normalize(), "f") if value is not None else None


def _parse_brands(raw_values, errors):
    """Brands come from the form as JSON objects {"id": 53, "title": "Nike"}. Returns {id: title}."""
    brands = {}
    for raw in raw_values:
        try:
            data = json.loads(raw)
            brand_id = int(data["id"])
            title = str(data.get("title") or f"#{brand_id}")[:100]
        except (ValueError, TypeError, KeyError):
            errors.append("Invalid brand.")
            continue
        if brand_id <= 0:
            errors.append("Invalid brand.")
            continue
        brands[brand_id] = title
    if len(brands) > MAX_BRANDS:
        errors.append(f"At most {MAX_BRANDS} brands per search.")
    return brands


def _parse_words(raw, label, errors):
    """Comma-separated words: trimmed, deduplicated (case-insensitive) and bounded."""
    words = []
    for word in (raw or "").split(","):
        word = " ".join(word.split())
        if not word:
            continue
        if len(word) > MAX_WORD_LENGTH:
            errors.append(f"{label} are limited to {MAX_WORD_LENGTH} characters each.")
            continue
        if word.casefold() not in (w.casefold() for w in words):
            words.append(word)
    if len(words) > MAX_REQUIRED_WORDS:
        errors.append(f"At most {MAX_REQUIRED_WORDS} {label.lower()}.")
    return words


def parse_form(form):
    """Validate the search builder fields.

    ``form`` is a werkzeug MultiDict (``get`` and ``getlist``). Returns ``(fields, errors)``.
    """
    errors = []
    domain = form.get("domain", DEFAULT_DOMAIN)
    if domain not in DOMAIN_CURRENCY:
        errors.append("Unknown Vinted country.")
        domain = DEFAULT_DOMAIN

    search_text = " ".join((form.get("search_text") or "").split())
    if len(search_text) > MAX_SEARCH_TEXT_LENGTH:
        errors.append(f"Keywords are limited to {MAX_SEARCH_TEXT_LENGTH} characters.")

    price_from = _parse_price(form.get("price_from"), "Minimum price", errors)
    price_to = _parse_price(form.get("price_to"), "Maximum price", errors)
    if price_from is not None and price_to is not None and price_from > price_to:
        errors.append("The minimum price is higher than the maximum price.")

    status_ids = []
    for raw in form.getlist("status_ids"):
        if not raw.isdigit() or int(raw) not in CONDITION_LABELS:
            errors.append("Unknown item condition.")
            continue
        status_ids.append(int(raw))

    brands = _parse_brands(form.getlist("brands"), errors)

    required_words = _parse_words(form.get("required_words"), "Required words", errors)
    excluded_words = _parse_words(form.get("excluded_words"), "Excluded words", errors)

    seller_countries = []
    for code in form.getlist("seller_countries"):
        if code not in SELLER_COUNTRY_CODES:
            errors.append("Unknown seller country.")
            continue
        if code not in seller_countries:
            seller_countries.append(code)

    fields = {
        "domain": domain,
        "currency": DOMAIN_CURRENCY[domain],
        "search_text": search_text,
        "price_from": price_from,
        "price_to": price_to,
        "status_ids": sorted(set(status_ids), key=list(CONDITION_LABELS).index),
        "brands": brands,
        "seller_countries": sorted(seller_countries),
        "required_words": required_words,
        "excluded_words": excluded_words,
    }

    chosen = []
    for name in form.getlist("sources"):
        if name not in sources.SOURCES:
            errors.append("Unknown source.")
        elif name not in chosen:
            chosen.append(name)
    if not chosen:
        errors.append("Choose at least one place to search (Vinted, eBay...).")
    fields["sources"] = [name for name in sources.SOURCES if name in chosen]
    # Options of every source are kept, so unticking a source and ticking it again remembers them.
    fields["source_options"] = {
        name: source.parse_options(form, fields, errors)
        for name, source in sources.SOURCES.items()
    }
    for name in fields["sources"]:
        errors.extend(
            sources.SOURCES[name].validate(fields, fields["source_options"][name])
        )
    return fields, errors


def build_url(fields, extra_params=()):
    """Canonical Vinted catalog URL for the builder fields (plus filters it does not manage)."""
    params = []
    if fields["search_text"]:
        params.append(("search_text", fields["search_text"]))
    params += [("brand_ids[]", str(b)) for b in fields["brands"]]
    params += [("status_ids[]", str(s)) for s in fields["status_ids"]]
    for key in ("price_from", "price_to"):
        if fields[key] is not None:
            params.append((key, _format_price(fields[key])))
    if fields["price_from"] is not None or fields["price_to"] is not None:
        params.append(("currency", DOMAIN_CURRENCY[fields["domain"]]))
    params += list(extra_params)
    url = f"https://www.vinted.{fields['domain']}/catalog?{urlencode(params)}"
    return core.normalize_query(url)


def parse_url(
    url,
    brand_labels=None,
    seller_countries=None,
    required_words=None,
    excluded_words=None,
    search_sources=None,
    source_options=None,
):
    """Builder fields for a stored query, plus the filters the builder cannot edit (kept as-is)."""
    brand_labels = brand_labels or {}
    pairs = parse_qsl(urlparse(url).query)
    brands = {}
    for key, value in pairs:
        if key == "brand_ids[]" and value.isdigit():
            brands[int(value)] = brand_labels.get(str(value)) or f"#{value}"

    def first(name):
        return next((v for k, v in pairs if k == name), "")

    def price(name):
        raw = first(name)
        try:
            return Decimal(raw) if raw else None
        except InvalidOperation:
            return None

    domain = domain_of(url)
    fields = {
        "domain": domain,
        "currency": DOMAIN_CURRENCY[domain],
        "search_text": first("search_text"),
        "price_from": price("price_from"),
        "price_to": price("price_to"),
        "status_ids": [
            int(v)
            for k, v in pairs
            if k == "status_ids[]" and v.isdigit() and int(v) in CONDITION_LABELS
        ],
        "brands": brands,
        "extra_params": [(k, v) for k, v in pairs if k not in _BUILDER_KEYS],
        "seller_countries": sorted(seller_countries or []),
        "required_words": list(required_words or []),
        "excluded_words": list(excluded_words or []),
        "sources": [
            name
            for name in (search_sources or sources.DEFAULT_SOURCES)
            if name in sources.SOURCES
        ],
    }
    stored = source_options or {}
    fields["source_options"] = {
        name: stored.get(name) or source.default_options(fields)
        for name, source in sources.SOURCES.items()
    }
    return fields


def describe(
    url,
    brand_labels=None,
    seller_countries=None,
    required_words=None,
    excluded_words=None,
    search_sources=None,
    source_options=None,
):
    """One-line human summary of a search, e.g. 'nike · Nike · 5–20 EUR total · New with tags · vinted.fr + ebay.fr'."""
    fields = parse_url(
        url,
        brand_labels,
        seller_countries,
        required_words,
        excluded_words,
        search_sources,
        source_options,
    )
    currency = DOMAIN_CURRENCY[fields["domain"]]
    parts = []
    if fields["search_text"]:
        parts.append(f"“{fields['search_text']}”")
    if fields["brands"]:
        parts.append(", ".join(fields["brands"].values()))
    low, high = (_format_price(fields["price_from"]), _format_price(fields["price_to"]))
    if low and high:
        parts.append(f"{low}–{high} {currency}")
    elif low:
        parts.append(f"≥ {low} {currency}")
    elif high:
        parts.append(f"≤ {high} {currency}")
    if high:
        parts[-1] += " total"
    if fields["status_ids"]:
        parts.append(", ".join(CONDITION_LABELS[s] for s in fields["status_ids"]))
    if fields["extra_params"]:
        names = sorted({k.removesuffix("[]") for k, _ in fields["extra_params"]})
        parts.append("+ " + ", ".join(names))
    if fields["required_words"]:
        parts.append("title has: " + ", ".join(fields["required_words"]))
    if fields["excluded_words"]:
        parts.append("without: " + ", ".join(fields["excluded_words"]))
    if fields["seller_countries"]:
        parts.append("sellers: " + ", ".join(fields["seller_countries"]))
    parts.append(
        " + ".join(
            sources.SOURCES[name].describe(fields, fields["source_options"][name])
            for name in fields["sources"]
        )
    )
    return " · ".join(parts)


def form_values(fields):
    """Fields formatted for re-displaying the form."""
    return {
        **fields,
        "price_from": _format_price(fields["price_from"]) or "",
        "price_to": _format_price(fields["price_to"]) or "",
        "required_words_text": ", ".join(fields.get("required_words", [])),
        "excluded_words_text": ", ".join(fields.get("excluded_words", [])),
        "brand_items": [
            {"id": bid, "title": title, "json": json.dumps({"id": bid, "title": title})}
            for bid, title in fields["brands"].items()
        ],
    }


def empty_form_values():
    return form_values(
        {
            "domain": DEFAULT_DOMAIN,
            "currency": DOMAIN_CURRENCY[DEFAULT_DOMAIN],
            "search_text": "",
            "price_from": None,
            "price_to": None,
            "status_ids": [],
            "brands": {},
            "extra_params": [],
            "seller_countries": [],
            "required_words": [],
            "excluded_words": [],
            "sources": list(sources.DEFAULT_SOURCES),
            "source_options": {
                name: source.default_options({"domain": DEFAULT_DOMAIN})
                for name, source in sources.SOURCES.items()
            },
        }
    )
