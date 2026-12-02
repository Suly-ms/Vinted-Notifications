"""Web UI tests. The database is replaced by in-memory fakes; tests/test_db.py covers the SQL."""

import json
import threading

import pytest
from werkzeug.datastructures import MultiDict

import accounts
import db as db_module
from web_ui_plugin import web_ui

ADMIN, ALICE = 1, 2
TOKEN = "csrf-test-token"
CSRF = {"X-CSRF-Token": TOKEN}


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    """ntfy destination checks resolve hostnames: tests record the calls instead."""
    calls = []
    monkeypatch.setattr(
        web_ui.ntfy,
        "check_destination",
        lambda url, allow_private: calls.append((url, allow_private)),
    )
    return calls


@pytest.fixture
def users(monkeypatch):
    """Fake accounts: {id: (id, username, password_hash, is_admin)} and their personal settings."""
    store = {
        ADMIN: (ADMIN, "admin", accounts.hash_password("admin-password"), True),
        ALICE: (ALICE, "alice", accounts.hash_password("alice-password"), False),
    }
    settings = {uid: dict(db_module.USER_SETTING_DEFAULTS) for uid in store}
    saved = []
    monkeypatch.setattr(web_ui.db, "get_user", store.get)
    monkeypatch.setattr(
        web_ui.db,
        "get_user_by_username",
        lambda name: next((u for u in store.values() if u[1] == name.lower()), None),
    )
    monkeypatch.setattr(web_ui.db, "get_user_settings", lambda uid: dict(settings[uid]))

    def set_user_settings(uid, values):
        saved.append((uid, values))
        settings[uid].update(values)

    monkeypatch.setattr(web_ui.db, "set_user_settings", set_user_settings)
    monkeypatch.setattr(web_ui.db, "get_parameter", lambda key: None)
    monkeypatch.setattr(web_ui.db, "get_all_parameters", dict)
    monkeypatch.setattr(
        web_ui.core, "check_version", lambda: (True, "2.1.0", "2.1.0", "")
    )
    monkeypatch.setattr(accounts, "_failures", {})
    return {"store": store, "settings": settings, "saved": saved}


@pytest.fixture
def anon(users):
    web_ui.app.config["TESTING"] = True
    return web_ui.app.test_client()


def login(client, users, user_id):
    with client.session_transaction() as session:
        session["uid"] = user_id
        session["pw"] = accounts.session_fingerprint(users["store"][user_id][2])
        session["csrf_token"] = TOKEN


@pytest.fixture
def client(anon, users):
    """Logged in as the admin."""
    login(anon, users, ADMIN)
    return anon


@pytest.fixture
def alice(anon, users):
    """Logged in as a regular account."""
    login(anon, users, ALICE)
    return anon


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


def test_healthz_is_public(anon):
    assert anon.get("/healthz").status_code == 200


def test_pages_redirect_to_login(anon):
    response = anon.get("/items?sort=oldest")
    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login?next=")
    assert anon.get("/api/brands?q=nike").status_code == 401


def test_login_and_logout(anon, users):
    page = anon.get("/login").get_data(as_text=True)
    assert 'name="password"' in page and "Log in" in page
    with anon.session_transaction() as session:
        token = session["csrf_token"]

    response = anon.post(
        "/login",
        data={
            "csrf_token": token,
            "username": "alice",
            "password": "alice-password",
            "next": "/items",
        },
    )
    assert response.status_code == 302 and response.headers["Location"] == "/items"
    with anon.session_transaction() as session:
        assert session["uid"] == ALICE
        assert session.get("csrf_token") != token  # new session after login
    assert anon.get("/").status_code == 200

    with anon.session_transaction() as session:
        token = session["csrf_token"]
    anon.post("/logout", headers={"X-CSRF-Token": token})
    assert anon.get("/").status_code == 302


def test_login_rejects_bad_password_and_open_redirects(anon):
    anon.get("/login")
    with anon.session_transaction() as session:
        token = session["csrf_token"]
    bad = anon.post(
        "/login",
        data={"csrf_token": token, "username": "alice", "password": "wrong-password"},
    )
    assert bad.status_code == 401
    good = anon.post(
        "/login",
        data={
            "csrf_token": token,
            "username": "alice",
            "password": "alice-password",
            "next": "//evil.example/",
        },
    )
    assert good.headers["Location"] == "/"


