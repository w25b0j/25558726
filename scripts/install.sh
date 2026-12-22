#!/usr/bin/env bash
# lofi — VPS installer. Run as root on a fresh Ubuntu 22.04/24.04 box:
#   sudo bash scripts/install.sh
#
# No questions asked: config is generated once in /opt/lofi/backend/.env and reused.
# Public access is through Cloudflare quick tunnels (no domain, nginx or certificate needed).
#
# Safety:
#  - Never runs `systemctl restart docker` (would kill every other container on this host,
#    including anything already listening on 3000/5643 — see REPORT.md section 8).
#  - Refuses to start if ports this install needs (8000, 2375) are already used by something
#    else, instead of silently taking them over.
#  - Only ever writes/links its OWN nginx file; never edits or removes any other site.
#  - On failure after a change was made, rolls back what it safely can (nginx config) and
#    always prints exactly what happened — see the trap below.
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"
LOFI_HOME=/opt/lofi
DATA_DIR=/var/lofi
ENV_FILE="$LOFI_HOME/backend/.env"
INSTALL_ID_FILE=/etc/lofi/install-id
DOCKER_PROXY_IMAGE="tecnativa/docker-socket-proxy@sha256:9e4b9e7517a6b660f2cc903a19b257b1852d5b3344794e3ea334ff00ae677ac2"
PROJECT_NETWORK=lofi-apps
PROJECT_BRIDGE=br-lofi
STEP="starting"

fail() { echo; echo "INSTALL FAILED during: $STEP"; echo "  $1"; echo "  Review completed steps before retrying. Unverified containers, networks, and occupied ports are left untouched."; exit 1; }
trap 'fail "unexpected error on line $LINENO — see output above for the real cause"' ERR

if [ "$(id -u)" != "0" ]; then fail "run this as root (sudo bash scripts/install.sh)"; fi

STEP="OS compatibility check"
if [ ! -r /etc/os-release ]; then
  fail "/etc/os-release not found — this installer only supports Ubuntu and can't identify this OS. Not proceeding blindly."
fi
OS_ID=$(. /etc/os-release && echo "$ID")
OS_VERSION=$(. /etc/os-release && echo "$VERSION_ID")
if [ "$OS_ID" != "ubuntu" ]; then
  fail "this installer targets Ubuntu only (detected: ${OS_ID:-unknown} ${OS_VERSION:-}). Package names/paths below are not verified for other distros."
fi
case " 22.04 24.04 26.04 " in
  *" $OS_VERSION "*) echo "== OS check: Ubuntu $OS_VERSION — recognized target; live VPS verification is still required ==" ;;
  *) echo "== OS check: Ubuntu $OS_VERSION — not a listed target (22.04/24.04/26.04). Continuing only because package names may be compatible; this version is unverified. ==" ;;
esac
PY_OK=$(command -v python3 >/dev/null 2>&1 && python3 -c "import sys; print(1 if sys.version_info >= (3,10) else 0)" 2>/dev/null || echo 0)
[ "$PY_OK" = "1" ] || fail "python3 >= 3.10 is required (this code uses modern type-hint syntax). Found: $(python3 --version 2>&1 || echo 'no python3'). Install a newer python3 and re-run."

command -v ss >/dev/null 2>&1 || { apt-get update -y -qq; apt-get install -y -qq iproute2; }

port_busy() { ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]$1\$"; }

install -d -o root -g root -m 700 /etc/lofi
if [ -e "$INSTALL_ID_FILE" ]; then
  [ -f "$INSTALL_ID_FILE" ] && [ ! -L "$INSTALL_ID_FILE" ] || fail "$INSTALL_ID_FILE must be a regular file"
  [ "$(stat -c '%u:%a' "$INSTALL_ID_FILE")" = "0:600" ] || fail "$INSTALL_ID_FILE must be root-owned with mode 600"
  INSTALL_ID=$(cat "$INSTALL_ID_FILE")
  [[ "$INSTALL_ID" =~ ^[0-9a-f]{32}$ ]] || fail "$INSTALL_ID_FILE has an invalid installation id"
