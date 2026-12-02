from datetime import UTC, datetime


class Item:
    """A single Vinted listing parsed from the catalog API.

    Raises ``ValueError`` if the payload lacks the fields needed to notify about it (id, title, price,
    photo timestamp).
    """

    def __init__(self, data):
        try:
            self.raw_data = data
            self.id = data["id"]
            self.title = data["title"] or ""
            self.brand_title = data.get("brand_title") or ""
            self.size_title = data.get("size_title")
            self.currency = data["price"]["currency_code"]
            self.price = data["price"]["amount"]
            self.url = data["url"]
            photo = data.get("photo") or {}
            self.photo = photo.get("url")
            # The catalog API exposes no creation date; the main photo's upload time is the best proxy.
            self.raw_timestamp = int(photo["high_resolution"]["timestamp"])
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"Unusable item payload ({e!r})") from e
        self.created_at_ts = datetime.fromtimestamp(self.raw_timestamp, tz=UTC)
        self.buy_url = (
            self.url.split("items")[0]
            + "transaction/buy/new?source_screen=item&transaction%5Bitem_id%5D="
            + str(self.id)
        )

    def __eq__(self, other):
        return isinstance(other, Item) and self.id == other.id

    def __hash__(self):
        return hash(("id", self.id))

    def is_new_item(self, minutes=20):
        """True if the item was listed less than ``minutes`` ago."""
        delta = datetime.now(UTC) - self.created_at_ts
        return delta.total_seconds() < minutes * 60

    # Alias for backward compatibility
    isNewItem = is_new_item
