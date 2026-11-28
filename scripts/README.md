# Scripts

## Purpose

This folder contains the stable backend control surface and the local runtime
tooling behind `xian-stack`.

## Key Files

- `backend.py`: the main machine-facing backend command surface
- `stack_credentials.py`: literal credential parsing, private atomic storage,
  and decoded environment handoff shared by Python, shell, and Make
- `configure_node.py`: builds node configuration arguments directly from the
  Make environment and parses `CONFIGURE_ARGS` as argument data
- `dex_automation_backend.py`: stack adapter for the optional
  `xian-dex-automation` Python sidecar, including generated config, service
  wallet key file, process lifecycle, and health probing
- `stack-env.sh`: shared environment/bootstrap shell helper for Compose flows
- `release-safety.sh`: cross-repo release gate that runs repo validation plus
  the native-VM and governance localnet safety paths
- `smoke-stack.sh` and `smoke-cli.sh`: isolated repo-level smoke entrypoints
- `smoke_isolation.py`: creates private runtime paths, images, projects and
  ports before launching the internal `smoke-*-run.sh` payloads; owns cleanup
- `localnet-init.py`: multi-node localnet creation, including local-only
  validator keys, bundle-backed genesis selection, fixed VM execution, and
  optional BDS wiring
- `localnet-dex-bootstrap.py`: opt-in local DEX deployment harness for a
  running local node or generated localnet; it deploys `con_pairs`, `con_dex`,
  optional `con_dex_helper`, and a reusable local demo pool for DEX UI and
  event testing
- `localnet-workload.py`: deterministic workload execution against the localnet
- `localnet-tps-bench.py`: repeatable throughput sweeps for a running localnet;
  it writes benchmark artifacts under `.artifacts/tps-bench/` and reports both
  committed chain throughput and end-to-end client workload throughput
- `localnet-e2e.py`: the layered 5-validator localnet end-to-end program
  that exercises the live stack phase by phase, including direct and
  permit-authorized `currency.approvals` flows, live contract rollback probes,
  native transfer fan-out, VM-heavy contract workloads,
  restart-and-convergence chaos coverage, timed soak/abuse coverage, an opt-in
  IntentKit Xian-native x402 buyer phase via `--intentkit-x402`, and writes
  artifacts under
  `.artifacts/localnet-e2e/<run-id>/`, including the node report
  `node_report.json`
- `localnet_node_report.py`: collects fixed VM capability status from a running
  localnet and emits a node report as JSON;
  it reads the Xian app metrics exporter, not the CometBFT metrics endpoint
- `localnet_*_checks.py`: live crash, partition, fresh-node sync, nonce,
  independent accounting, and resource-boundary scenarios
  used by the main E2E phase registry.
- `e2e_hooks/`: one-shot crash instrumentation copied only into disposable
  test containers; it is not included in the node image.
- `localnet_replay_corpus.py`: exports public block-replay inputs and verifies
  re-execution against the source network. `e2e_replay_hooks/` captures actual
  replay results so persisted CometBFT responses cannot satisfy the comparison.
- `localnet-protocol-safety.py`: focused protocol safety exercise against a
  real 5-validator localnet, including validator/delegation
  flows, real duplicate-vote evidence injection, governance state-patch
  activation, and announce-leave coverage, with JSON artifacts under
  `.artifacts/localnet-protocol-safety/<run-id>/`
- `localnet-workload.py`, `localnet-memwatch.py`,
  `localnet-leak-hunt.py`, `localnet-perf-summary.py`: deeper runtime
  investigation helpers
- `node_store_snapshot_backend.py`: image-backed offline full-store export and
  native inspection for the structured backend commands
  `node-store-snapshot-export` and `node-store-snapshot-inspect`
- `export_node_store_snapshot.py`: stopped-source archive production, protected
  identity exclusions, bounded archive streams, canonical signed v2 manifests,
  and destination-local no-overwrite publication; the public operator entrypoint
  is `xian snapshot export`, which also proves the managed runtime is stopped
- `release_manifest.py` and `trusted_publishers.py`: release and publisher
  support helpers
- `release_orchestrator.py`: local multi-repo release planner and tag pusher for
  the full Xian workspace

## Notes

The credentials file contains only `XIAN_POSTGRAPHILE_PASSWORD`. Values
use JSON strings after an explicit version marker, preserving quotes,
backslashes, dollar text, and newlines:

```text
# xian-stack-credentials-v1
XIAN_POSTGRAPHILE_PASSWORD="operator-selected value"
```

