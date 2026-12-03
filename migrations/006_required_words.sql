-- Per-search "title must contain": every word must appear in the listing title (case and accents ignored).
ALTER TABLE queries
    ADD COLUMN required_words TEXT[] NOT NULL DEFAULT '{}';
