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
from psycopg.types.json import Jsonb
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


def is_item_in_db_by_id(item_id, source="vinted"):
    return (
        _fetchone(
            "SELECT 1 FROM items WHERE source = %s AND item = %s",
            (source, str(item_id)),
        )
        is not None
    )


def get_last_timestamp(query_id):
    row = _fetchone("SELECT last_item FROM queries WHERE id = %s", (query_id,))
    return row[0] if row else None


def update_last_timestamp(query_id, timestamp):
    _execute(
        "UPDATE queries SET last_item = GREATEST(COALESCE(last_item, 0), %s) WHERE id = %s",
        (timestamp, query_id),
    )


def is_query_seeded(query_id, source="vinted"):
    """True once the first scrape of this query on ``source`` is done."""
    row = _fetchone(
        "SELECT %s = ANY(seeded_sources) FROM queries WHERE id = %s", (source, query_id)
    )
    return bool(row and row[0])


def mark_query_seeded(query_id, source="vinted"):
    _execute(
        "UPDATE queries SET seeded_sources = array_append(seeded_sources, %s) "
        "WHERE id = %s AND NOT %s = ANY(seeded_sources)",
        (source, query_id, source),
    )


def filter_unseen(query_id, item_ids, source="vinted"):
    """Return the subset of ``item_ids`` (as strings) never seen in this query's results on ``source``."""
    item_ids = [str(i) for i in item_ids]
    if not item_ids:
        return set()
    seen = {
        row[0]
        for row in _fetchall(
            "SELECT item FROM seen_items WHERE query_id = %s AND source = %s AND item = ANY(%s)",
            (query_id, source, item_ids),
        )
    }
    return set(item_ids) - seen


def mark_seen(query_id, item_ids, source="vinted"):
    item_ids = [str(i) for i in item_ids]
    if not item_ids:
        return
    _execute(
        "INSERT INTO seen_items (query_id, source, item) SELECT %s, %s, unnest(%s::text[]) "
        "ON CONFLICT (query_id, source, item) DO UPDATE SET seen_at = now()",
        (query_id, source, item_ids),
    )


def prune_seen_items(days=30):
    """Forget listings not seen for ``days`` days. Returns the number of rows deleted."""
    return _execute(
        "DELETE FROM seen_items WHERE seen_at < now() - make_interval(days => %s)",
        (days,),
    )


def add_item_to_db(
    id,
    title,
    query_id,
    price,
    timestamp,
    photo_url,
    currency="EUR",
    service_fee=None,
    total_price=None,
    notified=True,
    source="vinted",
    url=None,
    shipping=None,
):
    """Insert an item and advance the query's last timestamp. Returns False if the item already existed.

    ``notified`` is False for listings that were already online when the search started. Ids are unique per
    ``source``.
    """
    with _get_pool().connection() as conn:
        inserted = conn.execute(
            "INSERT INTO items (item, title, price, currency, timestamp, photo_url, query_id, "
            "service_fee, total_price, notified, source, url, shipping) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (source, item) DO NOTHING",
            (
                str(id),
                title,
                price,
                currency,
                timestamp,
                photo_url,
                query_id,
                service_fee,
                total_price,
                notified,
                source,
                url,
                shipping,
            ),
        ).rowcount
        conn.execute(
            "UPDATE queries SET last_item = GREATEST(COALESCE(last_item, 0), %s) WHERE id = %s",
            (timestamp, query_id),
        )
    return inserted == 1


_ITEM_COLUMNS = (
    "i.item, i.title, i.price, i.currency, i.timestamp, q.query, i.photo_url, q.query_name, "
    "i.total_price, i.notified, i.source, i.url, i.shipping, i.service_fee"
)


# Allowed sort orders for get_items(). Keys come from the web UI; never interpolate user input into SQL.
ITEM_SORTS = {
    "newest": "i.timestamp DESC, i.id DESC",
    "oldest": "i.timestamp ASC, i.id ASC",
    "price_asc": "COALESCE(i.total_price, i.price) ASC NULLS LAST, i.timestamp DESC",
    "price_desc": "COALESCE(i.total_price, i.price) DESC NULLS LAST, i.timestamp DESC",
}


