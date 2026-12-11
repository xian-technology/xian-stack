# Repository Guidelines

## Scope
- `xian-stack` owns Malachite node images, native development topology, runtime backend commands, and five-validator release qualification.
- This repo is a backend, not the long-term operator UX. Public workflows should move into `xian-cli`.
- Keep protocol logic out of this repo unless the runtime backend truly requires it.

## Shared Convention
- Follow the shared repo convention in `xian-meta/docs/REPO_CONVENTIONS.md`.
- Keep this repo aligned with that standard for root docs, backlog notes, and major folder entrypoints.
- Follow the shared change workflow in `xian-meta/docs/CHANGE_WORKFLOW.md`.
- Before push, review downstream impact on `xian-deploy` and `xian-docs-web`, and run the local validation path from this file.

## Project Layout
- `Makefile`: native image build, `node-*` and `localnet-*` development runtime
  operations, and validation entrypoints.
- `docker/`: native image and runtime definitions, plus archived release inputs.
- `scripts/malachite_localnet*.py` and `scripts/localnet_malachite_*.py`:
  development supervision and native end-to-end validation.
- `contracts/`: runtime-local contract mount/data directory.

## Workflow
- The shared `~/xian` sibling workspace is the only supported authoring model.
- The stack expects sibling checkouts of `xian-abci`, `xian-configs`,
  `xian-contracting`, and `xian-py`.
- Use `xian network localnet` for local validator management and
  `xian node malachite prepare` to prepare a reviewed home for `xian-deploy`.
  Reserve direct `make node-*` and `make localnet-*` commands for backend
  validation and development.
- Use `release-manifest.json` for active signed builds. Only archived release
  reproduction, replay, and maintenance use the explicit CometBFT recipe or
  `cometbft-` runtime targets.
- Prefer path-driven integration over copying code into images. The containers should consume mounted repos from the shared workspace.
- Keep runtime images on supported LTS toolchains. Do not reintroduce the deprecated NodeSource 16 install path.
- Keep the PostGraphile service on the stable v5 line once validated here.
- The current plugin ecosystem is mixed: `postgraphile` should track stable
  v5, while plugins without a stable v5 release may remain on their current RC
  line until upstream publishes stable versions.
- Keep PostGraphile startup behavior explicit. Prefer health checks and wrapper scripts over legacy retry flags that no longer exist in v5.

## Validation
- Preflight: `make validate`
- Lint and tests (CI runs them): `uv sync --locked --group dev`, then
  `uv run --locked ruff check .`, `uv run --locked ruff format --check .` and
  `uv run --locked pytest -q`. Sync the `xian-dex-automation` sibling for the
  automation backend tests. The historical ML-DSA test runs when its
  `xian-validator-key` executable is available.
- Native runtime smoke: `make smoke`
- Five-validator validation: `make localnet-e2e LOCALNET_E2E_SUITE=full`
- Inspect resolved paths: `make print-env`
- Validate the smallest affected runtime flow after preflight.
- Preferred operator smoke path lives in `xian-cli`; this repo validates the
  backend those commands call.
- Common paths:
  - `make abci-build`
  - `make localnet-build`
  - `make node-init`
  - `make node-status`
  - `make node-start`
  - `make node-stop`

## Notes
- This repo now has a real smoke harness for the base ABCI path. Keep it green when changing Dockerfiles, compose files, or backend lifecycle targets.
- `make node-status` is part of the backend contract consumed by `xian-cli`.
  Keep it emitting machine-readable JSON.
- The stack mounts `xian-configs` into the ABCI container so canonical chain
  fixtures can live outside `xian-abci`.

## Shared Agent Practices
- Keep changes clean, modular, and professional. Prefer small, cohesive modules, clear naming, explicit boundaries, and tests over quick patches.
- When code behavior, public APIs, user workflows, operator workflows, or configuration semantics change, check whether `../xian-docs-web` needs corresponding documentation updates. If this repo is `xian-docs-web`, update the relevant published docs in place. Write durable user/developer documentation, not a changelog entry.
- Follow `../xian-meta/docs/CODE_GRAPH_WORKFLOW.md` for graph freshness and source verification. Before relying on graph results, run `python3 ../xian-meta/scripts/graphify_workspace.py status --repo xian-stack` and refresh that repo if stale.
- For codebase questions, use the local graph first when `graphify-out/graph.json` exists: run `graphify query "<question>"`; use `graphify affected "<symbol>" --depth 1` for direct dependents, larger depths for transitive impact, and `graphify path "<A>" "<B>" --directed` for call paths and `graphify explain "<concept>"` for focused concepts.
- Dirty `graphify-out/` files are expected after hooks or incremental updates and are not a reason to skip graphify. Only skip graphify if the task is about stale or incorrect graph output, or the user explicitly says not to use it.
- Use `graphify-out/wiki/index.md` for broad navigation when it exists. Read `graphify-out/GRAPH_REPORT.md` only for broad architecture review or when query/path/explain do not surface enough context.
- For any non-trivial code change, update the local graph before final verification when `graphify-out/graph.json` exists. Run `python3 ../xian-meta/scripts/graphify_workspace.py refresh --repo xian-stack` from the repo root; use `--force` only for inspected, intentional shrinkage.
- After updating the graph, check cross-repo impact before finishing: use `graphify affected`, inspect returned source locations, and search affected sibling repos. A missing edge or truncated result does not prove there are no other consumers.
- If graphify or dependency analysis shows affected sibling repos, update those repos in the same change when the impact is real and the fix is in scope.
- Treat `graphify-out/` as a generated local artifact. Do not commit it.
