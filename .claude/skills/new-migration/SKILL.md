---
name: new-migration
description: Add a PostgreSQL schema or data migration (new column, table, index, parameter, default change). Use whenever a change needs the database schema or the parameters table to change.
---

# Add a migration

## Steps

1. List `migrations/`. Create `migrations/NNN_short_name.sql`, with `NNN` one higher than the last file (zero-padded, 3 digits).
2. Write plain SQL:
   - No `BEGIN`/`COMMIT`. The runner (`db.run_migrations`) applies all pending files in one transaction under an advisory lock and records them in `schema_migrations`.
   - Make it safe on existing data: `ADD COLUMN ... NOT NULL DEFAULT ...`, `IF NOT EXISTS`, backfills with `UPDATE`.
   - New parameters: `INSERT INTO parameters (key, value) VALUES (...) ON CONFLICT (key) DO NOTHING`.
   - Start with a one-line `--` comment that says why.
3. **Never edit a migration that is already committed or released.** Fix forward with a new file.
4. Update the SQL in `db.py` only (all SQL lives there, `%s` placeholders only). Check `_ITEM_COLUMNS` and the row indexes used by `web_ui_plugin/web_ui.py` if you change a SELECT.
5. Update `DESIGN.md` (data model section) if a table or column changes.
6. Add or update tests in `tests/test_db.py`, then run the `test` skill. The test fixture recreates the schema, so every migration runs from scratch.

## Example

```sql
-- Per-search banwords ("title must not contain"), in addition to the global banwords.
ALTER TABLE queries
    ADD COLUMN excluded_words TEXT[] NOT NULL DEFAULT '{}';
```

The running stack applies new migrations at startup: `docker compose up -d --build`.
