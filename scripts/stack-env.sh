#!/usr/bin/env bash

stack_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

_stack_unbracket_host() {
  local host="${1:-}"
  if [[ "${host}" == \[*\] ]]; then
    printf '%s\n' "${host:1:${#host}-2}"
    return
  fi
  printf '%s\n' "${host}"
}

_stack_display_host() {
  local host
  host="$(_stack_unbracket_host "${1:-}")"
  case "${host}" in
    0.0.0.0)
      printf '127.0.0.1\n'
      ;;
    ::)
      printf '::1\n'
      ;;
    *)
      printf '%s\n' "${host}"
      ;;
  esac
}

_stack_url_host() {
  local host
  host="$(_stack_display_host "${1:-}")"
  if [[ "${host}" == *:* && "${host}" != \[*\] ]]; then
    printf '[%s]\n' "${host}"
    return
  fi
  printf '%s\n' "${host}"
}

resolve_repo_dir() {
  local name="$1"
  local explicit_value="${2:-}"
  printf '%s\n' "${explicit_value:-${stack_root}/../${name}}"
}

export_stack_env() {
  export XIAN_CLI_DIR="${XIAN_CLI_DIR:-$(resolve_repo_dir xian-cli "${XIAN_CLI_DIR:-}")}"
  export XIAN_ABCI_DIR="${XIAN_ABCI_DIR:-$(resolve_repo_dir xian-abci "${XIAN_ABCI_DIR:-}")}"
  export XIAN_CONFIGS_DIR="${XIAN_CONFIGS_DIR:-$(resolve_repo_dir xian-configs "${XIAN_CONFIGS_DIR:-}")}"
  export XIAN_CONTRACTING_DIR="${XIAN_CONTRACTING_DIR:-$(resolve_repo_dir xian-contracting "${XIAN_CONTRACTING_DIR:-}")}"
  export XIAN_PY_DIR="${XIAN_PY_DIR:-$(resolve_repo_dir xian-py "${XIAN_PY_DIR:-}")}"
  export XIAN_INTENTKIT_DIR="${XIAN_INTENTKIT_DIR:-$(resolve_repo_dir xian-intentkit "${XIAN_INTENTKIT_DIR:-}")}"
  export XIAN_INTENTKIT_ENV="${XIAN_INTENTKIT_ENV:-local}"
  export XIAN_INTENTKIT_DEBUG="${XIAN_INTENTKIT_DEBUG:-true}"
  export XIAN_INTENTKIT_RELEASE="${XIAN_INTENTKIT_RELEASE:-local}"
  export XIAN_INTENTKIT_PROJECT_NAME="${XIAN_INTENTKIT_PROJECT_NAME:-xian-intentkit-stack-v4}"
  export XIAN_INTENTKIT_ENV_FILE="${XIAN_INTENTKIT_ENV_FILE:-${XIAN_INTENTKIT_DIR}/deployment-v4/stack.env}"
  export XIAN_INTENTKIT_HOST="${XIAN_INTENTKIT_HOST:-127.0.0.1}"
  export XIAN_INTENTKIT_PUBLIC_HOST="$(_stack_url_host "${XIAN_INTENTKIT_PUBLIC_HOST:-${XIAN_INTENTKIT_HOST}}")"
  export XIAN_INTENTKIT_PORT="${XIAN_INTENTKIT_PORT:-38000}"
  export XIAN_INTENTKIT_API_PORT="${XIAN_INTENTKIT_API_PORT:-38080}"
  export XIAN_INTENTKIT_S3_PORT="${XIAN_INTENTKIT_S3_PORT:-39000}"
  export XIAN_INTENTKIT_PRICE_STRATEGY="${XIAN_INTENTKIT_PRICE_STRATEGY:-}"
  export XIAN_INTENTKIT_PRICE_FIXED_USD="${XIAN_INTENTKIT_PRICE_FIXED_USD:-}"
  export XIAN_INTENTKIT_PRICE_SOLANA_MINT="${XIAN_INTENTKIT_PRICE_SOLANA_MINT:-}"
  export XIAN_INTENTKIT_PRICE_MARKET_URL="${XIAN_INTENTKIT_PRICE_MARKET_URL:-}"
  export XIAN_DEX_AUTOMATION_DIR="${XIAN_DEX_AUTOMATION_DIR:-$(resolve_repo_dir xian-dex-automation "${XIAN_DEX_AUTOMATION_DIR:-}")}"
  export XIAN_DEX_AUTOMATION_ENABLED="${XIAN_DEX_AUTOMATION_ENABLED:-0}"
  export XIAN_DEX_AUTOMATION_HOST="${XIAN_DEX_AUTOMATION_HOST:-127.0.0.1}"
  export XIAN_DEX_AUTOMATION_PUBLIC_HOST="$(_stack_url_host "${XIAN_DEX_AUTOMATION_PUBLIC_HOST:-${XIAN_DEX_AUTOMATION_HOST}}")"
  export XIAN_DEX_AUTOMATION_CONFIG="${XIAN_DEX_AUTOMATION_CONFIG:-${stack_root}/.artifacts/dex-automation/config.yaml}"
  # Preserve config-owned custody unless the operator explicitly overrides it.
  if [[ -n "${XIAN_DEX_AUTOMATION_PRIVATE_KEY_FILE:-}" ]]; then
    export XIAN_DEX_AUTOMATION_PRIVATE_KEY_FILE
  fi
  export XIAN_CONTRACTS_DIR="${XIAN_CONTRACTS_DIR:-${stack_root}/contracts}"
  export XIAN_PROMETHEUS_IMAGE="${XIAN_PROMETHEUS_IMAGE:-prom/prometheus:v3.12.0}"
  local errors=()
  local log_limit
  for log_limit in XIAN_DOCKER_LOG_MAX_FILE_MB XIAN_DOCKER_LOG_MAX_FILES; do
    if [[ -n "${!log_limit:-}" && ! "${!log_limit}" =~ ^[1-9][0-9]*$ ]]; then
      errors+=("${log_limit} must be a positive integer")
    fi
  done

  if [[ "${#errors[@]}" -gt 0 ]]; then
    printf 'xian-stack security configuration error:\n' >&2
    local error
    for error in "${errors[@]}"; do
      printf '  - %s\n' "${error}" >&2
    done
    return 1
  fi
}

require_stack_paths() {
  local required_paths=(
    "${XIAN_CLI_DIR}"
    "${XIAN_ABCI_DIR}"
    "${XIAN_CONFIGS_DIR}"
    "${XIAN_CONTRACTING_DIR}"
    "${XIAN_PY_DIR}"
    "${XIAN_CONTRACTS_DIR}"
  )

  for path in "${required_paths[@]}"; do
    if [[ ! -d "${path}" ]]; then
      printf 'missing required directory: %s\n' "${path}" >&2
      return 1
    fi
  done
}

require_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    printf 'docker is required but not installed\n' >&2
    return 1
  fi

  docker compose version >/dev/null
}

require_uv() {
  if ! command -v uv >/dev/null 2>&1; then
    printf 'uv is required but not installed\n' >&2
    return 1
  fi
}
