from datetime import UTC, datetime


def _photo_url(photo):
    if not isinstance(photo, dict):
        return None
    if photo.get("url"):
        return photo["url"]
    if photo.get("full_size_url"):
        return photo["full_size_url"]
    for thumb in photo.get("thumbnails") or []:
        if isinstance(thumb, dict) and thumb.get("url"):
            return thumb["url"]
    return None


class Item:
    """A single Vinted listing parsed from the catalogue search API (a listing as described in sources/base.py).

    Raises ``ValueError`` if the payload lacks the fields needed to notify about it (id, title, price).

    Since September 2026 the catalogue no longer exposes photo timestamps, so ``raw_timestamp`` is usually
    ``None``; newness is then decided by comparing listing ids, which Vinted allocates in increasing order.
    """

    source = "vinted"
    # Shipping is chosen at checkout and not counted; the seller's country needs one extra call (core).
    shipping = None
    seller_country = None

    def __init__(self, data, site_host="www.vinted.fr"):
        try:
            self.raw_data = data
            self.id = int(data["id"])
            item_box = data.get("item_box") or {}
            self.title = data.get("title") or item_box.get("accessibility_label") or ""
            if not self.title:
                raise ValueError("missing title")
            price = data["price"]
            self.price = price["amount"]
            self.currency = price["currency_code"]
            # Buyer protection fee and price + fee, as charged at checkout (shipping excluded).
            self.service_fee = (data.get("service_fee") or {}).get("amount")
            self.total_price = (data.get("total_item_price") or {}).get("amount")
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"Unusable item payload ({e!r})") from e

        first_line = item_box.get("first_line")
        self.brand_title = data.get("brand_title") or (
            first_line if first_line and first_line != self.title else ""
        )
        second_line = item_box.get("second_line") or ""
        self.size_title = data.get("size_title") or (
            second_line.split(" · ")[0] if " · " in second_line else None
        )

        url = data.get("url") or f"/items/{self.id}"
        self.url = url if url.startswith("http") else f"https://{site_host}{url}"
        self.photo = _photo_url(data.get("photo"))
        self.is_promoted = "promoted" in str(data.get("content_source") or "")

        timestamp = ((data.get("photo") or {}).get("high_resolution") or {}).get(
            "timestamp"
        )
        self.raw_timestamp = int(timestamp) if timestamp else None
        self.created_at_ts = (
            datetime.fromtimestamp(self.raw_timestamp, tz=UTC)
            if self.raw_timestamp
            else None
        )
        self.buy_url = (
            f"https://{site_host}/transaction/buy/new?source_screen=item"
            f"&transaction%5Bitem_id%5D={self.id}"
        )

    @property
    def seller_id(self):
        user = self.raw_data.get("user") or {}
        return user.get("id")

    def __eq__(self, other):
        return isinstance(other, Item) and self.id == other.id

    def __hash__(self):
        return hash(("id", self.id))

    def is_new_item(self, minutes=20):
        """True if listed less than ``minutes`` ago. Always True when the API gives no timestamp."""
        if self.created_at_ts is None:
            return True
        delta = datetime.now(UTC) - self.created_at_ts
        return delta.total_seconds() < minutes * 60

    # Alias for backward compatibility
    isNewItem = is_new_item
