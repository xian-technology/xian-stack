# xian-stack

`xian-stack` is the local runtime backend for Xian. It owns Docker images,
Compose topology, monitoring assets, localnet flows, and backend validation.
It is the implementation surface that sits behind the operator-facing
`xian-cli`, not a primary user-facing tool itself.

The stable machine-facing contract is `scripts/backend.py`. The `Makefile`
is the developer and debugging surface. `xian-cli` is the human-facing
control plane built on top of this backend.

## Runtime Shape

```mermaid
flowchart LR
  CLI["xian-cli"] -->|calls stable backend| Backend["scripts/backend.py"]
  Makefile["Makefile targets"] -->|developer and release gates| Backend
  Backend -->|renders and controls| Compose["Docker Compose topology"]
  Compose --> Node["Xian node"]
  Compose --> BDS["BDS and PostGraphile"]
  Compose --> Monitoring["Prometheus and Grafana"]
  Compose --> Dashboard["Dashboard"]
  Compose --> Sidecars["Optional sidecars"]
  Sidecars --> IntentKit["xian-intentkit"]
  Sidecars --> DexAutomation["xian-dex-automation"]
```

## Quick Start

Validate the stack:

```bash
python3 ./scripts/backend.py validate
make release-safety
```

Lint and run the Python test suite as CI does. The locked environment builds the
sibling `xian-abci`, `xian-contracting` and `xian-py` checkouts; the DEX
automation backend tests also need `xian-dex-automation` with its own synced
environment. The ML-DSA localnet test uses `xian-validator-key` on `PATH`.
Build it with Go from the pinned CometBFT source before running the suite:

```bash
uv sync --locked --group dev
(cd ../xian-dex-automation && uv sync --locked)
uv run --locked ruff check .
uv run --locked ruff format --check .
python3 scripts/build_comet_tools.py --output .artifacts/comet-bin
PATH="$PWD/.artifacts/comet-bin:$PATH" uv run --locked pytest -q
```

Run a stack-managed local development node with indexed reads and the local
observability UIs. `start` runs an existing node home (`.cometbft`, with BDS
data in `.bds.db`); it does not create one. Create a fresh single-node chain
with `xian-cli`, which generates a genesis whose only validator and founder is
the node's own key, then start it from this repo:

```bash
# in the sibling xian-cli checkout; the profile home defaults to ../xian-stack/.cometbft
uv run xian network create local-dev --chain-id xian-local-1 \
  --template single-node-dev --generate-validator-key --init-node
```

`make node-configure` builds genesis only from a bundle in `xian-configs`,
whose validator keys are fixed, so it cannot create a chain this node can sign
alone. To start over, stop the node and move `.cometbft` and `.bds.db` aside
before creating the new chain.

```bash
python3 ./scripts/backend.py start  --bds-enabled --dashboard --monitoring
python3 ./scripts/backend.py status --bds-enabled --dashboard --monitoring
python3 ./scripts/backend.py endpoints --bds-enabled --dashboard --monitoring
python3 ./scripts/backend.py health --bds-enabled --dashboard --monitoring
python3 ./scripts/backend.py stop   --bds-enabled --dashboard --monitoring
```

The stack-managed single node configures periodic empty blocks by default
(`XIAN_BLOCK_POLICY_MODE=periodic`, `XIAN_BLOCK_POLICY_INTERVAL=5s`) so local
contract time stays close to wall-clock time during interactive development.
Set `XIAN_BLOCK_POLICY_MODE=on_demand` and `XIAN_BLOCK_POLICY_INTERVAL=0s`
before `make node-configure` only when stale time during idle periods is
acceptable.

The transaction fee policy is chain state written at genesis, never node
configuration. `XIAN_TX_FEE_MODE`, `XIAN_MAX_TX_CHI` and `XIAN_MAX_BLOCK_CHI`
are genesis inputs: `make node-configure` forwards them only together with
`--genesis-bundle` in `CONFIGURE_ARGS` (and refuses them otherwise), and
`localnet-init` builds them into the localnet genesis. The chi caps apply in
every fee mode; an unset variable takes the node's genesis default
(`paid_metered`, 200,000 chi per transaction, 500,000 chi per block).

