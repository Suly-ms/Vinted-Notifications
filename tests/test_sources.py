"""Marketplace sources: the eBay client, the search builder's source handling and multi-source scraping."""

import queue
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from werkzeug.datastructures import MultiDict

import core
import search_builder as sb
import sources
from sources import ebay
from sources.base import Source


def ebay_item(**overrides):
    data = {
        "itemId": "v1|1234|0",
        "title": "AMD Ryzen 5 5600",
        "price": {"value": "79.90", "currency": "EUR"},
        "itemWebUrl": "https://www.ebay.fr/itm/1234",
        "image": {"imageUrl": "https://i.ebayimg.com/images/g/x/s-l500.jpg"},
        "itemLocation": {"country": "de"},
        "seller": {"username": "seller1"},
        "itemCreationDate": "2026-12-01T10:00:00.000Z",
        "shippingOptions": [
            {"shippingCost": {"value": "6.50", "currency": "EUR"}},
            {"shippingCost": {"value": "4.99", "currency": "EUR"}},
        ],
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# eBay listings
# ---------------------------------------------------------------------------


def test_ebay_listing_parses_price_shipping_and_country():
    listing = ebay.EbayListing(ebay_item())
    assert listing.source == "ebay"
    assert listing.id == "v1|1234|0"
    assert listing.price == Decimal("79.90")
    assert listing.shipping == Decimal("4.99")  # cheapest option
    assert listing.total_price == Decimal("84.89")
    assert listing.seller_country == "DE"
    assert listing.raw_timestamp == int(
        datetime(2026, 12, 1, 10, tzinfo=UTC).timestamp()
    )
    assert listing.photo.startswith("https://i.ebayimg.com/")
    assert core.total_price(listing) == Decimal("84.89")


def test_ebay_listing_without_shipping_counts_price_only():
    listing = ebay.EbayListing(ebay_item(shippingOptions=[]))
    assert listing.shipping is None and listing.total_price == Decimal("79.90")
    assert core.extra_costs(listing) == "shipping not included"


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "http://www.ebay.fr/itm/1",
        "https://evil.example/itm/1",
        "https://ebay.fr.evil.example/x",
        "https://ebay.abc.co/x",
        "https://user@www.ebay.fr/itm/1",
    ],
)
def test_ebay_listing_rejects_unsafe_links(url):
    with pytest.raises(ValueError):
        ebay.EbayListing(ebay_item(itemWebUrl=url))


def test_ebay_listing_rejects_incomplete_payload():
    with pytest.raises(ValueError):
        ebay.EbayListing({"itemId": "x", "title": "no price"})


def test_message_for_ebay_listing():
    listing = ebay.EbayListing(ebay_item())
    message = core.format_message("{total} ({price} {costs}) {source}", listing)
    assert message == "84.89 EUR (79.90 EUR + 4.99 EUR shipping) eBay"
    assert core.build_notification(listing, "")["source_label"] == "eBay"


def test_vinted_costs_text(fake_item):
    assert (
        core.extra_costs(fake_item(service_fee="0.95"))
        == "+ 0.95 EUR protection, shipping extra"
    )


# ---------------------------------------------------------------------------
# eBay requests
# ---------------------------------------------------------------------------


def _fields(**overrides):
    fields = {
        "domain": "fr",
        "currency": "EUR",
        "search_text": "ryzen 5 5600",
        "price_from": Decimal(60),
        "price_to": Decimal(130),
        "status_ids": [6, 3],
        "brands": {},
    }
    fields.update(overrides)
    return fields


