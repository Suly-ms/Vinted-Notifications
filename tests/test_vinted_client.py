import importlib
import time

import pytest
from requests.cookies import RequestsCookieJar

import proxies
from pyVintedVN.items.item import Item
from pyVintedVN.items.items import Items
from pyVintedVN.requester import (
    Requester,
    VintedSessionError,
    api_hosts,
    locale_for,
)

# pyVintedVN re-exports the `requester` instance under the module's name.
requester_module = importlib.import_module("pyVintedVN.requester")

# Shape of a svc-catalogue item (September 2026): no photo timestamp, relative URL, item_box lines.
RAW_ITEM = {
    "id": 10006336415,
    "title": "Jacket",
    "price": {"amount": "12.5", "currency_code": "EUR"},
    "url": "/items/10006336415-jacket",
    "photo": {
        "full_size_url": "https://images.vinted.net/42/f800.jpg",
        "high_resolution": {"id": "x", "orientation": None},
        "thumbnails": [{"url": "https://images.vinted.net/42/t.jpg"}],
    },
    "item_box": {"first_line": "Zara", "second_line": "M · Very good"},
    "content_source": "search",
    "user": {"id": 7},
}


def test_item_parses_new_catalogue_payload():
    item = Item(RAW_ITEM, "www.vinted.fr")
    assert item.id == 10006336415
    assert (item.price, item.currency) == ("12.5", "EUR")
    assert item.url == "https://www.vinted.fr/items/10006336415-jacket"
    assert item.photo == "https://images.vinted.net/42/f800.jpg"
    assert item.brand_title == "Zara"
    assert item.size_title == "M"
    assert item.seller_id == 7
    assert item.raw_timestamp is None
    assert item.is_new_item(minutes=1)
    assert not item.is_promoted
    assert (item.service_fee, item.total_price) == (None, None)


def test_item_reads_buyer_protection_fee():
    item = Item(
        {
            **RAW_ITEM,
            "service_fee": {"amount": "1.05", "currency_code": "EUR"},
            "total_item_price": {"amount": "13.55", "currency_code": "EUR"},
        }
    )
    assert (item.service_fee, item.total_price) == ("1.05", "13.55")


def test_item_keeps_legacy_fields_when_present():
    legacy = {
        **RAW_ITEM,
        "url": "https://www.vinted.de/items/1",
        "brand_title": "Nike",
        "size_title": "42",
        "photo": {
            "url": "https://images.vinted.net/1.jpg",
            "high_resolution": {"timestamp": 1_700_000_000},
        },
    }
    item = Item(legacy, "www.vinted.de")
    assert item.url == "https://www.vinted.de/items/1"
    assert (item.brand_title, item.size_title) == ("Nike", "42")
    assert item.photo == "https://images.vinted.net/1.jpg"
    assert item.raw_timestamp == 1_700_000_000
    assert not item.is_new_item(minutes=20)


def test_item_brand_ignores_title_echo_and_detects_promoted():
    item = Item(
        {
            **RAW_ITEM,
            "item_box": {"first_line": "Jacket"},
            "content_source": "search_promoted_items",
        }
    )
    assert item.brand_title == ""
    assert item.is_promoted


@pytest.mark.parametrize("missing", ["id", "price"])
def test_item_without_required_fields_is_rejected(missing):
    data = {k: v for k, v in RAW_ITEM.items() if k != missing}
    with pytest.raises(ValueError):
        Item(data)


def test_parse_url_maps_filters_to_attribute_ids():
    params = Items().parse_url(
        "https://www.vinted.fr/catalog?search_text=nike&brand_ids[]=53&brand_ids[]=12"
        "&catalog[]=5&status_ids[]=6&country_ids[]=16&price_to=50&order=newest_first&disposal[]=1",
        nbr_items=10,
    )
    assert params == {
        "search_text": "nike",
        "attribute_ids[brand]": "53,12",
        "attribute_ids[catalog]": "5",
        "attribute_ids[status]": "6",
        "country_ids": "16",
        "is_for_swap": "1",
        "price_to": "50",
        "order": "newest_first",
        "page": 1,
        "per_page": 10,
        "time": params["time"],
    }
    assert abs(params["time"] - time.time()) < 60


def test_parse_url_drops_blank_values():
    params = Items().parse_url(
        "https://www.vinted.fr/catalog?search_text=&price_from=&order=newest_first"
    )
    assert "price_from" not in params and "search_text" not in params
    assert Items().parse_url("https://www.vinted.fr/catalog", time=123)["time"] == 123


