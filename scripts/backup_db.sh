#!/usr/bin/env bash
# SQLite bazaning onlayn zaxira nusxasi (servis to'xtatilmaydi). 14 kundan eskilari o'chiriladi.
# Cron: 30 2 * * * /opt/chatplace_21crm_bridge/scripts/backup_db.sh
set -euo pipefail
cd "$(dirname "$0")/.."
DB="${DB_PATH:-data/bridge.db}"
DIR="data/backups"
[ -f "$DB" ] || { echo "Baza topilmadi: $DB"; exit 0; }
mkdir -p "$DIR"
OUT="$DIR/bridge-$(date +%Y%m%d-%H%M%S).db"
sqlite3 "$DB" ".backup '$OUT'"
sqlite3 "$OUT" "PRAGMA integrity_check;" | grep -qx ok
chmod 600 "$OUT"
find "$DIR" -name 'bridge-*.db' -mtime +14 -delete
echo "OK: $OUT"
