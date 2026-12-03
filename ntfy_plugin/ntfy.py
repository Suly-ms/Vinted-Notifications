"""ntfy notification sender (https://ntfy.sh, or a self-hosted server).

Messages are published as JSON to the server root, so titles with emoji or non-Latin characters need no header
encoding. Each notification is retried with exponential backoff on network errors, HTTP 429 and 5xx.
"""

import ipaddress
import queue as queue_module
import socket
import time
from urllib.parse import urlparse

import requests

import db
from logger import get_logger

logger = get_logger(__name__)

REQUEST_TIMEOUT = (5, 15)
MAX_ATTEMPTS = 6
MAX_BACKOFF_SECONDS = 60
CONFIG_TTL_SECONDS = 10


class NtfyError(Exception):
    """Permanent failure: retrying will not help (bad topic, bad token, invalid payload)."""


class NtfyInterrupted(Exception):
    """The process is stopping while a message is waiting for a retry."""


def _wait(delay, stop_event):
    """Sleep ``delay`` seconds; return True if ``stop_event`` was set meanwhile."""
    if stop_event is None:
        time.sleep(delay)
        return False
    return stop_event.wait(delay)


def validate_server_url(url):
    """Return an error message, or None if ``url`` is a usable ntfy server base URL."""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return "The ntfy server URL must start with http:// or https://."
    if parsed.query or parsed.fragment:
        return "The ntfy server URL must not contain a query string or fragment."
    return None


def check_destination(url, allow_private):
    """Return an error if ``url``'s host resolves to a non-public address and ``allow_private`` is False.

    Accounts choose their own ntfy server: without this check, a regular account could make the server send
    requests to internal services (the database, cloud metadata endpoints, the LAN). Admins may use a server on
    the local network. Checked again before every send, so a DNS change after saving is caught too.
    """
    if allow_private:
        return None
    host = urlparse(url or "").hostname
    if not host:
        return "Invalid ntfy server URL."
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return f"Cannot resolve the ntfy server {host!r}."
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if not address.is_global:
            return (
                "This ntfy server is on a private or local network: only admins may use one. "
                "Use a public server such as https://ntfy.sh."
            )
    return None


def validate_topic(topic):
    if not topic or len(topic) > 64:
        return "The ntfy topic must be 1 to 64 characters long."
    if not all(c.isascii() and (c.isalnum() or c in "-_") for c in topic):
        return "The ntfy topic may only contain letters, digits, '-' and '_'."
    return None


def build_payload(notification, topic, priority=3):
    """Translate a core notification dict into an ntfy JSON publish body."""
    payload = {
        "topic": topic,
        "title": (notification.get("title") or "New listing")[:250],
        "message": notification.get("message") or "",
        "priority": int(priority),
        "tags": ["shopping_bags"],
    }
    url = notification.get("url")
    if url:
        payload["click"] = url
        payload["actions"] = [
            {
                "action": "view",
                "label": f"Open {notification.get('source_label') or 'listing'}",
                "url": url,
                "clear": True,
            }
        ]
    photo_url = notification.get("photo_url")
    if photo_url:
        payload["attach"] = photo_url
        payload["filename"] = "photo.jpg"
    return payload


def send(session, server_url, token, payload, stop_event=None):
    """Publish one message, retrying transient failures.

    Raises NtfyError on permanent failure, NtfyInterrupted if ``stop_event`` is set while waiting to retry.
    """
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    delay = 2
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = session.post(
                server_url.rstrip("/") + "/",
                json=payload,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
                # A redirect could lead to an address check_destination() would refuse.
                allow_redirects=False,
            )
        except requests.RequestException as e:
            reason = e.__class__.__name__
        else:
            if response.ok:
                return
            if response.status_code != 429 and response.status_code < 500:
                # The response body is not echoed: the server URL is user-chosen.
                raise NtfyError(
                    f"ntfy rejected the message (HTTP {response.status_code})."
                )
            reason = f"HTTP {response.status_code}"
            retry_after = response.headers.get("Retry-After", "")
            if retry_after.isdigit():
                delay = int(retry_after)
        if attempt == MAX_ATTEMPTS:
            break
        logger.warning(
            f"ntfy send failed ({reason}), retry {attempt}/{MAX_ATTEMPTS - 1} in {delay}s"
        )
        if _wait(delay, stop_event):
            raise NtfyInterrupted()
        delay = min(delay * 2, MAX_BACKOFF_SECONDS)
    raise NtfyError(f"ntfy unreachable after {MAX_ATTEMPTS} attempts")


def load_config(user_id):
    """ntfy settings of one account."""
    settings = db.get_user_settings(user_id)
    user = db.get_user(user_id)
    try:
        priority = min(5, max(1, int(settings.get("ntfy_priority") or 3)))
    except ValueError:
        priority = 3
    return {
        "enabled": settings.get("notifications_enabled") == "True",
        "server_url": settings.get("ntfy_url") or "https://ntfy.sh",
        "topic": settings.get("ntfy_topic") or "",
        "token": settings.get("ntfy_token") or "",
        "priority": priority,
        "allow_private": bool(user and user[3]),
    }


def send_notification(notification, config=None, session=None, stop_event=None):
    """Send one notification with its account's configuration. Raises NtfyError on failure."""
    config = config or load_config(notification["user_id"])
    error = (
        validate_server_url(config["server_url"])
        or validate_topic(config["topic"])
        or check_destination(config["server_url"], config.get("allow_private", False))
    )
    if error:
        raise NtfyError(error)
    send(
        session or requests.Session(),
        config["server_url"],
        config["token"],
        build_payload(notification, config["topic"], config["priority"]),
        stop_event,
    )


def ntfy_process(queue, stop_event=None):
    """Process entry point: forward notifications from ``queue`` to ntfy until ``stop_event`` is set.

    Never returns while blocked on the queue. A message interrupted during a retry wait is put back in the queue.
    """
    logger.info("ntfy process started")
    session = requests.Session()
    # {user_id: (config, loaded_at)}: settings are re-read every CONFIG_TTL_SECONDS.
    configs = {}
    try:
        while stop_event is None or not stop_event.is_set():
            try:
                notification = queue.get(timeout=1)
            except queue_module.Empty:
                continue
            try:
                user_id = notification.get("user_id")
                cached = configs.get(user_id)
                if cached is None or time.monotonic() - cached[1] > CONFIG_TTL_SECONDS:
                    cached = (load_config(user_id), time.monotonic())
                    configs[user_id] = cached
                config = cached[0]
                if not config["enabled"]:
                    continue
                send_notification(notification, config, session, stop_event)
            except NtfyInterrupted:
                try:
                    queue.put_nowait(notification)
                except queue_module.Full:
                    logger.error("Stopping: pending notification dropped (queue full)")
                break
            except NtfyError as e:
                logger.error(f"Notification dropped: {e}")
            except Exception:
                logger.exception("Unexpected error sending notification")
    except KeyboardInterrupt:
        pass
    logger.info("ntfy process stopped")
