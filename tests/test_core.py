import pytest

import core


@pytest.mark.parametrize(
    "url, expected",
    [
        (
            "https://www.vinted.fr/catalog?search_text=nike&time=123&search_id=9&page=2",
            "https://www.vinted.fr/catalog?search_text=nike&order=newest_first",
        ),
        (
            "http://WWW.VINTED.DE/catalog?order=relevance",
            "https://www.vinted.de/catalog?order=newest_first",
        ),
        (
            "https://www.vinted.co.uk/brand/53-nike",
            "https://www.vinted.co.uk/catalog?brand_ids%5B%5D=53&order=newest_first",
        ),
    ],
)
def test_normalize_query(url, expected):
    assert core.normalize_query(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not a url",
        "javascript:alert(1)",
        "https://evil.example/catalog?search_text=x",
        "https://vinted.fr.evil.example/catalog",
        "https://www.vinted.fr:8443/catalog",
        "https://user:pass@www.vinted.fr/catalog",
        "file:///etc/passwd",
    ],
)
def test_normalize_query_rejects_non_vinted(url):
    with pytest.raises(ValueError):
        core.normalize_query(url)


def test_contains_banwords():
    assert core.contains_banwords("Nike Air FAKE", "replica|||fake")
    assert not core.contains_banwords("Nike Air", "replica|||fake")
    assert not core.contains_banwords("Nike Air", "|||  |||")
    assert not core.contains_banwords(None, "fake")


def test_query_display_name():
    url = "https://www.vinted.fr/catalog?search_text=nike&order=newest_first"
    assert core.query_display_name(url, "My search") == "My search"
    assert core.query_display_name(url, None) == "nike"
    filters_only = "https://www.vinted.fr/catalog?brand_ids%5B%5D=53"
    assert core.query_display_name(filters_only, None) == filters_only


def test_format_message(fake_item):
    item = fake_item(title="<b>Shoes</b> & co", brand_title="", size_title=None)
    message = core.format_message("{title} {price} {brand} {size} {unknown}", item)
    assert message == "<b>Shoes</b> & co 25.0 EUR - - {unknown}"


def test_format_message_invalid_template_falls_back(fake_item):
    assert core.format_message("{title", fake_item()) == "25.0 EUR - Nike"


def test_validate_message_template():
    assert core.validate_message_template("{title} {price}") is None
    assert "Unknown placeholder" in core.validate_message_template("{nope}")
    assert "Invalid template" in core.validate_message_template("{title")
    assert "Unknown placeholder" in core.validate_message_template("{title.__class__}")


def test_new_item_window_minutes():
    assert core.new_item_window_minutes(60) == 20
    assert core.new_item_window_minutes(3600) == 121


def test_build_notification(fake_item):
    payload = core.build_notification(fake_item(), "{price}")
    assert payload == {
        "title": "Nike Air",
        "message": "25.0 EUR",
        "url": "https://www.vinted.fr/items/1",
        "photo_url": "https://images.vinted.net/1.jpg",
        "price": "25.0 EUR",
        "total": None,
        "brand": "Nike",
        "source": "vinted",
        "source_label": "Vinted",
    }


def test_fees_in_message_and_total(fake_item):
    item = fake_item(price="7.00", service_fee="1.05", total_price="8.05")
    assert core.format_message("{price} + {fee} = {total}", item) == (
        "7.00 EUR + 1.05 EUR = 8.05 EUR"
    )
    assert core.build_notification(item, "")["total"] == "8.05 EUR"
    # total derived from the fee when the API omits it
    assert str(core.total_price(fake_item(price="7.00", service_fee="1.05"))) == "8.05"
    # no fee information: total falls back to the price in messages
    assert core.format_message("{total} {fee}", fake_item()) == "25.0 EUR -"


def test_query_max_price():
    assert (
        str(core.query_max_price("https://www.vinted.fr/catalog?price_to=20.5"))
        == "20.5"
    )
    assert core.query_max_price("https://www.vinted.fr/catalog?search_text=x") is None
    assert core.query_max_price("https://www.vinted.fr/catalog?price_to=abc") is None


def test_check_version_handles_network_errors(monkeypatch):
    import requests

    monkeypatch.setattr(core.db, "get_parameter", lambda key: "https://example.invalid")
    monkeypatch.setattr(core, "_version_cache", {"checked_at": 0.0, "latest": None})

    def boom(*args, **kwargs):
        raise requests.ConnectionError()

    monkeypatch.setattr(core.requests, "get", boom)
    up_to_date, current, latest, _ = core.check_version()
    assert up_to_date and current == latest


def test_contains_all_words():
    assert core.contains_all_words("AMD Ryzen 5 3600 processeur", ["3600", "ryzen 5"])
    assert not core.contains_all_words("AMD Ryzen 5 3600X cooling fan", ["3600", "cpu"])
    assert core.contains_all_words('Écran Samsung 27"', ["ecran"])
    assert core.contains_all_words("ecran samsung", ["Écran"])
    assert core.contains_all_words("anything", [])


def test_contains_any_word():
    assert core.contains_any_word("AMD Ryzen 5 3600 cooling FAN", ["ventirad", "fan"])
    assert core.contains_any_word("Ventirad d'origine", ["VENTIRAD"])
    assert core.contains_any_word("Boîte vide", ["boite"])
    assert not core.contains_any_word("AMD Ryzen 5 3600", ["fan"])
    assert not core.contains_any_word("anything", [])