The stack defaults to fail-closed host bindings:

- CometBFT RPC binds to `127.0.0.1` unless `--public-rpc` is set.
- CometBFT and app metrics bind to `127.0.0.1` unless `--public-metrics` is set.
  The node listens for app metrics on `0.0.0.0:9108` inside the container;
  `XIAN_APP_METRICS_HOST` and `XIAN_APP_METRICS_PORT` (default
  `127.0.0.1:9108`) only choose the host address and port it is published on,
  and a non-loopback host needs `XIAN_PUBLIC_METRICS_ENABLED=1`.
- PostGraphile binds to `127.0.0.1` unless you run a BDS node and pass
  `--public-query` (read-only BDS surface; does not expose live RPC, mempool,
  or raw ABCI traffic).
- The GraphiQL browser UI is available at `http://127.0.0.1:5000/graphiql`
  for interactive queries against the read-only `/graphql` endpoint.
- `endpoints`, `status`, and `health` report the GraphiQL URL, and health marks
  the BDS surface degraded when the browser UI is not reachable.
- Local credentials are generated once into private files ignored by git:
  `.stack-secrets.env` holds the PostGraphile password, and the BDS password
  lives only in its own owner-only file `.stack-bds-password` (override the
  path with `XIAN_BDS_PASSWORD_FILE`). Compose mounts that file as the secret
  `/run/secrets/xian_bds_password` into Postgres (`POSTGRES_PASSWORD_FILE`)
  and into the node, whose `xian.toml` names it in `[bds] password_file`. See
  [scripts/README.md](scripts/README.md) for the file format.
- BDS node settings (connection, pool, catch-up, spool) live only in the node's
  `xian.toml` `[bds]` table. Change them with `xian-configure-node` flags, for
  example `make node-configure CONFIGURE_ARGS="--bds-pool-max-size 20"`, or in
  the xian-cli profile. Stack BDS variables select service enablement, persistent
  storage, the password-file path and snapshot operations; unknown variables
  in that namespace are rejected.
- BDS uses a dedicated read-only PostgreSQL role for PostGraphile rather than
  the BDS owner account.
- PostGraphile uses the standard v5 Amber preset, connection filtering and
  aggregates. Native v5 behaviors control mutations and collection fields;
  Grafserv settings control request limits and the GraphiQL route. GraphQL
  `id` is a global ID, numeric database IDs use `rowId`, and JSONB values are
  returned as native JSON.
- Local stack defaults may use third-party image tags for Postgres,
  Prometheus, Grafana, and node-exporter. Set
  `XIAN_REQUIRE_DIGEST_PINNED_THIRD_PARTY_IMAGES=1` for production/release-style
  validation; then `XIAN_POSTGRES_IMAGE`, `XIAN_PROMETHEUS_IMAGE`,
  `XIAN_GRAFANA_IMAGE`, and `XIAN_NODE_EXPORTER_IMAGE` must use `@sha256:`
  image refs.

### PostgreSQL Storage

BDS, localnet, and database CI use PostgreSQL 18.7. The database volume mounts
at `/var/lib/postgresql`; the image stores its cluster in `18/docker` below
that directory. `XIAN_POSTGRES_IMAGE` overrides the single-node image.

### Localnet

Run a fresh Malachite localnet on Linux or macOS with Rust, `uv`, and the Xian
sibling checkouts. Build the Rust node, then use the stack backend to generate
the Xian application genesis and launch four validators. `init` also installs
the Python application into the sibling `xian-abci` project's environment.

```bash
cargo build --locked --release --manifest-path ../xian-abci/malachite-node/Cargo.toml
python3 scripts/backend.py malachite-localnet-init
python3 scripts/backend.py malachite-localnet-start
python3 scripts/backend.py malachite-localnet-status
python3 scripts/backend.py malachite-localnet-logs --node 0
python3 scripts/backend.py malachite-localnet-stop
```

