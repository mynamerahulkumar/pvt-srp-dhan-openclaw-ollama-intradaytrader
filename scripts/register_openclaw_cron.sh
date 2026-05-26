#!/usr/bin/env bash
# Register OpenClaw cron for morning brief (optional; disable config telegram.morning_enabled if using this).
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

if [ -f .env ]; then
  set -a
  # shellcheck source=/dev/null
  source .env
  set +a
fi

CHAT_ID="${TELEGRAM_CHAT_ID:-}"
if [ -z "$CHAT_ID" ]; then
  echo "TELEGRAM_CHAT_ID required in .env" >&2
  exit 1
fi

# Read morning time from config.yaml (default 08:30)
MORNING_TIME="${TELEGRAM_MORNING_TIME:-08:30}"
HOUR="${MORNING_TIME%%:*}"
MINUTE="${MORNING_TIME#*:}"
CRON_EXPR="${MINUTE} ${HOUR} * * 1-5"

BRIEF_CMD="python3 ${REPO_ROOT}/local_intraday_trader/src/daily_brief.py"

export OPENCLAW_CONFIG_PATH="${REPO_ROOT}/.openclaw-local/openclaw.json"
export OPENCLAW_STATE_DIR="${REPO_ROOT}/.openclaw-local/state"

echo "Registering OpenClaw cron: $CRON_EXPR (Asia/Kolkata)"
openclaw cron add \
  --name intraday-morning-telegram \
  --cron "$CRON_EXPR" \
  --tz Asia/Kolkata \
  --session isolated \
  --message "Run: ${BRIEF_CMD}" \
  --announce \
  --channel telegram \
  --to "$CHAT_ID"

echo "Done. Disable in-app scheduler: set telegram.morning_enabled: false in config.yaml"
