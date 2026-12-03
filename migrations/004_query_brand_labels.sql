-- Searches are now built in the web UI. Brand filters are stored in the query URL as ids; keep their names
-- (id -> title) to display and edit them without calling Vinted again.

ALTER TABLE queries
    ADD COLUMN brand_labels JSONB NOT NULL DEFAULT '{}'::jsonb;
