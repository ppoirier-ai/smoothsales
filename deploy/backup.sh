#!/bin/bash
# Nightly backup: both databases, kept 14 days. Add to root's crontab, for example:
#   30 3 * * * /opt/smoothsales/deploy/backup.sh >> /var/log/smoothsales-backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.env; set +a
DEST=${BACKUP_DIR:-/var/backups/smoothsales}; mkdir -p "$DEST"; chmod 700 "$DEST"
TS=$(date +%Y%m%d-%H%M)
for db in n8n sales_ops; do
  docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" -Fc "$db" > "$DEST/$db-$TS.dump"
done
find "$DEST" -name '*.dump' -mtime +14 -delete
echo "backup ok $TS"
