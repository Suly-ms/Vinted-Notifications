# Design

This document describes how Vinted-Notifications is built: its processes, data flow, data model and the main design decisions. For usage, see [README.md](README.md).

## Goals

- Notify the user within about one polling interval when a new listing matches one of their Vinted search URLs.
- Self-hosted with Docker Compose (app plus PostgreSQL). No external services besides Vinted and an ntfy server.
- Configurable at runtime from the web UI, without restarting.

Non-goals: multi-user support, purchasing automation, and an official Vinted API (none exists).

## Process model

`vinted_notifications.py` waits for PostgreSQL, applies migrations, and starts the processes below with `multiprocessing` (start method `spawn`). They communicate through `multiprocessing.Queue` objects and the shared database.

```text
                 ┌──────────────┐  items_queue  ┌────────────────┐ new_items_queue ┌────────────┐
 Vinted API ◄────│   scraper    │──────────────►│ item_extractor │────────────────►│ dispatcher │
                 │ loop, sleeps │ (list[Item],  │ dedupe, filter,│ notification    └─────┬──────┘
                 │ refresh delay│   query_id)   │ store, format  │ dicts                 │ only to running plugins
                 └──────────────┘               └────────────────┘            ┌──────────┴──────────┐
                                                                              ▼ (bounded 1000)      ▼ (bounded 1000)
                                                                     ┌────────────────┐     ┌──────────────┐
                                                                     │ ntfy sender    │     │  RSS server  │
                                                                     │ → ntfy server  │     │ :8080        │
                                                                     └────────────────┘     └──────────────┘
 ┌──────────────────┐                               ┌────────────────────┐
 │ web UI :8000     │── writes parameters ─────────►│ PostgreSQL         │◄── every process (own pool)
 │ waitress + Basic │                               └────────────────────┘
 └──────────────────┘
        ▲
        └── the main process (Supervisor) runs every 5 s: it restarts dead core processes and starts or
            stops the ntfy and RSS plugins according to the `*_process_running` parameters.
```

| Process | Target | Lifecycle |
| --- | --- | --- |
| scraper | `scraper_process` → `core.process_items`, then sleeps `query_refresh_delay` (re-read each cycle) | Core, restarted if it dies |
| item_extractor | `item_extractor` → `core.clear_item_queue` | Core, restarted if it dies |
| dispatcher | `dispatcher_function` | Core, restarted if it dies |
| web UI | `web_ui_plugin.web_ui.web_ui_process` (waitress) | Core, restarted if it dies |
| ntfy | `ntfy_plugin.ntfy.ntfy_process` | Plugin, follows `ntfy_process_running` |
| RSS | `rss_feed_plugin.rss_feed.rss_feed_process` (waitress) | Plugin, follows `rss_process_running` |

Control is indirect. The web UI never touches processes. It flips the `ntfy_process_running` and `rss_process_running` parameters, and the supervisor acts on them within 5 s. At startup both flags are reset to their "Auto Start" setting (`*_enabled`). All child processes are daemons; `SIGTERM` (from `docker stop`) shuts everything down cleanly.

## Item pipeline

1. **Validate and normalise the query** (`core.normalize_query`):
   - Accept only `http(s)://[www.]vinted.<tld>` URLs, without port or credentials.
   - Convert brand pages to `/catalog?brand_ids[]=`.
   - Force `order=newest_first`, and strip `time`, `search_id`, `page` and `disabled_personalization`.
   - The canonical URL is unique in `queries`.
2. **Scrape** (`Items.search`):
   - Set the `Host` header to the query's domain, translate the web URL into `/api/v2/catalog/items` params, and fetch `items_per_query` items.
   - On 401/403/404 the requester refreshes cookies (HEAD on the home page) up to 3 times, then resets the session once.
   - Every request has a timeout. Malformed listings are skipped.
3. **Pre-filter**: keep items whose photo timestamp falls within the "new" window. The window is the larger of 20 minutes and two refresh cycles.
4. **Filter** (`core.clear_item_queue`), oldest first. An exception on one item is logged and does not affect the others.
   1. Skip if the item is not newer than the query's `last_item` timestamp.
   2. Skip if the item ID is already stored (it matched another query).
   3. Skip if the allowlist is set and the seller's country is known and not in it. Seller countries are cached in an LRU of 5,000 entries.
   4. Skip if the title contains a banword (case-insensitive substring; the list is stored `|||`-separated).
5. **Store** the item (`INSERT … ON CONFLICT DO NOTHING`, which also advances `last_item` monotonically).
   - Only a real insert produces a notification dict (`core.build_notification`): `title`, `message` (from `message_template`), `url`, `photo_url`, `price`, `brand`.
6. **Dispatch** the notification to the queue of each plugin that is running. When a queue is full, the notification is dropped and logged.
7. **Deliver:**
   - **ntfy:** JSON publish to the server root with title, message, click URL, a "view" action and the photo as attachment URL. An optional bearer token is sent. Network errors, 429 and 5xx are retried with exponential backoff (6 attempts, honouring `Retry-After`).
   - **RSS:** a ring buffer of `rss_max_items` entries. The feed is regenerated on each request.

## Data model

PostgreSQL. The schema is defined in `migrations/` and applied by `db.run_migrations()`, which uses one transaction plus an advisory lock and records each migration in `schema_migrations`.

| Table | Columns | Notes |
| --- | --- | --- |
| `queries` | `id` BIGSERIAL PK, `query` TEXT UNIQUE, `query_name`, `last_item` BIGINT (unix ts), `created_at` | |
| `items` | `id` PK, `item` BIGINT UNIQUE (Vinted ID), `title`, `price` NUMERIC(12,2), `currency`, `timestamp` BIGINT, `photo_url`, `query_id` FK → `queries` ON DELETE CASCADE | Indexes on `timestamp` and `(query_id, timestamp)` |
| `allowlist` | `country` CHAR(2) PK, `CHECK ^[A-Z]{2}$` | Empty means all countries are allowed |
| `parameters` | `key` PK, `value` TEXT | Runtime configuration and process flags, stored as strings (`"True"`/`"False"`) |
| `schema_migrations` | `version` PK, `name`, `applied_at` | Managed by the migration runner |

Notable parameters:

- `ntfy_enabled`, `ntfy_url`, `ntfy_topic` (random at creation), `ntfy_token`, `ntfy_priority`
- `rss_enabled`, `rss_port`, `rss_max_items`
- `items_per_query`, `query_refresh_delay`, `banwords`
- `proxy_list`, `proxy_list_link`, `check_proxies`
- `message_template`, `user_agents` (JSON array), `default_headers` (JSON object), `github_url`

Deployment settings are environment variables: `DATABASE_URL`, `WEB_UI_USERNAME`, `WEB_UI_PASSWORD`, `FLASK_SECRET_KEY`, `BIND_HOST`, `WEB_UI_PORT`, `DB_POOL_MAX_SIZE`.

## Web UI security

- HTTP Basic auth on every route except `/healthz` and static files.
- Per-session CSRF token on every POST.
- Strict CSP: Bootstrap is vendored locally, so there are no third-party origins.
- The ntfy token is write-only.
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
| Photo timestamp as "created at" | The catalog API exposes no listing creation date | Re-uploaded photos can resurface old items |
| waitress instead of the Werkzeug dev server | Production-grade WSGI server, pure Python | None significant |
