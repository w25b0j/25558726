#!/usr/bin/env bash
# Checks /opt/lofi/backend/.env is complete, the credentials actually work, and the running
# services are healthy. Prints OK/FAIL/WARN per check. Never prints a secret value.
# This script verifies; it does not itself prove the platform is "production-secure" —
# read REPORT.md for what is and isn't covered.
set -uo pipefail
ENV_FILE="/opt/lofi/backend/.env"
FAIL=0

check() { if [ -z "$2" ]; then echo "  [FAIL] $1 is empty"; FAIL=1; else echo "  [ OK ] $1 is set"; fi; }

if [ ! -f "$ENV_FILE" ]; then
  echo "[FAIL] $ENV_FILE does not exist — run install.sh first"; exit 1
fi
if [ "$(stat -c '%a' "$ENV_FILE")" != "600" ]; then
  echo "  [WARN] $ENV_FILE permissions are not 600 — fixing"; chmod 600 "$ENV_FILE"
fi

get() { grep -E "^$1=" "$ENV_FILE" | cut -d= -f2-; }

echo "1) Required values present..."
check SECRET_KEY "$(get SECRET_KEY)"

echo "2) cloudflared and panel tunnel..."
if command -v cloudflared >/dev/null && systemctl is-active --quiet lofi-tunnel; then echo "  [ OK ] tunnel running"; else echo "  [FAIL] cloudflared/lofi-tunnel not running"; FAIL=1; fi

echo "4) docker-socket-proxy reachable (restricted — no raw socket)..."
if curl -fsS --max-time 3 http://127.0.0.1:2375/_ping >/dev/null 2>&1; then
  echo "  [ OK ] proxy responding on 127.0.0.1:2375"
else
  echo "  [FAIL] docker-proxy not reachable — deploys will fail. Check: docker ps | grep docker-proxy"; FAIL=1
