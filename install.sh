#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${IG_GATE_CONFIG_DIR:-$HOME/.config/instagram-gate}"
CERTS_DIR="$CONFIG_DIR/certs"
LOGS_DIR="$CONFIG_DIR/logs"
PLIST_LABEL="com.local.instagram-gate"
PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_LABEL}.plist"
WEB_PORT="${IG_GATE_WEB_PORT:-8765}"
PROXY_PORT="${IG_GATE_PROXY_PORT:-8766}"
PAC_URL="http://127.0.0.1:${WEB_PORT}/proxy.pac"

NO_CA=0
RENEW_CERT=0

for arg in "$@"; do
  case "$arg" in
    --no-ca)
      NO_CA=1
      ;;
    --renew-cert)
      RENEW_CERT=1
      ;;
    -h|--help)
      cat <<EOF
Usage: ./install.sh [--no-ca] [--renew-cert]

  Default       Install with an Instagram-only local certificate (seamless in-tab
                redirect across Chrome, Safari, Arc, Brave, Edge & Incognito/Private).
                The CA private key is deleted immediately after signing the leaf cert.
  --no-ca       Skip certificate & Keychain setup (blocks Instagram & pops open the gate).
  --renew-cert  Regenerate the 365-day Instagram-only certificate and update Keychain.
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This installer targets macOS (Darwin)." >&2
  exit 1
fi

find_python() {
  local candidates=(
    "/opt/homebrew/bin/python3"
    "/usr/local/bin/python3"
    "$(command -v python3 2>/dev/null || true)"
    "/usr/bin/python3"
  )
  for py in "${candidates[@]}"; do
    if [[ -n "$py" && -x "$py" ]]; then
      if "$py" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
        echo "$py"
        return 0
      fi
    fi
  done
  return 1
}

PYTHON_BIN="$(find_python)" || {
  echo "Error: Python 3.9+ is required." >&2
  exit 1
}

echo "Using Python: $PYTHON_BIN"
mkdir -p "$CONFIG_DIR" "$LOGS_DIR"
chmod 700 "$CONFIG_DIR"

# Ask for sudo upfront once so networksetup + Keychain setup flow smoothly.
echo ""
echo "macOS admin permission is needed to configure system Auto Proxy (PAC)"
if [[ "$NO_CA" -eq 0 ]]; then
  echo "and trust the local Instagram-only redirect certificate in System Keychain."
fi
sudo -v

# ---------------------------------------------------------------------------
# 1. Local Name-Constrained Certificate (strictly instagram.com + ig.me ONLY)
# ---------------------------------------------------------------------------
remove_old_ca_from_keychain() {
  local sha_file="$CERTS_DIR/ca_sha1.txt"
  local ca_crt="$CERTS_DIR/ca.crt"
  if [[ -f "$ca_crt" ]]; then
    sudo security remove-trusted-cert -d "$ca_crt" 2>/dev/null || true
  fi
  if [[ -f "$sha_file" ]]; then
    local sha1
    sha1="$(tr -d '[:space:]' < "$sha_file")"
    if [[ -n "$sha1" ]]; then
      sudo security delete-certificate -Z "$sha1" /Library/Keychains/System.keychain 2>/dev/null || true
    fi
  fi
}

if [[ "$NO_CA" -eq 1 ]]; then
  echo ""
  echo "[1/3] Skipping local certificate (--no-ca mode)."
  remove_old_ca_from_keychain
  rm -rf "$CERTS_DIR"
else
  echo ""
  echo "[1/3] Setting up local Instagram-only certificate..."
  mkdir -p "$CERTS_DIR"
  chmod 700 "$CERTS_DIR"

  NEED_CERT=1
  if [[ "$RENEW_CERT" -eq 0 && -f "$CERTS_DIR/leaf.crt" && -f "$CERTS_DIR/leaf.key" && -f "$CERTS_DIR/ca.crt" ]]; then
    if openssl x509 -checkend 2592000 -noout -in "$CERTS_DIR/leaf.crt" 2>/dev/null; then
      NEED_CERT=0
      echo "  Existing certificate is valid (>30 days remaining); keeping it."
    fi
  fi

  if [[ "$NEED_CERT" -eq 1 ]]; then
    remove_old_ca_from_keychain
    TMP_DIR="$(mktemp -d)"
    trap 'rm -rf "$TMP_DIR"' EXIT

    cat > "$TMP_DIR/ca.cnf" <<'EOF'
[req]
distinguished_name = dn
x509_extensions = v3_ca
prompt = no

[dn]
CN = Instagram Gate Local CA (instagram.com only)

[v3_ca]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always
nameConstraints = critical, permitted;DNS:instagram.com, permitted;DNS:ig.me
EOF

    cat > "$TMP_DIR/leaf.cnf" <<'EOF'
[req]
distinguished_name = dn
prompt = no

[dn]
CN = instagram.com

