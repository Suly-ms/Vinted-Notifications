-- Per-search banwords ("title must not contain"), in addition to the global banwords.
ALTER TABLE queries
    ADD COLUMN excluded_words TEXT[] NOT NULL DEFAULT '{}';
