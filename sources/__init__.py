"""Marketplace sources a search can run on.

To add a source: subclass ``sources.base.Source`` in a new module, return listings with the attributes listed in
``sources/base.py``, and register an instance in ``SOURCES`` below. The search form, scraper, filters, storage and
notifications pick it up from this registry. See AGENTS.md ("Adding a source").
"""

from .base import Source, SourceError
from .ebay import EbaySource
from .vinted import VintedSource

SOURCES = {source.name: source for source in (VintedSource(), EbaySource())}
DEFAULT_SOURCES = ["vinted"]

__all__ = ["DEFAULT_SOURCES", "SOURCES", "Source", "SourceError", "get", "label"]


def get(name):
    return SOURCES.get(name)


def label(name):
    source = SOURCES.get(name)
    return source.label if source else (name or "").capitalize()
