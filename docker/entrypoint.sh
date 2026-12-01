#!/usr/bin/env bash
set -euo pipefail

STATE_DIR="${BOT_STATE_DIR:-/app/state}"
DEFAULTS_DIR="/app/defaults/config"

mkdir -p "${STATE_DIR}/config" "${STATE_DIR}/data" "${STATE_DIR}/logs"

# Seed default configs into the persistent volume on first boot only
if [ ! -f "${STATE_DIR}/config/bot_config.json" ]; then
  echo "[entrypoint] Initialisation de ${STATE_DIR}/config/bot_config.json"
  cp "${DEFAULTS_DIR}/bot_config.json" "${STATE_DIR}/config/bot_config.json"
fi

if [ ! -f "${STATE_DIR}/config/daily_setups.json" ]; then
  echo "[entrypoint] Initialisation de ${STATE_DIR}/config/daily_setups.json"
  cp "${DEFAULTS_DIR}/daily_setups.json" "${STATE_DIR}/config/daily_setups.json"
fi

exec trading-bot \
  --config "${STATE_DIR}/config/bot_config.json" \
  --setups "${STATE_DIR}/config/daily_setups.json" \
  --data-dir "${STATE_DIR}/data" \
  --logs-dir "${STATE_DIR}/logs" \
  dashboard \
  --host 0.0.0.0 \
  --port "${BOT_PORT:-8080}"
