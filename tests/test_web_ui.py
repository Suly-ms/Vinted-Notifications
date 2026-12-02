import base64
import json

import pytest
from werkzeug.datastructures import MultiDict

from web_ui_plugin import web_ui


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("WEB_UI_USERNAME", "admin")
    monkeypatch.setenv("WEB_UI_PASSWORD", "s3cret")
    monkeypatch.setattr(
        web_ui.core, "check_version", lambda: (True, "2.0.0", "2.0.0", "")
    )
    web_ui.app.config["TESTING"] = True
    return web_ui.app.test_client()


def auth(user="admin", password="s3cret"):
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def test_healthz_is_public(client):
    assert client.get("/healthz").status_code == 200


@pytest.mark.parametrize("headers", [{}, auth(password="wrong"), auth(user="root")])
def test_pages_require_auth(client, headers):
    response = client.get("/config", headers=headers)
    assert response.status_code == 401
    assert "Basic" in response.headers["WWW-Authenticate"]


def test_no_password_configured_denies_everything(client, monkeypatch):
    monkeypatch.setenv("WEB_UI_PASSWORD", "")
    assert client.get("/logs", headers=auth(password="")).status_code == 401


def test_post_without_csrf_is_rejected(client, monkeypatch):
    called = []
    monkeypatch.setattr(web_ui.db, "clear_allowlist", lambda: called.append(1))
    response = client.post("/clear_allowlist", headers=auth())
    assert response.status_code == 400
    assert not called


def test_post_with_csrf_is_accepted(client, monkeypatch):
    called = []
    monkeypatch.setattr(web_ui.db, "clear_allowlist", lambda: called.append(1))
    client.get("/logs", headers=auth())  # creates the session token
    with client.session_transaction() as session:
        token = session["csrf_token"]
    response = client.post(
        "/clear_allowlist", headers={**auth(), "X-CSRF-Token": token}
    )
    assert response.status_code == 302
    assert called


def test_security_headers(client):
    response = client.get("/logs", headers=auth())
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert response.headers["X-Frame-Options"] == "DENY"
    assert 'name="csrf-token"' in response.get_data(as_text=True)


def test_config_page_never_renders_token(client, monkeypatch):
    params = {
        "ntfy_token": "tk_supersecret",
        "ntfy_url": "https://ntfy.sh",
        "ntfy_topic": "t",
    }
    monkeypatch.setattr(web_ui.db, "get_all_parameters", lambda: dict(params))
    body = client.get("/config", headers=auth()).get_data(as_text=True)
    assert "tk_supersecret" not in body
    assert "Remove the saved token" in body


def _valid_form(**overrides):
    form = {
        "items_per_query": "20",
        "query_refresh_delay": "60",
        "ntfy_priority": "3",
        "ntfy_url": "https://ntfy.sh/",
        "ntfy_topic": "vinted-abc",
        "message_template": "{price}",
        "user_agents": '["UA"]',
        "default_headers": '{"Accept": "*/*"}',
    }
    form.update(overrides)
    return MultiDict(form)


def test_validate_config_form_accepts_valid_input():
    values, errors = web_ui.validate_config_form(_valid_form(ntfy_token=""))
    assert errors == []
    assert values["ntfy_url"] == "https://ntfy.sh"
    assert "ntfy_token" not in values  # empty field keeps the stored token
    assert json.loads(values["user_agents"]) == ["UA"]


@pytest.mark.parametrize(
    "field, value",
    [
        ("query_refresh_delay", "abc"),
        ("query_refresh_delay", "1"),
        ("items_per_query", "500"),
        ("ntfy_topic", "bad topic"),
        ("ntfy_url", "javascript:alert(1)"),
        ("user_agents", '{"not": "a list"}'),
        ("default_headers", "[1]"),
        ("message_template", "{oops"),
        ("proxy_list_link", "file:///etc/passwd"),
    ],
)
def test_validate_config_form_rejects_invalid_input(field, value):
    _, errors = web_ui.validate_config_form(_valid_form(**{field: value}))
    assert errors


def test_api_logs_clamps_bad_params(client, monkeypatch):
    monkeypatch.setattr(web_ui, "_read_log_entries", list)
    response = client.get("/api/logs?offset=-5&limit=abc&level=<x>", headers=auth())
    assert response.status_code == 200
    assert response.get_json() == {"logs": [], "total": 0}


# ---------------------------------------------------------------------------
# Search builder routes
# ---------------------------------------------------------------------------


def _csrf(client):
    client.get("/logs", headers=auth())
    with client.session_transaction() as session:
        return session["csrf_token"]