@pytest.mark.parametrize(
    "site, hosts, locale",
    [
        ("www.vinted.fr", ["api.vinted.fr"], "fr-FR"),
        ("www.vinted.co.uk", ["api.vinted.co.uk"], "en-GB"),
        ("www.vinted.com", ["api.www.vinted.com", "api.vinted.com"], "en-US"),
        ("www.vinted.de", ["api.vinted.de"], "de-DE"),
    ],
)
def test_api_hosts_and_locale(site, hosts, locale):
    assert api_hosts(site) == hosts
    assert locale_for(site) == locale


# ---------------------------------------------------------------------------
# Requester with a scripted HTTP session
# ---------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code, headers=None, text="", cookies=None):
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text
        self.cookies = cookies or {}


class FakeHTTPSession:
    """Replays scripted responses; applies response cookies to the jar like requests does."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.cookies = RequestsCookieJar()
        self.proxies = {}

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, headers or {}))
        response = self.script.pop(0)
        for name, value in response.cookies.items():
            self.cookies.set(name, value)
        return response

    def close(self):
        pass


@pytest.fixture
def make_requester(monkeypatch):
    monkeypatch.setattr(proxies, "configure_proxy", lambda session: False)
    monkeypatch.setattr(requester_module, "_load_header_settings", lambda: ([], {}))

    def factory(script):
        r = Requester()
        r.session = FakeHTTPSession(script)
        monkeypatch.setattr(r, "_new_http_session", lambda: None)
        return r

    return factory


def homepage(token="tok1", anon="anon-1"):
    return FakeResponse(
        200, headers={"X-Anon-Id": anon}, cookies={"access_token_web": token}
    )


def test_api_get_bootstraps_session_and_sends_credentials(make_requester):
    r = make_requester([homepage(), FakeResponse(200, text="{}")])
    response = r.api_get("www.vinted.fr", "/svc-catalogue/items", {"page": 1})
    assert response.status_code == 200
    (home_url, _), (api_url, headers) = r.session.calls
    assert home_url == "https://www.vinted.fr/"
    assert api_url == "https://api.vinted.fr/svc-catalogue/items"
    assert headers["Cookie"] == "access_token_web=tok1"
    assert headers["X-Anon-Id"] == "anon-1"
    assert headers["Origin"] == "https://www.vinted.fr"
    assert headers["Locale"] == "fr-FR"


def test_api_get_refreshes_session_on_401(make_requester):
    r = make_requester(
        [
            homepage("old"),
            FakeResponse(401),
            homepage("new"),
            FakeResponse(200),
        ]
    )
    assert r.api_get("www.vinted.fr", "/svc-catalogue/items").status_code == 200
    assert r.session.calls[-1][1]["Cookie"] == "access_token_web=new"


def test_api_get_falls_back_to_alternate_com_host(make_requester):
    r = make_requester([homepage(), FakeResponse(404), FakeResponse(200)])
    assert r.api_get("www.vinted.com", "/svc-catalogue/items").status_code == 200
    assert r.session.calls[1][0].startswith("https://api.www.vinted.com/")
    assert r.session.calls[2][0].startswith("https://api.vinted.com/")
    # The working host is remembered.
    r.session.script.append(FakeResponse(200))
    r.api_get("www.vinted.com", "/svc-catalogue/items")
    assert r.session.calls[3][0].startswith("https://api.vinted.com/")


def test_bootstrap_without_token_raises(make_requester):
    r = make_requester([FakeResponse(403, text="blocked")])
    with pytest.raises(VintedSessionError, match="anti-bot"):
        r.api_get("www.vinted.fr", "/svc-catalogue/items")


def test_anon_id_falls_back_to_cookie(make_requester):
    r = make_requester(
        [
            FakeResponse(
                200, cookies={"access_token_web": "t", "anon_id": "from-cookie"}
            ),
            FakeResponse(200),
        ]
    )
    r.api_get("www.vinted.fr", "/svc-catalogue/items")
    assert r.session.calls[1][1]["X-Anon-Id"] == "from-cookie"


# ---------------------------------------------------------------------------
# Proxies
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "proxy, expected",
    [
        ("1.2.3.4:8080", "http://1.2.3.4:8080"),
        ("http://u:p@1.2.3.4:8080", "http://u:p@1.2.3.4:8080"),
        ("socks5://1.2.3.4:1080", "socks5://1.2.3.4:1080"),
    ],
)
def test_convert_proxy_string(proxy, expected):
    assert proxies.convert_proxy_string_to_dict(proxy) == {
        "http": expected,
        "https": expected,
    }


def test_proxy_list_link_rejects_non_http():
    assert proxies.fetch_proxies_from_link("file:///etc/passwd") == []
