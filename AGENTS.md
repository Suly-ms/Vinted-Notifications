# AGENTS.md

Guidance for AI coding agents (Claude Code, Codex, Copilot, Cursor…) working on this repository.
Humans should read [README.md](README.md), [DESIGN.md](DESIGN.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Project in one paragraph

Deal Watcher (formerly Vinted-Notifications) polls second-hand marketplaces (sources: Vinted's unofficial catalog API and eBay's official Browse API) for user-defined searches and pushes new listings to ntfy. It is a Python 3.12+ app made of several `multiprocessing` processes (start method `spawn`) that share a PostgreSQL database. The control panel is a Vue 3 + TypeScript single-page app (`frontend/`) talking to a Flask JSON API, both served by waitress on port 8000 behind a login (multi-account, admins create accounts). See [DESIGN.md](DESIGN.md) for the architecture.

## Layout

| Path | Role |
| --- | --- |
| `deal_watcher.py` | Entry point. Runs migrations, starts the processes, and supervises them every 5 s. |
| `search_builder.py` | Search form ⇄ stored search (Vinted-style catalog URL + sources + source options) and query summaries. |
| `sources/` | Marketplace sources: `base.py` (interface and listing attributes), `vinted.py`, `ebay.py`, registry in `__init__.py`. |
| `accounts.py` | Password hashing, username/password rules, login throttling. |
| `core.py` | Business logic: query normalisation and validation, item filtering, notification payloads, allowlist, banwords, version check. |
| `db.py` | All PostgreSQL access (psycopg 3, one pool per process) and the migration runner. |
| `migrations/NNN_*.sql` | Schema migrations, applied in numeric order, recorded in `schema_migrations`. |
| `pyVintedVN/` | Vendored Vinted API client (`Requester`, `Items.search`, `Item`). |
| `proxies.py` | Proxy list loading, checking and rotation. |
| `ntfy_plugin/ntfy.py` | ntfy sender (JSON publish, retries). |
| `web_ui_plugin/` | Flask JSON API under `/api/`; also serves the built front from `web_ui_plugin/dist/` (generated, not committed). |
| `frontend/` | Vue 3 + TypeScript + Vite front (Tailwind CSS 4 + daisyUI 5). `src/lib/api.ts` is the only HTTP client; pages in `src/views/`, shared pieces in `src/components/`. |
| `scripts/import_sqlite.py` | One-shot import from a 1.x SQLite database (into the first admin account). |
| `scripts/reset_password.py` | Set an account password from the command line. |
| `tests/` | pytest suite. `test_db.py` needs `TEST_DATABASE_URL`. |
| `version.py` | `__version__`. |

## Commands

```bash
pip install -r requirements-dev.txt
ruff check . && black --check .
TEST_DATABASE_URL=postgresql://... pytest      # WIPES that database's public schema
DATABASE_URL=postgresql://... WEB_UI_PASSWORD=x python deal_watcher.py
docker compose up -d --build                    # needs .env (see .env.example)

# Front (Node 24). The dev server proxies /api to http://127.0.0.1:8000 (override with API_TARGET).
cd frontend && npm ci
npm run dev                                     # http://localhost:5173, hot reload
npm run typecheck
npm run build                                   # writes ../web_ui_plugin/dist, served by Flask
```

## Agent skills

Project skills live in `.claude/skills/` (Claude Code loads them automatically; other agents can read them as playbooks):

| Skill | Use it to |
| --- | --- |
| `test` | Run ruff, black and pytest in Docker against a disposable PostgreSQL. |
| `run-stack` | Build, start, inspect and stop the Docker Compose stack; read logs. |
| `new-migration` | Add a numbered SQL migration safely. |
| `add-search-filter` | Add a per-search filter end to end (DB, builder, filtering, UI, tests). |
| `debug-scraper` | Diagnose empty searches and Vinted/eBay API errors. |
| `add-source` | Add a new marketplace source next to Vinted and eBay. |

## Claude Code plugins

`.claude/settings.json` lists the plugins for this project (`enabledPlugins`, Anthropic directory). Claude Code offers to install them when the folder is trusted; or run `claude plugin install <name>@anthropic-plugin-directory -s project`.

| Plugin | Use it for |
| --- | --- |
| `pyright-lsp` | Python diagnostics and navigation. Needs `npm i -g pyright`. |
| `typescript-lsp` | TypeScript in `frontend/`. Needs `npm i -g typescript-language-server typescript`. |
| `security-guidance` | Security warnings while editing (XSS, injection, secrets). |
| `playwright` | Drive a browser to check the web UI (never with a real account password). |
| `context7` | Up-to-date docs for Flask, psycopg, Vue, Tailwind, daisyUI… |
| `frontend-design` | UI work on the Vue front. |
| `pr-review-toolkit` | Review agents before opening a pull request. |
| `github` | GitHub MCP server: issues and pull requests. Needs a `GITHUB_PERSONAL_ACCESS_TOKEN` environment variable. |
| `claude-md-management` | Keep `CLAUDE.md` / `AGENTS.md` current. |

Personal choices (disabling a plugin for yourself, hooks) go in `.claude/settings.local.json`, which is not committed.

Recommended VS Code extensions are listed in `.vscode/extensions.json`.

## Rules

1. **Run from the repo root.** `logs/` and `migrations/` are relative paths.
2. **All SQL lives in `db.py`.**
   - Use `%s` placeholders only. Never build SQL with f-strings from input.
   - Functions raise on database errors; callers in worker loops catch and log.
3. **Configuration lives in the `parameters` table,** read with `db.get_parameter` / `get_all_parameters`. Use `db.set_parameters` to write several keys atomically.
   - Deployment secrets and addresses are env vars: `DATABASE_URL`, `WEB_UI_*`, `BIND_HOST`.
4. **Schema changes:**
   - Add a new `migrations/NNN_name.sql`. No `BEGIN`/`COMMIT`: the runner wraps all pending migrations in one transaction.
   - Never modify a released migration.
5. **Worker processes must never die on one bad item or request.** Catch inside the loop and use `logger.exception`. The supervisor restarts dead processes, but each restart drops in-flight work.
6. **Process targets must be picklable** (module-level functions), because the start method is `spawn`. Never create a DB pool before forking or spawning; `db` creates one lazily per process.
7. **Every outgoing HTTP call has a `timeout=`.**
8. **Web UI:**
   - The front only talks to `/api/` through `frontend/src/lib/api.ts`, which sends the session's CSRF token in `X-CSRF-Token` on every non-GET request. Flask rejects any POST/PUT/DELETE without it.
   - API routes return JSON: `_reply()` for `{status, message}` answers, `_invalid(errors)` for 400 validation errors. Request bodies are JSON; `_as_form()` turns them into a form so the existing validators (`search_builder.parse_form`, `validate_settings_form`, `validate_config_form`) are reused.
   - Render data with Vue text interpolation. Never use `v-html` or `innerHTML`.
   - Do not load external scripts, styles or fonts: the CSP forbids them. Add front dependencies with `npm` in `frontend/` (bundled by Vite).
   - Never send secrets (ntfy token, eBay secret) back to the browser: the API returns `has_*` flags instead.
9. **Notifications** are dicts built by `core.build_notification`: `title`, `message`, `url`, `photo_url`, `price`, `total`, `brand`, `source`, `source_label`. Plugins consume this shape. Do not parse the formatted message.
10. **Users never paste marketplace URLs.** Searches are built with `search_builder`; new filters belong there. **Query URLs must still pass `core.normalize_query`** (Vinted hosts only). The Vinted source sends cookies to the query host.
11. **Everything personal belongs to an account.** In the web UI, always pass `g.user.id` to `db`/`core` (queries, items, allowlist, user settings); never call an unscoped `db` function from a route. Personal settings live in `user_settings` (`db.get_user_settings`); system settings in `parameters`, admin-only. New admin endpoints go in `web_ui.ADMIN_ENDPOINTS`.
12. **Listing ids are unique per account and source.** Always pass `source` to the `db` item and `seen_items` helpers. Links coming from a source must be validated (https, the source's own domains) before storing them.
13. **Formatting:** `black` and `ruff` (config in `pyproject.toml`). CI runs pytest on 3.12–3.14.
14. **Do not touch `LICENSE`** (AGPL-3.0).

## Adding a source

1. Create `sources/<name>.py` with a `Source` subclass: set `name` (stored in the database, never rename it) and `label`, implement `search(query_url, fields, options, limit)`. Return listings with the attributes listed in `sources/base.py`, with ids as strings or ints and https links checked against the source's domains.
2. Override what applies: `setup_error()` (missing credentials), `begin_cycle()`, `validate()`, `default_options()` / `parse_options()` (source-specific form fields, stored in `queries.source_options[name]`), `describe()`, `min_interval_parameter` (API quota).
3. Register an instance in `SOURCES` in `sources/__init__.py`. The search form shows a checkbox for it automatically.
4. Source-specific form fields go in `frontend/src/components/QueryBuilder.vue` (and the `QueryForm` type in `frontend/src/lib/types.ts`); `_form_model` in `web_ui.py` sends their saved values back to the edit form. Credentials belong to the account: add them to `db.USER_SETTING_DEFAULTS`, edit them in My settings (`frontend/src/views/SettingsView.vue`) and never send them back (return a `has_*` flag).
5. Add tests with mocked HTTP responses (see `tests/test_sources.py`), and document the source in README.md and DESIGN.md (Sources table).

## Known issues

[AUDIT.md](AUDIT.md) is the current audit. D1 (Vinted API moved to `svc-catalogue`) and D2 (queue lock after `terminate()`) are fixed. Keep these invariants:

- Never `terminate()`/`kill()` a process that uses a `multiprocessing.Queue` without letting `Supervisor` replace that queue. Workers must stop on their `stop_event`.
- New listings are detected with `seen_items` (ids never seen for the query), not timestamps: the API no longer returns any.
- The Vinted API is private. Check `pyVintedVN/requester.py` first when scraping breaks.
