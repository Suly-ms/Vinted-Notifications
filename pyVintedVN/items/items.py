from urllib.parse import parse_qsl, urlparse

from logger import get_logger
from pyVintedVN.items.item import Item
from pyVintedVN.requester import requester
from pyVintedVN.settings import Urls

logger = get_logger(__name__)

# URL parameter name -> API parameter name. Multi-valued parameters are joined with commas.
_LIST_PARAMS = {
    "video_game_platform_ids[]": "video_game_platform_ids",
    "catalog[]": "catalog_ids",
    "color_ids[]": "color_ids",
    "brand_ids[]": "brand_ids",
    "size_ids[]": "size_ids",
    "material_ids[]": "material_ids",
    "status_ids[]": "status_ids",
    "country_ids[]": "country_ids",
    "city_ids[]": "city_ids",
}
_SCALAR_PARAMS = ("currency", "price_to", "price_from", "order")


class Items:
    """Search Vinted listings from a catalog URL."""

    def search(
        self,
        url: str,
        nbr_items: int = 20,
        page: int = 1,
        time: int | None = None,
        json: bool = False,
    ) -> list[Item]:
        """Return the listings for a Vinted search URL. Malformed listings are skipped.

        Raises ``requests.HTTPError`` if the API call fails.
        """
        locale = urlparse(url).netloc
        requester.set_locale(locale)
        params = self.parse_url(url, nbr_items, page, time)
        api_url = (
            f"https://{locale}{Urls.VINTED_API_URL}/{Urls.VINTED_PRODUCTS_ENDPOINT}"
        )

        response = requester.get(url=api_url, params=params)
        response.raise_for_status()
        raw_items = response.json().get("items", [])
        if json:
            return raw_items

        items = []
        for raw in raw_items:
            try:
                items.append(Item(raw))
            except ValueError as e:
                logger.debug(f"Skipping item: {e}")
        return items

    def parse_url(
        self, url: str, nbr_items: int = 20, page: int = 1, time: int | None = None
    ) -> dict:
        """Translate a Vinted web search URL into catalog API parameters."""
        queries = parse_qsl(urlparse(url).query)

        params = {
            "search_text": "+".join(v for k, v in queries if k == "search_text"),
        }
        for url_key, api_key in _LIST_PARAMS.items():
            params[api_key] = ",".join(v for k, v in queries if k == url_key)
        params["is_for_swap"] = ",".join("1" for k, _ in queries if k == "disposal[]")
        for key in _SCALAR_PARAMS:
            params[key] = ",".join(v for k, v in queries if k == key)
        params["page"] = page
        params["per_page"] = nbr_items
        params["time"] = time
        return params

    # Alias for backward compatibility
    parseUrl = parse_url
