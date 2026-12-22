#!/usr/bin/env bash
# Usage: sudo /usr/local/sbin/lofi-restore /var/lofi/backups/lofi-backup-....tar.gz
set -euo pipefail
ARCHIVE="${1:?Usage: lofi-restore <backup.tar.gz>}"
[ "$(id -u)" = 0 ] || { echo "Run as root" >&2; exit 1; }
[ -f "$ARCHIVE" ] || { echo "No such file: $ARCHIVE"; exit 1; }

install -d -o root -g root -m 700 /var/lofi/backups
STAGE=$(mktemp -d /var/lofi/backups/restore.XXXXXX)
BACKEND_WAS_ACTIVE=0
BACKEND_STOPPED=0
RESTORE_OK=0
cleanup() {
  rc=$?
  set +e
  if [ "$RESTORE_OK" != 1 ] && [ "$BACKEND_STOPPED" = 1 ]; then
    echo "Restore did not complete; restoring the pre-restore snapshot..." >&2
    if [ -d "$STAGE/rollback" ]; then
      install -d /opt/lofi/backend /var/lofi
      cp -a "$STAGE/rollback/.env" /opt/lofi/backend/.env
      cp -a "$STAGE/rollback/lofi.db" /var/lofi/lofi.db
      rm -rf /var/lofi/projects
      cp -a "$STAGE/rollback/projects" /var/lofi/projects
      chown lofi:lofi /opt/lofi/backend/.env /var/lofi/lofi.db
      chown -R lofi:lofi /var/lofi/projects
      chmod 600 /opt/lofi/backend/.env
      chmod 600 /var/lofi/lofi.db
    fi
  fi
  if [ "$BACKEND_STOPPED" = 1 ] && [ "$BACKEND_WAS_ACTIVE" = 1 ]; then
    systemctl start lofi-backend || echo "WARNING: could not start lofi-backend" >&2
  fi
  rm -rf -- "$STAGE"
  exit "$rc"
}
trap cleanup EXIT

python3 - "$ARCHIVE" <<'PYEOF'
import sys, tarfile
from pathlib import PurePosixPath
required = {"opt/lofi/backend/.env", "var/lofi/lofi.db", "var/lofi/projects"}
found = set()
try:
    with tarfile.open(sys.argv[1], "r:gz") as archive:
        members = archive.getmembers()
        if len(members) > 200000:
            raise ValueError("too many archive entries")
        total = 0
        for member in members:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"unsafe archive path: {member.name}")
            allowed = member.name in required or member.name.startswith("var/lofi/projects/")
            if not allowed:
                raise ValueError(f"unexpected archive path: {member.name}")
            if member.issym():
                # Project repositories may legitimately contain symlinks. Allow only relative
                # targets that remain lexically inside var/lofi/projects; reject links anywhere
                # else and reject absolute/escaping targets before tar extracts anything.
                if not member.name.startswith("var/lofi/projects/"):
                    raise ValueError(f"symlink outside project source: {member.name}")
                target = PurePosixPath(member.linkname)
                if target.is_absolute():
                    raise ValueError(f"absolute symlink target: {member.name}")
                stack = list(PurePosixPath(member.name).parent.parts)
                for part in target.parts:
                    if part in ("", "."):
                        continue
                    if part == "..":
                        if len(stack) <= 3:
                            raise ValueError(f"symlink escapes project root: {member.name}")
                        stack.pop()
                    else:
                        stack.append(part)
            elif not (member.isdir() or member.isfile()):
                raise ValueError(f"unsupported archive entry type: {member.name}")
            total += max(0, member.size)
            if total > 20 * 1024 * 1024 * 1024:
                raise ValueError("archive expands beyond 20 GiB")
            if member.name in required:
                found.add(member.name)
except (OSError, tarfile.TarError, ValueError) as error:
    print(f"Invalid backup archive: {error}", file=sys.stderr)
    raise SystemExit(1)
missing = required - found
if missing:
    print(f"Backup is missing required entries: {', '.join(sorted(missing))}", file=sys.stderr)
    raise SystemExit(1)
PYEOF

tar --no-same-owner --no-same-permissions -xzf "$ARCHIVE" -C "$STAGE"
[ -f "$STAGE/opt/lofi/backend/.env" ] && [ -f "$STAGE/var/lofi/lofi.db" ] && [ -d "$STAGE/var/lofi/projects" ] || { echo "Backup contents incomplete" >&2; exit 1; }

read -r -p "This replaces the current LOFI database, config and project files. Type YES to continue: " CONFIRM
[ "$CONFIRM" = YES ] || { echo "Aborted."; exit 1; }

mkdir -p "$STAGE/rollback"
cp -a /opt/lofi/backend/.env "$STAGE/rollback/.env"
cp -a /var/lofi/lofi.db "$STAGE/rollback/lofi.db"
cp -a /var/lofi/projects "$STAGE/rollback/projects"
if systemctl is-active --quiet lofi-backend; then BACKEND_WAS_ACTIVE=1; fi
systemctl stop lofi-backend
BACKEND_STOPPED=1

install -d /opt/lofi/backend /var/lofi
cp "$STAGE/opt/lofi/backend/.env" "$STAGE/new.env"
cp "$STAGE/var/lofi/lofi.db" "$STAGE/new.db"
chmod 600 "$STAGE/new.env" "$STAGE/new.db"
chown lofi:lofi "$STAGE/new.env" "$STAGE/new.db"
mv -f "$STAGE/new.env" /opt/lofi/backend/.env
mv -f "$STAGE/new.db" /var/lofi/lofi.db
mv /var/lofi/projects "$STAGE/old-projects"
mv "$STAGE/var/lofi/projects" /var/lofi/projects
chown -R lofi:lofi /var/lofi/projects

if [ "$BACKEND_WAS_ACTIVE" = 1 ]; then
  systemctl start lofi-backend
  for _ in $(seq 1 20); do
    if curl -fsS --max-time 2 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
      RESTORE_OK=1
      break
    fi
    sleep 1
  done
  [ "$RESTORE_OK" = 1 ] || { echo "Backend health check failed after restore" >&2; exit 1; }
else
  RESTORE_OK=1
fi
BACKEND_STOPPED=0
echo "Restore completed from $ARCHIVE."