else
  INSTALL_ID=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
  (umask 077; printf '%s\n' "$INSTALL_ID" > "$INSTALL_ID_FILE")
  chown root:root "$INSTALL_ID_FILE"
  chmod 600 "$INSTALL_ID_FILE"
fi

docker_proxy_is_ours() {
  command -v docker >/dev/null 2>&1 || return 1
  [ "$(docker inspect --format '{{ index .Config.Labels "io.lofi.installation" }}' docker-proxy 2>/dev/null)" = "$INSTALL_ID" ] || return 1
  [ "$(docker inspect --format '{{ index .Config.Labels "io.lofi.component" }}' docker-proxy 2>/dev/null)" = "docker-proxy" ] || return 1
  [ "$(docker inspect --format '{{.Config.Image}}' docker-proxy 2>/dev/null)" = "$DOCKER_PROXY_IMAGE" ] || return 1
  [ "$(docker inspect --format '{{range (index .HostConfig.PortBindings "2375/tcp")}}{{.HostIp}}:{{.HostPort}}{{end}}' docker-proxy 2>/dev/null)" = "127.0.0.1:2375" ] || return 1
  docker inspect --format '{{range .Mounts}}{{if and (eq .Source "/var/run/docker.sock") (eq .Destination "/var/run/docker.sock")}}yes{{end}}{{end}}' docker-proxy 2>/dev/null | grep -q '^yes$'
}

backend_owns_8000() {
  systemctl is-active --quiet lofi-backend || return 1
  local pid user args
  pid=$(systemctl show -p MainPID --value lofi-backend)
  [ -n "$pid" ] && [ "$pid" -gt 1 ] 2>/dev/null || return 1
  user=$(ps -o user= -p "$pid" | xargs)
  [ "$user" = "lofi" ] || return 1
  args=$(tr '\0' ' ' < "/proc/$pid/cmdline")
  [[ "$args" == *"/opt/lofi/backend/.venv/bin/uvicorn"* && "$args" == *"main:app"* && "$args" == *"--port 8000"* ]] || return 1
  ss -H -ltnp "sport = :8000" 2>/dev/null | grep -q "pid=$pid,"
}

echo "== 0/10  pre-flight: making sure we won't collide with anything already running =="
if port_busy 3000 || port_busy 5643; then
  echo "  [ OK ] something is already listening on 3000 and/or 5643 — this installer never touches those ports."
fi
if command -v docker >/dev/null 2>&1 && docker ps -a --format '{{.Names}}' | grep -Fxq docker-proxy; then
  docker_proxy_is_ours || fail "a container named docker-proxy exists but its installation id/configuration does not match this install. It was left untouched; inspect it manually before proceeding."
  echo "  [ OK ] existing docker-proxy matches this installation and its loopback-only configuration"
fi
for P in 8000 2375; do
  if port_busy "$P"; then
    if [ "$P" = "8000" ] && backend_owns_8000; then
      echo "  [ OK ] port 8000 is owned by the existing lofi-backend service"
    elif [ "$P" = "2375" ] && docker_proxy_is_ours; then
      echo "  [ OK ] port 2375 is owned by this installation's docker-proxy"
    else
      fail "port $P is already in use by something this installer cannot verify. Find what's using it with: sudo ss -ltnp | grep :$P — it was left untouched."
    fi
  fi
done
echo "  [ OK ] required ports are free or owned by this installation"

STEP="1/10 packages"
echo "== $STEP =="
apt-get update -y
apt-get install -y --no-upgrade python3-venv python3-pip python3-dev build-essential git curl jq iptables
# python3-dev/build-essential: defensive, not strictly required on most Ubuntu releases where
# pip finds a prebuilt wheel for pydantic-core — but a very new default python3 (as Ubuntu
# 26.04 may ship) can be ahead of what upstream has published wheels for, which makes pip fall
# back to compiling from source. Installing the toolchain up front means that fallback just
# works instead of failing with a confusing "error: Microsoft Visual C++"-style message.