These commands use `.malachite-localnet/` by default. Supply `--home PATH` on
each command to keep another chain there and `--port-offset N` on `init` to
run both chains at once. The validator RPCs bind to `127.0.0.1`, beginning at
port `37000` with three ports per validator. `--nodes 1` is available for
single-validator development. With an external Cargo target directory or Python
environment, pass `--node-bin` or `--app-bin` to `start`. The same home can be
started again after `stop`, retaining its genesis, keys, state, and logs.

Initialization reports a local-only founder key file for signing development
transactions. Treat the home as private. It contains every validator seed.

The signed transfer and restart smoke creates a disposable four-validator
chain.

```bash
XIAN_MALACHITE_E2E_NODE_BIN="$PWD/../xian-abci/malachite-node/target/release/xian-malachite" \
  uv run --locked --group dev pytest -q \
  tests/test_malachite_localnet.py::test_native_malachite_relay_and_restart
```

[Paid account and validator benchmarks](docs/ACCOUNT_BENCHMARK.md) cover the four-node hybrid and ML-DSA-65 profiles.

Initialize, start, and exercise a multi-node localnet:

```bash
python3 ./scripts/backend.py localnet-init --nodes 4 --clean
python3 ./scripts/backend.py localnet-up    --wait-for-health --rpc-timeout-seconds 120
python3 ./scripts/backend.py localnet-workload --scenario counter_basic
```

Localnet initialization checks the committed `xian-abci/uv.lock` against the
sibling `xian-contracting` checkout. Use the matching revisions in the release
manifest to reproduce a pinned localnet run.

The generated `docker-compose-localnet.yml` names its own Compose project,
`xian-localnet`, so single-node `make node-stop` / `abci-down` cannot remove
localnet validators as orphans. A compose file generated before this change
keeps the directory project; regenerate it with `localnet-init --clean`.

To select an isolated image tag before generating a localnet, set
`XIAN_NODE_INTEGRATED_IMAGE`. Every generated node service uses the selected tag.

Bootstrap DEX contracts on a running local node for stack validation. General
DEX installs should use the repo-owned bootstrap script in `xian-dex`; this
make target is a stack validation convenience:

```bash
make localnet-up
make localnet-dex-bootstrap
# or against a specific RPC:
XIAN_DEX_BOOTSTRAP_RPC_URL=http://127.0.0.1:26657 make localnet-dex-bootstrap
```

DEX bootstrap submissions supply xian-py's simulated chi plus its margin (a
fixed budget would pay half of whatever it leaves unused). The deployer key
comes from `--deployer-key-file` / `XIAN_DEX_DEPLOYER_KEY_FILE`,
`XIAN_DEX_DEPLOYER_PRIVATE_KEY`, or the local stack keys; it is never passed
on the command line, where `ps` and shell history would show it.

Higher-level harnesses:

```bash
make localnet-protocol-safety        # 5-validator protocol safety harness
make localnet-e2e                    # core five-validator chain suite
make localnet-e2e LOCALNET_E2E_SUITE=full  # full release campaign
make localnet-vm-tps-bench           # repeated manual/automatic throughput sweep
make release-safety                  # full release-grade safety gate
```

For a local run, the harness builds from the sibling checkouts in your workspace.
The hosted Localnet Safety and release gates use the node revisions in
`release-manifest.json` and the CLI, contract catalog, DEX and recovery worker
revisions in `.github/actions/checkout-localnet/action.yml`.

The `dex` and `full` suites require the `xian-dex` and `xian-dex-automation`
siblings for `07-dex-automation-recovery`. It deploys the hash-pinned canonical DEX bundle
and a dedicated pool, then checks concurrent evaluation, a killed automation
writer, recovery through another validator during configuration reload, a
reverted swap followed by a successful swap, and an unrelated wallet transfer
while automation is pending. All five nodes must agree on receipts and balances;
nonce and input-debit checks reject duplicate execution. Private test-wallet
inputs are temporary and removed on completion or failure.
The phase also hides receipts for successful and reverted swaps while retaining
real committed nonce reads. Independent rules must trade from the same wallet,
and the original decision must not repeat across worker recreation, RPC reload,
or eventual receipt restoration. Both cases are required in the probe report.

