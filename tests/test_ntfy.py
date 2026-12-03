import pytest
import requests

from ntfy_plugin import ntfy


class FakeResponse:
    def __init__(self, status_code, headers=None, text=""):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.headers = headers or {}
        self.text = text


class FakeSession:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def post(self, url, json, headers, timeout, **kwargs):
        self.calls.append((url, json, headers, kwargs))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(ntfy.time, "sleep", lambda s: None)


def test_build_payload():
    payload = ntfy.build_payload(
        {
            "title": "Veste 🧥",
            "message": "12 EUR",
            "url": "https://www.vinted.fr/items/1",
            "photo_url": "https://images.vinted.net/1.jpg",
        },
        "my-topic",
        4,
    )
    assert payload["topic"] == "my-topic"
    assert payload["title"] == "Veste 🧥"
    assert payload["priority"] == 4
    assert payload["click"] == "https://www.vinted.fr/items/1"
    assert payload["attach"] == "https://images.vinted.net/1.jpg"
    assert payload["actions"][0]["url"] == "https://www.vinted.fr/items/1"


def test_send_uses_bearer_token_and_server_root():
    session = FakeSession([FakeResponse(200)])
    ntfy.send(session, "https://ntfy.example/", "tk_abc", {"topic": "t"})
    url, _, headers, _ = session.calls[0]
    assert url == "https://ntfy.example/"
    assert headers == {"Authorization": "Bearer tk_abc"}


def test_send_retries_transient_errors():
    session = FakeSession(
        [
            requests.ConnectionError(),
            FakeResponse(429, {"Retry-After": "1"}),
            FakeResponse(503),
            FakeResponse(200),
        ]
    )
    ntfy.send(session, "https://ntfy.example", "", {"topic": "t"})
    assert len(session.calls) == 4


def test_send_gives_up_on_client_error():
    session = FakeSession([FakeResponse(403, text="forbidden")])
    with pytest.raises(ntfy.NtfyError, match="403"):
        ntfy.send(session, "https://ntfy.example", "", {"topic": "t"})
    assert len(session.calls) == 1


def test_send_gives_up_after_max_attempts():
    session = FakeSession([FakeResponse(500)] * ntfy.MAX_ATTEMPTS)
    with pytest.raises(ntfy.NtfyError):
        ntfy.send(session, "https://ntfy.example", "", {"topic": "t"})
    assert len(session.calls) == ntfy.MAX_ATTEMPTS


@pytest.mark.parametrize(
    "topic, valid",
    [
        ("vinted-abc_123", True),
        ("", False),
        ("a b", False),
        ("x" * 65, False),
        ("é", False),
    ],
)
def test_validate_topic(topic, valid):
    assert (ntfy.validate_topic(topic) is None) is valid


@pytest.mark.parametrize(
    "url, valid",
    [
        ("https://ntfy.sh", True),
        ("http://192.168.1.10:8080", True),
        ("ftp://ntfy.sh", False),
        ("ntfy.sh", False),
        ("https://ntfy.sh/?x=1", False),
    ],
)
def test_validate_server_url(url, valid):
    assert (ntfy.validate_server_url(url) is None) is valid


def test_send_interrupted_by_stop_event():
    import threading

    stop = threading.Event()
    stop.set()
    session = FakeSession([FakeResponse(503)])
    with pytest.raises(ntfy.NtfyInterrupted):
        ntfy.send(session, "https://ntfy.example", "", {"topic": "t"}, stop)


def test_ntfy_process_requeues_interrupted_message(monkeypatch):
    import queue
    import threading

    stop = threading.Event()
    q = queue.Queue()
    q.put({"title": "x"})

    def fake_send(notification, config, session, stop_event):
        stop.set()
        raise ntfy.NtfyInterrupted()

    monkeypatch.setattr(ntfy, "load_config", lambda user_id: {"enabled": True})
    monkeypatch.setattr(ntfy, "send_notification", fake_send)
    ntfy.ntfy_process(q, stop)
    assert q.get_nowait() == {"title": "x"}


def test_ntfy_process_uses_each_accounts_settings(monkeypatch):
    import queue
    import threading

    stop = threading.Event()
    q = queue.Queue()
    for user_id in (1, 2, 1):
        q.put({"title": f"for {user_id}", "user_id": user_id})
    configs = {1: {"enabled": True, "topic": "one"}, 2: {"enabled": False}}
    loaded, sent = [], []

    def fake_load(user_id):
        loaded.append(user_id)
        return configs[user_id]

    def fake_send(notification, config, session, stop_event):
        sent.append((notification["title"], config["topic"]))
        if len(sent) == 2:
            stop.set()

    monkeypatch.setattr(ntfy, "load_config", fake_load)
    monkeypatch.setattr(ntfy, "send_notification", fake_send)
    ntfy.ntfy_process(q, stop)
    assert sent == [
        ("for 1", "one"),
        ("for 1", "one"),
    ]  # account 2 turned notifications off
    assert loaded == [1, 2]  # settings cached per account


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000",
        "http://localhost",
        "http://db:5432",
        "http://169.254.169.254/latest",
        "http://10.0.0.5",
        "http://[::1]/",
    ],
)
def test_private_ntfy_servers_are_refused_for_regular_accounts(url, monkeypatch):
    def fake_resolve(host, *a, **k):
        addresses = {"localhost": "127.0.0.1", "db": "172.18.0.2"}
        address = addresses.get(host, host.strip("[]"))
        return [(None, None, None, None, (address, 0))]

    monkeypatch.setattr(ntfy.socket, "getaddrinfo", fake_resolve)
    assert "private" in ntfy.check_destination(url, allow_private=False)
    assert ntfy.check_destination(url, allow_private=True) is None


def test_public_ntfy_server_is_allowed(monkeypatch):
    monkeypatch.setattr(
        ntfy.socket,
        "getaddrinfo",
        lambda host, *a, **k: [(None, None, None, None, ("159.203.148.75", 0))],
    )
    assert ntfy.check_destination("https://ntfy.sh", allow_private=False) is None


def test_send_notification_checks_the_destination(monkeypatch):
    monkeypatch.setattr(
        ntfy.socket,
        "getaddrinfo",
        lambda host, *a, **k: [(None, None, None, None, ("192.168.1.10", 0))],
    )
    config = {
        "server_url": "http://ntfy.lan",
        "topic": "t",
        "token": "",
        "priority": 3,
        "allow_private": False,
    }
    with pytest.raises(ntfy.NtfyError, match="private"):
        ntfy.send_notification({"title": "x"}, config, session=object())


def test_rejected_message_does_not_echo_the_response_body():
    session = FakeSession([FakeResponse(400, text="internal secret page")])
    with pytest.raises(ntfy.NtfyError) as error:
        ntfy.send(session, "https://ntfy.example", "", {"topic": "t"})
    assert "internal secret page" not in str(error.value)
    assert session.calls[0][3]["allow_redirects"] is False