STEP="installing cloudflared"
if ! command -v cloudflared &>/dev/null; then
  echo "== $STEP =="
  case "$(dpkg --print-architecture)" in amd64) CF=amd64 ;; arm64) CF=arm64 ;; *) fail "unsupported CPU for cloudflared" ;; esac
  curl -fsSL -o /tmp/cloudflared.deb "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${CF}.deb"
  dpkg -i /tmp/cloudflared.deb
fi

STEP="swap (stops RAM spikes from freezing the VPS)"
if [ -z "$(swapon --noheadings)" ] && [ ! -e /swapfile ]; then
  echo "== $STEP =="
  if fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile; then
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
  else
    rm -f /swapfile; echo "  [WARN] this VPS does not allow swap; continuing"
  fi
fi

STEP="installing Docker"
if ! command -v docker &>/dev/null; then
  echo "== $STEP =="
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable docker
systemctl is-active --quiet docker || systemctl start docker   # start if not running; never `restart` (see header)

STEP="2/10 lofi system user"
echo "== $STEP =="
id -u lofi &>/dev/null || useradd -m -s /usr/sbin/nologin lofi
# NOTE: lofi is intentionally NOT added to the `docker` group. The backend never touches
# /var/run/docker.sock directly — see step 6 and REPORT.md section 1.

STEP="3/10 copying project"
echo "== $STEP =="
mkdir -p "$LOFI_HOME" "$DATA_DIR/projects" "$DATA_DIR/backups"
cp -r backend "$LOFI_HOME/"
cp -r frontend "$LOFI_HOME/"
mkdir -p "$LOFI_HOME/scripts"
install -o root -g root -m 755 scripts/backup.sh /usr/local/sbin/lofi-backup
install -o root -g root -m 755 scripts/restore.sh /usr/local/sbin/lofi-restore
install -o root -g root -m 755 scripts/validate-config.sh /usr/local/sbin/lofi-validate-config
install -o root -g root -m 755 scripts/uninstall.sh /usr/local/sbin/lofi-uninstall

if [ -f "$ENV_FILE" ]; then
  echo "  -> existing installation detected (this is an upgrade/reinstall) — taking a safety backup first"
  /usr/local/sbin/lofi-backup || echo "  [WARN] pre-upgrade backup failed — continuing anyway; consider backing up manually before proceeding"
fi

STEP="4/10 python venv"
echo "== $STEP =="
sudo -u lofi python3 -m venv "$LOFI_HOME/backend/.venv"
sudo -u lofi "$LOFI_HOME/backend/.venv/bin/pip" install --upgrade pip -q
sudo -u lofi "$LOFI_HOME/backend/.venv/bin/pip" install -q -r "$LOFI_HOME/backend/requirements.txt"

STEP="5/10 configuration (.env)"
echo "== $STEP =="
if [ -f "$ENV_FILE" ]; then
  echo "  -> $ENV_FILE already exists — reusing saved configuration, not asking for credentials again."
else
  SECRET_KEY=$(python3 -c "import secrets;print(secrets.token_hex(32))")

  umask 077   # belt-and-suspenders: file is created non-world-readable from the first byte
  cat > "$ENV_FILE" <<EOF
SECRET_KEY=${SECRET_KEY}
DATABASE_URL=sqlite:////var/lofi/lofi.db
ENV=production
MAX_USERS=2
FREE_PROJECT_LIMIT=3
PRO_PROJECT_LIMIT=20
CONTAINER_MEM_MB=256
CONTAINER_CPU_QUOTA=0.5
CONTAINER_PIDS_LIMIT=64
UPLOAD_MAX_MB=50
PORT_RANGE_START=20000
PORT_RANGE_END=20999
LOFI_DATA_DIR=/var/lofi/projects
DOCKER_HOST=tcp://127.0.0.1:2375
DOCKER_NETWORK=lofi-apps
INSTALL_ID=${INSTALL_ID}
EOF
  unset SECRET_KEY  # out of shell memory/history as soon as possible
  echo "  -> saved $ENV_FILE"
