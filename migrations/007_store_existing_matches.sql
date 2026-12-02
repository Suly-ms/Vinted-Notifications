-- Listings already online when a search starts are now stored (visible in the web UI) without notification.
ALTER TABLE items
    ADD COLUMN notified BOOLEAN NOT NULL DEFAULT TRUE;

-- Re-seed every search so its existing matching listings are stored. Seeding never notifies, and listings
-- already stored are skipped, so this sends nothing.
DELETE
FROM seen_items;

UPDATE queries
SET seeded_at = NULL;
