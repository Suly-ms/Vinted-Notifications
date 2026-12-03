import json
from decimal import Decimal

import pytest
from werkzeug.datastructures import MultiDict

import search_builder as sb


def form(**fields):
    fields.setdefault("sources", "vinted")
    data = MultiDict()
    for key, value in fields.items():
        for v in value if isinstance(value, list) else [value]:
            data.add(key, v)
    return data


def brand(bid, title):
    return json.dumps({"id": bid, "title": title})


def test_full_form_builds_canonical_url():
    fields, errors = sb.parse_form(
        form(
            domain="fr",
            search_text="  air   max ",
            price_from="5",
            price_to="20,50",
            status_ids=["3", "6"],
            brands=[brand(53, "Nike"), brand(2703, "Jordan")],
        )
    )
    assert errors == []
    assert fields["search_text"] == "air max"
    assert fields["price_to"] == Decimal("20.50")
    assert fields["status_ids"] == [6, 3]  # best condition first
    assert fields["brands"] == {53: "Nike", 2703: "Jordan"}
    url = sb.build_url(fields)
    assert url.startswith("https://www.vinted.fr/catalog?")
    assert "search_text=air+max" in url
    assert "brand_ids%5B%5D=53&brand_ids%5B%5D=2703" in url
    assert "status_ids%5B%5D=6&status_ids%5B%5D=3" in url
    assert "price_from=5&price_to=20.5&currency=EUR" in url
    assert url.endswith("order=newest_first")


def test_brand_only_search_and_other_currency():
    fields, errors = sb.parse_form(
        form(domain="pl", brands=[brand(53, "Nike")], price_to="100")
    )
    assert errors == []
    url = sb.build_url(fields)
    assert url.startswith("https://www.vinted.pl/catalog?")
    assert "currency=PLN" in url
    assert "search_text" not in url


@pytest.mark.parametrize(
    "fields, message",
    [
        ({}, "keywords or choose at least one brand"),
        ({"search_text": "x", "domain": "xx"}, "Unknown Vinted country"),
        ({"search_text": "x", "price_from": "abc"}, "Minimum price"),
        ({"search_text": "x", "price_to": "1.234"}, "Maximum price"),
        ({"search_text": "x", "price_from": "30", "price_to": "10"}, "higher than"),
        ({"search_text": "x", "status_ids": ["99"]}, "Unknown item condition"),
        ({"search_text": "x", "brands": ["not json"]}, "Invalid brand"),
        ({"search_text": "x", "brands": [json.dumps({"id": -1})]}, "Invalid brand"),
        ({"search_text": "x" * 201}, "limited to 200"),
        (
            {"search_text": "x", "brands": [brand(i, str(i)) for i in range(1, 22)]},
            "At most 20 brands",
        ),
    ],
)
def test_invalid_forms(fields, message):
    _, errors = sb.parse_form(form(**fields))
    assert any(message in e for e in errors), errors


def test_parse_url_roundtrip_and_extra_params():
    url = (
        "https://www.vinted.de/catalog?search_text=jacke&brand_ids[]=53&status_ids[]=2"
        "&price_to=40&currency=EUR&catalog[]=5&size_ids[]=207&order=newest_first"
    )
    fields = sb.parse_url(url, {"53": "Nike"})
    assert fields["domain"] == "de"
    assert fields["search_text"] == "jacke"
    assert fields["brands"] == {53: "Nike"}
    assert fields["status_ids"] == [2]
    assert fields["price_to"] == Decimal(40)
    assert fields["extra_params"] == [("catalog[]", "5"), ("size_ids[]", "207")]

    rebuilt = sb.build_url(fields, fields["extra_params"])
    again = sb.parse_url(rebuilt, {"53": "Nike"})
    assert {k: v for k, v in again.items()} == fields


def test_describe():
    url = sb.build_url(
        sb.parse_form(
            form(
                domain="fr",
                search_text="air max",
                brands=[brand(53, "Nike")],
                price_from="5",
                price_to="20",
                status_ids=["6"],
            )
        )[0]
    )
    assert sb.describe(url, {"53": "Nike"}) == (
        "“air max” · Nike · 5–20 EUR total · New with tags · vinted.fr"
    )
    assert sb.describe(
        "https://www.vinted.co.uk/catalog?brand_ids[]=7&catalog[]=5&price_to=9"
    ) == ("#7 · ≤ 9 GBP total · + catalog · vinted.co.uk")


def test_seller_countries():
    fields, errors = sb.parse_form(
        form(search_text="x", seller_countries=["FR", "BE", "FR"])
    )
    assert errors == [] and fields["seller_countries"] == ["BE", "FR"]
    _, errors = sb.parse_form(form(search_text="x", seller_countries=["ZZ"]))
    assert any("seller country" in e for e in errors)
    assert ("GB", "United Kingdom") in sb.SELLER_COUNTRIES
    url = sb.build_url(fields)
    assert "seller" not in url  # filtered locally, not sent to Vinted
    assert sb.describe(url, {}, ["BE", "FR"]).endswith("sellers: BE, FR · vinted.fr")


def test_form_values_for_template():
    values = sb.form_values(
        sb.parse_url(
            "https://www.vinted.fr/catalog?brand_ids[]=53&price_from=5.50",
            {"53": "Nike"},
        )
    )
    assert values["price_from"] == "5.5"
    assert values["price_to"] == ""
    assert values["brand_items"] == [
        {"id": 53, "title": "Nike", "json": brand(53, "Nike")}
    ]
    assert sb.empty_form_values()["domain"] == "fr"


def test_required_words():
    fields, errors = sb.parse_form(
        form(search_text="ryzen", required_words=" 3600 , Ryzen  5,,ryzen 5 ")
    )
    assert errors == [] and fields["required_words"] == ["3600", "Ryzen 5"]
    assert "3600" not in sb.build_url(fields)  # filtered locally, not sent to Vinted
    assert sb.describe(sb.build_url(fields), {}, [], ["3600"]).endswith(
        "title has: 3600 · vinted.fr"
    )
    values = sb.form_values(sb.parse_url(sb.build_url(fields), {}, [], ["3600", "x"]))
    assert values["required_words_text"] == "3600, x"
    _, errors = sb.parse_form(
        form(search_text="x", required_words=",".join(str(i) for i in range(11)))
    )
    assert any("At most 10" in e for e in errors)
    _, errors = sb.parse_form(form(search_text="x", required_words="a" * 51))
    assert any("limited to 50" in e for e in errors)


def test_excluded_words():
    fields, errors = sb.parse_form(
        form(search_text="ryzen", excluded_words="ventirad, Fan ,fan,, box")
    )
    assert errors == [] and fields["excluded_words"] == ["ventirad", "Fan", "box"]
    url = sb.build_url(fields)
    assert "ventirad" not in url  # filtered locally, not sent to Vinted
    assert sb.describe(url, {}, [], ["3600"], ["fan", "box"]).endswith(
        "title has: 3600 · without: fan, box · vinted.fr"
    )
    values = sb.form_values(sb.parse_url(url, {}, [], [], ["fan", "box"]))
    assert values["excluded_words_text"] == "fan, box"
    _, errors = sb.parse_form(form(search_text="x", excluded_words="b" * 51))
    assert any("Excluded words are limited to 50" in e for e in errors)