def test_ebay_build_params():
    params, headers = ebay.EbaySource().build_params(
        _fields(), {"marketplace": "EBAY_FR"}, 96
    )
    assert params["q"] == "ryzen 5 5600"
    assert params["sort"] == "newlyListed" and params["limit"] == "96"
    filters = params["filter"].split(",")
    assert "buyingOptions:{FIXED_PRICE|BEST_OFFER}" in filters
    assert "deliveryCountry:FR" in filters
    assert "conditionIds:{1000|3000|5000}" in filters
    assert "price:[60..130]" in filters and "priceCurrency:EUR" in filters
    assert headers["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_FR"
    assert headers["X-EBAY-C-ENDUSERCTX"] == "contextualLocation=country%3DFR"


def test_ebay_build_params_without_price_or_conditions():
    params, _ = ebay.EbaySource().build_params(
        _fields(price_from=None, price_to=None, status_ids=[]),
        {"marketplace": "EBAY_DE"},
        500,
    )
    assert "price" not in params["filter"] and "conditionIds" not in params["filter"]
    assert "deliveryCountry:DE" in params["filter"]
    assert params["limit"] == "200"


def test_ebay_validate():
    source = ebay.EbaySource()
    assert source.validate(_fields(), {"marketplace": "EBAY_FR"}) == []
    assert (
        "keywords"
        in source.validate(_fields(search_text=""), {"marketplace": "EBAY_FR"})[0]
    )
    assert "currency" in source.validate(_fields(), {"marketplace": "EBAY_GB"})[0]
    # no price: any marketplace currency is fine
    assert (
        source.validate(
            _fields(price_from=None, price_to=None), {"marketplace": "EBAY_GB"}
        )
        == []
    )


class FakeResponse:
    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, search_statuses=(200,)):
        self.posts, self.gets = [], []
        self.search_statuses = list(search_statuses)

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        return FakeResponse(
            200, {"access_token": f"token{len(self.posts)}", "expires_in": 7200}
        )

    def get(self, url, **kwargs):
        self.gets.append((url, kwargs))
        status = self.search_statuses.pop(0)
        return FakeResponse(status, {"itemSummaries": [ebay_item(), {"bad": 1}]})


KEYS = {"ebay_client_id": "My-App-PRD-123", "ebay_client_secret": "PRD-secret"}
OTHER_KEYS = {"ebay_client_id": "Other-App-PRD-9", "ebay_client_secret": "PRD-other"}


def test_ebay_search_uses_cached_token():
    source = ebay.EbaySource()
    source._session = FakeSession(search_statuses=(200, 200))
    listings = source.search("", _fields(), {"marketplace": "EBAY_FR"}, 50, KEYS)
    assert [item.id for item in listings] == ["v1|1234|0"]  # malformed item skipped
    source.search("", _fields(), {"marketplace": "EBAY_FR"}, 50, KEYS)
    assert len(source._session.posts) == 1  # token reused
    url, kwargs = source._session.posts[0]
    assert url == ebay.TOKEN_URL and kwargs["auth"] == ("My-App-PRD-123", "PRD-secret")
    assert kwargs["timeout"] and source._session.gets[0][1]["timeout"]
    assert source._session.gets[0][1]["headers"]["Authorization"] == "Bearer token1"


def test_ebay_tokens_are_per_account_keys():
    source = ebay.EbaySource()
    source._session = FakeSession(search_statuses=(200, 200, 200))
    source.search("", _fields(), {}, 10, KEYS)
    source.search("", _fields(), {}, 10, OTHER_KEYS)
    source.search("", _fields(), {}, 10, KEYS)
    assert [kwargs["auth"][0] for _, kwargs in source._session.posts] == [
        "My-App-PRD-123",
        "Other-App-PRD-9",
    ]
    auth_headers = [kw["headers"]["Authorization"] for _, kw in source._session.gets]
    assert auth_headers == ["Bearer token1", "Bearer token2", "Bearer token1"]


def test_ebay_search_refreshes_expired_token():
    source = ebay.EbaySource()
    source._session = FakeSession(search_statuses=(401, 200))
    assert len(source.search("", _fields(), {}, 10, KEYS)) == 1
    assert len(source._session.posts) == 2


def test_ebay_quota_error():
    source = ebay.EbaySource()
    source._session = FakeSession(search_statuses=(429,))
    with pytest.raises(sources.SourceError):
        source.search("", _fields(), {}, 10, KEYS)


def test_ebay_not_configured():
    source = ebay.EbaySource()
    assert "not configured" in source.setup_error({"ebay_client_id": "x"})
    assert source.setup_error(KEYS) is None
    with pytest.raises(sources.SourceError):
        source.access_token({})


# ---------------------------------------------------------------------------
# Search builder
# ---------------------------------------------------------------------------


def form(**fields):
    data = MultiDict()
    for key, value in fields.items():
        for v in value if isinstance(value, list) else [value]:
            data.add(key, v)
    return data


