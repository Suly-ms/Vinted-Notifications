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
        "rss_port": "8080",
        "rss_max_items": "100",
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
        ("rss_port", "70000"),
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
