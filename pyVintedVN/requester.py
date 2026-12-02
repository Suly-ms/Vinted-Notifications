import json
import random

import requests
from requests.exceptions import HTTPError

import proxies
from logger import get_logger

logger = get_logger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
)
# (connect, read) timeouts in seconds for every request to Vinted.
REQUEST_TIMEOUT = (5, 20)


def _load_header_settings():
    """Read user agents and default headers from the database, falling back to safe defaults."""
    try:
        import db

        user_agents = json.loads(db.get_parameter("user_agents") or "[]")
        default_headers = json.loads(db.get_parameter("default_headers") or "{}")
    except Exception as e:
        logger.warning(f"Could not load HTTP header settings, using defaults: {e}")
        return [], {}
    if not isinstance(user_agents, list):
        user_agents = []
    if not isinstance(default_headers, dict):
        default_headers = {}
    return [ua for ua in user_agents if isinstance(ua, str)], {
        str(k): str(v) for k, v in default_headers.items()
    }


class Requester:
    """HTTP client for Vinted: session headers, cookies, proxies and retry logic."""

    MAX_RETRIES = 3

    def __init__(self, debug=False):
        self.debug = debug
        self.session = requests.Session()
        self.locale = "www.vinted.fr"
        self.VINTED_AUTH_URL = f"https://{self.locale}/"
        self.HEADER = {}

    def _build_headers(self, locale):
        user_agents, default_headers = _load_header_settings()
        return {
            "User-Agent": (
                random.choice(user_agents) if user_agents else DEFAULT_USER_AGENT
            ),
            **default_headers,
            "Host": locale,
        }

    def set_locale(self, locale):
        """Target a Vinted domain (e.g. 'www.vinted.de') and refresh the headers."""
        self.locale = locale
        self.VINTED_AUTH_URL = f"https://{locale}/"
        self.HEADER = self._build_headers(locale)
        self.session.headers.update(self.HEADER)
        if self.debug:
            logger.debug(f"Locale set to {locale}")

    def _new_session(self):
        self.session.close()
        self.session = requests.Session()
        self.session.headers.update(self.HEADER or self._build_headers(self.locale))
        proxies.configure_proxy(self.session)

    def get(self, url, params=None):
        """GET with cookie refresh on 401/404 and one full session reset on persistent 401/403."""
        if not self.HEADER:
            self.set_locale(self.locale)
        proxies.configure_proxy(self.session)

        tried = 0
        session_reset = False
        while True:
            tried += 1
            response = self.session.get(url, params=params, timeout=REQUEST_TIMEOUT)
            if response.status_code == 200:
                return response
            if response.status_code in (401, 403, 404) and tried < self.MAX_RETRIES:
                logger.debug(f"Cookies invalid, retrying {tried}/{self.MAX_RETRIES}")
                self.set_cookies()
                continue
            if response.status_code in (401, 403) and not session_reset:
                logger.warning(
                    f"Received {response.status_code} from {response.url.split('?')[0]}; resetting session. "
                    f"Body starts with: {response.text[:200]!r}"
                )
                session_reset = True
                tried = 0
                self._new_session()
                continue
            return response

    def post(self, url, params=None):
        proxies.configure_proxy(self.session)
        response = self.session.post(url, params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        return response

    def set_cookies(self):
        """Clear session cookies and fetch fresh ones from the Vinted home page."""
        self.session.cookies.clear_session_cookies()
        try:
            self.session.head(self.VINTED_AUTH_URL, timeout=REQUEST_TIMEOUT)
        except requests.RequestException as e:
            logger.warning(f"Error fetching Vinted cookies: {e}")

    def update_cookies(self, cookies: dict):
        self.session.cookies.update(cookies)

    # Aliases for backward compatibility
    setLocale = set_locale
    setCookies = set_cookies


__all__ = ["HTTPError", "Requester", "requester"]

# One instance per process. Headers are loaded lazily on the first request.
requester = Requester()
