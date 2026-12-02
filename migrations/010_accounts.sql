-- User accounts. Each account owns its searches, items, allowlist and personal settings (ntfy, eBay keys,
-- banwords, message template). The parameters table keeps the system settings, edited by admins only.

CREATE TABLE users
(
    id            BIGSERIAL PRIMARY KEY,
    username      TEXT        NOT NULL,
    -- NULL until the first start sets it from WEB_UI_USERNAME / WEB_UI_PASSWORD (bootstrap admin).
    password_hash TEXT,
    is_admin      BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX users_username_key ON users (lower(username));

CREATE TABLE user_settings
(
    user_id BIGINT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    key     TEXT   NOT NULL,
    value   TEXT   NOT NULL,
    PRIMARY KEY (user_id, key)
);

-- The existing data becomes the first admin's.
INSERT INTO users (username, is_admin)
VALUES ('admin', TRUE);

INSERT INTO user_settings (user_id, key, value)
SELECT u.id, p.key, p.value
FROM parameters p,
     users u
WHERE p.key IN ('ntfy_url', 'ntfy_topic', 'ntfy_token', 'ntfy_priority', 'banwords', 'message_template',
                'ebay_client_id', 'ebay_client_secret', 'ebay_min_interval');

INSERT INTO user_settings (user_id, key, value)
SELECT id, 'notifications_enabled', 'True'
FROM users;

DELETE
FROM parameters
WHERE key IN ('ntfy_url', 'ntfy_topic', 'ntfy_token', 'ntfy_priority', 'banwords', 'message_template',
              'ebay_client_id', 'ebay_client_secret', 'ebay_min_interval');

-- Searches: unique per account.
ALTER TABLE queries
    ADD COLUMN user_id BIGINT REFERENCES users (id) ON DELETE CASCADE;
UPDATE queries
SET user_id = (SELECT min(id) FROM users);
ALTER TABLE queries
    ALTER COLUMN user_id SET NOT NULL,
    DROP CONSTRAINT queries_query_key,
    ADD CONSTRAINT queries_user_query_key UNIQUE (user_id, query);

-- Items: two accounts watching the same listing each get it.
ALTER TABLE items
    ADD COLUMN user_id BIGINT REFERENCES users (id) ON DELETE CASCADE;
UPDATE items i
SET user_id = q.user_id
FROM queries q
WHERE q.id = i.query_id;
ALTER TABLE items
    ALTER COLUMN user_id SET NOT NULL,
    DROP CONSTRAINT items_source_item_key,
    ADD CONSTRAINT items_user_source_item_key UNIQUE (user_id, source, item);

CREATE INDEX items_user_timestamp_idx ON items (user_id, timestamp DESC);

-- Seller country allowlist: per account.
ALTER TABLE allowlist
    ADD COLUMN user_id BIGINT REFERENCES users (id) ON DELETE CASCADE;
UPDATE allowlist
SET user_id = (SELECT min(id) FROM users);
ALTER TABLE allowlist
    ALTER COLUMN user_id SET NOT NULL,
    DROP CONSTRAINT allowlist_pkey,
    ADD PRIMARY KEY (user_id, country);
