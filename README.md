# xian-stack

`xian-stack` builds Xian’s signed Malachite node image and runs local
validator networks and their validation suites. The Rust consensus node
connects to the Python application over a private Unix socket. The application
executes contracts through the native Xian VM. `xian-cli` prepares node homes
and `xian-deploy` installs signed images on Linux hosts.

## Quick Start

Keep `xian-abci`, `xian-configs`, `xian-contracting`, `xian-py`, and `xian-js`
beside this repository. Use Python 3.14, uv, the Rust toolchain declared by the
node crate, and Docker for the container build and indexed end-to-end checks.

```bash
make localnet-build
LOCALNET_NODES=5 make localnet-init
make localnet-up
make localnet-status
make localnet-logs LOCALNET_LOG_NODE=0
make localnet-down
```

This creates a development chain under `.malachite-localnet/`. RPC listens on
loopback, starting at port 37000 with three ports per validator. Use
`XIAN_MALACHITE_LOCALNET_HOME` and `LOCALNET_PORT_OFFSET` to run a separate
chain without touching an existing home. `LOCALNET_GENESIS_PROFILE=strict`
uses hybrid accounts. `matrict` also enables the private payment pool.
If an application or consensus process exits, the supervisor stops the group
and records which process exited. `make localnet-logs` includes this report.

Run `make localnet-build` to prepare the host binary and application, then use
`make node-init`, `make node-start`, `make node-status`, and `make node-stop`
for a separate one-validator development home under `.malachite-node/`.
The deployed runtime instead starts from a prepared, reviewed genesis and
signed image. Follow [xian-deploy’s runtime guide](../xian-deploy/roles/xian_malachite/README.md).

Fresh strict and matrict localnets generate a private `peer-tls.key` per node
and a public `peer-roster.json` under the network home. Recreate disposable
strict localnets that predate this change or provision the new keys and
roster before starting them. Standard loopback localnets use the development
transport. Keep the roster and private seeds out of release assets.

