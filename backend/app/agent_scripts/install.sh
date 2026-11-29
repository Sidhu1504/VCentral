#!/bin/sh
# vCentral agent installer for Linux and FreeBSD (including pfSense and OPNsense).
#   sh install.sh --server https://vcentral.example --token vct_... [--fingerprint HEX] [--task-key-fp HEX] [--cacert FILE] [--template]
#   sh install.sh --server https://vcentral.example --upgrade [--cacert FILE]
# --upgrade: replace an installed agent (any version) with the one on this vCentral, keeping its identity.
# --template: install in a VM template; every VM deployed from it enrolls itself (needs a reusable token).
# On FreeBSD, fetch(1) is used when curl is not installed; the agent's install command sets up its rc.d service.
# --cacert lets curl/wget/fetch trust a self-signed vCentral certificate (the UI's command creates it after
# checking its fingerprint). The agent itself pins the certificate with --fingerprint.
# --task-key-fp pins vCentral's task signing key (SHA-256 of the public key) instead of trusting it on first use.
set -eu

SERVER=""; TOKEN=""; FP=""; TASKFP=""; CACERT=""; EXTRA=""; UPGRADE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --server) SERVER="$2"; shift 2 ;;
    --token) TOKEN="$2"; shift 2 ;;
    --fingerprint) FP="$2"; shift 2 ;;
    --task-key-fp) TASKFP="$2"; shift 2 ;;
    --cacert) CACERT="$2"; shift 2 ;;
    --template|--disable-tasks) EXTRA="$EXTRA $1"; shift ;;
    --upgrade) UPGRADE=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
[ -n "$SERVER" ] && { [ -n "$TOKEN" ] || [ "$UPGRADE" = 1 ]; } || { echo "Usage: install.sh --server URL (--token TOKEN | --upgrade) [--fingerprint HEX] [--task-key-fp HEX] [--cacert FILE]" >&2; exit 2; }
[ "$(id -u)" -eq 0 ] || { echo "Please run as root (use sudo)." >&2; exit 1; }

case "$(uname -s)" in
  FreeBSD) OS=freebsd ;;
  *) OS=linux ;;
esac
if [ "$OS" = linux ]; then
  command -v systemctl >/dev/null 2>&1 || { echo "This installer needs systemd." >&2; exit 1; }
fi

case "$OS-$(uname -m)" in
  *-x86_64|*-amd64) ARCH=amd64 ;;
  linux-i386|linux-i486|linux-i586|linux-i686) ARCH=386 ;;
  *-aarch64|*-arm64) ARCH=arm64 ;;
  *) echo "Unsupported CPU architecture on $OS: $(uname -m)" >&2; exit 1 ;;
esac

# Download next to the final location: /tmp is often mounted noexec on hardened servers.
mkdir -p /usr/local/bin
BIN=/usr/local/bin/vcentral-agent.download
trap 'rm -f "$BIN"' EXIT
URL="${SERVER%/}/api/agent/download/$OS-$ARCH"
echo "Downloading vCentral agent ($OS-$ARCH)..."
if command -v curl >/dev/null 2>&1; then
  if [ -n "$CACERT" ]; then curl -fsSL --cacert "$CACERT" -o "$BIN" "$URL"; else curl -fsSL -o "$BIN" "$URL"; fi
elif command -v wget >/dev/null 2>&1; then
  if [ -n "$CACERT" ]; then wget -q --ca-certificate="$CACERT" -O "$BIN" "$URL"; else wget -q -O "$BIN" "$URL"; fi
elif command -v fetch >/dev/null 2>&1; then
  if [ -n "$CACERT" ]; then fetch -q --ca-cert="$CACERT" -o "$BIN" "$URL"; else fetch -q -o "$BIN" "$URL"; fi
else
  echo "curl, wget or fetch is required." >&2; exit 1
fi
chmod 755 "$BIN"

if [ "$UPGRADE" = 1 ]; then
  "$BIN" upgrade
  exit $?
fi

set -- install --server "$SERVER" --token "$TOKEN"
[ -n "$FP" ] && set -- "$@" --fingerprint "$FP"
[ -n "$TASKFP" ] && set -- "$@" --task-key-fp "$TASKFP"
# shellcheck disable=SC2086
set -- "$@" $EXTRA
"$BIN" "$@"
