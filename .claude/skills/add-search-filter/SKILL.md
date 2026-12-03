---
name: add-search-filter
description: Add a new per-search filter or option to the web UI search builder (form field, storage, filtering, summary, tests). Use for requests like "add a filter for X to my searches" or "let me choose Y per query".
---

# Add a per-search filter

Users never paste Vinted URLs. Every search is built in the web UI by `search_builder.py`. A filter is either:

- **URL filter**: Vinted applies it (a catalog URL parameter, such as `price_to` or `status_ids[]`). Stored in `queries.query`.
- **Local filter**: the app applies it after scraping (such as `required_words`, `excluded_words`, `seller_countries`). Stored in its own `queries` column.

Prefer a URL filter when Vinted supports the parameter. It reduces results before they reach the app.

Searches run on several sources (`sources/`: Vinted, eBay). A URL filter must also be translated by every other
source that can express it (eBay: `EbaySource.build_params`), or be documented as source-specific (like brands).
A local filter applies to every source automatically. A source-only option belongs in that source's
`parse_options`/`default_options` (stored in `queries.source_options`), not in a new column.

## Checklist (local filter; follow the same order for a URL filter, skipping 1–2)

1. **Migration**: new `queries` column (use the `new-migration` skill).
2. **`db.py`**: add the column to `add_query_to_db`, `update_query_in_db` (include it in `search_changed`, so stale items and `seen_items` are cleared), and add a `get_<name>(query_id=None)` getter.
3. **`search_builder.py`**: parse and validate it in `parse_form` (bounded lengths, deduplicated, errors appended to `errors`), carry it through `parse_url`, `describe` (short summary text), `form_values` and `empty_form_values`.
   For a URL filter: emit it in `build_url` and read it back in `parse_url`. Keep `core.normalize_query` passing.
4. **`core.py`**: pass it through `process_query` / `process_update_query`. Load it in `_QueryFilters.__init__` and test it in `_QueryFilters.accepts`. Compare titles with `normalize_text` (case and accents ignored).
5. **`web_ui_plugin/web_ui.py`**: pass the field from `fields` in `api_add_query` / `api_update_query` (`_search_args`), and add it to `_form_model` so the edit form gets it back. A JSON list becomes a repeated form key, `true` becomes `"on"` (`_as_form`).
6. **Front**: add the field to `QueryForm` in `frontend/src/lib/types.ts` and the input to `frontend/src/components/QueryBuilder.vue` (daisyUI `fieldset`, `maxlength`, a short hint, server errors shown by `FormErrors`). Text only, never `v-html`. Run `npm run typecheck` in `frontend/`.
7. **Tests**: `tests/test_search_builder.py` (parse, round-trip, describe), `tests/test_core.py` (accept/reject), `tests/test_db.py` (store and update), `tests/test_web_ui.py` (JSON POST/PUT with the `X-CSRF-Token` header).
8. **Docs**: README feature list and DESIGN.md if the data model changed.
9. Run the `test` skill, then rebuild the stack (`run-stack` skill). Saving a query triggers an immediate scrape.

## Invariants

- Changing any search field must reset that query's items and `seen_items` (`update_query_in_db` does it when `search_changed` is true).
- The max price applies to the total (price + buyer protection), not to the item price.
- Unknown seller countries (`XX`) are allowed, never silently dropped.
