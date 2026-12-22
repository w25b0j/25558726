#!/usr/bin/env bash
set -euo pipefail

BRIDGE=br-lofi
ID_FILE=/etc/lofi/install-id
command -v iptables >/dev/null 2>&1 || { echo "iptables is required for the lofi host-network guard" >&2; exit 1; }
[ -r "$ID_FILE" ] || { echo "Missing installation identity: $ID_FILE" >&2; exit 1; }
INSTALL_ID=$(cat "$ID_FILE")
LOFI_UID=$(id -u lofi)
[[ "$INSTALL_ID" =~ ^[0-9a-f]{32}$ ]] || { echo "Invalid installation identity" >&2; exit 1; }
SUFFIX=${INSTALL_ID:0:12}
IN_CHAIN="LOFI_IN_${SUFFIX}"
OUT_CHAIN="LOFI_OUT_${SUFFIX}"

remove_chain_if_owned() {
  local chain="$1" expected="$2" actual
  if ! iptables -w -nL "$chain" >/dev/null 2>&1; then return 0; fi
  actual=$(iptables -w -S "$chain" | tail -n +2)
  if [ "$actual" != "$expected" ]; then
    echo "[WARN] $chain contains unexpected rules; leaving it untouched" >&2
    return 1
  fi
  iptables -w -F "$chain"
  iptables -w -X "$chain"
}

if [ "${1:-}" = "--remove" ]; then
  # Remove only the exact jumps created by this installation.
  iptables -w -C INPUT -i "$BRIDGE" -j "$IN_CHAIN" 2>/dev/null && iptables -w -D INPUT -i "$BRIDGE" -j "$IN_CHAIN" || true
  iptables -w -C OUTPUT -o lo -p tcp -d 127.0.0.1 --dport 2375 -j "$OUT_CHAIN" 2>/dev/null && iptables -w -D OUTPUT -o lo -p tcp -d 127.0.0.1 --dport 2375 -j "$OUT_CHAIN" || true
  remove_chain_if_owned "$IN_CHAIN" "-A $IN_CHAIN -j DROP" || true
  remove_chain_if_owned "$OUT_CHAIN" "-A $OUT_CHAIN -m owner ! --uid-owner ${LOFI_UID} -m owner ! --uid-owner 0 -j REJECT --reject-with icmp-port-unreachable" || true
  exit 0
fi

ip link show "$BRIDGE" >/dev/null 2>&1 || { echo "Docker bridge $BRIDGE does not exist" >&2; exit 1; }

ensure_owned_chain() {
  local chain="$1" expected="$2" actual
  if iptables -w -nL "$chain" >/dev/null 2>&1; then
    actual=$(iptables -w -S "$chain" | tail -n +2)
    if [ -n "$actual" ] && [ "$actual" != "$expected" ]; then
      echo "[ERROR] $chain already exists with unexpected rules; refusing to append or trust it" >&2
      exit 1
    fi
  else
    iptables -w -N "$chain"
  fi
  if [ -z "${actual:-}" ]; then
    # Exact single-rule policy only. No unreviewed ACCEPT/RETURN rules are permitted.
    case "$chain" in
      "$IN_CHAIN") iptables -w -A "$chain" -j DROP ;;
      "$OUT_CHAIN") iptables -w -A "$chain" -m owner ! --uid-owner lofi -m owner ! --uid-owner root -j REJECT ;;
    esac
  fi
}

default_in_rule="-A $IN_CHAIN -j DROP"
default_out_rule="-A $OUT_CHAIN -m owner ! --uid-owner ${LOFI_UID} -m owner ! --uid-owner 0 -j REJECT --reject-with icmp-port-unreachable"
ensure_owned_chain "$IN_CHAIN" "$default_in_rule"
ensure_owned_chain "$OUT_CHAIN" "$default_out_rule"
iptables -w -C INPUT -i "$BRIDGE" -j "$IN_CHAIN" 2>/dev/null || iptables -w -I INPUT 1 -i "$BRIDGE" -j "$IN_CHAIN"
iptables -w -C OUTPUT -o lo -p tcp -d 127.0.0.1 --dport 2375 -j "$OUT_CHAIN" 2>/dev/null || \
  iptables -w -I OUTPUT 1 -o lo -p tcp -d 127.0.0.1 --dport 2375 -j "$OUT_CHAIN"
