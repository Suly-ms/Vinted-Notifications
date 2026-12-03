"""One-shot import of a 1.x SQLite database into PostgreSQL (2.x).

Usage, from the repository root, with DATABASE_URL pointing at the new database:

    python -m scripts.import_sqlite path/to/vinted_notifications.db

With Docker Compose, copy the old file into the container first:

    docker compose cp ./data/vinted_notifications.db deal-watcher:/tmp/old.db
    docker compose exec deal-watcher python -m scripts.import_sqlite /tmp/old.db

Imports queries, items, the allowlist and the settings that still exist in 2.x, into the first admin account. Telegram settings and the old
HTML message template are not imported. Safe to re-run: existing rows are kept.
"""

import argparse
import sqlite3
import sys

import core
import db

# System settings (parameters) and the admin's personal settings (user_settings).
IMPORTED_PARAMETERS = (
    "items_per_query",
    "query_refresh_delay",
    "proxy_list",
    "proxy_list_link",
    "check_proxies",
    "user_agents",
    "default_headers",
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("sqlite_path")
    args = parser.parse_args(argv)

    source = sqlite3.connect(f"file:{args.sqlite_path}?mode=ro", uri=True)
    db.wait_for_db()
    db.run_migrations()
    admin_id = db.first_admin_id()
    if admin_id is None:
        sys.exit(
            "Start the app once first: it creates the admin account the data is imported into."
        )

    query_ids = {}
    skipped_queries = 0
    for old_id, query, last_item, query_name in source.execute(
        "SELECT id, query, last_item, query_name FROM queries"
    ):
        try:
            normalized = core.normalize_query(query)
        except ValueError:
            skipped_queries += 1
            print(f"Skipping invalid query {old_id}: {query}", file=sys.stderr)
            continue
        db.add_query_to_db(normalized, query_name, user_id=admin_id)
        new_id = next(
            q[0] for q in db.get_queries(user_id=admin_id) if q[1] == normalized
        )
        if last_item:
            db.update_last_timestamp(new_id, int(last_item))
        query_ids[old_id] = new_id

    imported_items = 0
    for item, title, price, currency, timestamp, photo_url, query_id in source.execute(
        "SELECT item, title, price, currency, timestamp, photo_url, query_id FROM items"
    ):
        if query_id not in query_ids or timestamp is None:
            continue
        if db.add_item_to_db(
            id=int(item),
            title=title or "",
            query_id=query_ids[query_id],
            price=price,
            timestamp=int(timestamp),
            photo_url=photo_url,
            currency=currency or "EUR",
        ):
            imported_items += 1

    countries = 0
    for (country,) in source.execute("SELECT country FROM allowlist"):
        _, success = core.process_add_country(country, admin_id)
        countries += int(success)

    params = dict(source.execute("SELECT key, value FROM parameters").fetchall())
    db.set_parameters({k: params[k] for k in IMPORTED_PARAMETERS if params.get(k)})
    if params.get("banwords"):
        db.set_user_settings(admin_id, {"banwords": params["banwords"]})

    print(
        f"Imported {len(query_ids)} queries ({skipped_queries} skipped), "
        f"{imported_items} items, {countries} countries and settings."
    )
    print("Configure ntfy in the web UI: Telegram settings were not imported.")


if __name__ == "__main__":
    main()
