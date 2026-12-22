#!/usr/bin/env bash
# Consistent SQLite + config + project-source backup. Runs as root via cron or manually.
set -euo pipefail
BACKUP_DIR=/var/lofi/backups
KEEP=7
STAMP=$(date +%Y%m%d-%H%M%S)
OUT="$BACKUP_DIR/lofi-backup-$STAMP.tar.gz"
STAGE=$(mktemp -d "$BACKUP_DIR/.backup.XXXXXX")
cleanup() { rm -rf -- "$STAGE"; }
trap cleanup EXIT

install -d -o root -g root -m 700 "$BACKUP_DIR"
mkdir -p "$STAGE/opt/lofi/backend" "$STAGE/var/lofi/projects"
[ -f /opt/lofi/backend/.env ] || { echo "Missing /opt/lofi/backend/.env" >&2; exit 1; }
[ -f /var/lofi/lofi.db ] || { echo "Missing /var/lofi/lofi.db" >&2; exit 1; }
[ -d /var/lofi/projects ] || { echo "Missing /var/lofi/projects" >&2; exit 1; }
cp -a /opt/lofi/backend/.env "$STAGE/opt/lofi/backend/.env"
# SQLite's backup API produces a transactionally consistent snapshot without stopping the API.
python3 - /var/lofi/lofi.db "$STAGE/var/lofi/lofi.db" <<'PYEOF'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=30)
dst = sqlite3.connect(sys.argv[2])
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
PYEOF
cp -a /var/lofi/projects/. "$STAGE/var/lofi/projects/"
tar -czf "$OUT" -C "$STAGE" opt/lofi/backend/.env var/lofi/lofi.db var/lofi/projects
chmod 600 "$OUT"
echo "Backup written to $OUT"
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'lofi-backup-*.tar.gz' -printf '%T@ %p\n' | sort -nr | tail -n +$((KEEP+1)) | cut -d' ' -f2- | while IFS= read -r old; do [ -n "$old" ] && rm -f -- "$old"; done
echo "Kept the newest $KEEP backups in $BACKUP_DIR"
