import pytest

import proxies
from pyVintedVN.items.item import Item
from pyVintedVN.items.items import Items

RAW_ITEM = {
    "id": 42,
    "title": "Jacket",
    "brand_title": "Zara",
    "size_title": "M",
    "price": {"amount": "12.5", "currency_code": "EUR"},
    "url": "https://www.vinted.fr/items/42-jacket",
    "photo": {
        "url": "https://images.vinted.net/42.jpg",
        "high_resolution": {"timestamp": 1_700_000_000},
    },
    "user": {"id": 7},
}


def test_item_parses_payload():
    item = Item(RAW_ITEM)
    assert (item.id, item.price, item.currency, item.raw_timestamp) == (
        42,
        "12.5",
        "EUR",
        1_700_000_000,
    )


@pytest.mark.parametrize("photo", [None, {}, {"url": "x"}])
def test_item_without_photo_timestamp_is_rejected(photo):
    with pytest.raises(ValueError):
        Item({**RAW_ITEM, "photo": photo})


def test_parse_url():
    params = Items().parse_url(
        "https://www.vinted.fr/catalog?search_text=nike&brand_ids[]=53&brand_ids[]=12"
        "&catalog[]=5&price_to=50&order=newest_first&disposal[]=1",
        nbr_items=10,
    )
    assert params["search_text"] == "nike"
    assert params["brand_ids"] == "53,12"
    assert params["catalog_ids"] == "5"
    assert params["price_to"] == "50"
    assert params["order"] == "newest_first"
    assert params["is_for_swap"] == "1"
    assert params["per_page"] == 10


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
