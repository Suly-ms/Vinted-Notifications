---
name: debug-scraper
description: Diagnose why a search finds nothing, misses listings, or why scraping fails (HTTP 401/403/404/429, empty results, stale results). Use when the user says a query "finds nothing" or "doesn't work", or when logs show Vinted errors.
---

# Debug the Vinted scraper

The Vinted API is private and undocumented. Read `pyVintedVN/requester.py`, `pyVintedVN/items.py` and `core.clear_item_queue` first.

## How it works (since Sept 2026)

- Search endpoint: `https://api.vinted.<tld>/svc-catalogue/items` (`Urls.VINTED_SEARCH_PATH`).
- Anonymous session bootstrapped from the website home page: `access_token_web` cookie + `X-Anon-Id`. Refreshed on 401/403.
- Filters are `attribute_ids[brand|catalog|size|color|material|status|video_game_platform]`; `country_ids`, `price_from`, `price_to`, `currency` stay plain. `per_page` up to 96.
- Results are frozen per long-lived session, so `requester.reset_sessions()` runs every cycle.
- No timestamps in the payload. New listings are detected with `seen_items`. The first scrape of a query stores current matches with `notified=false` and sends nothing.

## Triage, in order

1. **Logs** (`run-stack` skill): HTTP status codes, `first scrape, X of Y listings`, exceptions.
2. **Y = 0** (Vinted returned nothing): keywords too narrow, price range too low, or wrong filter mapping. Compare the query URL (`queries.query`) with the same search on the Vinted website.
3. **Y > 0 but X = 0** (local filters reject everything): check, in `_QueryFilters.accepts` order:
   total price (price + `service_fee`) above `price_to`; `required_words` missing from titles; global banwords; `excluded_words`; seller country / allowlist.
4. **401/403 loop**: the session bootstrap changed (cookie or header name). Inspect `Requester.bootstrap`.
5. **404**: the endpoint path or host moved (check `api_hosts`, especially `vinted.com`).
6. **429**: too many requests. Raise `query_refresh_delay` or add proxies (`proxies.py`).
7. **Old items after editing a query**: `update_query_in_db` must have cleared items and `seen_items` (`search_changed`).

## Limits

- Do not probe undocumented Vinted endpoints beyond what the app already calls. Use public research or the user's browser network tab instead.
- Never send the user's cookies, tokens or web UI password to an external service.
- Every HTTP call needs `timeout=`.

Add a regression test in `tests/test_vinted_client.py` (mock responses) for any parser or requester fix.
