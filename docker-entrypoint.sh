#!/usr/bin/env sh
set -eu

APP_UID="${APP_UID:-10001}"
APP_GID="${APP_GID:-10001}"

mkdir -p /app/logs

# Only chown when ownership differs (fast on big volumes)
if [ "$(stat -c '%u' /app/logs)" != "$APP_UID" ]; then
  chown -R "$APP_UID:$APP_GID" /app/logs
fi

umask 0027

# Drop privileges and exec the app (it becomes PID 1 and receives SIGTERM from docker stop)
exec gosu "$APP_UID:$APP_GID" "$@"