def test_login_is_throttled(anon):
    anon.get("/login")
    with anon.session_transaction() as session:
        token = session["csrf_token"]
    form = {"csrf_token": token, "username": "alice", "password": "nope-nope-nope"}
    codes = [anon.post("/login", data=form).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]
    form["password"] = "alice-password"  # even the right password is refused for now
    assert anon.post("/login", data=form).status_code == 429


def test_password_change_elsewhere_ends_the_session(alice, users):
    assert alice.get("/").status_code == 200
    store = users["store"]
    store[ALICE] = (*store[ALICE][:2], accounts.hash_password("new-password-1"), False)
    assert alice.get("/").status_code == 302


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/config"),
        ("get", "/users"),
        ("get", "/logs"),
        ("get", "/api/logs"),
        ("post", "/update_config"),
        ("post", "/users/add"),
        ("post", "/users/1/delete"),
    ],
)
def test_admin_pages_are_forbidden_to_users(alice, method, path):
    response = getattr(alice, method)(path, headers=CSRF)
    assert response.status_code == 403


def test_users_cannot_control_the_ntfy_sender(alice, monkeypatch):
    monkeypatch.setattr(
        web_ui.db, "set_parameter", lambda *a: pytest.fail("must not change")
    )
    assert alice.post("/control/ntfy/stop", headers=CSRF).status_code == 403


def test_users_toggle_their_own_notifications(alice, users):
    response = alice.post("/control/notifications/stop", headers=CSRF).get_json()
    assert response["status"] == "success"
    assert users["saved"] == [(ALICE, {"notifications_enabled": "False"})]


def test_post_without_csrf_is_rejected(client, monkeypatch):
    called = []
    monkeypatch.setattr(web_ui.db, "clear_allowlist", lambda uid: called.append(uid))
    assert client.post("/clear_allowlist").status_code == 400
    assert not called
    assert client.post("/clear_allowlist", headers=CSRF).status_code == 302
    assert called == [ADMIN]


def test_security_headers(client):
    response = client.get("/logs")
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert response.headers["X-Frame-Options"] == "DENY"
    assert 'name="csrf-token"' in response.get_data(as_text=True)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def test_settings_page_never_renders_secrets(alice, users):
    users["settings"][ALICE].update(
        ntfy_token="tk_supersecret",
        ebay_client_id="My-App-PRD-1",
        ebay_client_secret="PRD-topsecret",
    )
    page = alice.get("/settings").get_data(as_text=True)
    assert "My-App-PRD-1" in page
    assert "tk_supersecret" not in page and "PRD-topsecret" not in page
    assert "ntfy_token_clear" in page and "ebay_client_secret_clear" in page
    # system settings are not on the personal page
    assert "items_per_query" not in page


def _settings_form(**overrides):
    form = {
        "ntfy_priority": "3",
        "ntfy_url": "https://ntfy.sh/",
        "ntfy_topic": "deals-abc",
        "message_template": "{price}",
        "ebay_min_interval": "300",
    }
    form.update(overrides)
    return MultiDict(form)


def test_validate_settings_form():
    values, errors = web_ui.validate_settings_form(_settings_form(ntfy_token=""))
    assert errors == []
    assert values["ntfy_url"] == "https://ntfy.sh"
    assert "ntfy_token" not in values  # empty field keeps the stored token
    assert "ebay_client_secret" not in values
    assert values["notifications_enabled"] == "False"
    values, _ = web_ui.validate_settings_form(
        _settings_form(ebay_client_secret="PRD-new1")
    )
    assert values["ebay_client_secret"] == "PRD-new1"
    values, _ = web_ui.validate_settings_form(
        _settings_form(ebay_client_secret_clear="on", ntfy_token_clear="on")
    )
    assert values["ebay_client_secret"] == "" and values["ntfy_token"] == ""


@pytest.mark.parametrize(
    "field, value",
    [
        ("ntfy_topic", "bad topic"),
        ("ntfy_url", "javascript:alert(1)"),
        ("message_template", "{oops"),
        ("ebay_client_id", "bad id<>"),
        ("ebay_min_interval", "5"),
        ("ntfy_priority", "9"),
    ],
)
def test_validate_settings_form_rejects_invalid_input(field, value):
    _, errors = web_ui.validate_settings_form(_settings_form(**{field: value}))
    assert errors


