---
name: run-stack
description: Build, start, restart, inspect or stop the Docker Compose stack (app + PostgreSQL), read its logs and check its health. Use when asked to run the app, see it working, check logs, or "is the search working".
---

# Run the Docker Compose stack

Services: `db` (PostgreSQL 18, not published on the host) and `vinted-notifications` (web UI on `127.0.0.1:${WEB_UI_HOST_PORT:-8000}`).

## Rules

- `.env` holds secrets (`POSTGRES_PASSWORD`, `WEB_UI_PASSWORD`, `FLASK_SECRET_KEY`). **Never print, read aloud, commit or copy it.**
  If it is missing, tell the user to create it from `.env.example`.
- Never pass the user's web UI password to a browser tool or an external service.
- Do not run `docker compose down -v`: it deletes the database volume. Ask first.

## Commands

```bash
docker compose up -d --build            # build and (re)start after code changes
docker compose ps                       # state and published ports
docker compose logs --tail=200 vinted-notifications
docker compose logs -f --since=5m vinted-notifications   # follow (use a timeout)
curl -fsS http://127.0.0.1:${WEB_UI_HOST_PORT:-8000}/healthz   # public, no auth
docker compose restart vinted-notifications
docker compose down                     # stop, keep data
```

Read-only database checks (no secrets needed inside the container):

```bash
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT id, query_name, seeded_at FROM queries"'
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT key, value FROM parameters WHERE key LIKE '\''ntfy%'\'' AND key <> '\''ntfy_token'\''"'
```

## Reading the logs

- `Query N: first scrape, X of Y listings online match the filters` means the query was seeded.
- `Immediate scrape requested` means a web UI save triggered a scrape.
- `ntfy_process_running` = `False` means notifications are stopped (Start them in the web UI).
- Repeated 401/403/404 from `api.vinted.*` means a scraper problem: use the `debug-scraper` skill.
