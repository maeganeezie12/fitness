#!/usr/bin/env bash
# Daily snapshot of the DATABASE only (a few hundred KB). Photos are deliberately not copied here:
# keeping 14 copies of a photo folder would eat the disk. Copy data/photos to your PC now and then instead.
set -euo pipefail
APP=/opt/fitness_tracker
OUT=/root/backups
DB="$APP/data/fitness.db"
[ -f "$DB" ] || exit 0
mkdir -p "$OUT"
F="$OUT/fitness-$(date +%F).db"
"$APP/.venv/bin/python" - "$DB" "$F" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)          # safe even while the app is writing
dst.close(); src.close()
PY
gzip -f "$F"
find "$OUT" -name 'fitness-*.db.gz' -mtime +14 -delete
