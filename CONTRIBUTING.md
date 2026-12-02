# Contributing

Thanks for helping improve Vinted-Notifications.

## Setup

```bash
git clone <your fork>
cd Vinted-Notifications
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

# Disposable PostgreSQL for development and tests
docker run -d --name vn-dev-pg -e POSTGRES_PASSWORD=dev -e POSTGRES_USER=vinted -e POSTGRES_DB=vinted \
  -p 127.0.0.1:5432:5432 postgres:18-alpine

export DATABASE_URL=postgresql://vinted:dev@localhost:5432/vinted
export WEB_UI_PASSWORD=dev
python vinted_notifications.py   # UI on http://localhost:8000
```

Run the app from the repository root, because it uses relative paths (`logs/`, `migrations/`).

## Checks

```bash
ruff check .
black --check .
TEST_DATABASE_URL=postgresql://vinted:dev@localhost:5432/vinted_test pytest
pip-audit -r requirements.txt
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
- **Untrusted data:** item fields come from Vinted sellers, and queries come from users. Escape both before rendering them as HTML.
- **Dependencies:** pin exact versions in `requirements.txt`.
- **Security fixes:** report them privately first (see [SECURITY.md](SECURITY.md)).
- **Releases:** bump `version.py`, then publish a GitHub release. The release builds and pushes the multi-arch Docker image.

## License

By contributing, you agree that your contributions are licensed under the AGPL-3.0 (see [LICENSE](LICENSE)).
