---
name: test
description: Run the lint checks (ruff, black) and the pytest suite against a disposable PostgreSQL. Use before committing, after any code change, or when asked to "run the tests" or "check the code".
---

# Run checks and tests

The host may have no Python virtualenv. Run everything in Docker so the result matches CI.

## 1. Disposable test database

`tests/test_db.py` and the DB-backed tests **drop and recreate the `public` schema** of `TEST_DATABASE_URL`.
Never point it at the compose `db` service or any real data. Use a dedicated container on a free port:

```bash
docker start vn-test-pg 2>/dev/null || docker run -d --name vn-test-pg \
  -e POSTGRES_USER=test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=test \
  -p 127.0.0.1:55432:5432 postgres:18-alpine
until docker exec vn-test-pg pg_isready -U test >/dev/null 2>&1; do sleep 1; done
```

## 2. Lint, format check and tests

Run from the repository root:

```bash
docker run --rm --network host -v "$PWD":/app -w /app \
  --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e TEST_DATABASE_URL=postgresql://test:test@127.0.0.1:55432/test \
  python:3.13-slim sh -c '
    pip install -q --disable-pip-version-check --target /tmp/pkgs -r requirements-dev.txt &&
    export PYTHONPATH=/tmp/pkgs PATH=/tmp/pkgs/bin:$PATH &&
    ruff check . && black --check . && python -m pytest -q'
```

- `--user` keeps files created in the repo (caches) owned by the user.
- To auto-fix style, replace the checks with `ruff check --fix . && black .`, then re-run.
- Run one file or test with `python -m pytest -q tests/test_core.py -k name`.
- Without `TEST_DATABASE_URL`, DB tests are skipped. Report that, do not call the run green.

## 3. Front (when `frontend/` changed)

```bash
docker run --rm -v "$PWD":/app -w /app/frontend --user "$(id -u):$(id -g)" -e HOME=/tmp \
  node:24-alpine sh -c 'npm ci --no-audit --no-fund && npm run build'
```

`npm run build` type-checks (`vue-tsc`) before bundling into `web_ui_plugin/dist/`.

## 4. Report

Give the pass/fail count and the first failing assertion verbatim. Do not claim success if any step failed.

Optional cleanup: `docker rm -f vn-test-pg`.