Build an unsigned development image with `make abci-build`. For a supported
release, use the signed image from the tagged release and verify its digest
against the exact `release-manifest.json` asset. The native deployment role
also requires offline SLH-DSA approval of this image and manifest. Collect
three independent approvals after publication and before deployment,
following the [release ceremony](../xian-deploy/roles/xian_malachite/README.md#offline-release-approval).
Keep approval keys off CI. The release recipe must pin a node revision
including `malachite-node/transport`, `malachite-node/patches` and the matching
Cargo lock digest. Both local dependency directories ship in the build
context from that pinned revision.

### Run the Python-free validator image

`make validator-build` builds the unsigned `xian-validator:local` image
directly from the current ABCI and contracting checkouts. It runs the
Rust application and consensus node together. `make validator-operator` tests
the CLI, deployment checks and image with fresh homes. `make validator-e2e` builds
the image and runs two fresh five-validator networks in sequence, standard
then MatRiCT. Wallets and Python test tools run on the host.

See [packaging and recovery](docs/VALIDATOR_IMAGE.md) for image transfer,
home layout, startup and checkpoint recovery. Use separate fresh homes
for this rehearsal. The integrated image remains the signed default.

### Rehearse peer isolation and key rotation

Use a locally built native image with the current transport and application.

```bash
make abci-build
XIAN_REHEARSAL_IMAGE=xian-node-malachite:local \
  uv run --locked pytest -q -s tests/test_malachite_isolation.py
```

The test launches four strict validators with independent stores and peer
credentials on an internal Docker bridge. It publishes no ports. It checks
certified block and application hash agreement before and after a validator
outage. It then changes one transport key, checks that the unenrolled node
cannot follow the other three, updates the trusted rosters, and confirms that
all four converge again. Cleanup removes only the rehearsal containers,
anonymous volumes and bridge. Use separate machines for independent clock,
network, storage and host failure testing.

For application BDS maintenance, pass the prepared application's home directly
to the native tool, for example `xian-bds-snapshot --home /path/to/node/app export`.
Use the certified recovery commands in the deployment guide for consensus
history and signing state.

To include IntentKit v4, use `make node-start INTENTKIT=1` or
`make localnet-up INTENTKIT=1`. The normal status and stop targets include
the optional Docker services. See the [IntentKit guide](../xian-docs-web/tools/xian-intentkit.md)
for configuration and wallet key storage.

## Five-Validator Validation

```bash
make localnet-e2e                           # core validation
make localnet-e2e LOCALNET_E2E_SUITE=full    # full release qualification
make localnet-e2e LOCALNET_E2E_SUITE=load    # mixed workload and soak checks
make localnet-e2e LOCALNET_E2E_SUITE=dex     # trading and automation recovery
make localnet-e2e LOCALNET_E2E_SUITE=upgrade # only the governed protocol upgrade
make release-safety
```

The harness owns a fresh five-validator network and disposable PostgreSQL,
builds the Rust binary, and leaves evidence under `.artifacts/localnet-e2e`.
The core and full suites require Node.js and the sibling wallet build. The
full suite also uses the sibling contract catalog, DEX, and automation service.
The full suite also runs a transfer-only chain with short evidence windows
to test live pruning, archival reads and restart. It reuses the private
payment network's port range after that network stops.

The full suite ends with a governed protocol upgrade; the upgrade suite runs
only that phase. It builds a second application environment whose
vm-core has the `test-protocols` cargo feature, in `.artifacts` with its own
uv cache so the test wheel never reaches release environments. Pass
`LOCALNET_E2E_TEST_PROTOCOL_APP_BIN` to reuse one. On a disposable chain with
a 20-block minimum lead and a 5-block cancel cutoff, four validators run the
test build and one runs the release build. Governance schedules the test
protocol, cancels it before the cutoff, schedules it again and has a late
cancel refused. The release validator must exit with code 86 after the height
before activation and refuse to restart. The others cross, where the same
transfer costs one more chi. The stopped validator then restarts on the
test build and catches up. Release images refuse a vm-core with test
protocols (`scripts/release_protocols.py`).

Validate runs smoke checks on branch pushes, pull requests and manual runs.
Localnet Safety runs core on pull requests targeting `main`, and full on
every push to `main` and daily at 02:17 UTC. Select any suite manually
in Actions. Local runs default to core and manual CI runs default to full.
Release tags matching `v*` require full qualification before publication.
Validator Rehearsal builds the validator image from the release-manifest pins
and runs `make validator-e2e` on every push to `main`, on `v*` tags and on
manual runs, reusing image layers from the Actions cache.

Full runs each of the 12 core phases once in the same relative order, with
additional checks between them. Register new core phases in
`scripts/localnet_e2e_phases.py` and select them from the full registry.

E2E defaults to ports 27000–27032 (offset `-10000` from 37000). For
concurrent runs, set `LOCALNET_E2E_PORT_OFFSET` to give each network its
own range outside the host's dynamic TCP ports. Use an existing
locally built executable with `LOCALNET_E2E_NODE_BIN=/absolute/path/to/xian-malachite`.
`LOCALNET_E2E_BUILD=0` builds nothing, so the full and upgrade suites then need
`LOCALNET_E2E_TEST_PROTOCOL_APP_BIN`. Both Cargo and the harness honor `CARGO_TARGET_DIR`
relative to this checkout. Only the sanitized public proof is suitable for CI
publication.

The E2E guide describes the chain, BDS, fee accounting, private payments,
contract behavior, eviction and restart recovery, and certified snapshot and
checkpoint checks. [Five-validator E2E guide](../xian-docs-web/node/localnet-e2e.md)

To qualify public indexed reads, run the [GraphQL proxy rehearsal](docker/README.md#public-graphql)
separately from other five-validator runs.

## Principles

- Use a fresh genesis for current Malachite networks. Keep validator keys,
  signing journals, and consensus storage separate from working checkouts.
- Build releases from immutable component and toolchain pins. The release
  recipe binds the native node version and the exact `Cargo.lock` digest.
- Keep runtime-local paths and configurable ports private by default. Local
  tool commands must preserve existing homes when initializing another chain.

## Key Directories

- `docker/`: native node and sidecar images.
- `scripts/`: backend commands, native E2E and release validation.
- `release/rust-inputs/`: reviewed Rust wheel dependency locks per pinned
  component source revision.
- `tests/`: backend, security policy, and release validation tests.

## Validation

```bash
uv sync --locked --group dev
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -q
make validate
make smoke
```

The DEX automation backend tests use the sibling checkout’s locked environment.
`make smoke` builds the native executables and checks transaction relay and
restart without an existing localnet.

## Related Docs

- [Repository guidelines](AGENTS.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Private payment validation](docs/MATRICT_LOCALNET.md)
- [Stack scripts](scripts/README.md)
- [Linux deployment](../xian-deploy/README.md)
