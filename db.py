"""PostgreSQL data access layer.

Every process gets its own connection pool, created lazily on first use (pools must never be shared across
processes). Functions raise on database errors instead of silently returning ``None``; callers running in a loop
are expected to catch and log.
"""

import atexit
import datetime
import os
import threading
import time
from pathlib import Path

import psycopg
from psycopg_pool import ConnectionPool

from logger import get_logger

logger = get_logger(__name__)

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://vinted:vinted@localhost:5432/vinted"
)
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
# Arbitrary constant used as the advisory lock key while migrating.
_MIGRATION_LOCK_KEY = 727274

_pool = None
_pool_pid = None
_pool_lock = threading.Lock()


def _get_pool():
    global _pool, _pool_pid
    pid = os.getpid()
    if _pool is None or _pool_pid != pid:
        with _pool_lock:
            if _pool is None or _pool_pid != pid:
                _pool = ConnectionPool(
                    DATABASE_URL,
                    min_size=1,
                    max_size=int(os.environ.get("DB_POOL_MAX_SIZE", "5")),
                    timeout=30,
                    kwargs={"connect_timeout": 10},
                    open=True,
                )
                _pool_pid = pid
                atexit.register(close_pool)
    return _pool


def close_pool():
    global _pool, _pool_pid
    if _pool is not None and _pool_pid == os.getpid():
        _pool.close()
    _pool = None
    _pool_pid = None


def _fetchone(sql, params=()):
    with _get_pool().connection() as conn:
        return conn.execute(sql, params).fetchone()


def _fetchall(sql, params=()):
    with _get_pool().connection() as conn:
        return conn.execute(sql, params).fetchall()


def _execute(sql, params=()):
    """Run a write statement and return the number of affected rows."""
    with _get_pool().connection() as conn:
        return conn.execute(sql, params).rowcount


# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------


def wait_for_db(timeout=60):
    """Block until PostgreSQL accepts connections, or raise after ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            with psycopg.connect(DATABASE_URL, connect_timeout=5) as conn:
                conn.execute("SELECT 1")
            return
        except psycopg.OperationalError as e:
            if time.monotonic() > deadline:
                raise
            logger.info(f"Waiting for database: {e.__class__.__name__}")
            time.sleep(2)


def _migration_files():
    files = []
    for path in MIGRATIONS_DIR.glob("*.sql"):
        prefix = path.name.split("_", 1)[0]
        if not prefix.isdigit():
            raise ValueError(f"Migration file without numeric prefix: {path.name}")
        files.append((int(prefix), path))
    files.sort()
    versions = [v for v, _ in files]
    if len(versions) != len(set(versions)):
        raise ValueError("Duplicate migration numbers in migrations/")
    return files


def run_migrations():
    """Apply every migration in ``migrations/`` not yet recorded in ``schema_migrations``.

    All pending migrations run in one transaction, guarded by an advisory lock, so a failure leaves the schema
    untouched and two processes cannot migrate concurrently.
    """
    with _get_pool().connection() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, name TEXT NOT NULL, "
            "applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_MIGRATION_LOCK_KEY,))
        applied = {
            row[0] for row in conn.execute("SELECT version FROM schema_migrations")
        }
        for version, path in _migration_files():
            if version in applied:
                continue
            logger.info(f"Applying migration {path.name}")
            # No parameters: psycopg sends the file as-is, multiple statements allowed.
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (%s, %s)",
                (version, path.name),
            )


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------


def is_item_in_db_by_id(item_id):
    return _fetchone("SELECT 1 FROM items WHERE item = %s", (item_id,)) is not None


def get_last_timestamp(query_id):
    row = _fetchone("SELECT last_item FROM queries WHERE id = %s", (query_id,))
    return row[0] if row else None


def update_last_timestamp(query_id, timestamp):
    _execute(
        "UPDATE queries SET last_item = GREATEST(COALESCE(last_item, 0), %s) WHERE id = %s",
        (timestamp, query_id),
    )


def add_item_to_db(id, title, query_id, price, timestamp, photo_url, currency="EUR"):
    """Insert an item and advance the query's last timestamp. Returns False if the item already existed."""
    with _get_pool().connection() as conn:
        inserted = conn.execute(
            "INSERT INTO items (item, title, price, currency, timestamp, photo_url, query_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (item) DO NOTHING",
            (id, title, price, currency, timestamp, photo_url, query_id),
        ).rowcount
        conn.execute(
            "UPDATE queries SET last_item = GREATEST(COALESCE(last_item, 0), %s) WHERE id = %s",
            (timestamp, query_id),
        )
    return inserted == 1


