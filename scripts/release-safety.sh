#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/stack-env.sh"

repo_validation=1

while (($#)); do
  case "$1" in
    --skip-repo-validation)
      repo_validation=0
      ;;
    *)
      printf 'unknown argument: %s\n' "$1" >&2
      exit 1
      ;;
  esac
  shift
done

run_step() {
  printf '\n==> %s\n' "$1"
  shift
  "$@"
}

validate_repo() (
  cd "$1"
  ./scripts/validate-release.sh
)

cd "${stack_root}"
docker info --format '{{.ServerVersion}}' >/dev/null
require_uv

if [[ "${repo_validation}" == "1" ]]; then
  run_step "Validate xian-contracting release gate" \
    validate_repo "$(resolve_repo_dir xian-contracting "${XIAN_CONTRACTING_DIR:-}")"
  run_step "Validate xian-abci release gate" \
    validate_repo "$(resolve_repo_dir xian-abci "${XIAN_ABCI_DIR:-}")"
  run_step "Validate xian-stack repo" ./scripts/validate-stack.sh
fi

run_step "Run the five-validator Malachite release suite" \
  make localnet-e2e LOCALNET_E2E_SUITE=full
run_step "Rehearse the public GraphQL image against a real network" \
  make graphql-rehearsal
