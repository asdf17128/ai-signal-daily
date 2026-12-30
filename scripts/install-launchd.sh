#!/usr/bin/env bash
# Install or uninstall the macOS launchd scheduled agent for AI早高峰 (default: daily at 05:00 local time)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
LABEL="top.vinividivici.ai-signal-daily"
PLIST_DIR="${HOME}/Library/LaunchAgents"
PLIST_PATH="${PLIST_DIR}/${LABEL}.plist"
LOG_DIR="${REPO_ROOT}/state/cache_tmp/logs"

HOUR="${1:-5}"
MINUTE="${2:-0}"

if [[ "${1:-}" == "--uninstall" ]]; then
  launchctl bootout "gui/$(id -u)" "${PLIST_PATH}" 2>/dev/null || true
  rm -f "${PLIST_PATH}"
  echo "✓ Uninstalled ${LABEL}"
  exit 0
fi

mkdir -p "${PLIST_DIR}" "${LOG_DIR}"
chmod +x "${REPO_ROOT}/scripts/daily-publish.sh"

cat > "${PLIST_PATH}" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>

  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${REPO_ROOT}/scripts/daily-publish.sh</string>
  </array>

  <key>WorkingDirectory</key>
  <string>${REPO_ROOT}</string>

  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>TZ</key>
    <string>Asia/Shanghai</string>
    <key>HOME</key>
    <string>${HOME}</string>
  </dict>

  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>${HOUR}</integer>
    <key>Minute</key>
    <integer>${MINUTE}</integer>
  </dict>

  <key>ProcessType</key>
  <string>Background</string>

  <key>Nice</key>
  <integer>10</integer>

  <key>LimitLoadToSessionType</key>
  <string>Aqua</string>

  <key>StandardOutPath</key>
  <string>${LOG_DIR}/launchd-stdout.log</string>

  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/launchd-stderr.log</string>
</dict>
</plist>
PLIST

# Reload cleanly in current user's Aqua GUI session (retains Keychain/SSH access)
launchctl bootout "gui/$(id -u)" "${PLIST_PATH}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "${PLIST_PATH}"

echo "✓ Installed & loaded ${LABEL} -> daily at $(printf '%02d:%02d' "${HOUR}" "${MINUTE}") Asia/Shanghai"
echo "  Plist: ${PLIST_PATH}"
echo "  Logs:  ${LOG_DIR}/latest.log"
launchctl print "gui/$(id -u)/${LABEL}" | grep -E "state =|path =|program =|stdout path" || true
