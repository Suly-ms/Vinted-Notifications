"""HTTP client for Vinted.

Since September 2026 catalogue search lives on ``https://api.vinted.<tld>/svc-catalogue/items``. Calls need an
anonymous session bootstrapped from the website: the ``access_token_web`` cookie and an anonymous id
(``X-Anon-Id`` response header, or the ``anon_id`` cookie).
"""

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

# Value of the "Locale" header per Vinted top-level domain.
_LOCALES = {
    "fr": "fr-FR",
    "de": "de-DE",
    "at": "de-AT",
    "be": "fr-BE",
    "lu": "fr-LU",
    "nl": "nl-NL",
    "it": "it-IT",
    "es": "es-ES",
    "pt": "pt-PT",
    "pl": "pl-PL",
    "cz": "cs-CZ",
    "sk": "sk-SK",
    "lt": "lt-LT",
    "lv": "lv-LV",
    "ee": "et-EE",
    "se": "sv-SE",
    "dk": "da-DK",
    "fi": "fi-FI",
    "ro": "ro-RO",
    "hu": "hu-HU",
    "hr": "hr-HR",
    "si": "sl-SI",
    "gr": "el-GR",
    "ie": "en-IE",
    "co.uk": "en-GB",
    "com": "en-US",
}


class VintedSessionError(Exception):
    """The anonymous session could not be obtained (blocked, anti-bot page, network error)."""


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


def bare_domain(site_host):
    """'www.vinted.co.uk' -> 'vinted.co.uk'."""
    host = site_host.lower()
    return host.removeprefix("www.")


def api_hosts(site_host):
    """Candidate API hosts for a Vinted site, most likely first.

    vinted.com keeps the "www." in its API host according to field reports; the plain form is kept as fallback.
    """
    domain = bare_domain(site_host)
    if domain == "vinted.com":
        return ["api.www.vinted.com", "api.vinted.com"]
    return [f"api.{domain}"]


def locale_for(site_host):
    tld = bare_domain(site_host).removeprefix("vinted.")
    return _LOCALES.get(tld, "en-US")


class _Session:
    """Anonymous credentials for one Vinted site."""

    def __init__(self, token, anon_id):
        self.token = token
        self.anon_id = anon_id


