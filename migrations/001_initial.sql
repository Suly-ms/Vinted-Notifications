-- Initial PostgreSQL schema (v2.0.0).
-- Migrations run inside a single transaction managed by db.run_migrations():
-- do not add BEGIN/COMMIT here.

CREATE TABLE queries
(
    id         BIGSERIAL PRIMARY KEY,
    query      TEXT        NOT NULL UNIQUE,
    query_name TEXT,
    last_item  BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE items
(
    id        BIGSERIAL PRIMARY KEY,
    item      BIGINT NOT NULL UNIQUE,
    title     TEXT   NOT NULL,
    price     NUMERIC(12, 2),
    currency  TEXT,
    timestamp BIGINT NOT NULL,
    photo_url TEXT,
    query_id  BIGINT NOT NULL REFERENCES queries (id) ON DELETE CASCADE
);

CREATE INDEX items_timestamp_idx ON items (timestamp DESC);
CREATE INDEX items_query_id_timestamp_idx ON items (query_id, timestamp DESC);

CREATE TABLE allowlist
(
    country CHAR(2) PRIMARY KEY CHECK (country ~ '^[A-Z]{2}$')
);

CREATE TABLE parameters
(
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

INSERT INTO parameters (key, value)
VALUES ('ntfy_enabled', 'False'),
       ('ntfy_url', 'https://ntfy.sh'),
       -- Random, hard-to-guess default topic: topics on public ntfy servers are readable by anyone who knows the name.
       ('ntfy_topic', 'vinted-' || substr(md5(random()::text || clock_timestamp()::text), 1, 20)),
       ('ntfy_token', ''),
       ('ntfy_priority', '3'),
       ('ntfy_process_running', 'False'),

       ('rss_enabled', 'False'),
       ('rss_port', '8080'),
       ('rss_max_items', '100'),
       ('rss_process_running', 'False'),

       ('github_url', 'https://github.com/Suly-ms/Vinted-Notifications'),

       ('items_per_query', '20'),
       ('query_refresh_delay', '60'),
       ('banwords', ''),

       ('proxy_list', ''),
       ('proxy_list_link', ''),
       ('check_proxies', 'False'),
       ('last_proxy_check_time', '0'),

       ('message_template', E'💶 {price}\n🛍️ {brand}\n📏 {size}'),
       ('user_agents', '[
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:145.0) Gecko/20100101 Firefox/145.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15"
]'),
       ('default_headers',
        '{"Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9"}');