def test_form_with_both_sources():
    fields, errors = sb.parse_form(
        form(
            sources=["ebay", "vinted"],
            domain="fr",
            search_text="ryzen",
            ebay_marketplace="EBAY_DE",
        )
    )
    assert errors == []
    assert fields["sources"] == ["vinted", "ebay"]  # registry order
    assert fields["source_options"]["ebay"] == {"marketplace": "EBAY_DE"}
    url = sb.build_url(fields)
    summary = sb.describe(
        url, None, None, None, None, fields["sources"], fields["source_options"]
    )
    assert summary.endswith("vinted.fr + ebay.de")


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"search_text": "x"}, "Choose at least one place"),
        ({"sources": "amazon", "search_text": "x"}, "Unknown source"),
        ({"sources": "ebay", "brands": '{"id": 53, "title": "Nike"}'}, "eBay: enter"),
        (
            {"sources": "ebay", "search_text": "x", "ebay_marketplace": "EBAY_XX"},
            "Unknown eBay site",
        ),
        (
            {
                "sources": "ebay",
                "search_text": "x",
                "price_to": "10",
                "ebay_marketplace": "EBAY_US",
            },
            "uses USD",
        ),
    ],
)
def test_invalid_source_forms(fields, message):
    _, errors = sb.parse_form(form(**fields))
    assert any(message in e for e in errors), errors


def test_ebay_only_search_needs_no_brand():
    fields, errors = sb.parse_form(form(sources="ebay", search_text="ryzen"))
    assert errors == [] and fields["sources"] == ["ebay"]


def test_stored_query_defaults_to_vinted():
    fields = sb.parse_url("https://www.vinted.de/catalog?search_text=x")
    assert fields["sources"] == ["vinted"]
    assert fields["source_options"]["ebay"] == {"marketplace": "EBAY_DE"}


# ---------------------------------------------------------------------------
# Scraping loop
# ---------------------------------------------------------------------------


class FakeSource(Source):
    def __init__(self, name, needs=None, interval_setting=None):
        self.name = self.label = name
        self.needs = needs  # personal setting that must be set, like eBay keys
        self.min_interval_setting = interval_setting
        self.calls = []
        self.cycles = 0

    def setup_error(self, settings):
        if self.needs and not settings.get(self.needs):
            return f"{self.needs} missing"
        return None

    def begin_cycle(self, refresh_delay):
        self.cycles += 1

    def search(self, query_url, fields, options, limit, settings):
        self.calls.append((query_url, options, limit, settings.get("who")))
        return [f"{self.name}-listing"]


@pytest.fixture
def scraping(monkeypatch):
    fast, slow, keyed = (
        FakeSource("fast"),
        FakeSource("slow", interval_setting="slow_interval"),
        FakeSource("keyed", needs="key"),
    )
    monkeypatch.setattr(sources, "SOURCES", {s.name: s for s in (fast, slow, keyed)})
    params = {"items_per_query": "40", "query_refresh_delay": "60"}
    monkeypatch.setattr(core.db, "get_parameter", lambda key: params.get(key))
    monkeypatch.setattr(core.db, "prune_seen_items", lambda: 0)
    url = "https://www.vinted.fr/catalog?search_text=a"
    monkeypatch.setattr(
        core.db,
        "get_scrape_queries",
        lambda: [
            (1, url, 10, ["fast", "slow", "keyed"], {"slow": {"x": "1"}}),
            (2, url, 20, ["keyed"], {}),
        ],
    )
    settings = {
        10: {"who": "alice", "slow_interval": "300"},
        20: {"who": "bob", "key": "k"},
    }
    monkeypatch.setattr(core.db, "get_user_settings", lambda uid: settings[uid])
    monkeypatch.setattr(core, "_last_search", {})
    return fast, slow, keyed


def test_process_items_runs_each_source_with_the_owners_settings(scraping):
    fast, slow, keyed = scraping
    out = queue.Queue()
    core.process_items(out)
    batches = [out.get_nowait() for _ in range(out.qsize())]
    assert batches == [
        (["fast-listing"], 1, "fast"),
        (["slow-listing"], 1, "slow"),
        (["keyed-listing"], 2, "keyed"),  # alice has no key: skipped for her only
    ]
    assert fast.calls[0][2:] == (40, "alice") and slow.calls[0][1] == {"x": "1"}
    assert keyed.calls == [
        ("https://www.vinted.fr/catalog?search_text=a", {}, 40, "bob")
    ]

    # second cycle right away: the source with a minimum interval waits
    core.process_items(out)
    assert len(fast.calls) == 2 and len(slow.calls) == 1