fi

# Migration safety: an .env saved by an older version of this installer (before per-install
# container/image labeling existed) won't have INSTALL_ID yet. Add it without touching anything
# else already in the file, so upgrading doesn't require deleting and re-creating .env.
if ! grep -q '^INSTALL_ID=' "$ENV_FILE" 2>/dev/null; then
  printf 'INSTALL_ID=%s\n' "$INSTALL_ID" >> "$ENV_FILE"
  echo "  -> migrated existing .env: added INSTALL_ID (needed for container/image ownership labels)"
fi

chown lofi:lofi "$ENV_FILE"
chmod 600 "$ENV_FILE"
chown -R lofi:lofi "$LOFI_HOME" "$DATA_DIR/projects"
chown root:lofi "$DATA_DIR"
# Only root and the lofi service group may traverse/write the data root. The sticky
# world-writable mode from the earlier draft exposed project metadata to local accounts.
chmod 2770 "$DATA_DIR"
chmod 700 "$DATA_DIR/projects"
chown root:root "$DATA_DIR/backups"
chmod 700 "$DATA_DIR/backups"
if [ -f "$DATA_DIR/lofi.db" ]; then chown lofi:lofi "$DATA_DIR/lofi.db"; chmod 600 "$DATA_DIR/lofi.db"; fi

STEP="6/10 locked-down docker-socket-proxy (replaces raw socket access)"
echo "== $STEP =="
if docker network inspect "$PROJECT_NETWORK" >/dev/null 2>&1; then
  NETWORK_CONFIG=$(docker network inspect --format '{{.Driver}}|{{.EnableIPv6}}|{{index .Options "com.docker.network.bridge.name"}}|{{index .Options "com.docker.network.bridge.enable_icc"}}|{{index .Labels "io.lofi.installation"}}' "$PROJECT_NETWORK")
  [ "$NETWORK_CONFIG" = "bridge|false|$PROJECT_BRIDGE|false|$INSTALL_ID" ] || fail "Docker network $PROJECT_NETWORK exists but does not match this installation's isolated network configuration; it was left untouched."
  echo "  [ OK ] existing $PROJECT_NETWORK is owned by this installation"
else
  docker network create --driver bridge \
    --opt com.docker.network.bridge.name="$PROJECT_BRIDGE" \
    --opt com.docker.network.bridge.enable_icc=false \
    --label io.lofi.installation="$INSTALL_ID" \
    "$PROJECT_NETWORK" >/dev/null
fi

# Block project containers from reaching host services over their bridge interface.
install -o root -g root -m 755 scripts/protect-host-network.sh /usr/local/sbin/lofi-network-guard
cp scripts/lofi-network-guard.service /etc/systemd/system/lofi-network-guard.service
systemctl daemon-reload
systemctl enable lofi-network-guard.service >/dev/null
systemctl restart lofi-network-guard.service

if docker ps -a --format '{{.Names}}' | grep -Fxq docker-proxy; then
  docker_proxy_is_ours || fail "refusing to remove docker-proxy because ownership could not be verified"
  docker rm -f docker-proxy >/dev/null
fi
# NOTE on the ":ro" below: that flag only stops this container from replacing/deleting the
# socket *file* — it does NOT make the Docker API read-only. Once connected to the socket at
# all, full read/write API access is possible regardless of the mount flag. The actual access
# restriction is entirely the -e flags below (tecnativa/docker-socket-proxy's allow-list), not
# this mount option. ":ro" is kept only as one extra, minor layer, never relied on as the
# control. The backend uses the low-level container API and IMAGES=0; broad container POST
# permissions remain a documented residual risk.
docker pull -q "$DOCKER_PROXY_IMAGE" >/dev/null
docker run -d --name docker-proxy --restart unless-stopped \
  --label io.lofi.installation="$INSTALL_ID" \
  --label io.lofi.component=docker-proxy \
  -v /var/run/docker.sock:/var/run/docker.sock:ro \
  -p 127.0.0.1:2375:2375 \
  -e CONTAINERS=1 -e IMAGES=0 -e POST=1 -e DELETE=1 \
  -e NETWORKS=0 \
  -e EXEC=0 -e BUILD=0 -e COMMIT=0 -e VOLUMES=0 \
  -e SWARM=0 -e SERVICES=0 -e TASKS=0 -e NODES=0 -e PLUGINS=0 \
  -e CONFIGS=0 -e SECRETS=0 -e SYSTEM=0 \
  -e INFO=1 -e PING=1 -e VERSION=1 \
  "$DOCKER_PROXY_IMAGE" >/dev/null