def test_update_settings_saves_for_the_logged_in_account(alice, users):
    form = {**_settings_form(), "ntfy_topic": "alice-topic"}
    assert alice.post("/update_settings", data=form, headers=CSRF).status_code == 302
    assert users["saved"][0][0] == ALICE
    assert users["settings"][ALICE]["ntfy_topic"] == "alice-topic"
    assert users["settings"][ADMIN]["ntfy_topic"] == ""


def test_change_password(alice, users, monkeypatch):
    changed = []
    monkeypatch.setattr(
        web_ui.db, "set_password_hash", lambda uid, h: changed.append((uid, h))
    )
    wrong = {"current_password": "nope", "new_password": "x" * 12}
    wrong["confirm_password"] = wrong["new_password"]
    alice.post("/settings/password", data=wrong, headers=CSRF)
    assert changed == []
    ok = {**wrong, "current_password": "alice-password"}
    alice.post("/settings/password", data=ok, headers=CSRF)
    assert changed and changed[0][0] == ALICE
    assert accounts.check_password(changed[0][1], "x" * 12)


def test_ebay_test_endpoint_reports_missing_configuration(alice):
    response = alice.post("/ebay/test", headers=CSRF).get_json()
    assert response["status"] == "error" and "not configured" in response["message"]


# ---------------------------------------------------------------------------
# System configuration and users (admin)
# ---------------------------------------------------------------------------


def _config_form(**overrides):
    form = {
        "items_per_query": "20",
        "query_refresh_delay": "60",
        "user_agents": '["UA"]',
        "default_headers": '{"Accept": "*/*"}',
    }
    form.update(overrides)
    return MultiDict(form)


def test_validate_config_form_accepts_valid_input():
    values, errors = web_ui.validate_config_form(_config_form())
    assert errors == []
    assert json.loads(values["user_agents"]) == ["UA"]
    assert "banwords" not in values and "ntfy_url" not in values


@pytest.mark.parametrize(
    "field, value",
    [
        ("query_refresh_delay", "abc"),
        ("query_refresh_delay", "1"),
        ("items_per_query", "500"),
        ("user_agents", '{"not": "a list"}'),
        ("default_headers", "[1]"),
        ("proxy_list_link", "file:///etc/passwd"),
    ],
)
def test_validate_config_form_rejects_invalid_input(field, value):
    _, errors = web_ui.validate_config_form(_config_form(**{field: value}))
    assert errors


def test_api_logs_clamps_bad_params(client, monkeypatch):
    monkeypatch.setattr(web_ui, "_read_log_entries", list)
    response = client.get("/api/logs?offset=-5&limit=abc&level=<x>")
    assert response.status_code == 200
    assert response.get_json() == {"logs": [], "total": 0}


def test_admin_creates_accounts(client, monkeypatch):
    created = []
    monkeypatch.setattr(
        web_ui.db,
        "create_user",
        lambda name, h, is_admin=False: created.append((name, is_admin)) or 3,
    )
    for form in (
        {"username": "x", "password": "long-enough-pw"},  # username too short
        {"username": "bob", "password": "short"},
    ):
        client.post("/users/add", data=form, headers=CSRF)
    assert created == []
    client.post(
        "/users/add",
        data={"username": "bob", "password": "long-enough-pw"},
        headers=CSRF,
    )
    assert created == [("bob", False)]


def test_admin_cannot_delete_themself(client, monkeypatch):
    monkeypatch.setattr(
        web_ui.db, "delete_user", lambda uid: pytest.fail("must not delete")
    )
    client.post(f"/users/{ADMIN}/delete", headers=CSRF)
    deleted = []
    monkeypatch.setattr(web_ui.db, "delete_user", deleted.append)
    client.post(f"/users/{ALICE}/delete", headers=CSRF)
    assert deleted == [ALICE]


