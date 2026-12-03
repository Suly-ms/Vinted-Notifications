"""Vinted source: runs the stored catalog URL through the vendored ``pyVintedVN`` client."""

import math

from pyVintedVN import Vinted, requester

from .base import Source

# Default "is new" window in minutes; widened automatically for long refresh delays.
MIN_NEW_ITEM_WINDOW_MINUTES = 20


def new_item_window_minutes(refresh_delay_seconds):
    """Items older than this are ignored. Always at least two refresh cycles wide."""
    return max(
        MIN_NEW_ITEM_WINDOW_MINUTES, math.ceil(2 * refresh_delay_seconds / 60) + 1
    )


class VintedSource(Source):
    name = "vinted"
    label = "Vinted"

    def __init__(self):
        self._window = MIN_NEW_ITEM_WINDOW_MINUTES

    def begin_cycle(self, refresh_delay):
        self._window = new_item_window_minutes(refresh_delay)
        # A new anonymous session per cycle: an old one keeps receiving the same frozen search results.
        requester.reset_sessions()

    def validate(self, fields, options):
        if not fields.get("search_text") and not fields.get("brands"):
            return ["Vinted: enter keywords or choose at least one brand."]
        return []

    def describe(self, fields, options):
        return f"vinted.{fields['domain']}"

    def search(self, query_url, fields, options, limit, settings=None):
        listings = Vinted().items.search(query_url, nbr_items=limit)
        # Only filters when the API still provides a timestamp; otherwise seen_items decides.
        return [item for item in listings if item.is_new_item(minutes=self._window)]
