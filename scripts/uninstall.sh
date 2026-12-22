#!/usr/bin/env bash
# lofi — uninstaller. Removes lofi's own services, containers, network, nginx site and
# systemd units. Never touches: ports 3000/5643, /opt/duckdns (existing DuckDNS setup, if
# any), or /var/lofi/backups (your backups are kept by default).
#
# Usage: sudo /usr/local/sbin/lofi-uninstall
set -euo pipefail
LOFI_HOME=/opt/lofi
DATA_DIR=/var/lofi
ENV_FILE="$LOFI_HOME/backend/.env"

if [ "$(id -u)" != "0" ]; then echo "run as root: sudo /usr/local/sbin/lofi-uninstall"; exit 1; fi

echo "This will stop and remove lofi's backend, docker-proxy, project containers, its nginx"
echo "site, and its systemd units."
echo "It will NOT touch: ports 3000/5643, /opt/duckdns, or $DATA_DIR/backups (kept)."
echo "Deployed project containers (lofi-<slug>) will be stopped and removed along with their"
echo "source under $DATA_DIR/projects — take a backup first if you want to keep that:"
echo "  sudo /usr/local/sbin/lofi-backup"
echo
read -r -p "Type YES to continue: " CONFIRM
[ "$CONFIRM" = "YES" ] || { echo "Aborted — nothing was changed."; exit 0; }

echo "== stopping lofi's own services (not touching anything else) =="
systemctl stop lofi-backend 2>/dev/null || true
systemctl disable lofi-backend 2>/dev/null || true
systemctl disable --now lofi-tunnel 2>/dev/null || true
pkill -u lofi -f 'cloudflared tunnel' 2>/dev/null || true
rm -f /etc/systemd/system/lofi-tunnel.service
systemctl stop lofi-network-guard.service 2>/dev/null || true
systemctl disable lofi-network-guard.service 2>/dev/null || true
# harmless no-op if this installer never created its own duckdns timer (e.g. an existing
# /opt/duckdns setup was migrated instead) — rm -f below is also a no-op in that case
# Only stop the uniquely named timer created by this installer. Never touch a generic
# duckdns-update.timer/service that may belong to the operator or a pre-existing setup.
systemctl stop lofi-duckdns-update.timer 2>/dev/null || true
systemctl disable lofi-duckdns-update.timer 2>/dev/null || true
systemctl stop lofi-duckdns-update.service 2>/dev/null || true

if command -v docker >/dev/null 2>&1; then
  if [ -f /etc/lofi/install-id ]; then
    INSTALL_ID=$(cat /etc/lofi/install-id)
    echo "== removing this installation's own project containers only =="
    # both labels required: io.lofi.component=project alone is not enough to prove it's THIS
    # installation's container — a second, independent lofi install on this host would use the
    # same component label, and must never have its containers touched by this one's cleanup.
    docker ps -aq --filter "label=io.lofi.component=project" --filter "label=io.lofi.installation=${INSTALL_ID}" \
      | xargs -r docker rm -f >/dev/null 2>&1 || true
    if docker ps -a --format '{{.Names}}' | grep -Fxq docker-proxy; then
      OWNER=$(docker inspect --format '{{ index .Config.Labels "io.lofi.installation" }}' docker-proxy 2>/dev/null || echo "")
      COMPONENT=$(docker inspect --format '{{ index .Config.Labels "io.lofi.component" }}' docker-proxy 2>/dev/null || echo "")
      if [ "$OWNER" = "$INSTALL_ID" ] && [ "$COMPONENT" = "docker-proxy" ]; then
        docker rm -f docker-proxy >/dev/null
        echo "  removed docker-proxy (verified it belonged to this installation)"
      else
        echo "  [SKIP] a docker-proxy container exists but does not belong to this installation — left untouched"
      fi
    fi
    NET_OWNER=$(docker network inspect --format '{{ index .Labels "io.lofi.installation" }}' lofi-apps 2>/dev/null || echo "")
    if [ "$NET_OWNER" = "$INSTALL_ID" ]; then
      docker network rm lofi-apps >/dev/null 2>&1 || echo "  [SKIP] could not remove the lofi-apps network (containers from another source may still use it)"
    fi
  else
    echo "  [SKIP] no /etc/lofi/install-id found — cannot safely verify ownership of project containers, docker-proxy, or lofi-apps; leaving all of them untouched"
  fi
  if [ -n "${INSTALL_ID:-}" ]; then
    docker rmi "lofi-python-base-${INSTALL_ID}" "lofi-node-base-${INSTALL_ID}" >/dev/null 2>&1 || true
  fi