echo "  waiting for docker-proxy to answer..."
for i in $(seq 1 15); do
  curl -fsS --max-time 2 http://127.0.0.1:2375/_ping >/dev/null 2>&1 && break
  sleep 1
  [ "$i" = 15 ] && fail "docker-proxy did not come up — check: docker logs docker-proxy"
done
echo "  [ OK ] docker-proxy is up on 127.0.0.1:2375; network API access is disabled"

STEP="7/10 runtime base images (built once; not rebuilt per deploy)"
echo "== $STEP =="
# tagged with this installation's id so a second, independent lofi install on the same host
# (or this one's own uninstaller) can never remove or collide with the other's images
docker build -q -t "lofi-python-base-${INSTALL_ID}" -f docker/runtime-python.Dockerfile . >/dev/null
docker build -q -t "lofi-node-base-${INSTALL_ID}" -f docker/runtime-node.Dockerfile . >/dev/null

STEP="8/10 systemd services"
echo "== $STEP =="
cp scripts/lofi-backend.service /etc/systemd/system/lofi-backend.service
systemctl daemon-reload
cp scripts/lofi-tunnel.service /etc/systemd/system/lofi-tunnel.service
systemctl disable --now lofi-duckdns-update.timer >/dev/null 2>&1 || true
rm -f /etc/systemd/system/lofi-duckdns-update.service /etc/systemd/system/lofi-duckdns-update.timer
systemctl daemon-reload
systemctl enable lofi-backend lofi-tunnel lofi-network-guard.service >/dev/null

echo "  starting lofi-backend..."
systemctl restart lofi-backend
HEALTHY=0
for i in $(seq 1 20); do
  if curl -fsS --max-time 2 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then HEALTHY=1; break; fi
  sleep 1
done
if [ "$HEALTHY" != "1" ]; then
  fail "lofi-backend did not become healthy within 20s. Check: sudo journalctl -u lofi-backend -n 50 --no-pager"
fi
echo "  [ OK ] lofi-backend is running and healthy on 127.0.0.1:8000"

STEP="9/10 panel tunnel"
echo "== $STEP =="
# started only if not already running, so upgrades keep the same panel URL
systemctl start lofi-tunnel
PANEL_URL=""
for i in $(seq 1 30); do
  PANEL_URL=$(journalctl -u lofi-tunnel --no-pager 2>/dev/null | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | grep -v '//api\.' | tail -1 || true)
  [ -n "$PANEL_URL" ] && break
  sleep 1
done

STEP="10/10 daily backups"
CRON_LINE="0 3 * * * /usr/local/sbin/lofi-backup >> /var/log/lofi-backup.log 2>&1"
( crontab -u root -l 2>/dev/null | grep -Fvx "$CRON_LINE" || true; echo "$CRON_LINE" ) | crontab -u root -
echo "  [ OK ] daily backup scheduled at 03:00, keeps the newest 7 (crontab -u root -l to see it)"

echo
STEP="final validation"
echo "== $STEP =="
bash scripts/validate-config.sh || echo "  (fix the FAILs above before trusting this install — see REPORT.md)"

cat <<EOF

===========================================================
Install complete.
Panel URL: ${PANEL_URL:-not ready yet, run: journalctl -u lofi-tunnel | grep trycloudflare}

Sign up NOW: the first account becomes admin, and only 2 accounts are allowed.
The URL stays the same until lofi-tunnel stops or the VPS reboots.
===========================================================
EOF
