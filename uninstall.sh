#!/usr/bin/env bash
set -euo pipefail

CONFIG_DIR="${IG_GATE_CONFIG_DIR:-$HOME/.config/instagram-gate}"
CERTS_DIR="$CONFIG_DIR/certs"
SERVICES_FILE="$CONFIG_DIR/configured_services.txt"
PLIST_LABEL="com.local.instagram-gate"
PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_LABEL}.plist"
WEB_PORT="${IG_GATE_WEB_PORT:-8765}"
PAC_URL="http://127.0.0.1:${WEB_PORT}/proxy.pac"

PURGE=0
for arg in "$@"; do
  case "$arg" in
    --purge)
      PURGE=1
      ;;
    -h|--help)
      echo "Usage: ./uninstall.sh [--purge]"
      echo "  --purge  Also delete your saved custom 100-word statement and logs."
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

echo "Uninstalling Instagram Gate..."
sudo -v

# 1. Disable PAC on configured or matching network services
echo "[1/3] Disabling system Auto Proxy (PAC)..."
disable_service_pac() {
  local svc="$1"
  [[ -z "$svc" ]] && return 0
  local info
  info="$(networksetup -getautoproxyurl "$svc" 2>/dev/null || true)"
  if echo "$info" | grep -q "$PAC_URL" || [[ -f "$SERVICES_FILE" && "$(grep -Fx "$svc" "$SERVICES_FILE" || true)" == "$svc" ]]; then
    sudo networksetup -setautoproxystate "$svc" off 2>/dev/null || true
    sudo networksetup -setautoproxyurl "$svc" "" 2>/dev/null || true
    echo "  Disabled PAC on: $svc"
  fi
}

while IFS= read -r svc; do
  [[ -z "$svc" || "$svc" == "An asterisk"* || "$svc" == \** ]] && continue
  disable_service_pac "$svc"
done < <(networksetup -listallnetworkservices)

# 2. Stop & remove LaunchAgent
echo "[2/3] Stopping background LaunchAgent..."
UID_NUM="$(id -u)"
if [[ -f "$PLIST_PATH" ]]; then
  launchctl bootout "gui/${UID_NUM}" "$PLIST_PATH" 2>/dev/null || true
  rm -f "$PLIST_PATH"
  echo "  Removed LaunchAgent: $PLIST_PATH"
else
  launchctl bootout "gui/${UID_NUM}/${PLIST_LABEL}" 2>/dev/null || true
fi

# 3. Remove local CA from System Keychain
echo "[3/3] Removing local Instagram-only certificate from Keychain..."
if [[ -f "$CERTS_DIR/ca.crt" ]]; then
  sudo security remove-trusted-cert -d "$CERTS_DIR/ca.crt" 2>/dev/null || true
fi
if [[ -f "$CERTS_DIR/ca_sha1.txt" ]]; then
  SHA1="$(tr -d '[:space:]' < "$CERTS_DIR/ca_sha1.txt")"
  if [[ -n "$SHA1" ]]; then
    sudo security delete-certificate -Z "$SHA1" /Library/Keychains/System.keychain 2>/dev/null || true
    echo "  Removed CA certificate from System Keychain."
  fi
fi

rm -rf "$CERTS_DIR"
rm -f "$SERVICES_FILE"

if [[ "$PURGE" -eq 1 ]]; then
  rm -rf "$CONFIG_DIR"
  echo "Purged $CONFIG_DIR."
else
  echo "Kept your saved statement config at $CONFIG_DIR/config.json (use --purge to remove)."
fi

echo ""
echo "Instagram Gate has been completely uninstalled."
