# AGENTS.md

Guidance for AI coding agents (Claude Code, Codex, Copilot, Cursor…) working on this repository.
Humans should read [README.md](README.md), [DESIGN.md](DESIGN.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Project in one paragraph

Vinted-Notifications polls Vinted's unofficial catalog API for user-defined search URLs and pushes new listings to ntfy. It is a Python 3.12+ app made of several `multiprocessing` processes (start method `spawn`) that share a PostgreSQL database. A Flask web UI, served by waitress on port 8000 behind HTTP Basic auth, is the control panel. See [DESIGN.md](DESIGN.md) for the architecture.

## Layout

| Path | Role |
| --- | --- |
| `vinted_notifications.py` | Entry point. Runs migrations, starts the processes, and supervises them every 5 s. |
| `search_builder.py` | Search form ⇄ Vinted catalog URL (country, keywords, brands, price, condition) and query summaries. |
| `core.py` | Business logic: query normalisation and validation, item filtering, notification payloads, allowlist, banwords, version check. |
| `db.py` | All PostgreSQL access (psycopg 3, one pool per process) and the migration runner. |
| `migrations/NNN_*.sql` | Schema migrations, applied in numeric order, recorded in `schema_migrations`. |
| `pyVintedVN/` | Vendored Vinted API client (`Requester`, `Items.search`, `Item`). |
| `proxies.py` | Proxy list loading, checking and rotation. |
| `ntfy_plugin/ntfy.py` | ntfy sender (JSON publish, retries). |
| `web_ui_plugin/` | Flask app, Jinja templates, and Bootstrap vendored in `static/vendor/`. |
| `scripts/import_sqlite.py` | One-shot import from a 1.x SQLite database. |
| `tests/` | pytest suite. `test_db.py` needs `TEST_DATABASE_URL`. |
| `version.py` | `__version__`. |

## Commands

```bash
pip install -r requirements-dev.txt
ruff check . && black --check .
TEST_DATABASE_URL=postgresql://... pytest      # WIPES that database's public schema
DATABASE_URL=postgresql://... WEB_UI_PASSWORD=x python vinted_notifications.py
docker compose up -d --build                    # needs .env (see .env.example)
```

## Agent skills

Project skills live in `.claude/skills/` (Claude Code loads them automatically; other agents can read them as playbooks):

| Skill | Use it to |
| --- | --- |
| `test` | Run ruff, black and pytest in Docker against a disposable PostgreSQL. |
| `run-stack` | Build, start, inspect and stop the Docker Compose stack; read logs. |
| `new-migration` | Add a numbered SQL migration safely. |
| `add-search-filter` | Add a per-search filter end to end (DB, builder, filtering, UI, tests). |
| `debug-scraper` | Diagnose empty searches and Vinted API errors. |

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
   - Every POST needs the CSRF token (`base.html` injects it into forms and `fetch`).
   - Insert dynamic data with `textContent`, never `innerHTML`.
   - Do not add external scripts or styles: the CSP forbids them. Vendor them under `static/vendor/`.
   - Never render secrets (the ntfy token) back into pages.
9. **Notifications** are dicts built by `core.build_notification`: `title`, `message`, `url`, `photo_url`, `price`, `brand`. Plugins consume this shape. Do not parse the formatted message.
10. **Users never paste Vinted URLs.** Searches are built with `search_builder`; new filters belong there. **Query URLs must still pass `core.normalize_query`** (Vinted hosts only). The scraper sends cookies to the query host.
11. **Formatting:** `black` and `ruff` (config in `pyproject.toml`). CI runs pytest on 3.12–3.14.
12. **Do not touch `LICENSE`** (AGPL-3.0).

## Known issues

[AUDIT.md](AUDIT.md) is the current audit. D1 (Vinted API moved to `svc-catalogue`) and D2 (queue lock after `terminate()`) are fixed. Keep these invariants:

- Never `terminate()`/`kill()` a process that uses a `multiprocessing.Queue` without letting `Supervisor` replace that queue. Workers must stop on their `stop_event`.
- New listings are detected with `seen_items` (ids never seen for the query), not timestamps: the API no longer returns any.
- The Vinted API is private. Check `pyVintedVN/requester.py` first when scraping breaks.
