#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_DIR="${PLANNER_BACKUP_DIR:-$HOME/backups/music-practice-planner}"
BACKUP_SCRIPT="$SCRIPT_DIR/backup_data.py"
BACKUP_LOG="$BACKUP_DIR/backup.log"
CRON_LINE="23 3 * * * /usr/bin/python3 $BACKUP_SCRIPT >> $BACKUP_LOG 2>&1"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
touch "$BACKUP_LOG"
chmod 600 "$BACKUP_LOG"

CURRENT_CRON="$(crontab -l 2>/dev/null || true)"
if ! grep -Fq "$BACKUP_SCRIPT" <<< "$CURRENT_CRON"; then
  {
    if [ -n "$CURRENT_CRON" ]; then
      printf '%s\n' "$CURRENT_CRON"
    fi
    printf '%s\n' "$CRON_LINE"
  } | crontab -
fi

/usr/bin/python3 "$BACKUP_SCRIPT"
printf 'Daily backup scheduled for 03:23; archives older than 30 days are removed.\n'