def test_users_page(client, monkeypatch):
    from datetime import datetime

    monkeypatch.setattr(
        web_ui.db,
        "list_users",
        lambda: [
            (ADMIN, "admin", True, datetime(2026, 1, 1), 2),
            (ALICE, "<alice>", False, datetime(2026, 1, 2), 0),
        ],
    )
    page = client.get("/users").get_data(as_text=True)
    assert "&lt;alice&gt;" in page and "<alice>" not in page
    assert f"/users/{ALICE}/delete" in page and f"/users/{ADMIN}/delete" not in page


# ---------------------------------------------------------------------------
# Searches and items (scoped to the logged-in account)
# ---------------------------------------------------------------------------


def test_add_query_is_saved_for_the_logged_in_account(alice, monkeypatch):
    added = []
    monkeypatch.setattr(
        web_ui.core,
        "process_query",
        lambda *args, user_id: added.append((args, user_id)) or ("Query added.", True),
    )
    response = alice.post(
        "/add_query",
        headers=CSRF,
        data={
            "sources": "vinted",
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
    (url, name, labels, countries, words, excluded, srcs, options), user_id = added[0]
    assert user_id == ALICE
    assert srcs == ["vinted"] and options["ebay"] == {"marketplace": "EBAY_FR"}
    assert url.startswith("https://www.vinted.fr/catalog?search_text=air+max")
    assert name == "Sneakers" and labels == {53: "Nike"} and countries == []
    assert words == ["3600", "ryzen 5"]
    assert excluded == ["ventirad", "fan"]


def test_add_query_rejects_invalid_form(client, monkeypatch):
    monkeypatch.setattr(
        web_ui.core, "process_query", lambda *a, **k: pytest.fail("must not save")
    )
    response = client.post(
        "/add_query", headers=CSRF, data={"domain": "fr", "price_from": "abc"}
    )
    assert response.status_code == 302


def test_cannot_edit_another_accounts_query(alice, monkeypatch):
    lookups = []
    monkeypatch.setattr(
        web_ui.db,
        "get_query",
        lambda qid, user_id=None: lookups.append((qid, user_id)),  # not found
    )
    monkeypatch.setattr(
        web_ui.core,
        "process_update_query",
        lambda *a, **k: pytest.fail("must not update"),
    )
    form = {"sources": "vinted", "domain": "fr", "search_text": "x"}
    alice.post("/update_query/99", data=form, headers=CSRF)
    assert lookups == [(99, ALICE)]


def test_remove_query_is_scoped(alice, monkeypatch):
    calls = []
    monkeypatch.setattr(
        web_ui.core,
        "process_remove_query",
        lambda qid, uid: calls.append((qid, uid)) or ("Query not found.", False),
    )
    alice.post("/remove_query/7", headers=CSRF)
    alice.post("/remove_query/all", headers=CSRF)
    assert calls == [(7, ALICE), ("all", ALICE)]


def test_api_brands(client, monkeypatch):
    calls = []

    def fake_search(domain, keyword, limit=10):
        calls.append((domain, keyword))
        return [{"id": 53, "title": "Nike", "item_count": 1}]

    monkeypatch.setattr(web_ui, "search_brands", fake_search)
    assert client.get("/api/brands?q=n").get_json() == {"brands": []}
    data = client.get("/api/brands?q=nik&domain=evil").get_json()
    assert data["brands"][0]["title"] == "Nike"
    assert calls == [("fr", "nik")]


def test_api_brands_failure_is_reported(client, monkeypatch):
    def boom(domain, keyword, limit=10):
        raise RuntimeError("vinted down")

    monkeypatch.setattr(web_ui, "search_brands", boom)
    response = client.get("/api/brands?q=nike")
    assert response.status_code == 502
    assert "unavailable" in response.get_json()["error"]


@pytest.fixture
def one_query(monkeypatch):
    """Fake query store returning one query of the logged-in account; records the user_id asked for."""
    asked = []
    url = "https://www.vinted.fr/catalog?search_text=x&brand_ids%5B%5D=53&catalog%5B%5D=5&order=newest_first"

    def per_query(value):
        def getter(query_id=None, user_id=None):
            asked.append(user_id)
            return {7: value}

        return getter

    monkeypatch.setattr(
        web_ui.db,
        "get_queries",
        lambda user_id=None: asked.append(user_id) or [(7, url, None, "Ryzen")],
    )
    monkeypatch.setattr(
        web_ui.db, "get_brand_labels", lambda user_id=None: {7: {"53": "<b>Nike</b>"}}
    )
    monkeypatch.setattr(web_ui.db, "get_seller_countries", per_query([]))
    monkeypatch.setattr(web_ui.db, "get_required_words", per_query([]))
    monkeypatch.setattr(web_ui.db, "get_excluded_words", per_query([]))
    monkeypatch.setattr(
        web_ui.db,
        "get_query_sources",
        per_query((["vinted", "ebay"], {"ebay": {"marketplace": "EBAY_DE"}})),
    )
    return asked


def test_queries_page(alice, one_query):
    page = alice.get("/queries").get_data(as_text=True)
    assert set(one_query) == {ALICE}
    assert "query_builder.js" in page
    assert "&lt;b&gt;Nike&lt;/b&gt;" in page and "<b>Nike</b>" not in page
    assert "be edited here" in page and "(catalog)" in page
    assert "vinted.fr + ebay.de" in page
    assert 'id="edit7-source-ebay"\n                       checked' in page
    assert 'value="EBAY_DE"\n                        selected' in page
    assert "not configured" in page  # alice has no eBay keys


def test_adding_or_editing_a_search_triggers_a_scrape(client, monkeypatch):
    scrape_now = threading.Event()
    monkeypatch.setitem(web_ui.app.config, "SCRAPE_NOW", scrape_now)
    monkeypatch.setattr(
        web_ui.core, "process_query", lambda *a, **k: ("Query added.", True)
    )
    form = {"sources": "vinted", "domain": "fr", "search_text": "ryzen"}
    client.post("/add_query", headers=CSRF, data=form)
    assert scrape_now.is_set()
    with client.session_transaction() as session:
        assert "Searching now" in str(session.get("_flashes"))

    scrape_now.clear()
    monkeypatch.setattr(
        web_ui.db,
        "get_query",
        lambda qid, user_id=None: (qid, "https://www.vinted.fr/catalog", None, None),
    )
    monkeypatch.setattr(
        web_ui.core, "process_update_query", lambda *a, **k: ("Query updated.", True)
    )
    client.post("/update_query/1", headers=CSRF, data=form)
    assert scrape_now.is_set()


def test_items_page_sort_is_whitelisted_and_scoped(alice, monkeypatch):
    calls = []
    monkeypatch.setattr(
        web_ui.db,
        "get_items",
        lambda limit, query_id, sort, user_id: calls.append((sort, user_id)) or [],
    )
    monkeypatch.setattr(web_ui.db, "get_queries", lambda user_id=None: [])
    body = alice.get("/items?sort=price_asc").get_data(as_text=True)
    assert 'value="price_asc" selected' in body
    alice.get("/items?sort=evil")
    assert calls == [("price_asc", ALICE), ("newest", ALICE)]


def test_items_page_links_each_source(client, monkeypatch):
    query = "https://www.vinted.fr/catalog?search_text=r"
    rows = [
        ("v1|9|0", "Ryzen", "80.00", "EUR", 1, query, None, "R", "84.99", True)
        + ("ebay", "https://www.ebay.fr/itm/9", "4.99", None),
        (5, "Ryzen V", "70.00", "EUR", 1, query, None, "R", "73.50", False)
        + ("vinted", None, None, "3.50"),
    ]
    monkeypatch.setattr(web_ui.db, "get_items", lambda **kw: rows)
    monkeypatch.setattr(web_ui.db, "get_queries", lambda user_id=None: [])
    page = client.get("/items").get_data(as_text=True)
    assert "https://www.ebay.fr/itm/9" in page and "View on eBay" in page
    assert "https://www.vinted.fr/items/5" in page and "View on Vinted" in page
    assert "+ 4.99 EUR shipping" in page
    assert "+ 3.50 EUR protection, shipping extra" in page


def test_only_admins_may_use_a_private_ntfy_server(no_dns, monkeypatch):
    web_ui.validate_settings_form(_settings_form())
    web_ui.validate_settings_form(_settings_form(), is_admin=True)
    assert no_dns == [("https://ntfy.sh", False), ("https://ntfy.sh", True)]
    monkeypatch.setattr(
        web_ui.ntfy, "check_destination", lambda url, allow_private: "private network"
    )
    _, errors = web_ui.validate_settings_form(_settings_form())
    assert errors == ["private network"]
