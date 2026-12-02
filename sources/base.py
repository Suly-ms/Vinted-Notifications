"""Interface every marketplace source implements.

A *search* is defined once (keywords, price range, conditions, title words, seller countries) and run on each
source the user ticked. A source turns that definition into its own API request and returns *listings*.

Listings are duck-typed objects with these attributes (``pyVintedVN.items.item.Item`` and
``sources.ebay.EbayListing`` both provide them):

=================  ===================================================================================
``source``         Source name (``"vinted"``, ``"ebay"``).
``id``             Listing id, unique within its source (int or str; stored as text).
``title``          Listing title.
``price``          Item price (str/Decimal-compatible) and ``currency`` (ISO code).
``service_fee``    Buyer protection fee, or None.
``shipping``       Shipping cost to the buyer, or None when unknown or not counted.
``total_price``    What the buyer pays that the search's max price applies to, or None.
``brand_title``    Brand, or empty. ``size_title``: size, or None.
``url``            https link to the listing. ``photo``: image URL, or None.
``raw_timestamp``  Listing creation time (epoch seconds), or None.
``seller_id``      Source-specific seller id, or None.
``seller_country`` ISO country of the seller when the source returns it, else None.
=================  ===================================================================================
"""


class SourceError(Exception):
    """A source cannot run (missing credentials, API refused the request...)."""


class Source:
    """Base class. Subclasses set ``name`` and ``label`` and implement :meth:`search`."""

    #: Short identifier stored in ``queries.sources``. Never change it once released.
    name = ""
    #: Human name shown in the web UI and notifications.
    label = ""
    #: Personal setting (``user_settings``) holding the minimum number of seconds between two searches of the same
    #: query on this source (API quotas), or None to search every cycle.
    min_interval_setting = None

    def setup_error(self, settings):
        """Return why this source cannot run for an account (e.g. missing credentials), or None if it can.

        ``settings`` is the account's personal settings (``db.get_user_settings``).
        """

    def begin_cycle(self, refresh_delay):
        """Called once per scrape cycle, before any search. ``refresh_delay`` is in seconds."""

    def validate(self, fields, options):
        """Return a list of error messages for a search definition this source cannot run."""
        return []

    def default_options(self, fields):
        """Source-specific options for a new search (stored in ``queries.source_options[name]``)."""
        return {}

    def parse_options(self, form, fields, errors):
        """Read this source's options from the search form. Append problems to ``errors``."""
        return {}

    def describe(self, fields, options):
        """Short label of where the search runs, e.g. ``vinted.fr``."""
        return self.label

    def search(self, query_url, fields, options, limit, settings):
        """Return up to ``limit`` listings, newest first, using the account's ``settings`` (credentials).

        Raise on failure (the caller logs it).
        """
        raise NotImplementedError