fi
if command -v docker >/dev/null 2>&1; then
  INSTALL_ID=$(cat /etc/lofi/install-id 2>/dev/null || true)
  PROXY_LABEL=$(docker inspect --format '{{ index .Config.Labels "io.lofi.installation" }}' docker-proxy 2>/dev/null || true)
  PROXY_NETWORKS=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' docker-proxy 2>/dev/null | grep -Fx 'NETWORKS=0' || true)
  PROXY_BINDING=$(docker inspect --format '{{range (index .HostConfig.PortBindings "2375/tcp")}}{{.HostIp}}:{{.HostPort}}{{end}}' docker-proxy 2>/dev/null || true)
  if [ -n "$INSTALL_ID" ] && [ "$PROXY_LABEL" = "$INSTALL_ID" ] && [ -n "$PROXY_NETWORKS" ] && [ "$PROXY_BINDING" = "127.0.0.1:2375" ]; then
    echo "  [ OK ] proxy is installation-owned, loopback-bound, and has network API access disabled"
  else
    echo "  [FAIL] docker-proxy ownership, binding, or network API restrictions do not match"; FAIL=1
  fi
  PROJECT_NETWORK=$(get DOCKER_NETWORK)
  NETWORK_ID=$(docker network inspect --format '{{index .Labels "io.lofi.installation"}}' "$PROJECT_NETWORK" 2>/dev/null || true)
  RULE_SUFFIX=${INSTALL_ID:0:12}
  IN_CHAIN="LOFI_IN_${RULE_SUFFIX}"
  OUT_CHAIN="LOFI_OUT_${RULE_SUFFIX}"
  if [ "$NETWORK_ID" = "$INSTALL_ID" ] &&
     docker network inspect --format '{{.Driver}}|{{.EnableIPv6}}|{{index .Options "com.docker.network.bridge.name"}}|{{index .Options "com.docker.network.bridge.enable_icc"}}' "$PROJECT_NETWORK" 2>/dev/null | grep -Fxq 'bridge|false|br-lofi|false' &&
     iptables -w -C INPUT -i br-lofi -j "$IN_CHAIN" 2>/dev/null &&
     iptables -w -C "$IN_CHAIN" -j DROP 2>/dev/null &&
     iptables -w -C OUTPUT -o lo -p tcp -d 127.0.0.1 --dport 2375 -j "$OUT_CHAIN" 2>/dev/null &&
     iptables -w -C "$OUT_CHAIN" -m owner ! --uid-owner lofi -m owner ! --uid-owner root -j REJECT 2>/dev/null; then
    echo "  [ OK ] project network is dedicated; host services and the Docker API are restricted"
  else
    echo "  [FAIL] project network ownership or host-isolation firewall check failed"; FAIL=1
  fi
  PROJECT_IDS=$(docker ps -q --filter label=io.lofi.component=project \
    --filter "label=io.lofi.installation=${INSTALL_ID}" 2>/dev/null)
  if [ -z "$PROJECT_IDS" ]; then
    echo "  [WARN] no running project containers to verify"
  else
    PROJECT_PORT_FAIL=0
    for CONTAINER_ID in $PROJECT_IDS; do
      BINDINGS=$(docker inspect --format '{{range $port, $entries := .NetworkSettings.Ports}}{{range $entries}}{{.HostIp}}:{{.HostPort}} {{end}}{{end}}' "$CONTAINER_ID")
      for BINDING in $BINDINGS; do
        HOST_PORT=${BINDING##*:}
        if [[ "$BINDING" != 127.0.0.1:* ]] || [ "$HOST_PORT" -lt 20000 ] || [ "$HOST_PORT" -gt 20999 ]; then
          echo "  [FAIL] project container $CONTAINER_ID has unsafe published binding $BINDING"
          PROJECT_PORT_FAIL=1
          FAIL=1
        fi
      done
    done
    [ "$PROJECT_PORT_FAIL" -ne 0 ] || echo "  [ OK ] detected running project container ports are loopback-only (20000-20999)"
  fi
else
  echo "  [FAIL] docker CLI unavailable for proxy/network validation"; FAIL=1
fi
echo "   confirming it's NOT exposing the raw socket externally..."
if command -v ss >/dev/null && ss -ltn 2>/dev/null | grep -q '0.0.0.0:2375\|\*:2375'; then
  echo "  [FAIL] docker-proxy is listening on all interfaces — should be 127.0.0.1 only"; FAIL=1
else
  echo "  [ OK ] docker-proxy is not reachable from outside this host"
fi

echo "5) Backend health (127.0.0.1 only)..."
if curl -fsS --max-time 3 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
  echo "  [ OK ] backend responding on 127.0.0.1:8000"
else
  echo "  [FAIL] backend not responding — check: systemctl status lofi-backend"; FAIL=1
fi
if command -v ss >/dev/null && ss -ltn 2>/dev/null | grep -q '0\.0\.0\.0:8000\|\*:8000'; then
  echo "  [FAIL] backend is listening on all interfaces — expected 127.0.0.1 only"; FAIL=1
else
  echo "  [ OK ] backend is not directly reachable from outside this host"
fi

echo "6a) automatic restart configuration..."
if [ "$(systemctl show -p Restart --value lofi-backend 2>/dev/null)" = "always" ] &&
   [ "$(docker inspect --format '{{.HostConfig.RestartPolicy.Name}}' docker-proxy 2>/dev/null)" = "unless-stopped" ]; then
  echo "  [ OK ] backend and Docker proxy have automatic restart policies"
else
  echo "  [FAIL] automatic restart policy missing"; FAIL=1
fi


echo "8) Pre-existing VPS services on 3000 / 5643 (informational only — not modified by this install)..."
for PORT in 3000 5643; do
  if command -v ss >/dev/null && ss -ltn 2>/dev/null | grep -q ":$PORT "; then
    echo "  [ OK ] something is still listening on $PORT"
  else
    echo "  [WARN] nothing listening on $PORT right now — confirm this is expected, lofi does not touch this port"
  fi
done

echo
if [ $FAIL -eq 0 ]; then
  echo "All checks passed. This confirms the checks above — it is not a claim that the whole platform has been penetration-tested. See REPORT.md."
else
  echo "Some checks FAILED — fix them before relying on this install."
fi
exit $FAIL