The BDS password is the whole content of one owner-only file (mode `0600`;
trailing newlines are ignored, as Postgres' `POSTGRES_PASSWORD_FILE` does):
`XIAN_BDS_PASSWORD_FILE`, by default `.stack-bds-password` beside the
credentials file. It is generated on first use, must differ from the
PostGraphile password and must not be `xian`. Consumers only ever receive its
path: Compose mounts it as `/run/secrets/xian_bds_password` for Postgres, the
PostGraphile role setup and the node.

The reader requires the version marker and JSON-quoted strings. Unknown keys,
malformed values and duplicate entries fail before commands run. Shell
expressions are literal values. Nonempty environment values override stored
values. Credentials are created with mode `0600`, and a private sibling lock
serializes first use. Compose receives decoded environment values.
`CONFIGURE_ARGS` uses shell-style
quoting to group arguments, with no command or variable expansion.

- Prefer stable script entrypoints over ad hoc shell fragments in CI or
  operator docs.
- `backend.py` is the contract to build on if another repo or tool wants to
  drive the local stack programmatically.
- `dex_automation_backend.py` expects the sibling `xian-dex-automation` repo
  by default. Override `XIAN_DEX_AUTOMATION_DIR`,
  `XIAN_DEX_AUTOMATION_CONFIG`, or
  `XIAN_DEX_AUTOMATION_PRIVATE_KEY_FILE` for non-standard layouts.
- `network.json` under `.localnet/` includes local-only validator private keys
  for automated governance flows. Treat it as disposable dev material and do
  not reuse it outside the local test network.
- `localnet-dex-bootstrap.py` is a post-start local harness, not a genesis
  mutation and not product packaging. The base contract bundle remains
  unchanged; local DEX availability is an explicit operator action. Product
  entrypoints live in `xian-dex`, and this stack script remains available for
  release/e2e validation and low-level local debugging.
- The protocol safety runner should be executed through `uv` with the
  `xian-abci` project and local `xian-py` package available, preferably through
  `make localnet-protocol-safety`.
- `make localnet-node-report` is the quick operator/debugging path for
  checking whether all localnet nodes report the fixed Xian VM capability.
- `make localnet-vm-tps-bench` is the benchmark wrapper for a tuned 5-node
  native-VM localnet. Prefer `committed_workload_tps` over client-side
  `workload_tps` when reporting chain throughput.
- `./scripts/release-safety.sh` and `make release-safety` are the release-grade
  stack entrypoints. They validate sibling repos, run the localnet e2e harness,
  enforce the node report, and run the protocol safety localnet.

```mermaid
flowchart LR
  Backend["backend.py"] --> Compose["Compose lifecycle"]
  Backend --> Localnet["localnet-init and localnet-up"]
  Localnet --> Workloads["localnet-workload"]
  Localnet --> E2E["localnet-e2e"]
  Localnet --> ProtocolSafety["protocol-safety"]
  E2E --> RuntimeReport["Node report"]
  ProtocolSafety --> ReleaseSafety["release-safety"]
  RuntimeReport --> ReleaseSafety
```

The offline store commands share `node_store_runtime_guard.py`, also shipped as
`/usr/local/bin/xian-node-store-check-stopped`. Run this stdlib script on the
Docker host with `--home HOME`; it accepts a fresh home only after a successful
global container query and refuses any running writable parent/subpath mount.
Unknown Docker query or mount inventories cannot prove a node stopped.

Export mounts the donor at the runtime home and its known host alias, preserving
configured absolute identity exclusions through the shared Node path rules.
Unavailable absolute identity files are refused before copying. Use relative
identity paths within the node home, or an accessible configured home alias;
never remove keys or signing state to make a backup proceed.

## Performance campaigns

`localnet-tps-bench.py` runs repeated transfer/contract-heavy workloads with
explicit nonce/chi (`manual`) or persistent SDK nonce/simulation (`automatic`).
`localnet_benchmark_checks.py` validates successful samples and compares medians
against an explicitly accepted, compatible baseline. `localnet-workload.py`
keeps its `simulated` default for existing E2E consumers. See the public
[performance guide](../../xian-docs-web/node/performance.md) for invocation,
measurement boundaries and the hosted CI policy. Benchmark reports exclude
wallet derivation seeds, private keys and raw workload output.

The [paid account benchmark guide](../docs/ACCOUNT_BENCHMARK.md) covers
`account_benchmark.py`, the native Comet tools and local migration checks.
The shielded relayer and DEX deployer accept encrypted active backups with
`XIAN_SHIELDED_RELAYER_ACTIVE_BACKUP_FILE` / `XIAN_SHIELDED_RELAYER_BACKUP_PASSWORD`
and `XIAN_ACTIVE_BACKUP_FILE` / `XIAN_BACKUP_PASSWORD`, respectively.
Select one credential source. The signer verifies the backup's role and
chain when constructing a transaction.