class Requester:
    """Vinted HTTP client: session bootstrap, headers, proxies, retries."""

    MAX_RETRIES = 3

    def __init__(self, debug=False):
        self.debug = debug
        self.session = requests.Session()
        self.locale = "www.vinted.fr"
        self.VINTED_AUTH_URL = f"https://{self.locale}/"
        self.user_agent = None
        self.default_headers = {}
        self._sessions = {}  # site host -> _Session
        self._api_host = {}  # site host -> API host known to work

    # -- configuration ---------------------------------------------------

    def _load_settings(self):
        user_agents, self.default_headers = _load_header_settings()
        self.user_agent = (
            random.choice(user_agents) if user_agents else DEFAULT_USER_AGENT
        )

    def set_locale(self, locale):
        """Target a Vinted site, e.g. 'www.vinted.de'."""
        self.locale = locale
        self.VINTED_AUTH_URL = f"https://{locale}/"
        if self.user_agent is None:
            self._load_settings()

    def _base_headers(self):
        if self.user_agent is None:
            self._load_settings()
        return {"User-Agent": self.user_agent, **self.default_headers}

    def _api_headers(self, site_host, session):
        site = f"https://{site_host}"
        headers = {
            **self._base_headers(),
            "Accept": "application/json, text/plain, */*",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Origin": site,
            "Referer": f"{site}/",
            "Locale": locale_for(site_host),
            "Platform": "web",
            "X-Next-App": "marketplace-web",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-site",
            # Explicit Cookie header: the session cookie is set on the website host, not on the API host.
            "Cookie": f"access_token_web={session.token}",
        }
        if session.anon_id:
            headers["X-Anon-Id"] = session.anon_id
        return headers

    def _new_http_session(self):
        self.session.close()
        self.session = requests.Session()

    # -- anonymous session -------------------------------------------------

    def bootstrap(self, site_host):
        """Visit the website to obtain ``access_token_web`` and the anonymous id."""
        proxies.configure_proxy(self.session)
        self.session.cookies.clear()
        try:
            response = self.session.get(
                f"https://{site_host}/",
                headers={
                    **self._base_headers(),
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                },
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException as e:
            raise VintedSessionError(f"Cannot reach {site_host}: {e!r}") from e

        token = self.session.cookies.get("access_token_web")
        anon_id = response.headers.get("X-Anon-Id") or self.session.cookies.get(
            "anon_id"
        )
        if not token:
            raise VintedSessionError(
                f"No access_token_web cookie from {site_host} (HTTP {response.status_code}); "
                "the IP may be blocked by Vinted's anti-bot protection"
            )
        self._sessions[site_host] = _Session(token, anon_id)
        logger.debug(f"Vinted session ready for {site_host}")
        return self._sessions[site_host]

    def reset_sessions(self):
        """Start over with a new HTTP session and new anonymous credentials.

        Vinted serves frozen search results to a long-lived session (same connection and cookies).
        """
        self._sessions.clear()
        self._new_http_session()

    def _session_for(self, site_host):
        return self._sessions.get(site_host) or self.bootstrap(site_host)

    # -- requests ----------------------------------------------------------

    def api_get(self, site_host, path, params=None):
        """GET an API path (e.g. '/svc-catalogue/items') for a site.

        Refreshes the session once on 401/403, and tries the alternate API host on 404. Returns the last response.
        """
        hosts = api_hosts(site_host)
        known = self._api_host.get(site_host)
        if known in hosts:
            hosts = [known] + [h for h in hosts if h != known]

        response = None
        for attempt in range(2):
            session = self._session_for(site_host)
            proxies.configure_proxy(self.session)
            for host in hosts:
                response = self.session.get(
                    f"https://{host}{path}",
                    params=params,
                    headers=self._api_headers(site_host, session),
                    timeout=REQUEST_TIMEOUT,
                )
                if response.status_code != 404:
                    break
            if response.status_code == 200:
                self._api_host[site_host] = host
                return response
            if response.status_code in (401, 403) and attempt == 0:
                logger.info(
                    f"Vinted API answered {response.status_code}, refreshing the session"
                )
                self._sessions.pop(site_host, None)
                self._new_http_session()
                continue
            break
        if response.status_code >= 400:
            logger.warning(
                f"Vinted API {path} answered HTTP {response.status_code}: {response.text[:120]!r}"
            )
        return response

    def get(self, url, params=None):
        """GET a website URL with the current site's cookies, refreshing the session on 401/403."""
        proxies.configure_proxy(self.session)
        response = None
        for attempt in range(self.MAX_RETRIES):
            response = self.session.get(
                url,
                params=params,
                headers={
                    **self._base_headers(),
                    "Accept": "application/json, text/plain, */*",
                },
                timeout=REQUEST_TIMEOUT,
            )
            if response.status_code in (401, 403) and attempt < self.MAX_RETRIES - 1:
                self.set_cookies()
                continue
            return response
        return response

    def post(self, url, params=None):
        proxies.configure_proxy(self.session)
        response = self.session.post(url, params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        return response

    def set_cookies(self):
        """Refresh the website session for the current locale."""
        try:
            self.bootstrap(self.locale)
        except VintedSessionError as e:
            logger.warning(f"Error fetching Vinted cookies: {e}")

    def update_cookies(self, cookies: dict):
        self.session.cookies.update(cookies)

    # Aliases for backward compatibility
    setLocale = set_locale
    setCookies = set_cookies


__all__ = [
    "HTTPError",
    "Requester",
    "VintedSessionError",
    "api_hosts",
    "locale_for",
    "requester",
]

# One instance per process. Settings are loaded lazily on the first request.
requester = Requester()
