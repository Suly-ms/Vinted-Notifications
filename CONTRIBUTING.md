# Contributing

Thanks for helping improve Deal Watcher.

## Setup

```bash
git clone <your fork>
cd deal-watcher
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

# Disposable PostgreSQL for development and tests
docker run -d --name vn-dev-pg -e POSTGRES_PASSWORD=dev -e POSTGRES_USER=vinted -e POSTGRES_DB=vinted \
  -p 127.0.0.1:5432:5432 postgres:18-alpine

export DATABASE_URL=postgresql://vinted:dev@localhost:5432/vinted
export WEB_UI_PASSWORD=dev
python deal_watcher.py   # API and built UI on http://localhost:8000
```

The web UI is a Vue 3 + TypeScript app in `frontend/` (Vite, Tailwind CSS 4, daisyUI 5). It needs Node.js 24:

```bash
cd frontend
npm ci
npm run dev        # http://localhost:5173 with hot reload; /api is proxied to http://127.0.0.1:8000
npm run build      # type-checks, then writes ../web_ui_plugin/dist (served by Flask on :8000)
```

Set `API_TARGET` to proxy to another backend, for example the Compose stack on another port.

Run the app from the repository root, because it uses relative paths (`logs/`, `migrations/`).

## Checks

```bash
ruff check .
black --check .
TEST_DATABASE_URL=postgresql://vinted:dev@localhost:5432/vinted_test pytest
pip-audit -r requirements.txt
(cd frontend && npm run typecheck && npm audit)
```

The database integration tests (`tests/test_db.py`) **drop and recreate the `public` schema** of `TEST_DATABASE_URL`. Point it at a dedicated, disposable database, never at real data. Without `TEST_DATABASE_URL` those tests are skipped.

CI runs every check on Python 3.12, 3.13 and 3.14 against PostgreSQL 18.

## Guidelines

- Read [DESIGN.md](DESIGN.md) for the architecture. [AGENTS.md](AGENTS.md) lists the coding rules, which apply to humans too.
- Keep each pull request focused on one fix or feature. Do not mix reformatting with logic changes.
- Add or update tests for every behaviour change.
- **Database changes:**
  - Add `migrations/NNN_description.sql`, with `NNN` one higher than the last migration. Do not write `BEGIN`/`COMMIT` in it.
  - Never edit a migration that has already been released.
  - New parameters are inserted with `INSERT ... ON CONFLICT DO NOTHING`.
- **Untrusted data:** item fields come from Vinted sellers, and queries come from users. Render them with Vue text interpolation, never `v-html`.
- **Dependencies:** pin exact versions in `requirements.txt`. Front dependencies go in `frontend/package.json`; commit `package-lock.json`.
- **Security fixes:** report them privately first (see [SECURITY.md](SECURITY.md)).
- **Releases:** bump `version.py`, merge into `main`, then publish a GitHub release tagged `vX.Y.Z`. The release workflow builds the multi-arch image and pushes it to `ghcr.io/suly-ms/deal-watcher` (`vX.Y.Z` and `latest`). The web UI compares `version.py` with the latest release tag.

## License

By contributing, you agree that your contributions are licensed under the AGPL-3.0 (see [LICENSE](LICENSE)).