See [performance measurement and CI baseline policy](../xian-docs-web/node/performance.md#repeatable-five-node-benchmarks)
for the two submission modes, repeated measurements and regression checks.

### Optional Sidecars

Deterministic DEX automation:

```bash
python3 ./scripts/backend.py start --no-bds-enabled --dex-automation
```

The default admin UI is `http://127.0.0.1:38280`. Config and service-wallet
key file are written under `.artifacts/dex-automation/`. Execution stays
disabled until `wallet.execute=true` in the config. Binding the admin UI to
a non-loopback host requires the same explicit `--public-query` opt-in.

The backend generates a service key only when creating a new configuration.
An existing configuration owns its key source; set
`XIAN_DEX_AUTOMATION_PRIVATE_KEY_FILE` only for an intentional override.
An existing empty key file is treated as damaged custody and is never replaced
automatically. Restore the intended key before starting or bootstrapping.

Automation status reports the effective credential source in
`dex_automation_credential_source`: `kind` is `file`, `environment`, or `null`,
and `source` is the absolute file path or environment-variable name. The
`dex_automation_wallet_key_path` field is `null` unless a file is selected.
Missing or invalid configuration produces a generic
`dex_automation_credential_source_error`, without exposing config or key values.

### Releases

Plan or apply a coordinated workspace release:

```bash
python3 ./scripts/release_orchestrator.py plan
python3 ./scripts/release_orchestrator.py apply
```

Release images are built from digest-pinned base images and checksum-pinned
external inputs, signed by digest, and accompanied by signed release assets.
See `docs/RELEASES.md` for verification commands.

For a fresh-chain Malachite release, derive a candidate recipe from the
committed Xian application and node source.

```bash
python3 scripts/release_manifest.py prepare-malachite \
  --abci-dir ../xian-abci --py-dir ../xian-py --image-name xian-node-malachite \
  --output release-manifest.candidate.json
```

The recipe pins the application commit, native version, and native
`Cargo.lock` SHA-256. Select the reviewed recipe as
`release-manifest.malachite.json` in the release commit. The release workflow
checks native relay and restart,
builds the Malachite image, and signs the image digest and recipe. The native
image starts the Rust node and Xian application together and connects them
through a private Unix socket.

## Runtime Recipes

`xian-stack` has two surfaces by design:

- `scripts/backend.py` is the stable machine contract used by `xian-cli`, CI,
  and automation.
- `make ...` targets are the developer and release-engineering surface for
  image builds, localnet harnesses, and deep validation.

Use the smallest recipe that proves the behavior you care about:

| Need | Command | What it proves |
| --- | --- | --- |
| Single local node with optional services | `python3 ./scripts/backend.py start ...` | Compose wiring, node health, dashboard / monitoring / BDS sidecars |
| Clean multi-node topology | `LOCALNET_NODES=5 make localnet-init && make localnet-up` | Validator topology, genesis distribution, peer connectivity |
| Workload smoke on a running localnet | `make localnet-workload` | Basic contract submission and transaction flow |
| Core five-validator Malachite E2E | `make localnet-e2e` | Signed payments, contract settlement and rollback, indexing recovery, fees, quorum, and fresh observer catch-up |
| Full E2E | `make localnet-e2e LOCALNET_E2E_SUITE=full` | Broad contract and product coverage, governance, snapshots, limits, and replay |
| DEX and automation | `make localnet-e2e LOCALNET_E2E_SUITE=dex` | Mixed trading and the automation recovery drill |
| x402 payments | `make localnet-e2e LOCALNET_E2E_SUITE=x402` | Live buyer and seller settlement, replay rejection, and indexed payment events |
| Load and soak | `make localnet-e2e LOCALNET_E2E_SUITE=load` | Burst and sustained mixed traffic |
| Focused IntentKit integration | `make localnet-e2e LOCALNET_E2E_SUITE=intentkit-x402 LOCALNET_E2E_INTENTKIT_X402=1` | Five-node bootstrap, health, compiler and local VM parity, core x402 and required IntentKit payment checks |
| Protocol safety harness | `make localnet-protocol-safety` | Validator set, delegation, evidence, governance, and state-patch behavior |
| Release gate | `make release-safety` | Repo validation plus the release-grade localnet gates |

The localnet harnesses are intentionally heavier than a clean topology. A
clean five-node network tells you that the validators can start and peer. The
e2e harness tells you that the product stack still behaves under realistic
contract, indexer, governance, recovery, and restart pressure.

The core and full E2E suites require a funded MatRiCT round trip on five local
validators with strict accounts, ML-DSA validator keys and paid metering.
See [the five-validator procedure](docs/MATRICT_LOCALNET.md) for build inputs,
the disabled-profile check and receipt requirements. Building the
native dependencies on a fresh host requires Rust 1.98 or newer and a C compiler;
the node image builds with Rust 1.100.0.

The independent `IntentKit x402 Integration` workflow runs on manual dispatch,
weekly, and on pull requests affecting its harness. Sibling repository revisions,
including IntentKit, are pinned in `.github/workflows/intentkit-x402.yml`; update
those pins deliberately when validating a dependency change. The focused suite
requires the IntentKit flag and rejects skipped phases. IntentKit uses its frozen
lockfile and the pinned sibling SDK. Its API import is checked before building
the five-node network, and its source/lockfile must remain unchanged afterward.

The payment path uses the real IntentKit tool and HTTP client with a local HTTP
seller and real on-chain settlement. Agent context, signer lookup and order
storage are supplied by the harness; this does not test an LLM agent session or
IntentKit's database persistence. The workflow uploads source revisions, the
phase summary and node report for seven days. Private network/config files and
signed payment payloads are excluded from that artifact.

The E2E run includes 48 seeded accounting operations by default. Set
`LOCALNET_E2E_INVARIANT_ROUNDS` to increase that workload and
`LOCALNET_E2E_SEED` to reproduce a sequence. Recovery checks create temporary
non-validator observers and briefly install crash hooks in disposable test
containers. The hooks are not part of the node image.

The `02-ed25519-genesis` phase checks all five validators reject forged and
noncanonical Ed25519 transactions for a signature error, then commits a contract
verification matrix and compares its results across validators. It also checks
that genesis contract submission timestamps match the shared genesis time in
both the generated state and live node queries.

The `03-contract-functionality` phase deploys eleven authored contracts and runs
214 interactions spanning builtin functions, collections, text/bytes, decimal
ledgers, escrow, batch payments, foreign storage, signatures and time/random
bridges. It checks explicit outcomes and state on all five validators, including
rollback and recovery after expected failures. Canonical deployment also covers
f-strings with nested quoted lookups and dictionary-literal interpolation,
checking their returned values and persisted state. Numeric checks pin exact V2 decimal arithmetic and rounding; two final RNG calls verify exact transaction-context seeding
and agreement across validators. See the
[contract coverage matrix](workloads/e2e/contract_suite/README.md) for scenarios
and limits. The same sources run in a fast native test before network execution.

Runtime regressions run inside the existing contract orchestration, storage,
validator governance, and nonce phases. They check owned-contract access and
metadata permissions, a shared chi budget across serial and nested constructors,
failed-constructor billing and rollback, zero-chi admission rejection without
consuming a nonce, and invalid stored values without interrupting later blocks.
The validator phase rejects registration through an intermediary contract while
retaining the valid validator removal and re-registration flow.

The storage phase also verifies dictionary key equality and duplicate replacement,
bounded large-integer comparisons, nested list removal, and rollback of writes and
events after an unhashable key. All five validators must agree on receipts and
persisted results, and a follow-up transaction must succeed after the failure.
It also exercises shared references and shallow copies, receiver evaluation order,
mutable defaults, live/lazy/consumable iterators and views, sorting and numeric
builtins, historical hash aliases, selected-object identity, lazy huge ranges and
storage snapshots. Cyclic return values and size-changing dictionary iteration
must roll back writes/events, and the next valid call must still succeed.

The permanent `21-fresh-node-sync` phase first catches up a nonvalidator by
block replay. It stops that source, uses the public CLI to export a signed
full-node-store archive, and restores a fresh nonvalidator with its own keys and
signing state. Tampered, wrong-chain and incomplete archives must fail before
publication. The restored observer must agree with all five validators, accept
still-valid evidence from before the backup, and remain consistent across two
restarts. The phase also checks governed evidence-retention growth and reduction
without shortening the retained target.

Each successful run also exports `replay-corpus/`: public configuration,
CometBFT block databases, expected transaction-result digests, and source
revisions. It excludes application state and node identity/signing files.
Transactions can still contain sensitive test inputs, so audit the complete
corpus before sharing it. Use the encrypted transport below for a sensitive
local capture. The harness rebuilds application state by replaying every block and compares the
application root, transaction outcomes, chi usage, and events for every block. The scheduled
Localnet Safety workflow repeats this replay on native ARM64 and x86-64 runners.
The current V2 application workflows are exercised by the five-node suite and
included in its captured block replay. The separate historical V1 application
observer in `xian-contracting` requires its pinned older release and is not run
against current V2 images. The public replay artifact records the image,
architecture, execution policy and result; encrypted replay also records the
authenticated transport digests. It never uploads raw replay logs or homes.
For a CI retry of an ordinary unencrypted artifact, manually dispatch
**Localnet Safety** with `replay_run_id` set to the prior run that uploaded
`xian-stack-replay-corpus`.
This skips network generation and runs only the two architecture jobs, checking
out the exact runtime commits recorded in that corpus. The image is built from
those inputs; portable replay tooling and hooks come from the reviewed workflow
revision. Both Stack revisions are recorded separately in the result. Replay
clears peer discovery and host-specific advertised addresses only in its
disposable config, without changing the archive, genesis or ledger data. An
exited replay process fails promptly and retains its local private diagnostic
log. This does not validate later application changes; leave the input empty
for a fresh full safety run.

To replay a sensitive local capture on those same native runners, first create
a private key directory and encrypt the exact archive with the maintained helper:

```bash
mkdir -m 700 /tmp/xian-replay-key
uv run python scripts/replay_corpus_bridge.py encrypt \
  --input .artifacts/localnet-e2e/<run-id>/replay-corpus \
  --output .artifacts/replay-ciphertext \
  --key-file /tmp/xian-replay-key/key
```

The helper creates a fresh mode-0600 key file and refuses existing outputs.
Publish only `blocks.tar.gz.enc` and the public `manifest.json` on a temporary
evidence Git commit. Never commit the key or a raw home/config directory. Verify
that the fixed repository secret `XIAN_REPLAY_CORPUS_TEST_KEY` does not already
exist, then set it through stdin from the key file; stop if the query fails or
the name is already in use. Dispatch **Localnet Safety** with the immutable
40-hex `replay_corpus_ref`, ciphertext `replay_archive_sha256`, and public
`replay_manifest_sha256` printed by the helper. These inputs cannot be combined
with `replay_run_id`; any replay input suppresses both network-generation jobs.
Retry encrypted evidence with the same three ref/digest inputs while the scoped
key and evidence ref remain available; `replay_run_id` alone does not decrypt it.

The import job verifies both digests and keeps its artifact encrypted. The
reviewed helper at the workflow revision authenticates and decrypts only inside
each native replay job, using the scoped secret. ARM64 and x86-64 replays run
sequentially. Their public results bind the ciphertext, original archive and
manifest digests; private plaintext and raw diagnostic cleanup steps run on
success or failure. Retain both proofs before deleting the temporary secret, key and
evidence Git ref. Repository source-cleanliness checks remain strict.

To replay a retained corpus with another locally built image:

```bash
uv run python scripts/localnet_replay_corpus.py \
  --corpus .artifacts/localnet-e2e/<run-id>/replay-corpus \
  --image xian-node-integrated:local --output .artifacts/replay-check
```

The corpus must record an execution policy that matches the selected image.
Use a fresh output directory for each replay. See the
[public E2E guide](../xian-docs-web/node/localnet-e2e.md) for the coverage and
interpretation of these checks.

`make localnet-e2e` runs the five-validator Malachite suite with native
processes and a disposable PostgreSQL container. It builds the Rust release
binary from `../xian-abci/malachite-node` unless `LOCALNET_E2E_BUILD=0` is set.
Use `LOCALNET_E2E_ENGINE=cometbft` for the Compose-based CometBFT lane.

The CometBFT harness uses periodic blocks with a one-second interval, including when
throughput tuning is selected. Its lifecycle, quorum, and full-store restore checks
need later idle heights. Set `XIAN_LOCALNET_BLOCK_POLICY_INTERVAL` to choose
another periodic interval; an explicit `on_demand` mode is refused before
bootstrap. On-demand production remains available in localnet workload and
performance flows.

In the CometBFT lane, `02-block-cadence` temporarily measures `on_demand`,
`idle_interval` and `periodic` modes, including recovery after a brief validator
absence. Stage21 repeats those measurements while evidence-retention growth is
pending, then verifies full-store restore and restart continuity. Every rehearsal
restores the exact prior configuration before later phases. Observation windows
contain no probe transactions; real consensus work such as liveness recovery or
pending slash processing can still require blocks.

Fresh CometBFT full-suite bootstrap first runs a separate three-validator stale-time
preflight, then stops it before starting the five-validator chain. Its genesis
time is deliberately old; the proof records actual H1 transactions and the
successor's clock jump, rather than claiming a real multi-day wall-clock wait.
Resuming later phases does not repeat that extra chain. The five-node cadence phase also checks
one positive-period unbond, its automatic successor anchor, early claim denial,
and preservation of that captured lock after temporarily setting the period to
zero. It restores the original policy and retains the test token as locked stake.

`localnet-e2e` prints `[localnet-e2e] starting ...` and `completed ...` phase
markers. Per-phase JSON, the final node report, and the summary live under
`.artifacts/localnet-e2e/<run-id>/`; use those files to resume or debug a long
run without guessing which layer is active.
Failed phases also retain their error and bounded node/peer/container diagnostics
under `<phase>-failure/nodes.json` before release-gate cleanup.

For automation, prefer the backend command equivalents where available:

```bash
python3 ./scripts/backend.py validate
python3 ./scripts/backend.py localnet-init --nodes 5 --clean
python3 ./scripts/backend.py localnet-up --wait-for-health
python3 ./scripts/backend.py localnet-e2e --engine malachite
```

## Principles

- **Runtime plumbing, not operator UX.** Images, Compose topology, smoke
  flows, and localnet harnesses live here. User-facing lifecycle commands
  live in `xian-cli`.
- **`scripts/backend.py` is the stable machine contract.** External callers
  (CLI, CI, automation) target it. The `Makefile` is for developers and
  debugging.
- **Optional layers stay optional.** Monitoring, dashboard, BDS,
  DEX automation, and IntentKit are easy to enable without becoming
  required to understand the core node.
- **Fail-closed network bindings.** Loopback by default; public exposure is
  always an explicit opt-in flag.
- **Localnet flows are product safety nets, not product packaging.** They
  smoke-test cross-repo behavior after the core node starts; product repos own
  their installer entrypoints.
- **Independent sibling repos stay independent.** `xian-intentkit` and
  `xian-dex-automation` are attached as optional services without copying
  their topology into this repo.

## Key Directories

- `docker/` — runtime image build definitions for the node and BDS layers.
- `docker-compose-*.yml` — Compose topology files (`abci`, `abci-bds`,
  `abci-dev`, `contracting`, `intentkit`, `localnet`, `monitoring`).
- `scripts/` — backend control plane (`backend.py`), release orchestrator,
  smoke flows, localnet tooling, and TPS benchmarks.
- `monitoring/` — Prometheus, node-exporter, Grafana dashboards (including
  dedicated `Xian VM Runtime` and `Xian BDS Recovery`), alert rules with their
  promtool tests, and the Alertmanager wiring guide.
- `workloads/` — localnet workload fixtures and contracts.
- `contracts/` — stack-local runtime contract mount; localnet bootstrap pulls
  product bundles from their owning repos (e.g. `xian-dex`).
- `tests/` — backend, smoke, and harness coverage.
- `docs/` — runtime, release, and governance notes.

## Backend Surface

The stable interface exposed by `scripts/backend.py` covers:

- `validate`
- `start`, `stop`, `status`
- `endpoints`, `health`
- `bds-snapshot-export`, `bds-snapshot-import`
- `smoke`, `smoke-cli`
- `localnet-*` flows
- `localnet-dex-bootstrap` for opt-in canonical DEX deployment
- `localnet-node-report` for fixed VM node capability checks

Use the `Makefile` for lower-level debugging, image builds, and developer
shell access. Use `xian-cli` for human-facing operator workflows.

## Capabilities

- build and run the local Xian runtime: one container runs CometBFT and the
  node (the optional dashboard runs from the same image)
- run canonical-network nodes from pinned published `xian-node` release
  images, with source builds available as a local override
- expose a stable machine-facing backend command surface
  (`scripts/backend.py`)
- start optional dashboard, BDS, Prometheus, and Grafana layers
- start an optional stack-managed DEX automation service for deterministic,
  rule-based DEX actions
- attach a stack-managed `xian-intentkit` deployment while keeping its repo
  and Compose files independent
- run smoke checks and CLI-driven smoke flows
- initialize multi-node localnets and drive workload scenarios against them
- ship monitoring dashboards and alert rules that match validated operator
  profiles

## Validation

```bash
make validate
make smoke
make smoke-cli
```

Exercise the production GraphQL configuration against a disposable PostgreSQL
18.7 database with populated BDS tables:

```bash
docker build -f docker/postgraphile.Dockerfile -t xian-postgraphile:check .
XIAN_POSTGRAPHILE_TEST_IMAGE=xian-postgraphile:check uv run --locked pytest -q tests/test_postgraphile_native.py
```

CI runs this contract test. It checks SDK event reads, large numeric IDs,
cursor pagination, native JSON, filters, aggregates, relations, GraphiQL,
request limits and read-only permissions. It also validates query documents
from the SDK, MCP server and Telegram bot checkouts against the generated
schema. The test removes only its own containers and network.

Both smoke commands create fresh temporary node/data directories and credentials,
unique image tags and Compose projects, and free loopback ports. They override
inherited runtime settings, including Make command-line overrides, and clean up
only their own resources on success, failure or interruption. Each run builds
its own image; shared image tags and existing node homes are never reused.
Cleanup failures return an error and retain the run directory for diagnosis.

`make smoke-cli` checks the CLI operator flow; `make release-safety` runs the
full release gate before tagging.

## Related Docs

- [AGENTS.md](AGENTS.md) — repo-specific guidance for AI agents and contributors
- [docs/README.md](docs/README.md) — index of internal docs
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — major components and dependency direction
- [docs/BACKLOG.md](docs/BACKLOG.md) — open work and follow-ups
- [docs/RELEASES.md](docs/RELEASES.md) — release process, signing, and reproducibility checks
- [docs/RUNTIME_LIMITS.md](docs/RUNTIME_LIMITS.md) — runtime resource limits and policy
- [docs/RUNTIME_RELEASE_BACKLOG.md](docs/RUNTIME_RELEASE_BACKLOG.md) — runtime release follow-ups
- [docs/LOCALNET_PROTOCOL_SAFETY.md](docs/LOCALNET_PROTOCOL_SAFETY.md) — 5-validator protocol safety harness
- [docs/LOCALNET_WORKLOAD_BACKLOG.md](docs/LOCALNET_WORKLOAD_BACKLOG.md) — localnet workload follow-ups
