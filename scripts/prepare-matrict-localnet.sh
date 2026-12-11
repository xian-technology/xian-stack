#!/usr/bin/env bash
# Prepare the two host-side executables and the independent wallet for the five-node gate.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tools="${XIAN_COMET_TOOLS_DIR:-$root/.artifacts/comet-bin}"
js="${XIAN_JS_DIR:-$root/../xian-js}"
if [[ "${1:-}" != --native && ( ! -x "$tools/cometbft" || ! -x "$tools/xian-validator-key" ) ]]; then
    python3 "$root/scripts/build_comet_tools.py" --output "$tools"
fi
if [[ ! -x "$js/node_modules/.bin/tsc" ]]; then
    npm --prefix "$js" ci --ignore-scripts
fi
npm --prefix "$js" run build --workspace @xian-tech/types
npm --prefix "$js" run build --workspace @xian-tech/client