def test_add_query_from_builder(client, monkeypatch):
    added = []
    monkeypatch.setattr(
        web_ui.core,
        "process_query",
        lambda url, name, labels, countries, words, excluded: added.append(
            (url, name, labels, countries, words, excluded)
        )
        or ("Query added.", True),
    )
    token = _csrf(client)
    response = client.post(
        "/add_query",
        headers=auth(),
        data={
            "csrf_token": token,
            "domain": "fr",
            "search_text": "air max",
            "brands": '{"id": 53, "title": "Nike"}',
            "status_ids": "6",
            "price_to": "30",
            "query_name": "Sneakers",
            "required_words": " 3600 ,ryzen   5,, RYZEN 5",
            "excluded_words": "ventirad, fan, FAN",
        },
    )
    assert response.status_code == 302
    url, name, labels, countries, words, excluded = added[0]
    assert url.startswith("https://www.vinted.fr/catalog?search_text=air+max")
    assert name == "Sneakers" and labels == {53: "Nike"} and countries == []
    assert words == ["3600", "ryzen 5"]
    assert excluded == ["ventirad", "fan"]


def test_add_query_rejects_invalid_form(client, monkeypatch):
    monkeypatch.setattr(
        web_ui.core, "process_query", lambda *a: pytest.fail("must not save")
    )
    token = _csrf(client)
    response = client.post(
        "/add_query",
        headers=auth(),
        data={"csrf_token": token, "domain": "fr", "price_from": "abc"},
        follow_redirects=False,
    )
    assert response.status_code == 302


def test_api_brands(client, monkeypatch):
    calls = []

    def fake_search(domain, keyword, limit=10):
        calls.append((domain, keyword))
        return [{"id": 53, "title": "Nike", "item_count": 1}]

    monkeypatch.setattr(web_ui, "search_brands", fake_search)
    assert client.get("/api/brands?q=n", headers=auth()).get_json() == {"brands": []}
    data = client.get("/api/brands?q=nik&domain=evil", headers=auth()).get_json()
    assert data["brands"][0]["title"] == "Nike"
    assert calls == [("fr", "nik")]


def test_api_brands_failure_is_reported(client, monkeypatch):
    def boom(domain, keyword, limit=10):
        raise RuntimeError("vinted down")

    monkeypatch.setattr(web_ui, "search_brands", boom)
    response = client.get("/api/brands?q=nike", headers=auth())
    assert response.status_code == 502
    assert "unavailable" in response.get_json()["error"]


def test_queries_page_renders_builder(client, monkeypatch):
    monkeypatch.setattr(
        web_ui.db,
        "get_queries",
        lambda: [
            (
                1,
                "https://www.vinted.fr/catalog?search_text=x&brand_ids%5B%5D=53&catalog%5B%5D=5&order=newest_first",
                None,
                None,
            )
        ],
    )
    monkeypatch.setattr(
        web_ui.db, "get_brand_labels", lambda: {1: {"53": "<b>Nike</b>"}}
    )
    body = client.get("/queries", headers=auth()).get_data(as_text=True)
    assert "query_builder.js" in body
    assert "&lt;b&gt;Nike&lt;/b&gt;" in body and "<b>Nike</b>" not in body
    assert "be edited here" in body and "(catalog)" in body
    assert 'name="url"' not in body and "Vinted search URL" not in body


def test_adding_or_editing_a_search_triggers_a_scrape(client, monkeypatch):
    import threading

    scrape_now = threading.Event()
    monkeypatch.setitem(web_ui.app.config, "SCRAPE_NOW", scrape_now)
    monkeypatch.setattr(web_ui.core, "process_query", lambda *a: ("Query added.", True))
    token = _csrf(client)
    form = {"csrf_token": token, "domain": "fr", "search_text": "ryzen"}
    client.post("/add_query", headers=auth(), data=form)
    assert scrape_now.is_set()
    with client.session_transaction() as session:
        assert "Searching now" in str(session.get("_flashes"))

    scrape_now.clear()
    monkeypatch.setattr(
        web_ui.db,
        "get_query",
        lambda qid: (qid, "https://www.vinted.fr/catalog", None, None),
    )
    monkeypatch.setattr(
        web_ui.core, "process_update_query", lambda *a: ("Query updated.", True)
    )
    client.post("/update_query/1", headers=auth(), data=form)
    assert scrape_now.is_set()


def test_items_page_sort_is_whitelisted(client, monkeypatch):
    calls = []
    monkeypatch.setattr(
        web_ui.db, "get_items", lambda limit, query_id, sort: calls.append(sort) or []
    )
    monkeypatch.setattr(web_ui.db, "get_queries", list)
    body = client.get("/items?sort=price_asc", headers=auth()).get_data(as_text=True)
    assert 'value="price_asc" selected' in body
    client.get("/items?sort=evil", headers=auth())
    assert calls == ["price_asc", "newest"]
