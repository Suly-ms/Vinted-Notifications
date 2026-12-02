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

    def post(self, url, json, headers, timeout):
        self.calls.append((url, json, headers))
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
    url, _, headers = session.calls[0]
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

    monkeypatch.setattr(ntfy, "load_config", dict)
    monkeypatch.setattr(ntfy, "send_notification", fake_send)
    ntfy.ntfy_process(q, stop)
    assert q.get_nowait() == {"title": "x"}
