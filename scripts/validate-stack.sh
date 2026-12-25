#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/stack-env.sh"

export_stack_env
require_stack_paths
require_docker
require_uv

cd "${stack_root}"

python3 ./scripts/release_manifest.py validate
bash -n docker/malachite/run-node.sh
docker compose -f docker-compose-contracting.yml config -q
docker compose --profile monitoring -f docker-compose-monitoring.yml config -q
if [[ -f "${XIAN_INTENTKIT_DIR}/docker-compose.yml" ]]; then
  docker compose --env-file /dev/null \
    --project-name "${XIAN_INTENTKIT_PROJECT_NAME:-xian-intentkit-stack-v4}" \
    --project-directory "${XIAN_INTENTKIT_DIR}" \
    -f "${XIAN_INTENTKIT_DIR}/docker-compose.yml" \
    -f docker-compose-intentkit.yml -f docker-compose-intentkit-linux.yml \
    config -q
fi
uv run --project "${XIAN_CLI_DIR}" python3 "${XIAN_CONFIGS_DIR}/scripts/validate-manifests.py"
./scripts/test-monitoring-rules.sh

printf 'xian-stack validation passed\n'