def get_items(limit=50, query_id=None, sort="newest"):
    """Return items as tuples (item, title, price, currency, timestamp, query, photo_url, query_name,
    total_price, notified, source, url, shipping, service_fee). ``sort`` is a key of ITEM_SORTS (prices sort on the total when known).
    """
    order_by = ITEM_SORTS.get(sort, ITEM_SORTS["newest"])
    where = "WHERE i.query_id = %s " if query_id is not None else ""
    params = (query_id, limit) if query_id is not None else (limit,)
    return _fetchall(
        f"SELECT {_ITEM_COLUMNS} FROM items i JOIN queries q ON i.query_id = q.id "
        f"{where}ORDER BY {order_by} LIMIT %s",
        params,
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


def add_query_to_db(
    query,
    name=None,
    brand_labels=None,
    seller_countries=None,
    required_words=None,
    excluded_words=None,
    sources=None,
    source_options=None,
):
    """Insert a query. ``brand_labels`` maps brand id -> title; ``sources`` lists source names (default Vinted)
    and ``source_options`` maps a source name to its options. Returns False if it already existed.
    """
    labels = {str(k): v for k, v in (brand_labels or {}).items()}
    return (
        _execute(
            "INSERT INTO queries (query, query_name, brand_labels, seller_countries, "
            "required_words, excluded_words, sources, source_options) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (query) DO NOTHING",
            (
                query,
                name,
                Jsonb(labels),
                list(seller_countries or []),
                list(required_words or []),
                list(excluded_words or []),
                list(sources or ["vinted"]),
                Jsonb(source_options or {}),
            ),
        )
        == 1
    )


def get_query_sources(query_id=None):
    """``(sources, source_options)`` of one query, or ``{query_id: (sources, source_options)}`` for all."""
    if query_id is not None:
        row = _fetchone(
            "SELECT sources, source_options FROM queries WHERE id = %s", (query_id,)
        )
        return (list(row[0]), row[1] or {}) if row else (["vinted"], {})
    return {
        row[0]: (list(row[1]), row[2] or {})
        for row in _fetchall("SELECT id, sources, source_options FROM queries")
    }


def get_excluded_words(query_id=None):
    """Per-search banwords of one query (list), or of every query ({query_id: list})."""
    if query_id is not None:
        row = _fetchone("SELECT excluded_words FROM queries WHERE id = %s", (query_id,))
        return list(row[0]) if row else []
    return {
        row[0]: list(row[1])
        for row in _fetchall("SELECT id, excluded_words FROM queries")
    }


def get_required_words(query_id=None):
    """Required title words of one query (list), or of every query ({query_id: list})."""
    if query_id is not None:
        row = _fetchone("SELECT required_words FROM queries WHERE id = %s", (query_id,))
        return list(row[0]) if row else []
    return {
        row[0]: list(row[1])
        for row in _fetchall("SELECT id, required_words FROM queries")
    }


def get_seller_countries(query_id=None):
    """Seller country filter of one query (list), or of every query ({query_id: list})."""
    if query_id is not None:
        row = _fetchone(
            "SELECT seller_countries FROM queries WHERE id = %s", (query_id,)
        )
        return list(row[0]) if row else []
    return {
        row[0]: list(row[1])
        for row in _fetchall("SELECT id, seller_countries FROM queries")
    }


def get_brand_labels():
    """Return {query_id: {brand_id (str): title}} for every query."""
    return {
        row[0]: row[1] or {}
        for row in _fetchall("SELECT id, brand_labels FROM queries")
    }


def remove_query_from_db(query_id):
    """Delete a query and, by cascade, its items. Returns False if it did not exist."""
    return _execute("DELETE FROM queries WHERE id = %s", (query_id,)) == 1


def remove_all_queries_from_db():
    _execute("DELETE FROM queries")


def update_query_in_db(
    query_id,
    query,
    name,
    brand_labels=None,
    seller_countries=None,
    required_words=None,
    excluded_words=None,
    sources=None,
    source_options=None,
):
    """Returns (success, message).

    When the search itself changes (URL, words, seller countries, sources or source options), its stored items
    and seen listings are deleted and it is re-seeded on the next scrape. Renaming only keeps everything.
    """
    try:
        with _get_pool().connection() as conn:
            old = conn.execute(
                "SELECT query, required_words, excluded_words, seller_countries, sources, source_options "
                "FROM queries WHERE id = %s FOR UPDATE",
                (query_id,),
            ).fetchone()
            if old is None:
                return False, "Query not found."
            new_values = (
                query,
                required_words,
                excluded_words,
                seller_countries,
                sources,
                source_options,
            )
            search_changed = any(
                (
                    new is not None and list(new) != list(current)
                    if isinstance(new, list | tuple)
                    else new is not None and new != current
                )
                for new, current in zip(new_values, old, strict=True)
            )
            conn.execute(
                "UPDATE queries SET query = %s, query_name = %s WHERE id = %s",
                (query, name, query_id),
            )
            if sources is not None:
                conn.execute(
                    "UPDATE queries SET sources = %s WHERE id = %s",
                    (list(sources), query_id),
                )
            if source_options is not None:
                conn.execute(
                    "UPDATE queries SET source_options = %s WHERE id = %s",
                    (Jsonb(source_options), query_id),
                )
            if excluded_words is not None:
                conn.execute(
                    "UPDATE queries SET excluded_words = %s WHERE id = %s",
                    (list(excluded_words), query_id),
                )
            if required_words is not None:
                conn.execute(
                    "UPDATE queries SET required_words = %s WHERE id = %s",
                    (list(required_words), query_id),
                )
            if seller_countries is not None:
                conn.execute(
                    "UPDATE queries SET seller_countries = %s WHERE id = %s",
                    (list(seller_countries), query_id),
                )
            if brand_labels is not None:
                conn.execute(
                    "UPDATE queries SET brand_labels = %s WHERE id = %s",
                    (Jsonb({str(k): v for k, v in brand_labels.items()}), query_id),
                )
            if search_changed:
                conn.execute("DELETE FROM items WHERE query_id = %s", (query_id,))
                conn.execute("DELETE FROM seen_items WHERE query_id = %s", (query_id,))
                conn.execute(
                    "UPDATE queries SET seeded_sources = '{}', last_item = NULL WHERE id = %s",
                    (query_id,),
                )
    except psycopg.errors.UniqueViolation:
        return False, "Another search already has exactly these filters."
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
