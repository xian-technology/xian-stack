# xian-stack

[![CI](https://github.com/xian-technology/xian-stack/actions/workflows/validate.yml/badge.svg)](https://github.com/xian-technology/xian-stack/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

`xian-stack` builds the signed Xian node image and runs local validator networks,
together with the test suites that qualify a release. Use it to develop against
a real multi-validator chain on your own machine.

[`xian-cli`](https://github.com/xian-technology/xian-cli) is the operator-facing
command line on top of this backend, and
[`xian-deploy`](https://github.com/xian-technology/xian-deploy) installs the
signed images on Linux hosts.

## Overview

```mermaid
flowchart LR
  Sources["xian-abci, xian-contracting, xian-configs, xian-py"] --> Localnet["Native localnet"]
  Sources --> Image["Node image"]
  Localnet --> E2E["End-to-end suites"]
  Image --> E2E
  E2E --> Release["Signed release"]
  Release --> Deploy["xian-deploy"]
  CLI["xian-cli"] --> Localnet
  Sidecars["Optional: PostGraphile, monitoring, IntentKit"] --> Localnet
```

A node is two processes: the Rust consensus node and the Python application,
connected by a private Unix socket. The application executes contracts through
the native Xian VM. Local networks run both natively from the sibling checkouts;
releases package them in one image.

## Quick Start

You need Python 3.14, [uv](https://docs.astral.sh/uv/), the Rust toolchain that
the node crate declares, and Docker for image builds and indexed end-to-end
checks. Keep `xian-abci`, `xian-configs`, `xian-contracting`, `xian-py` and
`xian-js` beside this repo.

```bash
make localnet-build
LOCALNET_NODES=5 make localnet-init
make localnet-up
make localnet-status
make localnet-logs LOCALNET_LOG_NODE=0
make localnet-down
```

This creates a development chain under `.malachite-localnet/`. RPC listens on
loopback, starting at port 37000 with three ports per validator. If an
application or consensus process exits, the supervisor stops the group and
records which process it was; `make localnet-logs` includes this report.

`make help` lists every target.

## Local Networks

| Setting | Effect |
| --- | --- |
| `LOCALNET_NODES` | number of validators (default 4) |
| `XIAN_MALACHITE_LOCALNET_HOME`, `LOCALNET_PORT_OFFSET` | run a separate chain without touching an existing home |
| `LOCALNET_GENESIS_PROFILE=strict` | hybrid accounts |
| `LOCALNET_GENESIS_PROFILE=matrict` | hybrid accounts and the private payment pool |
| `INTENTKIT=1` on `make localnet-up` or `make node-start` | also start IntentKit v4 in Docker; see the [IntentKit guide](https://docs.xian.technology/tools/xian-intentkit) |

Fresh strict and matrict localnets generate a private `peer-tls.key` per node
and a public `peer-roster.json` under the network home. A strict localnet
without them must be recreated, or given keys and a roster, before it starts.
Standard loopback localnets use the development transport. Keep the roster and
private seeds out of release assets.

For a one-validator development home under `.malachite-node/`, run
`make localnet-build` once, then `make node-init`, `make node-start`,
`make node-status` and `make node-stop`.

For BDS maintenance, pass the application's home directly to the native tool,
for example `xian-bds-snapshot --home /path/to/node/app export`. Consensus
history and signing state use the certified recovery commands in the
[runtime guide](https://github.com/xian-technology/xian-deploy/blob/main/roles/xian_malachite/README.md).

## Node Images

| Target | Builds |
| --- | --- |
| `make abci-build` | an unsigned development image, `xian-node-malachite:local` |
| `make validator-build` | the unsigned, Python-free `xian-validator:local` from the current checkouts |
| `make validator-operator` | the validator image, and tests it with the CLI and the deployment checks |
| `make validator-e2e` | the validator image, and runs two fresh five-validator networks: standard, then MatRiCT |

The integrated image is the signed default. The Python-free image runs the Rust
application and consensus node together and is for qualification in separate,
fresh homes; see [packaging and recovery](docs/VALIDATOR_IMAGE.md).

For a supported deployment, use the signed image from the tagged release and
check its digest against that release's `release-manifest.json`. Deployment also
needs three independent offline approvals of the image and manifest, collected
after publication; follow the
[release ceremony](https://github.com/xian-technology/xian-deploy/blob/main/roles/xian_malachite/README.md#offline-release-approval)
and keep approval keys off CI. The release recipe must pin a node revision that
includes `malachite-node/transport`, `malachite-node/patches` and the matching
Cargo lock digest. [Releases](docs/RELEASES.md) describes the whole procedure.

## End-to-End Validation

```bash
make localnet-e2e                             # core validation
make localnet-e2e LOCALNET_E2E_SUITE=full     # full release qualification
make localnet-e2e LOCALNET_E2E_SUITE=load     # mixed workload and soak checks
make localnet-e2e LOCALNET_E2E_SUITE=dex      # trading and automation recovery
make localnet-e2e LOCALNET_E2E_SUITE=upgrade  # only the governed protocol upgrade
make release-safety                           # repository gates and the full suite
```

The harness owns a fresh five-validator network and a disposable PostgreSQL,
builds the Rust binary, and leaves evidence under `.artifacts/localnet-e2e`.
The core and full suites need Node.js and the sibling wallet build; the full
suite also uses the sibling contract catalog, DEX and automation service.

[Localnet end-to-end suites](docs/LOCALNET_E2E.md) covers what each suite does,
ports and reuse of binaries, when CI runs them, and the peer isolation
rehearsal. The [five-validator guide](https://docs.xian.technology/node/localnet-e2e)
explains the checks from an operator's point of view.

## Principles

- **Fresh genesis for current networks.** Keep validator keys, signing journals
  and consensus storage separate from working checkouts.
- **Immutable release inputs.** Releases build from pinned components and
  toolchains. The recipe binds the native node version and the exact
  `Cargo.lock` digest.
- **Private by default.** Runtime paths and ports stay local. Commands must
  preserve existing homes when they initialize another chain.
- **A backend, not the operator interface.** Public workflows belong in
  `xian-cli`; protocol logic belongs in `xian-abci` and `xian-contracting`.

## Key Directories

- `scripts/` — backend commands, localnet and end-to-end harness, release tools
- `docker/` — node and sidecar images, including PostGraphile
- `monitoring/` — Prometheus, Alertmanager and Grafana configuration
- `workloads/` — contracts and scenarios the test suites run
- `release/rust-inputs/` — reviewed Rust wheel dependency locks per pinned
  component revision
- `contracts/` — runtime-local contract mount, not a home for shared contracts
- `tests/` — backend, security policy and release validation tests
- `docs/` — architecture, release procedures, validator image and backlog

## Validation

```bash
uv sync --locked --group dev
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -q
make validate
make smoke
```

`make smoke` builds the native executables and checks transaction relay and
restart without an existing localnet.

## Related Docs

- [AGENTS.md](AGENTS.md) — guidance for AI agents and contributors
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — components and dependency direction
- [docs/BACKLOG.md](docs/BACKLOG.md) — open work and follow-ups
- [docs/LOCALNET_E2E.md](docs/LOCALNET_E2E.md) — end-to-end suites and rehearsals
- [docs/VALIDATOR_IMAGE.md](docs/VALIDATOR_IMAGE.md) — Python-free validator packaging and recovery
- [docs/RELEASES.md](docs/RELEASES.md) — release order, signing and verification
- [docs/MATRICT_LOCALNET.md](docs/MATRICT_LOCALNET.md) — private payment validation
- [scripts/README.md](scripts/README.md) — what each script does
- [docker/README.md](docker/README.md) — sidecar images and public GraphQL
- [monitoring/README.md](monitoring/README.md) — metrics, dashboards and alerts

## License

MIT, see [LICENSE](LICENSE).