_ITEM_COLUMNS = "i.item, i.title, i.price, i.currency, i.timestamp, q.query, i.photo_url, q.query_name"


def get_items(limit=50, query_id=None):
    """Return items, newest first, as tuples (item, title, price, currency, timestamp, query, photo_url, query_name)."""
    if query_id is not None:
        return _fetchall(
            f"SELECT {_ITEM_COLUMNS} FROM items i JOIN queries q ON i.query_id = q.id "
            "WHERE i.query_id = %s ORDER BY i.timestamp DESC LIMIT %s",
            (query_id, limit),
        )
    return _fetchall(
        f"SELECT {_ITEM_COLUMNS} FROM items i JOIN queries q ON i.query_id = q.id "
        "ORDER BY i.timestamp DESC LIMIT %s",
        (limit,),
    )


def get_last_found_item():
    rows = get_items(limit=1)
    return rows[0] if rows else None


def get_total_items_count():
    return _fetchone("SELECT COUNT(*) FROM items")[0]


def get_items_per_day():
    row = _fetchone("SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM items")
    total, min_ts, max_ts = row
    if not total:
        return 0
    min_date = datetime.datetime.fromtimestamp(min_ts).date()
    max_date = datetime.datetime.fromtimestamp(max_ts).date()
    days = max(1, (max_date - min_date).days + 1)
    return round(total / days, 1)


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


def get_queries():
    """Return all queries as tuples (id, query, last_item, query_name), oldest first."""
    return _fetchall("SELECT id, query, last_item, query_name FROM queries ORDER BY id")


def get_query(query_id):
    return _fetchone(
        "SELECT id, query, last_item, query_name FROM queries WHERE id = %s",
        (query_id,),
    )


def get_total_queries_count():
    return _fetchone("SELECT COUNT(*) FROM queries")[0]


def is_query_in_db(processed_query):
    return (
        _fetchone("SELECT 1 FROM queries WHERE query = %s", (processed_query,))
        is not None
    )


def add_query_to_db(query, name=None):
    """Insert a query. Returns False if it already existed."""
    return (
        _execute(
            "INSERT INTO queries (query, query_name) VALUES (%s, %s) ON CONFLICT (query) DO NOTHING",
            (query, name),
        )
        == 1
    )


def remove_query_from_db(query_id):
    """Delete a query and, by cascade, its items. Returns False if it did not exist."""
    return _execute("DELETE FROM queries WHERE id = %s", (query_id,)) == 1


def remove_all_queries_from_db():
    _execute("DELETE FROM queries")


def update_query_in_db(query_id, query, name):
    """Returns (success, message)."""
    try:
        updated = _execute(
            "UPDATE queries SET query = %s, query_name = %s WHERE id = %s",
            (query, name, query_id),
        )
    except psycopg.errors.UniqueViolation:
        return False, "Another query already uses this URL."
    if updated != 1:
        return False, "Query not found."
    return True, "Query updated."


# ---------------------------------------------------------------------------
# Allowlist
# ---------------------------------------------------------------------------


def add_to_allowlist(country):
    _execute(
        "INSERT INTO allowlist (country) VALUES (%s) ON CONFLICT DO NOTHING",
        (country,),
    )


def remove_from_allowlist(country):
    _execute("DELETE FROM allowlist WHERE country = %s", (country,))


def get_allowlist():
    """Return the allowed country codes. An empty list means every country is allowed."""
    return [
        row[0] for row in _fetchall("SELECT country FROM allowlist ORDER BY country")
    ]


def clear_allowlist():
    _execute("DELETE FROM allowlist")


# ---------------------------------------------------------------------------
# Parameters
# ---------------------------------------------------------------------------


def get_parameter(key):
    row = _fetchone("SELECT value FROM parameters WHERE key = %s", (key,))
    return row[0] if row else None


def set_parameter(key, value):
    _execute(
        "INSERT INTO parameters (key, value) VALUES (%s, %s) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        (key, str(value)),
    )


def set_parameters(values):
    """Upsert several parameters atomically."""
    with _get_pool().connection() as conn, conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO parameters (key, value) VALUES (%s, %s) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            [(k, str(v)) for k, v in values.items()],
        )


def get_all_parameters():
    return {row[0]: row[1] for row in _fetchall("SELECT key, value FROM parameters")}
