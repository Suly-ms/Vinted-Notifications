# Design

This document describes how Deal Watcher (formerly Vinted-Notifications) is built: its processes, data flow, data model and the main design decisions. For usage, see [README.md](README.md).

## Goals

- Notify the user within about one polling interval when a new listing matches one of their searches, on every marketplace (source) the search is set to: Vinted and eBay today.
- Make new sources cheap to add: one module implementing `sources.base.Source`, registered in `sources/__init__.py`.
- Self-hosted with Docker Compose (app plus PostgreSQL). No external services besides the marketplaces and an ntfy server.
- Configurable at runtime from the web UI, without restarting.

Non-goals: multi-user support, purchasing automation, and an official Vinted API (none exists).

## Sources

| Source | Module | Access | Total price (max applies to it) | Seller country |
| --- | --- | --- | --- | --- |
| Vinted | `sources/vinted.py` → `pyVintedVN` | Private catalogue API, anonymous session | price + buyer protection fee | `/api/v2/users/{id}`, cached |
| eBay | `sources/ebay.py` | Official Browse API `item_summary/search`, OAuth client credentials (keys in `parameters`) | price + cheapest shipping to the eBay site's country | `itemLocation.country` in the result |

A search is defined once: its canonical Vinted-style catalog URL in `queries.query` (keywords, price, conditions, brands, Vinted site) plus `queries.sources` and `queries.source_options` (e.g. `{"ebay": {"marketplace": "EBAY_FR"}}`). Each source translates the parsed fields (`search_builder.parse_url`) into its own request. eBay maps conditions to `conditionIds`, the price range to `price:[..]` + `priceCurrency`, and restricts to `buyingOptions:{FIXED_PRICE|BEST_OFFER}` and `deliveryCountry`. Brands only apply to Vinted.

A source can declare `min_interval_parameter` (eBay: `ebay_min_interval`, default 300 s) to respect API quotas: the scraper then skips that source for a query until the interval has passed. The timer is kept in the scraper process and keyed by the search definition, so an edited search runs at once. A source whose `setup_error()` is set (e.g. no eBay keys) is skipped with one warning per cycle.

## Process model

`deal_watcher.py` waits for PostgreSQL, applies migrations, and starts the processes below with `multiprocessing` (start method `spawn`). They communicate through `multiprocessing.Queue` objects and the shared database.

```text
                 ┌──────────────┐  items_queue  ┌────────────────┐ new_items_queue ┌────────────┐
 Vinted API ◄────│   scraper    │──────────────►│ item_extractor │────────────────►│ dispatcher │
                 │ loop, sleeps │ (list[Item],  │ dedupe, filter,│ notification    └─────┬──────┘
                 │ refresh delay│   query_id)   │ store, format  │ dicts                 │ only if ntfy runs
                 └──────────────┘               └────────────────┘                       │
                                                                                         ▼ (bounded 1000)
                                                                                ┌────────────────┐
                                                                                │ ntfy sender    │
                                                                                │ → ntfy server  │
                                                                                └────────────────┘
 ┌──────────────────┐                               ┌────────────────────┐
 │ web UI :8000     │── writes parameters ─────────►│ PostgreSQL         │◄── every process (own pool)
 │ waitress + login │                               └────────────────────┘
 └──────────────────┘
        ▲
        └── the main process (Supervisor) runs every 5 s: it restarts dead core processes and starts or
            stops the ntfy plugin according to the `ntfy_process_running` parameter.
```

Every process receives a `multiprocessing.Event` and returns when it is set; none exits while blocked on a queue. A process killed inside `Queue.get()` would leave the queue locked, so when a process ends abnormally (crash, kill, stop timeout) the supervisor replaces every queue it touched and restarts the processes attached to them.

| Process | Target | Lifecycle |
| --- | --- | --- |
| scraper | `scraper_process` → `core.process_items`, then sleeps `query_refresh_delay` (re-read each cycle) | Core, restarted if it dies |
| item_extractor | `item_extractor` → `core.clear_item_queue` | Core, restarted if it dies |
| dispatcher | `dispatcher_function` | Core, restarted if it dies |
| web UI | `web_ui_plugin.web_ui.web_ui_process` (waitress) | Core, restarted if it dies |
| ntfy | `ntfy_plugin.ntfy.ntfy_process` | Plugin, follows `ntfy_process_running` |

