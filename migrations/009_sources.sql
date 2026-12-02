-- Searches can run on several marketplaces (sources): Vinted and eBay for now.
-- A search keeps its definition in queries.query (a Vinted-style catalog URL); each ticked source translates it.

ALTER TABLE queries
    ADD COLUMN sources        TEXT[] NOT NULL DEFAULT '{vinted}',
    ADD COLUMN source_options JSONB  NOT NULL DEFAULT '{}',
    -- Sources whose first scrape is done: seeding is per source, so adding eBay later notifies nothing old.
    ADD COLUMN seeded_sources TEXT[] NOT NULL DEFAULT '{}';

UPDATE queries
SET seeded_sources = '{vinted}'
WHERE seeded_at IS NOT NULL;

ALTER TABLE queries
    DROP COLUMN seeded_at;

-- Listing ids are only unique within a source, and eBay ids are not numbers.
ALTER TABLE items
    DROP CONSTRAINT items_item_key,
    ALTER COLUMN item TYPE TEXT USING item::text,
    ADD COLUMN source   TEXT NOT NULL DEFAULT 'vinted',
    ADD COLUMN url      TEXT,
    ADD COLUMN shipping NUMERIC(12, 2),
    ADD CONSTRAINT items_source_item_key UNIQUE (source, item);

ALTER TABLE seen_items
    DROP CONSTRAINT seen_items_pkey,
    ALTER COLUMN item TYPE TEXT USING item::text,
    ADD COLUMN source TEXT NOT NULL DEFAULT 'vinted',
    ADD PRIMARY KEY (query_id, source, item);

INSERT INTO parameters (key, value)
VALUES ('ebay_client_id', ''),
       ('ebay_client_secret', ''),
       -- The Browse API allows 5,000 calls a day by default: one search per query every 5 minutes.
       ('ebay_min_interval', '300')
ON CONFLICT (key) DO NOTHING;

-- The default notification no longer assumes Vinted fees. Custom templates are left untouched.
UPDATE parameters
SET value = E'💶 {total} ({price} {costs})\n🛍️ {brand}\n📏 {size}\n🏪 {source}'
WHERE key = 'message_template'
  AND value = E'💶 {price} + {fee} protection = {total} (+ shipping)\n🛍️ {brand}\n📏 {size}';
