---
name: add-source
description: Add a new marketplace source (e.g. Leboncoin, Wallapop, Etsy) that searches can run on, next to Vinted and eBay. Use for requests like "search on X too" or "add X as a source".
---

# Add a marketplace source

Follow the "Adding a source" section of `AGENTS.md`. Model the code on `sources/ebay.py` (official API, credentials)
or `sources/vinted.py` (wraps a client). Checklist:

1. **Check access first.** Prefer an official, documented API. If the site has none, tell the user: scraping a
   private API breaks often and may violate the site's terms. Do not probe undocumented endpoints without the
   user's explicit go-ahead.
2. `sources/<name>.py`: `Source` subclass with a stable `name`, `label`, `search()`. Listings expose the
   attributes listed in `sources/base.py`. Every HTTP call has `timeout=`. Links: https and the source's own
   domains only (see `ebay._safe_url`).
3. Map the generic search fields (`search_text`, `price_from`, `price_to`, `currency`, `status_ids`) to the
   source's parameters. Compute `total_price` as what the buyer pays that the max price should cover.
4. Credentials: per account, in `db.USER_SETTING_DEFAULTS`, a card in `frontend/src/views/SettingsView.vue`, secret
   never sent back (`has_*` flag in `_settings_json`), a test endpoint and button. Quotas: `min_interval_parameter`.
5. Register in `sources/__init__.py`. Source-specific form fields go in `frontend/src/components/QueryBuilder.vue`
   (+ `QueryForm` in `src/lib/types.ts`, `_form_model` in `web_ui.py`) and `parse_options()`.
6. Tests with mocked HTTP in `tests/test_sources.py`; docs in README.md and DESIGN.md (Sources table).
7. Run the `test` skill, then the `run-stack` skill.