[v3_leaf]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid,issuer
subjectAltName = DNS:instagram.com, DNS:*.instagram.com, DNS:ig.me, DNS:*.ig.me
EOF

    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
      -keyout "$TMP_DIR/ca.key" -out "$CERTS_DIR/ca.crt" \
      -days 3650 -config "$TMP_DIR/ca.cnf" 2>/dev/null

    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
      -keyout "$CERTS_DIR/leaf.key" -out "$TMP_DIR/leaf.csr" \
      -config "$TMP_DIR/leaf.cnf" 2>/dev/null

    openssl x509 -req -in "$TMP_DIR/leaf.csr" \
      -CA "$CERTS_DIR/ca.crt" -CAkey "$TMP_DIR/ca.key" -CAcreateserial \
      -out "$CERTS_DIR/leaf.crt" -days 365 \
      -extfile "$TMP_DIR/leaf.cnf" -extensions v3_leaf 2>/dev/null

    openssl verify -CAfile "$CERTS_DIR/ca.crt" -verify_hostname www.instagram.com "$CERTS_DIR/leaf.crt" >/dev/null

    # Delete the CA private key immediately so NO other domain cert can ever be signed.
    rm -rf "$TMP_DIR"
    trap - EXIT

    chmod 600 "$CERTS_DIR/leaf.key"
    chmod 644 "$CERTS_DIR/leaf.crt" "$CERTS_DIR/ca.crt"

    openssl x509 -in "$CERTS_DIR/ca.crt" -noout -fingerprint -sha1 \
      | sed 's/.*=//;s/://g' > "$CERTS_DIR/ca_sha1.txt"

    echo "  Generated name-constrained Instagram-only certificate (CA private key destroyed)."
  fi

  sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain "$CERTS_DIR/ca.crt"
  echo "  Trusted in macOS System Keychain."
fi

# ---------------------------------------------------------------------------
# 2. LaunchAgent (auto-starts at login and stays alive in background)
# ---------------------------------------------------------------------------
echo ""
echo "[2/3] Installing & starting background LaunchAgent..."
mkdir -p "$HOME/Library/LaunchAgents"

cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${PLIST_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>${PROJECT_DIR}/gate_server.py</string>
    <string>--web-port</string>
    <string>${WEB_PORT}</string>
    <string>--proxy-port</string>
    <string>${PROXY_PORT}</string>
  </array>
  <key>WorkingDirectory</key>
  <string>${PROJECT_DIR}</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${LOGS_DIR}/gate.log</string>
  <key>StandardErrorPath</key>
  <string>${LOGS_DIR}/gate.log</string>
</dict>
</plist>
EOF

UID_NUM="$(id -u)"
launchctl bootout "gui/${UID_NUM}" "$PLIST_PATH" 2>/dev/null || true
launchctl bootstrap "gui/${UID_NUM}" "$PLIST_PATH"

READY=0
for _ in $(seq 1 25); do
  if curl -sf "http://127.0.0.1:${WEB_PORT}/api/status" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 0.2
done

if [[ "$READY" -ne 1 ]]; then
  echo "Error: Daemon failed to start. Check logs at: $LOGS_DIR/gate.log" >&2
  exit 1
fi
echo "  Daemon running at http://127.0.0.1:${WEB_PORT}/ (proxy 127.0.0.1:${PROXY_PORT})."

# ---------------------------------------------------------------------------
# 3. Configure macOS System Auto Proxy (PAC) on all enabled network services
# ---------------------------------------------------------------------------
echo ""
echo "[3/3] Enabling system Auto Proxy (PAC) for Instagram domains only..."
SERVICES_FILE="$CONFIG_DIR/configured_services.txt"
: > "$SERVICES_FILE"

CONFIGURED_COUNT=0
while IFS= read -r svc; do
  [[ -z "$svc" ]] && continue
  [[ "$svc" == "An asterisk"* ]] && continue
  [[ "$svc" == \** ]] && continue
  if sudo networksetup -setautoproxyurl "$svc" "$PAC_URL" 2>/dev/null; then
    sudo networksetup -setautoproxystate "$svc" on 2>/dev/null || true
    echo "$svc" >> "$SERVICES_FILE"
    echo "  Enabled PAC on: $svc"
    CONFIGURED_COUNT=$((CONFIGURED_COUNT + 1))
  fi
done < <(networksetup -listallnetworkservices)

if [[ "$CONFIGURED_COUNT" -eq 0 ]]; then
  echo "Warning: No active network services were configured." >&2
fi

echo ""
echo "============================================================"
echo " Instagram Gate is installed and ACTIVE!"
echo "============================================================"
echo "  Gate UI:      http://127.0.0.1:${WEB_PORT}/"
echo "  PAC URL:      ${PAC_URL}"
echo "  Applies to:   Chrome, Safari, Arc, Brave, Edge, Firefox"
echo "                (normal AND Incognito / Private windows)"
echo "  Other sites:  100% DIRECT (untouched)"
echo ""
echo "Try opening https://www.instagram.com in a normal or Incognito tab!"
echo "Manage anytime with: $PROJECT_DIR/ig-gate status | lock | open | stop | uninstall"
echo ""
