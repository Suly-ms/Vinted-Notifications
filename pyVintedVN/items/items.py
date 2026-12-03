import time as _time
from urllib.parse import parse_qsl, urlparse

from logger import get_logger
from pyVintedVN.items.item import Item
from pyVintedVN.requester import requester
from pyVintedVN.settings import Urls

logger = get_logger(__name__)

# Website URL parameter -> catalogue API parameter. Multi-valued parameters are joined with commas.
# Since September 2026 most filters are "attribute_ids[<name>]"; country and city kept their names.
_LIST_PARAMS = {
    "video_game_platform_ids[]": "attribute_ids[video_game_platform]",
    "catalog[]": "attribute_ids[catalog]",
    "color_ids[]": "attribute_ids[color]",
    "brand_ids[]": "attribute_ids[brand]",
    "size_ids[]": "attribute_ids[size]",
    "material_ids[]": "attribute_ids[material]",
    "status_ids[]": "attribute_ids[status]",
    "country_ids[]": "country_ids",
    "city_ids[]": "city_ids",
}
_SCALAR_PARAMS = ("currency", "price_to", "price_from", "order")


class Items:
    """Search Vinted listings from a website catalog URL."""

    def search(
        self,
        url: str,
        nbr_items: int = 20,
        page: int = 1,
        time: int | None = None,
        json: bool = False,
        include_promoted: bool = False,
    ) -> list[Item]:
        """Return the listings for a Vinted search URL, without promoted listings by default.

        Malformed listings are skipped. Raises ``requests.HTTPError`` if the API call fails, and
        ``VintedSessionError`` if no anonymous session can be obtained.
        """
        site_host = urlparse(url).netloc
        requester.set_locale(site_host)
        params = self.parse_url(url, nbr_items, page, time)

        response = requester.api_get(site_host, Urls.VINTED_SEARCH_PATH, params)
        response.raise_for_status()
        raw_items = response.json().get("items", [])
        if json:
            return raw_items

        items = []
        for raw in raw_items:
            try:
                item = Item(raw, site_host)
            except ValueError as e:
                logger.debug(f"Skipping item: {e}")
                continue
            if item.is_promoted and not include_promoted:
                continue
            items.append(item)
        return items

    def parse_url(
        self, url: str, nbr_items: int = 20, page: int = 1, time: int | None = None
    ) -> dict:
        """Translate a Vinted website search URL into catalogue API parameters.

        Empty values are dropped: the API answers 400 to blank ``price_from``/``price_to``/``time``.
        """
        queries = parse_qsl(urlparse(url).query)

        params = {
            "search_text": " ".join(v for k, v in queries if k == "search_text"),
        }
        for url_key, api_key in _LIST_PARAMS.items():
            params[api_key] = ",".join(v for k, v in queries if k == url_key)
        if any(k == "disposal[]" for k, _ in queries):
            params["is_for_swap"] = "1"
        for key in _SCALAR_PARAMS:
            params[key] = ",".join(v for k, v in queries if k == key)
        params["page"] = page
        params["per_page"] = nbr_items
        # Like the website, send the current time: it identifies a fresh search snapshot.
        params["time"] = time if time is not None else int(_time.time())
        return {k: v for k, v in params.items() if v not in ("", None)}

    # Alias for backward compatibility
    parseUrl = parse_url