Control is indirect. The web UI never touches processes. It flips the `ntfy_process_running` parameter, and the supervisor acts on it within 5 s. At startup the flag is reset to the "Auto Start" setting (`ntfy_enabled`). All child processes are daemons; `SIGTERM` (from `docker stop`) shuts everything down cleanly.

## Item pipeline

0. **Build the search** (`search_builder.py`): the Queries page turns keywords, country, brands, price range and condition into a canonical Vinted catalog URL. Brand suggestions come from `GET /api/brands`, which proxies `https://www.vinted.<tld>/api/v2/brands?keyword=` (cached 1 h). Brand names are stored in `queries.brand_labels`. Filters the builder does not manage (from older queries) are kept when editing.
1. **Validate and normalise the query** (`core.normalize_query`):
   - Accept only `http(s)://[www.]vinted.<tld>` URLs, without port or credentials.
   - Convert brand pages to `/catalog?brand_ids[]=`.
   - Force `order=newest_first`, and strip `time`, `search_id`, `page` and `disabled_personalization`.
   - The canonical URL is unique in `queries`.
2. **Scrape** (`core.process_items`), once per `query_refresh_delay`, or immediately when the web UI saves a search (shared `scrape_now` Event set by the web process, waited on by the scraper). Each query runs on each of its sources; one failing source or query is logged and skipped. Batches are `(listings, query_id, source)`. eBay is described in [Sources](#sources); the Vinted source (`Items.search`) works as follows:
   - The requester starts each cycle with a fresh anonymous session: it loads the website home page to get the `access_token_web` cookie and the `X-Anon-Id`. A long-lived session keeps receiving frozen results.
   - It calls `https://api.vinted.<tld>/svc-catalogue/items` with the `Cookie`, `X-Anon-Id`, `Origin`, `Locale` and `Platform` headers, and with filters mapped to `attribute_ids[...]` plus `time=now`.
   - On 401/403 it refreshes the session once. On 404 for vinted.com it tries the alternate API host.
   - Promoted listings and malformed listings are dropped. Every request has a timeout.
   - The API returns no listing timestamp since September 2026, and `newest_first` is not in id order.
3. **Detect new listings** (`core.clear_item_queue`): a listing is new when its id is absent from `seen_items` for that query and source. The first batch of a query on a source (seeding, tracked in `queries.seeded_sources`) stores the matching listings already online with `notified = false`, without notifications. Adding eBay to an existing search therefore notifies nothing old. Every scraped id is then marked seen. Ids not seen for 30 days are pruned. Vinted refreshes results in batches, often more than 20 at once, hence the default of 96 items per query.
4. **Filter** the new listings, oldest first. An exception on one item is logged and does not affect the others.
   1. Skip if the item (source + id) is already stored (it matched another query).
   2. Skip if the search has a maximum price and the item's total exceeds it (Vinted: price + buyer protection fee, from `total_item_price`/`service_fee`; eBay: price + cheapest shipping). The marketplace is asked for items up to that price, so the total check only removes items pushed over budget by fees or shipping.
   3. Skip if the title contains a banword (case-insensitive substring; the list is stored `|||`-separated).
   4. Skip if the global allowlist or the search's `seller_countries` is set and the seller's known country is not in it. eBay returns the item location; for Vinted, countries come from `/api/v2/users/{id}` on the session's site and are cached in an LRU of 5,000 entries. Unknown countries pass.
5. **Store** the item (`INSERT … ON CONFLICT (source, item) DO NOTHING`), with its source, link and shipping cost. Only a real insert produces a notification dict (`core.build_notification`): `title`, `message` (from `message_template`), `url`, `photo_url`, `price`, `total`, `brand`, `source`, `source_label`. eBay links are kept only if they point to an eBay domain over https.
6. **Dispatch** the notification to the ntfy queue if ntfy is running. When a queue is full, the notification is dropped and logged.
7. **Deliver** to ntfy: JSON publish to the server root with title, message, click URL, a "view" action and the photo as attachment URL. An optional bearer token is sent. Network errors, 429 and 5xx are retried with exponential backoff (6 attempts, honouring `Retry-After`).

## Data model

PostgreSQL. The schema is defined in `migrations/` and applied by `db.run_migrations()`, which uses one transaction plus an advisory lock and records each migration in `schema_migrations`.

| Table | Columns | Notes |
| --- | --- | --- |
| `queries` | `id` BIGSERIAL PK, `query` TEXT UNIQUE, `query_name`, `last_item` (legacy), `brand_labels` JSONB, `seller_countries` TEXT[], `required_words` TEXT[], `excluded_words` TEXT[], `sources` TEXT[] (default `{vinted}`), `source_options` JSONB, `seeded_sources` TEXT[], `created_at` | A source missing from `seeded_sources` = first scrape pending on it. Changing the search (URL, words, countries, sources, options) clears its items and seen listings |
| `seen_items` | `query_id` FK ON DELETE CASCADE, `source`, `item` TEXT, `seen_at`; PK (`query_id`, `source`, `item`) | Ids returned by each query's searches; pruned after 30 days |
| `items` | `id` PK, `source`, `item` TEXT (listing id in its source), UNIQUE (`source`, `item`), `title`, `price` NUMERIC(12,2), `service_fee`, `shipping`, `total_price`, `currency`, `timestamp` BIGINT, `photo_url`, `url`, `notified`, `query_id` FK → `queries` ON DELETE CASCADE | Indexes on `timestamp` and `(query_id, timestamp)`. `url` is NULL for Vinted items stored before 2.1 (rebuilt from the query host) |
| `allowlist` | `country` CHAR(2) PK, `CHECK ^[A-Z]{2}$` | Empty means all countries are allowed |
| `parameters` | `key` PK, `value` TEXT | Runtime configuration and process flags, stored as strings (`"True"`/`"False"`) |
| `schema_migrations` | `version` PK, `name`, `applied_at` | Managed by the migration runner |

Notable parameters:

- `ntfy_enabled`, `ntfy_url`, `ntfy_topic` (random at creation), `ntfy_token`, `ntfy_priority`
- `items_per_query`, `query_refresh_delay`, `banwords`
- `ebay_client_id`, `ebay_client_secret` (never rendered back), `ebay_min_interval`
- `proxy_list`, `proxy_list_link`, `check_proxies`
- `message_template`, `user_agents` (JSON array), `default_headers` (JSON object), `github_url`

Deployment settings are environment variables: `DATABASE_URL`, `WEB_UI_USERNAME` / `WEB_UI_PASSWORD` (first admin, first start only), `FLASK_SECRET_KEY`, `SESSION_COOKIE_SECURE`, `BIND_HOST`, `WEB_UI_PORT`, `DB_POOL_MAX_SIZE`.

## Accounts

| Table | Columns | Notes |
| --- | --- | --- |
| `users` | `id`, `username` (unique, case-insensitive), `password_hash` (werkzeug scrypt), `is_admin`, `created_at` | No public sign-up; admins create accounts |
| `user_settings` | `user_id` FK ON DELETE CASCADE, `key`, `value`; PK (`user_id`, `key`) | Personal settings: `notifications_enabled`, `ntfy_*`, `banwords`, `message_template`, `ebay_client_id`, `ebay_client_secret`, `ebay_min_interval` (defaults in `db.USER_SETTING_DEFAULTS`) |

`queries`, `items` and `allowlist` carry a `user_id` (ON DELETE CASCADE): deleting an account deletes its data. Searches are unique per account, and items per account and source, so two accounts watching the same listing each get it. The `parameters` table keeps the system settings only.

- **Scraper**: runs every account's searches (`db.get_scrape_queries`), with the owner's settings (eBay keys, interval). eBay tokens are cached per keyset.
- **Filters and storage** (`core.clear_item_queue`): the owner's banwords, allowlist and template; notifications carry `user_id`.
- **ntfy process**: sends each notification with its owner's ntfy settings (cached 10 s), and skips accounts with notifications off. The process itself (`ntfy_process_running`) is controlled by admins.
- **Upgrade** (migration 010): existing data and personal settings go to an admin account without password; on start, `bootstrap_admin_account()` gives it `WEB_UI_USERNAME` / `WEB_UI_PASSWORD`. A fresh database gets the same admin.

## Web UI

The web UI is a single-page app talking to a JSON API, both served by the same waitress process:

- **Front** (`frontend/`): Vue 3 + TypeScript, Vue Router, Tailwind CSS 4 and daisyUI 5 (light and dark themes), bootstrap-icons, built by Vite. `npm run build` writes `web_ui_plugin/dist/`; the Docker image builds it in a Node stage, so the repository holds no built files. `src/lib/api.ts` is the only HTTP client; `src/lib/session.ts` keeps the current user, the CSRF token and the version info.
- **API** (`web_ui_plugin/web_ui.py`): JSON routes under `/api/` (session and login, dashboard, queries and brands, items, settings, allowlist; system config, ntfy sender, users and logs for admins). Bodies are JSON; `_as_form()` maps them onto the form validators already used by the scraper side (`search_builder.parse_form`, settings and config validation). Errors are JSON too (`{status, message, errors?}`), including 401/403/404.
- **Serving**: `/assets/*` serves the hashed bundles; any other non-API path returns `index.html`, and Vue Router handles it. Unknown `/api/` paths are 404, never the SPA.
- **Development**: `npm run dev` in `frontend/` runs Vite with hot reload and proxies `/api` to a running backend (`API_TARGET`, default `http://127.0.0.1:8000`).

## Web UI security

- Login form and a signed session cookie (`HttpOnly`, `SameSite=Strict`, 30 days, `Secure` with `SESSION_COOKIE_SECURE`). The session stores the user id and a fingerprint of the password hash: changing a password or deleting the account ends its sessions. The session is renewed on login.
- Failed logins are throttled: 5 failures per username or client address in 5 minutes block further attempts for that window.
- Every data access in the web UI is scoped by `g.user.id`; admin-only endpoints are listed in `ADMIN_ENDPOINTS`.
- Per-session CSRF token on every POST, PUT and DELETE, including login, sent in the `X-CSRF-Token` header. `GET /api/session` gives the token to the front.
- Strict CSP (`script-src 'self'`, no inline scripts): the front is bundled by Vite and served from the same origin, so there are no third-party origins.
- API responses are `Cache-Control: no-store`; the SPA's `index.html` is `no-cache`, hashed assets under `/assets/` are cached for a year.
- The ntfy token and eBay secret are write-only.
- All settings are validated before they are saved.

See [SECURITY.md](SECURITY.md).

## Proxies

`proxies.get_random_proxy` merges `proxy_list` (`;`-separated) with the lines fetched from `proxy_list_link` (http(s) only). When `check_proxies` is on, it HEAD-checks every proxy against vinted.fr in parallel (10 workers, 2 s timeout). It caches the result per process and rechecks after 6 h or after a config change. A proxy without a scheme is treated as `http://`. SOCKS proxies need the `socks5://` scheme and use PySocks.

## Design decisions and trade-offs

| Decision | Why | Cost |
| --- | --- | --- |
| PostgreSQL instead of SQLite | Real concurrency for 6 processes, no `database is locked`, constraints (UNIQUE, FK cascade, CHECK), transactional migrations | One more container to run and back up |
| Parameters table as both config store and process flag bus | Survives restarts, editable from any process | Up to 5 s latency for start/stop, values stored as strings |
| ntfy instead of Telegram | No bot token, no open command surface, works with a self-hosted server, rich notifications through simple HTTP | Topic confidentiality on public servers relies on an unguessable name or a token |
| One process per concern, supervised | Isolation: a slow ntfy server cannot stall scraping; a crash is restarted | Work in flight in a crashed process is lost |
| `spawn` start method | Same behaviour on Python 3.12–3.14 and every OS; no inherited DB connections | Slower process start, targets must be picklable |
| Vendored `pyVintedVN` | Full control over headers, cookies and proxies | Breaks whenever Vinted changes its private API |
| One search definition, many sources | The user describes what they want once; sources translate it | Filters a source cannot express (Vinted brands on eBay) are ignored there; the price currency follows the Vinted site |
| eBay through the official API | Stable, documented, free, gives shipping costs and seller location | Needs a developer account; 5,000 calls/day, hence a per-query interval |
| "Never seen in this query" as "new" | The catalogue API exposes no listing date, and sort order does not follow ids | A bumped old listing is notified once |
| waitress instead of the Werkzeug dev server | Production-grade WSGI server, pure Python | None significant |