fi

echo "== restoring the exact pre-install nginx state =="
NGINX_STATE=/etc/lofi/nginx-state
if [ -f "$NGINX_STATE" ]; then
  if grep -q '^available=present$' "$NGINX_STATE" && ([ -e /etc/lofi/nginx-available.original ] || [ -L /etc/lofi/nginx-available.original ]) ; then
    rm -f /etc/nginx/sites-available/lofi.conf
    cp -a /etc/lofi/nginx-available.original /etc/nginx/sites-available/lofi.conf
  elif grep -q '^available=absent$' "$NGINX_STATE"; then
    rm -f /etc/nginx/sites-available/lofi.conf
  fi
  if grep -q '^enabled=present$' "$NGINX_STATE" && ([ -e /etc/lofi/nginx-enabled.original ] || [ -L /etc/lofi/nginx-enabled.original ]) ; then
    rm -f /etc/nginx/sites-enabled/lofi.conf
    cp -a /etc/lofi/nginx-enabled.original /etc/nginx/sites-enabled/lofi.conf
  elif grep -q '^enabled=absent$' "$NGINX_STATE"; then
    rm -f /etc/nginx/sites-enabled/lofi.conf
  fi
else
  echo "  [WARN] no Nginx ownership state found; leaving Nginx files untouched rather than guessing"
fi
if command -v nginx >/dev/null 2>&1; then
  if nginx -t >/dev/null 2>&1; then systemctl reload nginx 2>/dev/null || true
  else echo "  [WARN] restored Nginx config does not currently validate; Nginx was not reloaded"; fi
fi
echo "  NOTE: any Let's Encrypt certificate for this domain is left under /etc/letsencrypt (useful"
echo "        if you reinstall later); remove it yourself with 'certbot delete' if you don't want it."

echo "== removing systemd unit files =="
rm -f /etc/systemd/system/lofi-backend.service
rm -f /etc/systemd/system/lofi-network-guard.service
rm -f /etc/systemd/system/lofi-duckdns-update.service /etc/systemd/system/lofi-duckdns-update.timer
# Remove only firewall rules/chains named from this installation ID. The guard refuses to
# delete a chain containing any unexpected rule.
if [ -x /usr/local/sbin/lofi-network-guard ] && [ -f /etc/lofi/install-id ]; then
  /usr/local/sbin/lofi-network-guard --remove || echo "  [WARN] firewall cleanup incomplete; inspect the LOFI_* chains manually"
fi
rm -f /usr/local/sbin/lofi-network-guard
systemctl daemon-reload

echo "== removing the daily backup cron entry (backups already taken are kept) =="
CRON_LINE="0 3 * * * /usr/local/sbin/lofi-backup >> /var/log/lofi-backup.log 2>&1"
( crontab -u root -l 2>/dev/null | grep -Fvx "$CRON_LINE" || true ) | crontab -u root - 2>/dev/null || true

echo "== removing application files =="
rm -rf "$LOFI_HOME"
rm -f /usr/local/sbin/lofi-backup /usr/local/sbin/lofi-restore /usr/local/sbin/lofi-validate-config
# Keep /etc/lofi/install-id and Nginx original-state backups for audit/reinstall recovery.

cat <<EOF

Uninstalled. Kept on purpose, not deleted:
  - $DATA_DIR/backups          your database/config backups
  - $DATA_DIR/lofi.db           the live database file (delete yourself if you really want it gone)
  - /etc/letsencrypt              your HTTPS certificate, in case you reinstall later
  - /etc/lofi/                   installation identity and original Nginx state/backups
  - /opt/duckdns                  your pre-existing DuckDNS setup, if any — never touched
  - ports 3000 and 5643           not touched at any point, before or during this uninstall

To fully wipe everything, including backups and the database:
  sudo rm -rf /var/lofi /etc/lofi
  sudo /usr/local/sbin/lofi-uninstall   (itself, if you kept a copy — this uninstalls itself with the files above)
EOF
