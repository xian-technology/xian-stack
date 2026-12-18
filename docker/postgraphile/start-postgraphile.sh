#!/bin/sh
set -eu

retry_delay_seconds="${POSTGRAPHILE_RETRY_DELAY_SECONDS:-2}"
export POSTGRAPHILE_SCHEMA_WAIT_TIMEOUT_SECONDS="${POSTGRAPHILE_SCHEMA_WAIT_TIMEOUT_SECONDS-60}"
export POSTGRAPHILE_REQUIRED_TABLES="${POSTGRAPHILE_REQUIRED_TABLES-addresses,bds_meta,blocks,contracts,dex_markets,dex_trades,events,rewards,state,state_changes,state_patches,transactions}"

if [ -z "${POSTGRAPHILE_CONNECTION:-}" ]; then
  POSTGRAPHILE_CONNECTION="$(node /usr/src/app/connection-string.mjs)" || exit 1
  export POSTGRAPHILE_CONNECTION
fi

# Only an explicitly private publication may use the direct development CLI.
case "${POSTGRAPHILE_PUBLISHED_HOST-127.0.0.1}" in
  127.0.0.1|::1|localhost) require_ready="${POSTGRAPHILE_REQUIRE_READY:-1}" ;;
  *) require_ready=1 ;;
esac
case "$require_ready" in
  0|false|False|FALSE|no|off) ;;
  *)
    export POSTGRAPHILE_ENFORCE_QUERY_LIMITS=1
    export POSTGRAPHILE_DISABLE_DEFAULT_MUTATIONS=1
    exec node /usr/src/app/public-proxy.mjs
    ;;
esac

if [ "${POSTGRAPHILE_SCHEMA_WAIT_TIMEOUT_SECONDS}" != "0" ] && [ -n "${POSTGRAPHILE_REQUIRED_TABLES}" ]; then
  node /usr/src/app/wait-for-bds-schema.mjs
fi

while true; do
  if postgraphile \
    -C "${POSTGRAPHILE_CONFIG:-/usr/src/app/graphile.config.mjs}" \
    -c "${POSTGRAPHILE_CONNECTION}" \
    -s "${POSTGRAPHILE_SCHEMA:-public}" \
    -n "${POSTGRAPHILE_HOST:-0.0.0.0}" \
    -p "${POSTGRAPHILE_PORT:-5000}"; then
    exit 0
  fi

  printf 'postgraphile exited during startup, retrying in %ss\n' "${retry_delay_seconds}" >&2
  sleep "${retry_delay_seconds}"
done
