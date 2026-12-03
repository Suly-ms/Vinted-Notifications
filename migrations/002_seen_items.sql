-- Vinted's catalogue stopped exposing photo timestamps in September 2026, and "newest_first" order does not
-- follow listing ids. New listings are now detected per query as "id not seen before in this query's results".
-- A query is seeded by its first scrape: the listings already online are recorded without notification.

ALTER TABLE queries
    ADD COLUMN seeded_at TIMESTAMPTZ;

CREATE TABLE seen_items
(
    query_id BIGINT      NOT NULL REFERENCES queries (id) ON DELETE CASCADE,
    item     BIGINT      NOT NULL,
    seen_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (query_id, item)
);

CREATE INDEX seen_items_seen_at_idx ON seen_items (seen_at);

-- Upgrades: listings already notified count as seen, and queries that found items are already seeded.
INSERT INTO seen_items (query_id, item)
SELECT query_id, item
FROM items
ON CONFLICT DO NOTHING;

UPDATE queries
SET seeded_at = now()
WHERE id IN (SELECT DISTINCT query_id FROM items);

-- 20 results per scrape miss listings: Vinted refreshes search results in batches of more than 20.
UPDATE parameters
SET value = '96'
WHERE key = 'items_per_query'
  AND value = '20';
