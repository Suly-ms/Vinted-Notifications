"""Web UI (JSON API) tests. The database is replaced by in-memory fakes; tests/test_db.py covers the SQL."""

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


def _token(client):
    """The CSRF token of an anonymous session, as the web app gets it."""
    return client.get("/api/session").get_json()["csrf_token"]


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


def test_healthz_is_public(anon):
    assert anon.get("/healthz").status_code == 200


def test_api_needs_a_login(anon):
    for path in ("/api/items?sort=oldest", "/api/brands?q=nike", "/api/settings"):
        response = anon.get(path)
        assert response.status_code == 401
        assert response.get_json()["status"] == "error"


def test_session_reports_the_user(anon, users):
    data = anon.get("/api/session").get_json()
    assert data["user"] is None and data["csrf_token"]
    assert data["version"]["current"] == "2.1.0"
    login(anon, users, ALICE)
    data = anon.get("/api/session").get_json()
    assert data["user"] == {"id": ALICE, "username": "alice", "is_admin": False}


def test_login_and_logout(anon):
    token = _token(anon)
    response = anon.post(
        "/api/login",
        json={"username": "alice", "password": "alice-password"},
        headers={"X-CSRF-Token": token},
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["user"]["username"] == "alice"
    assert data["csrf_token"] != token  # new session after login
    with anon.session_transaction() as session:
        assert session["uid"] == ALICE
    assert anon.get("/api/settings").status_code == 200

    anon.post("/api/logout", headers={"X-CSRF-Token": data["csrf_token"]})
    assert anon.get("/api/settings").status_code == 401


def test_login_rejects_bad_password(anon):
    token = _token(anon)
    response = anon.post(
        "/api/login",
        json={"username": "alice", "password": "wrong-password"},
        headers={"X-CSRF-Token": token},
    )
    assert response.status_code == 401
    assert response.get_json()["message"] == "Invalid username or password."


def test_login_needs_the_csrf_token(anon):
    _token(anon)
    response = anon.post(
        "/api/login", json={"username": "alice", "password": "alice-password"}
    )
    assert response.status_code == 400
    with anon.session_transaction() as session:
        assert "uid" not in session


def test_login_is_throttled(anon):
    headers = {"X-CSRF-Token": _token(anon)}
    body = {"username": "alice", "password": "nope-nope-nope"}
    codes = [
        anon.post("/api/login", json=body, headers=headers).status_code
        for _ in range(6)
    ]
    assert codes == [401] * 5 + [429]
    body["password"] = "alice-password"  # even the right password is refused for now
    assert anon.post("/api/login", json=body, headers=headers).status_code == 429


def test_password_change_elsewhere_ends_the_session(alice, users, monkeypatch):
    monkeypatch.setattr(web_ui.db, "get_allowlist", lambda uid: [])
    assert alice.get("/api/allowlist").status_code == 200
    store = users["store"]
    store[ALICE] = (*store[ALICE][:2], accounts.hash_password("new-password-1"), False)
    assert alice.get("/api/allowlist").status_code == 401


@pytest.mark.parametrize(
    "method, path",
    [
        ("get", "/api/config"),
        ("put", "/api/config"),
        ("get", "/api/users"),
        ("post", "/api/users"),
        ("delete", "/api/users/1"),
        ("put", "/api/users/1/password"),
        ("put", "/api/users/1/admin"),
        ("get", "/api/logs"),
        ("get", "/api/system/ntfy"),
    ],
)
def test_admin_routes_are_forbidden_to_users(alice, method, path):
    response = getattr(alice, method)(path, headers=CSRF, json={})
    assert response.status_code == 403


def test_users_cannot_control_the_ntfy_sender(alice, monkeypatch):
    monkeypatch.setattr(
        web_ui.db, "set_parameter", lambda *a: pytest.fail("must not change")
    )
    response = alice.put("/api/system/ntfy", json={"running": False}, headers=CSRF)
    assert response.status_code == 403


def test_admin_starts_the_ntfy_sender(client, monkeypatch):
    changed = []
    monkeypatch.setattr(web_ui.db, "set_parameter", lambda *a: changed.append(a))
    response = client.put("/api/system/ntfy", json={"running": True}, headers=CSRF)
    assert response.get_json()["running"] is True
    assert changed == [("ntfy_process_running", "True")]


def test_users_toggle_their_own_notifications(alice, users):
    response = alice.put(
        "/api/settings/notifications", json={"enabled": False}, headers=CSRF
    ).get_json()
    assert response["status"] == "success" and response["enabled"] is False
    assert users["saved"] == [(ALICE, {"notifications_enabled": "False"})]


def test_changes_without_csrf_are_rejected(client, monkeypatch):
    called = []
    monkeypatch.setattr(web_ui.db, "clear_allowlist", lambda uid: called.append(uid))
    response = client.delete("/api/allowlist")
    assert response.status_code == 400 and "CSRF" in response.get_json()["message"]
    assert (
        client.delete("/api/allowlist", headers={"X-CSRF-Token": "x"}).status_code
        == 400
    )
    assert not called
    assert client.delete("/api/allowlist", headers=CSRF).status_code == 200
    assert called == [ADMIN]


def test_security_headers(client):
    response = client.get("/api/session")
    csp = response.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "script-src 'self';" in csp
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Cache-Control"] == "no-store"


# ---------------------------------------------------------------------------
# The single-page app
# ---------------------------------------------------------------------------


@pytest.fixture
def dist(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<div id=app></div>")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    (tmp_path / "assets" / "index-abc.js").write_text("console.log(1)")
    monkeypatch.setattr(web_ui, "DIST_DIR", str(tmp_path))
    return tmp_path


def test_app_pages_are_served_without_login(anon, dist):
    for path in ("/", "/items", "/queries/whatever", "/login?next=/items"):
        response = anon.get(path)
        assert response.status_code == 200
        assert "<div id=app>" in response.get_data(as_text=True)
        assert response.headers["Cache-Control"] == "no-cache"
    assert anon.get("/favicon.svg").get_data(as_text=True) == "<svg/>"
    asset = anon.get("/assets/index-abc.js")
    assert (
        asset.status_code == 200
        and "max-age=31536000" in asset.headers["Cache-Control"]
    )


def test_unknown_api_routes_are_json_404(client, dist):
    response = client.get("/api/nope")
    assert response.status_code == 404 and response.get_json()["status"] == "error"


def test_app_not_built(anon, tmp_path, monkeypatch):
    monkeypatch.setattr(web_ui, "DIST_DIR", str(tmp_path))
    response = anon.get("/")
    assert response.status_code == 503 and "npm run build" in response.get_data(
        as_text=True
    )


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def test_settings_never_returns_secrets(alice, users):
    users["settings"][ALICE].update(
        ntfy_token="tk_supersecret",
        ebay_client_id="My-App-PRD-1",
        ebay_client_secret="PRD-topsecret",
        banwords="box|||fan",
    )
    response = alice.get("/api/settings")
    data = response.get_json()
    assert data["ebay_client_id"] == "My-App-PRD-1"
    assert data["has_ntfy_token"] and data["has_ebay_secret"]
    assert data["banwords"] == ["box", "fan"]
    text = response.get_data(as_text=True)
    assert "tk_supersecret" not in text and "PRD-topsecret" not in text
    # system settings are not in the personal settings
    assert "items_per_query" not in data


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


def _settings_json(**overrides):
    body = {
        "notifications_enabled": True,
        "ntfy_url": "https://ntfy.sh/",
        "ntfy_topic": "alice-topic",
        "ntfy_priority": "4",
        "ntfy_token": "",
        "ntfy_token_clear": False,
        "ebay_client_id": "",
        "ebay_client_secret": "",
        "ebay_client_secret_clear": False,
        "ebay_min_interval": 300,
        "banwords": ["box", " fan ", ""],
        "message_template": "{price}",
        # read-only fields sent back by the web app are ignored
        "has_ntfy_token": True,
        "has_ebay_secret": False,
    }
    body.update(overrides)
    return body


def test_update_settings_saves_for_the_logged_in_account(alice, users):
    response = alice.put("/api/settings", json=_settings_json(), headers=CSRF)
    assert response.status_code == 200
    assert response.get_json()["settings"]["ntfy_topic"] == "alice-topic"
    assert users["saved"][0][0] == ALICE
    saved = users["settings"][ALICE]
    assert saved["ntfy_topic"] == "alice-topic" and saved["ntfy_priority"] == "4"
    assert saved["notifications_enabled"] == "True"
    assert saved["banwords"] == "box|||fan"
    assert saved["ebay_min_interval"] == "300"
    assert users["settings"][ADMIN]["ntfy_topic"] == ""


def test_update_settings_reports_every_error(alice, users):
    body = _settings_json(ntfy_topic="bad topic", ebay_min_interval=5)
    response = alice.put("/api/settings", json=body, headers=CSRF)
    assert response.status_code == 400
    assert len(response.get_json()["errors"]) == 2
    assert users["saved"] == []


def test_update_settings_clears_a_secret(alice, users):
    users["settings"][ALICE]["ebay_client_secret"] = "PRD-old-secret"
    body = _settings_json(ebay_client_secret_clear=True)
    alice.put("/api/settings", json=body, headers=CSRF)
    assert users["settings"][ALICE]["ebay_client_secret"] == ""


def test_change_password(alice, users, monkeypatch):
    changed = []
    monkeypatch.setattr(
        web_ui.db, "set_password_hash", lambda uid, h: changed.append((uid, h))
    )
    wrong = {"current_password": "nope", "new_password": "x" * 12}
    wrong["confirm_password"] = wrong["new_password"]
    assert (
        alice.post("/api/settings/password", json=wrong, headers=CSRF).status_code
        == 400
    )
    assert changed == []
    ok = {**wrong, "current_password": "alice-password"}
    assert (
        alice.post("/api/settings/password", json=ok, headers=CSRF).status_code == 200
    )
    assert changed and changed[0][0] == ALICE
    assert accounts.check_password(changed[0][1], "x" * 12)


def test_ebay_test_endpoint_reports_missing_configuration(alice):
    response = alice.post("/api/ebay/test", headers=CSRF).get_json()
    assert response["status"] == "error" and "not configured" in response["message"]


def test_only_admins_may_use_a_private_ntfy_server(no_dns, monkeypatch):
    web_ui.validate_settings_form(_settings_form())
    web_ui.validate_settings_form(_settings_form(), is_admin=True)
    assert no_dns == [("https://ntfy.sh", False), ("https://ntfy.sh", True)]
    monkeypatch.setattr(
        web_ui.ntfy, "check_destination", lambda url, allow_private: "private network"
    )
    _, errors = web_ui.validate_settings_form(_settings_form())
    assert errors == ["private network"]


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


def test_config_round_trip(client, monkeypatch):
    params = {"items_per_query": "20", "ntfy_enabled": "True", "github_url": "x"}
    saved = []
    monkeypatch.setattr(web_ui.db, "get_all_parameters", lambda: dict(params))
    monkeypatch.setattr(web_ui.db, "set_parameters", saved.append)
    data = client.get("/api/config").get_json()
    assert data["items_per_query"] == "20" and data["ntfy_enabled"] is True
    assert data["check_proxies"] is False and "github_url" not in data

    body = {
        **data,
        "query_refresh_delay": 60,
        "user_agents": '["UA"]',
        "default_headers": "{}",
        "check_proxies": True,
    }
    assert client.put("/api/config", json=body, headers=CSRF).status_code == 200
    assert (
        saved[0]["check_proxies"] == "True" and saved[0]["query_refresh_delay"] == "60"
    )
    body["items_per_query"] = 500
    assert client.put("/api/config", json=body, headers=CSRF).status_code == 400
    assert len(saved) == 1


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
    for body in (
        {"username": "x", "password": "long-enough-pw"},  # username too short
        {"username": "bob", "password": "short"},
    ):
        assert client.post("/api/users", json=body, headers=CSRF).status_code == 400
    assert created == []
    body = {"username": "bob", "password": "long-enough-pw", "is_admin": True}
    assert client.post("/api/users", json=body, headers=CSRF).status_code == 201
    assert created == [("bob", True)]


def test_admin_cannot_delete_themself(client, monkeypatch):
    monkeypatch.setattr(
        web_ui.db, "delete_user", lambda uid: pytest.fail("must not delete")
    )
    assert client.delete(f"/api/users/{ADMIN}", headers=CSRF).status_code == 400
    deleted = []
    monkeypatch.setattr(web_ui.db, "delete_user", deleted.append)
    assert client.delete(f"/api/users/{ALICE}", headers=CSRF).status_code == 200
    assert deleted == [ALICE]
    assert client.delete("/api/users/99", headers=CSRF).status_code == 404


def test_admin_sets_roles_and_passwords(client, monkeypatch):
    calls = []
    monkeypatch.setattr(web_ui.db, "set_admin", lambda uid, v: calls.append((uid, v)))
    monkeypatch.setattr(
        web_ui.db, "set_password_hash", lambda uid, h: calls.append((uid, "pw"))
    )
    client.put(f"/api/users/{ALICE}/admin", json={"is_admin": True}, headers=CSRF)
    short = client.put(
        f"/api/users/{ALICE}/password", json={"password": "x"}, headers=CSRF
    )
    assert short.status_code == 400
    client.put(
        f"/api/users/{ALICE}/password", json={"password": "y" * 12}, headers=CSRF
    )
    assert calls == [(ALICE, True), (ALICE, "pw")]


def test_users_list(client, monkeypatch):
    from datetime import datetime

    monkeypatch.setattr(
        web_ui.db,
        "list_users",
        lambda: [
            (ADMIN, "admin", True, datetime(2026, 1, 1), 2),
            (ALICE, "alice", False, datetime(2026, 1, 2), 0),
        ],
    )
    users = client.get("/api/users").get_json()["users"]
    assert users[1] == {
        "id": ALICE,
        "username": "alice",
        "is_admin": False,
        "created_at": "2026-01-02",
        "queries": 0,
    }


# ---------------------------------------------------------------------------
# Searches and items (scoped to the logged-in account)
# ---------------------------------------------------------------------------


def _query_json(**overrides):
    """A search as the web app sends it (frontend/src/lib/types.ts, QueryForm)."""
    body = {
        "sources": ["vinted"],
        "domain": "fr",
        "search_text": "air max",
        "ebay_marketplace": "",
        "brands": [{"id": 53, "title": "Nike"}],
        "price_from": "",
        "price_to": "30",
        "required_words": " 3600 ,ryzen   5,, RYZEN 5",
        "excluded_words": "ventirad, fan, FAN",
        "status_ids": [6],
        "seller_countries": [],
        "query_name": "Sneakers",
    }
    body.update(overrides)
    return body


def test_as_form_converts_json_for_the_validators():
    form = web_ui._as_form(
        {"a": True, "b": False, "c": None, "d": [1, "x"], "e": {"id": 5}, "f": 2.5}
    )
    assert "a" in form and form["a"] == "on"
    assert "b" not in form and "c" not in form
    assert form.getlist("d") == ["1", "x"]
    assert json.loads(form["e"]) == {"id": 5}
    assert form["f"] == "2.5"


def test_add_query_is_saved_for_the_logged_in_account(alice, monkeypatch):
    added = []
    monkeypatch.setattr(
        web_ui.core,
        "process_query",
        lambda *args, user_id: added.append((args, user_id)) or ("Query added.", True),
    )
    response = alice.post("/api/queries", json=_query_json(), headers=CSRF)
    assert response.status_code == 201
    (url, name, labels, countries, words, excluded, srcs, options), user_id = added[0]
    assert user_id == ALICE
    assert srcs == ["vinted"] and options["ebay"] == {"marketplace": "EBAY_FR"}
    assert url.startswith("https://www.vinted.fr/catalog?search_text=air+max")
    assert name == "Sneakers" and labels == {53: "Nike"} and countries == []
    assert words == ["3600", "ryzen 5"]
    assert excluded == ["ventirad", "fan"]


def test_add_query_rejects_invalid_input(client, monkeypatch):
    monkeypatch.setattr(
        web_ui.core, "process_query", lambda *a, **k: pytest.fail("must not save")
    )
    body = _query_json(price_from="abc", sources=[])
    response = client.post("/api/queries", json=body, headers=CSRF)
    assert response.status_code == 400
    assert len(response.get_json()["errors"]) == 2


def test_add_duplicate_query_is_a_warning(client, monkeypatch):
    monkeypatch.setattr(
        web_ui.core, "process_query", lambda *a, **k: ("Query already exists.", False)
    )
    response = client.post("/api/queries", json=_query_json(), headers=CSRF)
    assert response.status_code == 409 and response.get_json()["status"] == "warning"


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
    response = alice.put("/api/queries/99", json=_query_json(), headers=CSRF)
    assert response.status_code == 404
    assert lookups == [(99, ALICE)]


def test_remove_query_is_scoped(alice, monkeypatch):
    calls = []
    monkeypatch.setattr(
        web_ui.core,
        "process_remove_query",
        lambda qid, uid: calls.append((qid, uid)) or ("Query not found.", False),
    )
    assert alice.delete("/api/queries/7", headers=CSRF).status_code == 404
    alice.delete("/api/queries", headers=CSRF)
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
        web_ui.db, "get_brand_labels", lambda user_id=None: {7: {"53": "Nike"}}
    )
    monkeypatch.setattr(web_ui.db, "get_seller_countries", per_query([]))
    monkeypatch.setattr(web_ui.db, "get_required_words", per_query(["3600"]))
    monkeypatch.setattr(web_ui.db, "get_excluded_words", per_query([]))
    monkeypatch.setattr(
        web_ui.db,
        "get_query_sources",
        per_query((["vinted", "ebay"], {"ebay": {"marketplace": "EBAY_DE"}})),
    )
    return asked


def test_queries_list(alice, one_query):
    data = alice.get("/api/queries").get_json()
    assert set(one_query) == {ALICE}
    (query,) = data["queries"]
    assert query["query_id"] == 7 and query["display"] == "Ryzen"
    assert query["extra_filters"] == ["catalog"]
    assert "vinted.fr + ebay.de" in query["summary"]
    assert query["form"] == {
        "sources": ["vinted", "ebay"],
        "domain": "fr",
        "search_text": "x",
        "ebay_marketplace": "EBAY_DE",
        "brands": [{"id": 53, "title": "Nike"}],
        "price_from": "",
        "price_to": "",
        "required_words": "3600",
        "excluded_words": "",
        "status_ids": [],
        "seller_countries": [],
        "query_name": "Ryzen",
    }
    builder = data["builder"]
    ebay = next(s for s in builder["sources"] if s["name"] == "ebay")
    assert "not configured" in ebay["setup_error"]  # alice has no eBay keys
    assert builder["new_form"]["ebay_marketplace"] == "EBAY_FR"
    assert {"tld": "fr", "country": "France", "currency": "EUR"} in builder["domains"]


def test_saved_form_can_be_sent_back_unchanged(alice, one_query, monkeypatch):
    """The form of a stored search, sent back as is, gives the same search."""
    form = alice.get("/api/queries").get_json()["queries"][0]["form"]
    updated = []
    monkeypatch.setattr(
        web_ui.db,
        "get_query",
        lambda qid, user_id=None: (qid, "https://www.vinted.fr/catalog?catalog[]=5"),
    )
    monkeypatch.setattr(
        web_ui.core,
        "process_update_query",
        lambda *args, user_id: updated.append(args) or ("Query updated.", True),
    )
    response = alice.put("/api/queries/7", json=form, headers=CSRF)
    assert response.status_code == 200
    query_id, url, name, labels, _, words, _, srcs, options = updated[0]
    assert query_id == 7 and name == "Ryzen" and labels == {53: "Nike"}
    assert "catalog%5B%5D=5" in url  # kept filter the builder cannot edit
    assert words == ["3600"] and srcs == ["vinted", "ebay"]
    assert options["ebay"] == {"marketplace": "EBAY_DE"}


def test_adding_or_editing_a_search_triggers_a_scrape(client, monkeypatch):
    scrape_now = threading.Event()
    monkeypatch.setitem(web_ui.app.config, "SCRAPE_NOW", scrape_now)
    monkeypatch.setattr(
        web_ui.core, "process_query", lambda *a, **k: ("Query added.", True)
    )
    body = _query_json(brands=[], status_ids=[])
    response = client.post("/api/queries", json=body, headers=CSRF)
    assert scrape_now.is_set()
    assert "Searching now" in response.get_json()["message"]

    scrape_now.clear()
    monkeypatch.setattr(
        web_ui.db,
        "get_query",
        lambda qid, user_id=None: (qid, "https://www.vinted.fr/catalog", None, None),
    )
    monkeypatch.setattr(
        web_ui.core, "process_update_query", lambda *a, **k: ("Query updated.", True)
    )
    client.put("/api/queries/1", json=body, headers=CSRF)
    assert scrape_now.is_set()


def test_items_sort_is_whitelisted_and_scoped(alice, monkeypatch):
    calls = []
    monkeypatch.setattr(
        web_ui.db,
        "get_items",
        lambda limit, query_id, sort, user_id: calls.append((sort, query_id, user_id))
        or [],
    )
    monkeypatch.setattr(web_ui.db, "get_queries", lambda user_id=None: [])
    data = alice.get("/api/items?sort=price_asc&query=3&limit=9999").get_json()
    assert data["sort"] == "price_asc" and data["query"] == 3 and data["limit"] == 500
    alice.get("/api/items?sort=evil&query=x")
    assert calls == [("price_asc", 3, ALICE), ("newest", None, ALICE)]


def test_items_link_each_source(client, monkeypatch):
    query = "https://www.vinted.fr/catalog?search_text=r"
    rows = [
        ("v1|9|0", "Ryzen", "80.00", "EUR", 1, query, None, "R", "84.99", True)
        + ("ebay", "https://www.ebay.fr/itm/9", "4.99", None),
        (5, "Ryzen V", "70.00", "EUR", 1, query, None, "R", "73.50", False)
        + ("vinted", None, None, "3.50"),
        (6, "Bad link", "1.00", "EUR", 1, query, None, "R", None, True)
        + ("ebay", "javascript:alert(1)", None, None),
    ]
    monkeypatch.setattr(web_ui.db, "get_items", lambda **kw: rows)
    monkeypatch.setattr(web_ui.db, "get_queries", lambda user_id=None: [])
    ebay, vinted, bad = client.get("/api/items").get_json()["items"]
    assert ebay["url"] == "https://www.ebay.fr/itm/9" and ebay["source_label"] == "eBay"
    assert ebay["costs"] == "+ 4.99 EUR shipping" and ebay["total"] == "84.99"
    assert vinted["url"] == "https://www.vinted.fr/items/5"
    assert vinted["costs"] == "+ 3.50 EUR protection, shipping extra"
    assert vinted["notified"] is False
    assert bad["url"] is None


def test_dashboard_is_scoped(alice, monkeypatch):
    asked = []

    def record(value):
        return lambda *a, **kw: asked.append(kw.get("user_id")) or value

    monkeypatch.setattr(web_ui.db, "get_last_found_item", record(None))
    monkeypatch.setattr(web_ui.db, "get_total_items_count", record(3))
    monkeypatch.setattr(web_ui.db, "get_total_queries_count", record(1))
    monkeypatch.setattr(web_ui.db, "get_items_per_day", record(1.5))
    monkeypatch.setattr(web_ui.db, "get_queries", record([]))
    monkeypatch.setattr(web_ui.db, "get_items", record([]))
    data = alice.get("/api/dashboard").get_json()
    assert set(asked) == {ALICE}
    assert data["stats"]["total_items"] == 3 and data["stats"]["last_item"] is None
    assert data["notifications_on"] is True and data["ntfy_running"] is False


def test_allowlist_is_scoped(alice, monkeypatch):
    calls = []
    monkeypatch.setattr(
        web_ui.db, "get_allowlist", lambda uid: calls.append(uid) or ["FR"]
    )
    monkeypatch.setattr(
        web_ui.core,
        "process_add_country",
        lambda c, uid: calls.append((c, uid)) or ('Country "DE" added.', True),
    )
    monkeypatch.setattr(
        web_ui.core,
        "process_remove_country",
        lambda c, uid: calls.append((c, uid)) or ("Invalid country code.", False),
    )
    assert alice.get("/api/allowlist").get_json() == {"countries": ["FR"]}
    assert (
        alice.post("/api/allowlist", json={"country": "de"}, headers=CSRF).status_code
        == 201
    )
    assert alice.post("/api/allowlist", json={}, headers=CSRF).status_code == 400
    assert alice.delete("/api/allowlist/ZZ", headers=CSRF).status_code == 404
    assert calls == [ALICE, ("de", ALICE), ("ZZ", ALICE)]
