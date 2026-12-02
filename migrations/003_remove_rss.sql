-- The RSS feed was removed in favour of ntfy notifications.

DELETE
FROM parameters
WHERE key IN ('rss_enabled', 'rss_port', 'rss_max_items', 'rss_process_running');
