-- The GitHub repository was renamed to Suly-ms/deal-watcher: point the version check and the UI links at it.
-- Only the old default is replaced; a URL an admin changed is kept.
UPDATE parameters
SET value = 'https://github.com/Suly-ms/deal-watcher'
WHERE key = 'github_url'
  AND value = 'https://github.com/Suly-ms/Vinted-Notifications';
