#!/usr/bin/env bash
# Prepare the independent wallet for the five-node gate.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
js="${XIAN_JS_DIR:-$root/../xian-js}"
if [[ ! -x "$js/node_modules/.bin/tsc" ]]; then
    npm --prefix "$js" ci --ignore-scripts
fi
npm --prefix "$js" run build --workspace @xian-tech/types
npm --prefix "$js" run build --workspace @xian-tech/client
